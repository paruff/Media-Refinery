"""#104: *_URL settings are http(s) only and have no trailing slash; a bad one turns the server off."""

import logging

import pytest

from app.core.config import Settings

URL_KEYS = ["PLEX_URL", "JELLYFIN_URL", "ABS_URL", "MUSIC_ASSISTANT_URL"]


@pytest.mark.parametrize("key", URL_KEYS)
def test_trailing_slashes_and_whitespace_are_trimmed(monkeypatch, key):
    monkeypatch.setenv(key, "  http://media.lan:8096/base//  ")
    assert getattr(Settings(_env_file=None), key) == "http://media.lan:8096/base"


@pytest.mark.parametrize("key", URL_KEYS)
@pytest.mark.parametrize(
    "bad",
    [
        "media.lan:8096",
        "ftp://media.lan",
        "http://",
        "http://media.lan:port",
        "http://media.lan:99999",
        "http://[::1",
        "http://media.lan?x=1",
        "http://media.lan#frag",
    ],
)
def test_a_bad_url_warns_and_disables_without_logging_the_value(
    monkeypatch, caplog, key, bad
):
    monkeypatch.setenv(key, bad)
    with caplog.at_level(logging.WARNING):
        assert getattr(Settings(_env_file=None), key) == ""
    assert key in caplog.text
    assert bad not in caplog.text


@pytest.mark.parametrize("url", ["", "https://media.lan", "http://[::1]:8096"])
def test_empty_and_valid_urls_pass_silently(monkeypatch, caplog, url):
    monkeypatch.setenv("PLEX_URL", url)
    with caplog.at_level(logging.WARNING):
        assert url == Settings(_env_file=None).PLEX_URL
    assert caplog.text == ""


def test_credentials_in_a_bad_url_never_reach_the_log(monkeypatch, caplog):
    monkeypatch.setenv("JELLYFIN_URL", "htp://admin:hunter2@media.lan")
    with caplog.at_level(logging.WARNING):
        assert Settings(_env_file=None).JELLYFIN_URL == ""
    assert "hunter2" not in caplog.text
