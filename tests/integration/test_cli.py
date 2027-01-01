"""G9: `refinery` CLI over the shared services."""

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from typer.testing import CliRunner

from app.cli import app
from app.core import database
from app.core.config import settings
from app.core.orchestrator import PipelineOrchestrator
from tests.pipeline_helpers import make_mkv, make_mp3, tree_digest

pytestmark = pytest.mark.integration


@pytest.fixture
def fixtures(tmp_path, monkeypatch):
    for name in ("WORK_DIR", "ARCHIVE_DIR", "QUARANTINE_DIR"):
        monkeypatch.setattr(settings, name, str(tmp_path / name.lower()))
    for name in (
        "MUSIC_ROOT",
        "MOVIES_ROOT",
        "TV_ROOT",
        "AUDIOBOOKS_ROOT",
        "CALIBRE_LIBRARY",
    ):
        monkeypatch.setattr(settings, name, str(tmp_path / "lib" / name.lower()))
    monkeypatch.setattr(settings, "LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(  # these tests plan a movie too; music-only is the shipped default
        settings, "ENABLED_TYPES", ["music", "movie", "series", "audiobook", "ebook"]
    )
    # a DB per test for the commands that are not dry runs; none of it exists until used
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'real.sqlite'}")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(
        database,
        "AsyncSessionLocal",
        sessionmaker(engine, expire_on_commit=False, class_=AsyncSession),
    )
    src = tmp_path / "fixtures"
    src.mkdir()
    monkeypatch.setattr(settings, "INPUT_DIR", str(src))
    make_mp3(src / "song.mp3", artist="A", album="B", title="C", date="2020", track="1")
    make_mkv(src / "Test Movie (2020).mkv")
    return src


def _refinery(*args):
    return CliRunner().invoke(app, [str(a) for a in args])


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def _media(tmp_path: Path) -> dict[str, str]:
    """Digest of every place a user's media can be."""
    return tree_digest(
        *(tmp_path / d for d in ("fixtures", "lib", "archive_dir", "quarantine_dir"))
    )


def _assert_only_wrote_dry_run(tmp_path: Path, before: dict[str, str]) -> None:
    """R-SAFE-4: nothing changed or removed, and new files only under work/dry-run/."""
    work = tmp_path / "work_dir"
    after = tree_digest(tmp_path)
    assert [k for k, v in before.items() if after.get(k) != v] == []
    assert [
        k
        for k in after.keys() - before.keys()
        if k != str(work) and not Path(k).is_relative_to(work / "dry-run")
    ] == []


def _json_rows(text: str) -> list[dict]:
    decoder = json.JSONDecoder()
    rows, i = [], 0
    while (i := text.find("{", i)) != -1:
        row, i = decoder.raw_decode(text, i)
        rows.append(row)
    return rows


def _publish_song(fixtures: Path, tmp_path: Path) -> tuple[str, Path]:
    """`run` the music fixture for real; (sha256 of the original, published file)."""
    original = hashlib.sha256((fixtures / "song.mp3").read_bytes()).hexdigest()
    result = _refinery("run", "--type", "music", fixtures)
    assert result.exit_code == 0, result.output
    (published,) = (tmp_path / "lib").rglob("*.mp3")
    return original, published


def test_help_lists_every_command():
    out = CliRunner().invoke(app, ["--help"]).output
    for cmd in ("scan", "plan", "approve", "run", "verify", "audit"):
        assert cmd in out


def test_run_dry_run_prints_plan_table_and_writes_nothing_outside_work(
    fixtures, tmp_path
):
    before = tree_digest(tmp_path)
    mtimes = {p: p.stat().st_mtime_ns for p in fixtures.iterdir()}
    result = CliRunner().invoke(app, ["run", "--dry-run", str(fixtures)])
    assert result.exit_code == 0, result.output
    assert "song.mp3" in result.output
    assert "Test Movie" in result.output
    assert {p: p.stat().st_mtime_ns for p in fixtures.iterdir()} == mtimes
    _assert_only_wrote_dry_run(tmp_path, before)
    # one preflight report per item
    assert len(list((tmp_path / "work_dir" / "dry-run").glob("*.json"))) == 2


def test_type_filter_limits_items(fixtures):
    result = CliRunner().invoke(
        app, ["plan", "--dry-run", "--type", "music", str(fixtures)]
    )
    assert result.exit_code == 0, result.output
    assert "copy/tag: 1" in result.output  # the song is planned
    assert "enriched: 1" in result.output  # the movie is classified but out of scope


def test_plan_reports_library_and_writes_nothing(fixtures, tmp_path):
    before = tree_digest(tmp_path)
    mtimes = {p: p.stat().st_mtime_ns for p in fixtures.iterdir()}
    result = CliRunner().invoke(app, ["plan", str(fixtures)])  # no --dry-run needed
    assert result.exit_code == 0, result.output
    assert "2 items" in result.output and "estimated disk" in result.output
    assert {p: p.stat().st_mtime_ns for p in fixtures.iterdir()} == mtimes
    _assert_only_wrote_dry_run(tmp_path, before)


