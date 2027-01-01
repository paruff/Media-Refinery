"""G11 review: container->server path mapping, one rescan per album/run, guarded orchestrator call."""

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.orchestrator import PipelineOrchestrator
from app.services.notify import Notifier, map_path
from tests.pipeline_helpers import make_config, make_session_factory

pytestmark = pytest.mark.asyncio


def cfg(**over):
    base = {
        "PLEX_URL": "http://plex:32400/",
        "PLEX_TOKEN": "pt",
        "PLEX_SECTIONS": {"music": "3", "movie": "1"},
        "JELLYFIN_URL": "http://jf:8096",
        "JELLYFIN_API_KEY": "jk",
        "ABS_URL": "http://abs:80",
        "ABS_TOKEN": "at",
        "ABS_LIBRARY_ID": "lib9",
        "MUSIC_ASSISTANT_URL": "http://ma:8095",
        "MUSIC_ASSISTANT_TOKEN": "mt",
        "NOTIFY_PATH_MAP": {},
    }
    return SimpleNamespace(**{**base, **over})


def notifier(config=None, **kw):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Notifier(config or cfg(), client, **kw), seen


def names(seen):
    return [f"{r.url.host}{r.url.path}" for r in seen]


# ---- path mapping ---------------------------------------------------------
def test_map_path_uses_the_longest_matching_prefix():
    mapping = {"/output": "/data", "/output/Movies": "/mnt/films"}
    assert map_path("/output/Movies/Dune (2021)", mapping) == "/mnt/films/Dune (2021)"
    assert map_path("/output/Music/A", mapping) == "/data/Music/A"
    assert map_path("/elsewhere/x", mapping) == "/elsewhere/x"
    assert map_path("/outputs/x", mapping) == "/outputs/x"  # whole path segments only


async def test_plex_and_jellyfin_receive_server_side_paths():
    n, seen = notifier(cfg(NOTIFY_PATH_MAP={"/output/Music": "/data/music"}))
    await n.published("music", Path("/output/Music/Artist/Album/01.flac"))
    plex = next(r for r in seen if r.url.host == "plex")
    jf = next(r for r in seen if r.url.host == "jf")
    assert plex.url.params["path"] == "/data/music/Artist/Album"
    assert b"/data/music/Artist/Album" in jf.content


async def test_trailing_slash_in_server_url_does_not_double_the_slash():
    n, seen = notifier()
    await n.published("music", Path("/o/Music/A/B/1.flac"))
    assert "//" not in next(r for r in seen if r.url.host == "plex").url.path


# ---- batching -------------------------------------------------------------
async def test_an_album_causes_one_rescan_per_server_not_one_per_track():
    n, seen = notifier()
    tracks = [Path(f"/o/Music/A/B/{i:02d}.flac") for i in range(12)]
    await n.published_batch("music", tracks)
    assert names(seen).count("plex/library/sections/3/refresh") == 1
    assert names(seen).count("jf/Library/Media/Updated") == 1
    assert names(seen).count("ma/api") == 1


async def test_two_albums_get_two_folder_rescans_but_one_library_wide_sync():
    n, seen = notifier()
    await n.published_batch("music", [Path("/o/M/A/1.flac"), Path("/o/M/B/1.flac")])
    assert names(seen).count("plex/library/sections/3/refresh") == 2
    assert names(seen).count("ma/api") == 1


async def test_schedule_coalesces_publishes_until_flush():
    n, seen = notifier(quiet=3600)  # never fires on its own in the test
    for i in range(5):
        n.schedule("audiobook", Path(f"/o/Books/X/{i}.m4b"))
    assert seen == []
    await n.flush()
    assert names(seen) == ["abs/api/libraries/lib9/scan"]


async def test_a_publish_during_a_flush_does_not_cancel_the_inflight_rescan():
    gate, seen = asyncio.Event(), []

    async def handler(req):
        await gate.wait()  # the server is slow: the flush is mid-request
        seen.append(req)
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    n = Notifier(cfg(), client, quiet=0.01)
    n.schedule("audiobook", Path("/o/Books/X/1.m4b"))
    await asyncio.sleep(0.05)  # timer fired, flush is waiting on the server
    n.schedule("audiobook", Path("/o/Books/Y/1.m4b"))  # used to cancel that flush
    gate.set()
    await asyncio.sleep(0.1)
    await n.flush()
    assert names(seen).count("abs/api/libraries/lib9/scan") == 2


# ---- library ids ----------------------------------------------------------
async def test_audiobookshelf_url_without_library_id_warns_and_sends_nothing(caplog):
    n, seen = notifier(cfg(ABS_LIBRARY_ID=""))
    with caplog.at_level(logging.WARNING, logger="notify"):
        assert await n.published("audiobook", Path("/ab/A/B.m4b")) == []
    assert seen == []
    assert "ABS_LIBRARY_ID" in caplog.text


