"""Pictures and subtitle files get their own outcome, not the video path (#108)."""

import subprocess

import pytest
import pytest_asyncio

from app.core.orchestrator import PipelineOrchestrator
from app.models.media import FileState, MediaItem
from tests.pipeline_helpers import import_input, make_config, make_session_factory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

SRT = "1\n00:00:00,000 --> 00:00:01,000\nhello\n"


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *args], check=True)


@pytest_asyncio.fixture
async def env(tmp_path):
    cfg = make_config(tmp_path)
    engine, factory = await make_session_factory(tmp_path)
    yield cfg, factory
    await engine.dispose()


async def _run(cfg, factory):
    ids = await import_input(cfg, factory)
    await PipelineOrchestrator(factory, cfg).run_until_idle()
    async with factory() as session:
        return [await session.get(MediaItem, i) for i in ids]


@pytest.mark.parametrize("name", ["subs.srt", "scan.bmp"])
async def test_subtitle_and_image_files_are_quarantined_in_place(env, name):
    cfg, factory = env
    source = cfg.input_dir / name
    if source.suffix == ".srt":
        source.write_text(SRT)
    else:
        _ffmpeg("-f", "lavfi", "-i", "color=s=32x32", "-frames:v", "1", str(source))
    original = source.read_bytes()

    (item,) = await _run(cfg, factory)

    assert item.state == FileState.quarantined
    assert item.error_log.startswith("no_media")
    assert source.read_bytes() == original, "R-SAFE-1: the original is not touched"


@pytest.mark.parametrize("name", ["NOTES.txt", "film.nfo", "dump.bin"])
async def test_text_files_ffmpeg_draws_as_video_are_quarantined(env, name):
    """ffprobe renders these as ANSI/binary-text video; they must not become a movie (#243)."""
    cfg, factory = env
    source = cfg.input_dir / name
    # these exact bytes also pass the probe ffmpeg uses for .bin
    source.write_text(
        "BBC Shakespeare Collection - notes\n"
        "Disc 1: A Midsummer Night s Dream (1981)\n" * 40
    )
    original = source.read_bytes()

    (item,) = await _run(cfg, factory)

    assert item.state == FileState.quarantined
    assert item.error_log.startswith("no_media")
    assert source.read_bytes() == original, "R-SAFE-1: the original is not touched"


@pytest.mark.parametrize("name", ["cover.mp3", "raw.mjpeg"])
async def test_media_that_looks_like_a_picture_is_still_processed(env, name):
    cfg, factory = env
    source = cfg.input_dir / name
    if source.suffix == ".mp3":
        art = cfg.input_dir.parent / "art.png"
        _ffmpeg("-f", "lavfi", "-i", "color=s=32x32", "-frames:v", "1", str(art))
        _ffmpeg(
            *("-f", "lavfi", "-i", "sine=duration=2", "-i", str(art)),
            *("-map", "0", "-map", "1", "-c:v", "copy"),
            *("-disposition:v", "attached_pic", str(source)),
        )
    else:
        _ffmpeg("-f", "lavfi", "-i", "testsrc=s=64x64:r=5:d=2", str(source))

    (item,) = await _run(cfg, factory)

    assert not str(item.error_log or "").startswith("no_media")
