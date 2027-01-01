"""#198: scripts/beta_trial.sh trials one media type at a time (music unless told otherwise).

Docker is replaced by a stub that records its arguments, so this runs anywhere.
"""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "beta_trial.sh"
pytestmark = pytest.mark.unit


def trial(tmp_path, *args, stub_extra=""):
    """Run the script on an empty library; return (result, one line per docker call)."""
    log = tmp_path / "docker.log"
    log.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n{stub_extra}')
    stub.chmod(0o755)
    lib = tmp_path / "lib"
    lib.mkdir(exist_ok=True)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)}
    result = subprocess.run(
        [str(SCRIPT), str(lib), *args], env=env, capture_output=True, text=True
    )
    return result, log.read_text().splitlines()


def test_trials_music_when_no_type_is_given(tmp_path):
    result, calls = trial(tmp_path)
    assert result.returncode == 0, result.stderr
    assert calls
    assert all('ENABLED_TYPES=["music"]' in c for c in calls)


def test_trials_the_given_type(tmp_path):
    result, calls = trial(tmp_path, "media-refinery:ci", "movie")
    assert result.returncode == 0, result.stderr
    assert calls
    assert all('ENABLED_TYPES=["movie"]' in c for c in calls)


def test_rejects_an_unknown_type_before_running_anything(tmp_path):
    # a typo like "movies" would otherwise process nothing and look like a clean trial
    result, calls = trial(tmp_path, "media-refinery:ci", "movies")
    assert result.returncode == 2
    assert "unknown media type: movies" in result.stderr
    assert calls == []


def test_counts_the_input_before_the_run_archives_it(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    for name in ("a.mp3", "b.mp3"):
        (lib / name).write_bytes(b"x")
    # the run moves published sources out of the input, as the real one does
    extra = f'case "$*" in *"refinery run"*) rm "{lib}/a.mp3" ;; esac\n'
    result, _ = trial(tmp_path, stub_extra=extra)
    assert result.returncode == 0, result.stderr
    assert "input files:  2 " in result.stdout


def test_prints_the_summary_and_fails_when_verify_fails(tmp_path):
    extra = 'case "$*" in *"refinery verify"*) exit 1 ;; esac\n'
    result, _ = trial(tmp_path, stub_extra=extra)
    assert result.returncode == 1
    assert "## summary" in result.stdout
    assert "verify: FAILED" in result.stdout
