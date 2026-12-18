"""OAuth client comes from .env, and the token file is never left half-written."""

from __future__ import annotations

import json
from http.client import HTTPConnection
from threading import Event
from unittest.mock import MagicMock
from urllib.parse import urlparse

from google_auth_oauthlib.flow import InstalledAppFlow

from autoshorts.core import settings_manager
from autoshorts.core.paths import atomic_write


def _isolate_env(monkeypatch, tmp_path, values: dict[str, str]):
    env_file = tmp_path / ".env"
    env_file.write_text("".join(f'{k}="{v}"\n' for k, v in values.items()), encoding="utf-8")
    monkeypatch.setattr(settings_manager, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_SECRET", raising=False)
    return env_file


def test_client_file_is_built_from_env_when_missing(monkeypatch, tmp_path):
    _isolate_env(
        monkeypatch,
        tmp_path,
        {
            "GOOGLE_OAUTH_CLIENT_ID": "id-123.apps.googleusercontent.com",
            "GOOGLE_OAUTH_CLIENT_SECRET": "GOCSPX-test",
        },
    )
    target = tmp_path / "data" / "client_secret.json"
    assert settings_manager.ensure_client_secret_file(target) is True
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["installed"]["client_id"] == "id-123.apps.googleusercontent.com"
    assert payload["installed"]["client_secret"] == "GOCSPX-test"


def test_missing_env_credentials_are_reported(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path, {"GOOGLE_OAUTH_CLIENT_ID": "only-id"})
    assert settings_manager.get_google_oauth_client() is None
    assert (
        settings_manager.ensure_client_secret_file(tmp_path / "data" / "client_secret.json")
        is False
    )


def test_existing_client_file_is_left_alone(monkeypatch, tmp_path):
    _isolate_env(monkeypatch, tmp_path, {})
    target = tmp_path / "client_secret.json"
    target.write_text('{"installed": {}}', encoding="utf-8")
    assert settings_manager.ensure_client_secret_file(target) is True
    assert target.read_text(encoding="utf-8") == '{"installed": {}}'


def test_save_then_read_round_trips_through_env(monkeypatch, tmp_path):
    env_file = _isolate_env(monkeypatch, tmp_path, {})
    settings_manager.save_google_oauth_client("id-9.apps.googleusercontent.com", "GOCSPX-9")
    assert "GOOGLE_OAUTH_CLIENT_SECRET" in env_file.read_text(encoding="utf-8")
    assert settings_manager.get_google_oauth_client() == (
        "id-9.apps.googleusercontent.com",
        "GOCSPX-9",
    )


def test_atomic_token_write_leaves_no_partial_file(tmp_path):
    token = tmp_path / "token.json"
    token.write_text('{"refresh_token": "old"}', encoding="utf-8")
    atomic_write(token, '{"refresh_token": "new"}', encoding="utf-8")
    assert json.loads(token.read_text(encoding="utf-8")) == {"refresh_token": "new"}
    assert not list(tmp_path.glob("*.tmp"))


def _oauth_callback(redirect_uri: str, path: str) -> int:
    port = urlparse(redirect_uri).port
    assert port is not None
    connection = HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        connection.request("GET", path)
        result = connection.getresponse()
        result.read()
        return result.status
    finally:
        connection.close()


def test_callback_requires_the_active_oauth_state(monkeypatch, tmp_path):
    client_file = tmp_path / "client_secret.json"
    client_file.write_text("{}", encoding="utf-8")
    token_file = tmp_path / "token.json"
    completed = Event()
    flow = MagicMock()
    flow.authorization_url.return_value = ("https://accounts.google.com/", "expected-state")
    flow.credentials.to_json.return_value = '{"refresh_token": "test-token"}'
    monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file", lambda *_a, **_kw: flow)
    monkeypatch.setattr(settings_manager, "YOUTUBE_OAUTH_STATE", {})

    response = settings_manager.start_youtube_oauth_session(
        client_file, token_file, on_authorized=completed.set, timeout_sec=5.0
    )
    redirect_uri = response["redirect_uri"]

    assert _oauth_callback(redirect_uri, "/?code=wrong-code") == 400
    assert _oauth_callback(redirect_uri, "/?state=wrong-state&error=access_denied") == 400
    assert (
        _oauth_callback(redirect_uri, "/?state=expected-state&state=expected-state&code=wrong-code")
        == 400
    )
    assert _oauth_callback(redirect_uri, "/other?state=expected-state&code=wrong-code") == 404
    flow.fetch_token.assert_not_called()
    assert not token_file.exists()
    assert settings_manager.get_youtube_oauth_state()["status"] == "running"

    assert _oauth_callback(redirect_uri, "/?state=expected-state&code=connected") == 200
    assert completed.wait(3.0)
    flow.fetch_token.assert_called_once_with(code="connected", timeout=15)
    assert json.loads(token_file.read_text(encoding="utf-8")) == {"refresh_token": "test-token"}
    assert settings_manager.get_youtube_oauth_state()["status"] == "authorized"


def test_superseded_oauth_exchange_cannot_replace_new_credentials(monkeypatch, tmp_path):
    client_file = tmp_path / "client_secret.json"
    client_file.write_text("{}", encoding="utf-8")
    token_file = tmp_path / "token.json"
    exchanging = Event()
    finish_old_exchange = Event()
    old_listener_closed = Event()
    new_authorized = Event()
    old_flow, new_flow = MagicMock(), MagicMock()
    old_flow.authorization_url.return_value = ("https://accounts.google.com/", "old-state")
    new_flow.authorization_url.return_value = ("https://accounts.google.com/", "new-state")
    new_flow.credentials.to_json.return_value = '{"refresh_token": "new-token"}'

    def wait_to_finish_old_exchange(**_kwargs):
        exchanging.set()
        assert finish_old_exchange.wait(5.0)

    old_flow.fetch_token.side_effect = wait_to_finish_old_exchange
    flows = iter((old_flow, new_flow))
    monkeypatch.setattr(
        InstalledAppFlow, "from_client_secrets_file", lambda *_a, **_kw: next(flows)
    )
    monkeypatch.setattr(settings_manager, "YOUTUBE_OAUTH_STATE", {})

    old_session = settings_manager.start_youtube_oauth_session(client_file, token_file)
    old_listener = settings_manager._ACTIVE_OAUTH_SERVER
    close = old_listener.server_close

    def mark_closed() -> None:
        close()
        old_listener_closed.set()

    monkeypatch.setattr(old_listener, "server_close", mark_closed)
    try:
        assert _oauth_callback(old_session["redirect_uri"], "/?state=old-state&code=old") == 200
        assert exchanging.wait(3.0)
        new_session = settings_manager.start_youtube_oauth_session(
            client_file, token_file, on_authorized=new_authorized.set, timeout_sec=5.0
        )
        assert _oauth_callback(new_session["redirect_uri"], "/?state=new-state&code=new") == 200
        assert new_authorized.wait(3.0)
    finally:
        finish_old_exchange.set()

    assert old_listener_closed.wait(3.0)
    old_flow.credentials.to_json.assert_not_called()
    assert json.loads(token_file.read_text(encoding="utf-8")) == {"refresh_token": "new-token"}
    assert settings_manager.get_youtube_oauth_state()["status"] == "authorized"
