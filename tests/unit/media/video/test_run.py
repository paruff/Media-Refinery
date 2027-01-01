"""run(): a failed tool logs only the tail of stderr; callers still get all of it."""

import logging
import subprocess
import sys

import pytest

from app.media.video._run import run

TAIL = 2000
STDERR = "START-OF-STDERR" + "x" * (TAIL * 2) + "END-OF-STDERR"
FAILING = [
    sys.executable,
    "-c",
    f"import sys; sys.stderr.write({STDERR!r}); sys.exit(3)",
]


def _logged(caplog):
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    return record.getMessage()


def _assert_only_tail(message):
    assert "exited 3" in message
    assert message.endswith(STDERR[-TAIL:])
    assert "START-OF-STDERR" not in message


def test_failed_run_logs_only_the_tail_and_returns_all_of_stderr(caplog):
    result = run(FAILING)

    assert result is not None
    assert result.stderr == STDERR
    _assert_only_tail(_logged(caplog))


def test_checked_failure_logs_only_the_tail_and_raises_with_all_of_stderr(caplog):
    with pytest.raises(subprocess.CalledProcessError) as raised:
        run(FAILING, check=True)

    assert raised.value.stderr == STDERR
    _assert_only_tail(_logged(caplog))