async def test_plex_url_without_any_section_id_warns(caplog):
    n, seen = notifier(cfg(PLEX_SECTIONS={}, JELLYFIN_URL="", MUSIC_ASSISTANT_URL=""))
    with caplog.at_level(logging.WARNING, logger="notify"):
        await n.published_batch("music", [Path("/m/A/1.flac"), Path("/m/B/1.flac")])
    assert seen == []
    assert caplog.text.count("PLEX_SECTIONS") == 1  # once per batch, not per folder


async def test_no_library_id_warning_for_a_type_the_server_does_not_take(caplog):
    n, _ = notifier(cfg(PLEX_SECTIONS={}, ABS_LIBRARY_ID=""))
    with caplog.at_level(logging.WARNING, logger="notify"):
        await n.published("ebook", Path("/b/x.epub"))
    assert caplog.text == ""


# ---- concurrency ----------------------------------------------------------
def all_at_once(expected):
    """Transport that answers only once `expected` requests are in flight together."""
    seen, everyone = [], asyncio.Event()

    async def handler(req):
        seen.append(req)
        if len(seen) == expected:
            everyone.set()
        await asyncio.wait_for(everyone.wait(), 1)  # sequential calls time out here
        return httpx.Response(200)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


async def test_the_servers_are_called_concurrently():
    client, seen = all_at_once(3)  # plex, jellyfin, music assistant
    n = Notifier(cfg(), client)
    assert await n.published("music", Path("/m/A/1.flac")) == []
    assert len(seen) == 3


async def test_a_flush_sends_the_media_types_concurrently():
    client, seen = all_at_once(4)  # 3 for music, 1 for audiobooks
    n = Notifier(cfg(), client, quiet=3600)
    n.schedule("music", Path("/m/A/1.flac"))
    n.schedule("audiobook", Path("/ab/B/1.m4b"))
    assert await n.flush() == []
    assert len(seen) == 4


async def test_a_large_backlog_is_sent_a_few_requests_at_a_time():
    running, peak = 0, 0

    async def handler(req):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    n = Notifier(cfg(), client)
    await n.published_batch("music", [Path(f"/m/A{i}/1.flac") for i in range(30)])
    assert 1 < peak <= 8


async def test_a_server_failing_for_several_folders_is_named_once():
    def down(req):
        raise httpx.ConnectError("down")

    n = Notifier(cfg(), httpx.AsyncClient(transport=httpx.MockTransport(down)))
    failed = await n.published_batch("music", [Path("/m/A/1"), Path("/m/B/1")])
    assert failed == ["plex", "jellyfin", "music_assistant"]


# ---- closing ---------------------------------------------------------------
async def test_aclose_sends_what_is_queued_then_closes_the_client():
    n, seen = notifier(quiet=3600)
    n.schedule("audiobook", Path("/o/Books/X/1.m4b"))
    await n.aclose()
    assert names(seen) == ["abs/api/libraries/lib9/scan"]
    assert n.client.is_closed


async def test_aclose_waits_for_a_rescan_already_in_flight():
    gate, done = asyncio.Event(), []

    async def handler(req):
        await gate.wait()
        done.append(req)
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    n = Notifier(cfg(), client, quiet=0.01)
    n.schedule("audiobook", Path("/o/Books/X/1.m4b"))
    await asyncio.sleep(0.05)  # the timer fired and is waiting on the server
    closing = asyncio.create_task(n.aclose())
    await asyncio.sleep(0.05)
    assert not client.is_closed
    gate.set()
    await closing
    assert len(done) == 1 and client.is_closed


async def test_app_shutdown_closes_the_notifier_client(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.main import app

    (tmp_path / "input").mkdir()
    monkeypatch.setattr(settings, "INPUT_DIR", str(tmp_path / "input"))
    monkeypatch.setattr(settings, "LOG_DIR", str(tmp_path / "logs"))

    async with app.router.lifespan_context(app):
        client = app.state.orchestrator.notifier.client
        assert not client.is_closed
    assert client.is_closed


# ---- orchestrator guard ---------------------------------------------------
async def test_a_notifier_bug_never_fails_the_published_item(tmp_path, caplog):
    cfg_ = make_config(tmp_path)
    engine, factory = await make_session_factory(tmp_path)
    bad = MagicMock()
    bad.schedule.side_effect = TypeError("PLEX_SECTIONS is not a dict")
    orch = PipelineOrchestrator(factory, cfg_, notifier=bad)
    with caplog.at_level(logging.WARNING):
        orch._notify("music", Path("/o/x.flac"))  # must not raise
    assert "notify" in caplog.text.lower()
    await engine.dispose()
