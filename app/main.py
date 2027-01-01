import asyncio
import contextlib
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.auth import check_bind_security, is_loopback, require_token
from app.api.v1.items import router as items_router
from app.api.v1.ops import router as ops_router
from app.api.v1.ops import secured as ops_secured_router
from app.core.config import settings
from app.core.database import AsyncSessionLocal, init_db
from app.core.orchestrator import PipelineConfig
from app.core.watcher import InputWatcher
from app.services.refinery import build_orchestrator
from app.ui.routes import HERE as UI_DIR
from app.ui.routes import router as ui_router

logger = logging.getLogger("uvicorn")
LOG_FILE_NAME = "rotation.log"
LOG_HANDLER_NAME = "media-refinery"


def remove_log_handlers() -> None:
    """Detach and close what configure_logging() added."""
    for handler in [h for h in logger.handlers if h.get_name() == LOG_HANDLER_NAME]:
        logger.removeHandler(handler)
        handler.close()


def configure_logging() -> None:
    """Structured logging to stdout and a rotating file under settings.LOG_DIR."""
    # httpx logs every request URL at INFO, and provider URLs carry API keys (R-SAFE-6)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    log_dir = Path(settings.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = str((log_dir / LOG_FILE_NAME).resolve())
    if any(getattr(h, "baseFilename", None) == log_file for h in logger.handlers):
        return
    remove_log_handlers()  # LOG_DIR changed: replace the old pair, don't stack another
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    file_handler = RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3)
    stdout_handler = logging.StreamHandler(sys.stdout)
    for handler in (stdout_handler, file_handler):
        handler.set_name(LOG_HANDLER_NAME)
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def _log_worker_exit(task: asyncio.Task) -> None:
    """The worker only ends on shutdown; any other exit must be loud, /ready then fails."""
    if not task.cancelled() and (exc := task.exception()):
        logger.error("Pipeline worker stopped", exc_info=exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    check_bind_security(settings.API_HOST, settings.API_TOKEN)
    await init_db()
    orchestrator = build_orchestrator(
        AsyncSessionLocal, PipelineConfig.from_settings(), logger=logger
    )
    worker = asyncio.create_task(orchestrator.run_forever())
    worker.add_done_callback(_log_worker_exit)
    watcher = InputWatcher(settings.INPUT_DIR, AsyncSessionLocal, logger=logger)
    watcher.run()  # non-blocking; must run on the loop thread
    app.state.orchestrator = orchestrator
    app.state.worker = worker
    app.state.watcher = watcher
    try:
        yield
    finally:
        watcher.stop()
        orchestrator.running = False
        worker.cancel()
        try:
            with contextlib.suppress(asyncio.CancelledError):
                await worker
        finally:
            await orchestrator.notifier.aclose()  # sends what is queued, then closes


app = FastAPI(title="Media Normalizer Daemon Edition", lifespan=lifespan)

UI_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Anti-clickjacking/sniffing everywhere; a strict CSP on the UI (the API docs use a CDN)."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/ui"):
        response.headers["Content-Security-Policy"] = UI_CSP
    return response


def allowed_hosts() -> list[str]:
    """A loopback bind has no token, so by default only loopback Host names are served: a
    DNS-rebinding page (evil.example -> 127.0.0.1) is then refused. Set MR_ALLOWED_HOSTS to widen."""
    if settings.ALLOWED_HOSTS == ["*"] and is_loopback(settings.API_HOST):
        return ["localhost", "127.0.0.1", "[::1]"]
    return settings.ALLOWED_HOSTS


app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())

app.include_router(
    ops_router, include_in_schema=False
)  # /health and /ready stay at the root for probes
app.include_router(ops_router, prefix="/api/v1")
secured = [Depends(require_token)]
app.include_router(ops_secured_router, prefix="/api/v1", dependencies=secured)
app.include_router(items_router, prefix="/api/v1", dependencies=secured)
app.include_router(ui_router)
app.mount("/ui/static", StaticFiles(directory=UI_DIR / "static"), name="ui-static")