@pytest.mark.parametrize("command", ["scan", "approve"])
def test_other_dry_runs_write_only_under_work_dry_run(command, fixtures, tmp_path):
    before = tree_digest(tmp_path)
    result = _refinery(command, "--dry-run", fixtures)
    assert result.exit_code == 0, result.output
    _assert_only_wrote_dry_run(tmp_path, before)


def test_approve_changes_no_media_and_repeats_as_a_no_op(fixtures, tmp_path):
    before = _media(tmp_path)
    first = _refinery("approve", "--type", "music", fixtures)
    assert first.exit_code == 0, first.output
    assert "approved 1" in first.output
    again = _refinery("approve", "--type", "music", fixtures)
    assert again.exit_code == 0, again.output
    assert "approved 0" in again.output
    assert _media(tmp_path) == before
    for root in ("lib", "archive_dir", "quarantine_dir"):
        assert _files(tmp_path / root) == []


def test_review_flagged_items_need_include_review(fixtures, tmp_path, monkeypatch):
    monkeypatch.setattr(
        PipelineOrchestrator, "_needs_review", staticmethod(lambda item: True)
    )
    before = _media(tmp_path)
    ran = _refinery("run", "--type", "music", fixtures)
    assert ran.exit_code == 0, ran.output
    held = _refinery("approve", "--type", "music", fixtures)
    assert held.exit_code == 0, held.output
    assert "approved 0" in held.output
    asked = _refinery("approve", "--include-review", "--type", "music", fixtures)
    assert asked.exit_code == 0, asked.output
    assert "approved 1" in asked.output
    assert _media(tmp_path) == before  # approving alone publishes nothing
    assert _files(tmp_path / "lib") == []


def test_run_archives_the_original_unchanged_and_a_rerun_changes_nothing(
    fixtures, tmp_path
):
    song = (fixtures / "song.mp3").read_bytes()
    movie = (fixtures / "Test Movie (2020).mkv").read_bytes()
    _publish_song(fixtures, tmp_path)
    (archived,) = _files(tmp_path / "archive_dir")
    assert archived.read_bytes() == song
    assert not (fixtures / "song.mp3").exists()
    # outside --type: left where it was
    assert (fixtures / "Test Movie (2020).mkv").read_bytes() == movie

    (fixtures / "song.mp3").write_bytes(song)  # the same file dropped in again
    before = _media(tmp_path)
    again = _refinery("run", "--type", "music", fixtures)
    assert again.exit_code == 0, again.output
    assert _media(tmp_path) == before


def test_verify_passes_a_good_library_and_changes_nothing(fixtures, tmp_path):
    _publish_song(fixtures, tmp_path)
    before = _media(tmp_path)
    result = _refinery("verify", tmp_path / "lib")
    assert result.exit_code == 0, result.output
    (row,) = _json_rows(result.stdout)
    assert row["ok"] is True and row["problems"] == []
    assert _media(tmp_path) == before


@pytest.mark.parametrize("problem", ["sha256 changed", "missing"])
def test_verify_reports_drift_and_does_not_touch_any_file(problem, fixtures, tmp_path):
    _, published = _publish_song(fixtures, tmp_path)
    if problem == "missing":
        published.unlink()
    else:
        published.write_bytes(published.read_bytes() + b"drift")
    before = _media(tmp_path)
    result = _refinery("verify", tmp_path / "lib")
    assert result.exit_code == 1, result.output
    (row,) = _json_rows(result.stdout)
    assert row["ok"] is False and problem in row["problems"]
    assert _media(tmp_path) == before  # no repair, no delete, no restore


def test_audit_changes_no_files_and_repeats_the_same(fixtures, tmp_path):
    original, _ = _publish_song(fixtures, tmp_path)
    before = _media(tmp_path)
    first = _refinery("audit", tmp_path / "lib")
    assert first.exit_code == 0, first.output
    (row,) = _json_rows(first.stdout)
    assert row["id"] == original
    assert isinstance(json.loads(row["issues"]), list)
    again = _refinery("audit", tmp_path / "lib")
    assert again.exit_code == 0, again.output
    assert _json_rows(again.stdout) == [row]
    assert _media(tmp_path) == before
    # an audited item is still covered by verify
    checked = _refinery("verify", tmp_path / "lib")
    assert checked.exit_code == 0, checked.output
    assert [r["id"] for r in _json_rows(checked.stdout)] == [original]


def test_audit_skips_items_that_were_never_published(fixtures, tmp_path):
    approved = _refinery("approve", "--type", "music", fixtures)
    assert approved.exit_code == 0, approved.output
    result = _refinery("audit", fixtures)
    assert result.exit_code == 0, result.output
    assert _json_rows(result.stdout) == []
    assert "approved 0" in _refinery("approve", "--type", "music", fixtures).output
