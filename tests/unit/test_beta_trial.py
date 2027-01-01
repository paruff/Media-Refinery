"""#198: scripts/beta_trial.sh trials one media type at a time (music unless told otherwise).

Docker is replaced by a stub that records its arguments, so this runs anywhere.
"""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "beta_trial.sh"
pytestmark = pytest.mark.unit


def trial(tmp_path, *args):
    """Run the script on an empty library; return (result, one line per docker call)."""
    log = tmp_path / "docker.log"
    log.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    stub.chmod(0o755)
    lib = tmp_path / "lib"
    lib.mkdir()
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
