import json
import logging
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    AliasChoices,
    BeforeValidator,
    Field,
    ValidationInfo,
)
from pydantic_settings import BaseSettings, NoDecode

_ROOT = Path(__file__).parent.parent.parent
_log = logging.getLogger(__name__)


def _lenient_map(v: object) -> object:
    """Env JSON map; a malformed value disables the optional feature instead of aborting startup."""
    if not isinstance(v, str):
        return v
    try:
        parsed = json.loads(v) if v.strip() else {}
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        _log.warning("ignoring malformed JSON map setting: %.40r", v)
        return {}
    return parsed


LenientMap = Annotated[dict[str, str], NoDecode, BeforeValidator(_lenient_map)]


def _server_url(value: str, info: ValidationInfo) -> str:
    """http(s) with a host, no trailing slash; a bad value turns that optional server off."""
    url = value.strip().rstrip("/")
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises ValueError unless numeric and in range
        valid = (
            parts.scheme in ("http", "https")
            and bool(parts.hostname)
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        # never the value itself: a URL may embed credentials (R-SAFE-6)
        _log.warning("ignoring %s: not a plain http(s) URL", info.field_name)
        return ""
    return url


ServerURL = Annotated[str, AfterValidator(_server_url)]


class Settings(BaseSettings):
    DATABASE_URL: str = (
        f"sqlite+aiosqlite:///{_ROOT / 'data' / 'media_refinery.sqlite'}"
    )
    INPUT_DIR: str = str(_ROOT / "input")
    OUTPUT_DIR: str = str(_ROOT / "output")
    LOG_DIR: str = str(_ROOT / "logs")
    STAGING_DIR: str = str(_ROOT / "staging")
    # Pipeline spine (spec §5): library roots per type, work/archive/quarantine.
    MUSIC_ROOT: str = str(_ROOT / "output" / "Music")
    MOVIES_ROOT: str = str(_ROOT / "output" / "Movies")
    TV_ROOT: str = str(_ROOT / "output" / "TV")
    AUDIOBOOKS_ROOT: str = str(_ROOT / "output" / "Audiobooks")
    CALIBRE_LIBRARY: str = str(_ROOT / "output" / "Books")  # R-EBOOK-3
    EBOOK_FETCH_METADATA: bool = True  # R-EBOOK-2: fetch-ebook-metadata, non-fatal
    WORK_DIR: str = str(_ROOT / "work")
    ARCHIVE_DIR: str = str(_ROOT / "archive")
    QUARANTINE_DIR: str = str(_ROOT / "quarantine")
    DRY_RUN: bool = False
    TMDB_API_KEY: str = ""  # movie enrichment; empty = guessit names only
    TVDB_API_KEY: str = ""  # TV enrichment
    ACOUSTID_API_KEY: str = ""  # music identification; empty = embedded tags only
    ACOUSTID_MIN_SCORE: float = 0.85  # below this a music plan needs manual approval
    # Lead pipeline (G16): only these types are processed; others are experimental and off.
    ENABLED_TYPES: list[str] = ["music", "ebook", "audiobook", "movie", "series"]
    # Opt-in approval rules: media types ("music", "movie", "series", "audiobook", "ebook") that skip review.
    AUTO_APPROVE_TYPES: list[str] = []

    # R-API-1: loopback needs no token; any other bind host requires MR_API_TOKEN.
    API_HOST: str = Field(
        "127.0.0.1", validation_alias=AliasChoices("MR_API_HOST", "API_HOST")
    )
    # Opt-in Host allow-list (DNS-rebinding guard), e.g. MR_ALLOWED_HOSTS='["localhost","media.lan"]'.
    ALLOWED_HOSTS: list[str] = Field(
        ["*"], validation_alias=AliasChoices("MR_ALLOWED_HOSTS", "ALLOWED_HOSTS")
    )
    # Behind a reverse proxy every request has the proxy's address: with this on, the login
    # throttle keys on the last X-Forwarded-For entry (the one the proxy appended).
    TRUST_FORWARDED_FOR: bool = False
    API_TOKEN: str = Field(
        "", validation_alias=AliasChoices("MR_API_TOKEN", "API_TOKEN")
    )

    # R-NOTIFY: each server is optional; empty URL = off. Secrets via env only.
    PLEX_URL: ServerURL = ""
    PLEX_TOKEN: str = ""
    PLEX_SECTIONS: LenientMap = {}  # media type -> Plex section id
    JELLYFIN_URL: ServerURL = ""
    JELLYFIN_API_KEY: str = ""
    ABS_URL: ServerURL = ""
    ABS_TOKEN: str = ""
    ABS_LIBRARY_ID: str = ""
    MUSIC_ASSISTANT_URL: ServerURL = ""
    MUSIC_ASSISTANT_TOKEN: str = ""
    # container path prefix -> the path the media server sees, e.g. {"/output/Music": "/data/music"}
    NOTIFY_PATH_MAP: LenientMap = {}

    class Config:
        env_file = ".env"
        extra = "ignore"  # .env also feeds compose (PUID, DATA_DIR, ...)


settings = Settings()  # type: ignore[call-arg]  # API_* are env-only aliases
