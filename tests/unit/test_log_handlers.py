"""configure_logging() must not stack handlers on the global "uvicorn" logger (#108)."""

import logging

from app.main import configure_logging


def test_new_log_dir_replaces_the_previous_handlers(tmp_path, monkeypatch):
    logger = logging.getLogger("uvicorn")
    monkeypatch.setattr("app.main.settings.LOG_DIR", str(tmp_path / "first"))
    configure_logging()
    first = [h for h in logger.handlers if hasattr(h, "baseFilename")]
    count = len(logger.handlers)

    monkeypatch.setattr("app.main.settings.LOG_DIR", str(tmp_path / "second"))
    configure_logging()

    assert len(logger.handlers) == count
    files = [h.baseFilename for h in logger.handlers if hasattr(h, "baseFilename")]
    assert files == [str((tmp_path / "second" / "rotation.log").resolve())]
    assert first[0].stream is None, "the replaced file handler is closed"
