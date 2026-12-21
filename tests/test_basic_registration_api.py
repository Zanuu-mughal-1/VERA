"""Offline API boundary tests for basic email/password registration."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask
import pytest
from sqlalchemy.exc import DBAPIError

from app.auth.sessions import SESSION_COOKIE_NAME
from app.config import Settings


def _settings() -> Settings:
    settings = Settings()
    settings.database_url = "postgresql+psycopg://offline.invalid/test_test"
    settings.session_secret_key = "A" * 40 + "xy1!"
    settings.rate_limit_hmac_key = "B" * 40 + "xy2!"
    settings.session_cookie_secure = True
    return settings


def _app(monkeypatch):
    import app.auth as auth

    monkeypatch.setattr(auth, "get_settings", _settings)
    monkeypatch.setattr(auth, "validate_auth_runtime_config", lambda _settings: None)
    app = Flask("basic-registration-offline-test")
    auth.register_auth_blueprint(app)
    return app


def _cookie(response) -> str:
    header = response.headers.get("Set-Cookie", "")
    assert SESSION_COOKIE_NAME + "=" in header
    return header


def test_registration_is_public_needs_only_email_and_password_and_issues_session(monkeypatch):
    import app.auth as auth
    from app.auth.signup import SignupResult

    calls = []
    monkeypatch.setattr(auth, "register_user", lambda **kwargs: calls.append(kwargs) or SignupResult(
        "ok", uuid.UUID("33333333-3333-4333-8333-333333333333"),
        None, "raw-session", "csrf-value"))
    response = _app(monkeypatch).test_client().post("/api/v1/auth/register", json={
        "email": "new@example.test", "password": "LongEnoughPass!88"
    })
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    header = _cookie(response)
    assert "HttpOnly" in header and "Secure" in header and "SameSite=Lax" in header
    assert response.get_json()["csrf_token"] == "csrf-value"
    assert response.get_json()["active_workspace_id"] is None
    assert "workspace" not in response.get_json()
    assert len(calls) == 1
    assert set(calls[0]) == {"email_value", "password_value", "client_ip", "settings"}


@pytest.mark.parametrize("body", [{"password": "LongEnoughPass!88"}, {"email": "new@example.test"},
                                   {"email": "invalid", "password": "LongEnoughPass!88"},
                                   {"email": "new@example.test", "password": "short"}])
def test_basic_registration_rejects_missing_or_invalid_fields(monkeypatch, body):
    import app.auth as auth
    from app.auth.signup import SignupResult

    monkeypatch.setattr(auth, "register_user", lambda **_kwargs: SignupResult("unavailable"))
    response = _app(monkeypatch).test_client().post("/api/v1/auth/register", json=body)
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "REGISTRATION_UNAVAILABLE"
    assert response.headers["Cache-Control"] == "no-store"


def test_basic_registration_app_registers_no_invitation_routes(monkeypatch):
    app = _app(monkeypatch)
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert "/api/v1/auth/register" in rules
    assert not any("invitation" in rule for rule in rules)


def test_registration_response_does_not_forward_database_error_text(monkeypatch):
    import app.auth as auth

    def fail(**_kwargs):
        raise DBAPIError("connection", {}, RuntimeError("private detail"), False)

    monkeypatch.setattr(auth, "register_user", fail)
    response = _app(monkeypatch).test_client().post("/api/v1/auth/register", json={
        "email": "new@example.test", "password": "LongEnoughPass!88"
    })
    assert response.status_code == 503
    assert "private detail" not in response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store"


def test_registration_success_without_user_id_does_not_issue_session(monkeypatch):
    import app.auth as auth
    from app.auth.signup import SignupResult

    monkeypatch.setattr(auth, "register_user", lambda **_kwargs: SignupResult(
        "ok", None, None, "raw-session", "csrf-value"))
    response = _app(monkeypatch).test_client().post("/api/v1/auth/register", json={
        "email": "new@example.test", "password": "LongEnoughPass!88"
    })
    assert response.status_code == 422
    assert response.headers.get("Set-Cookie") is None
    assert response.headers["Cache-Control"] == "no-store"
    assert response.get_json()["error"]["code"] == "REGISTRATION_UNAVAILABLE"


def test_registration_cookie_authenticates_me_without_workspace(monkeypatch):
    import app.auth as auth
    from app.auth.sessions import SessionIdentity
    from app.auth.signup import SignupResult

    user_id = uuid.UUID("33333333-3333-4333-8333-333333333333")
    looked_up = []
    monkeypatch.setattr(auth, "register_user", lambda **_kwargs: SignupResult(
        "ok", user_id, None, "raw-session", "csrf-value"))

    def lookup(raw_token, _settings):
        looked_up.append(raw_token)
        return SessionIdentity(
            user_id=user_id,
            email="new@example.test",
            active_workspace_id=None,
            csrf_token="csrf-value",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=8),
        )

    monkeypatch.setattr(auth, "lookup_session", lookup)
    client = _app(monkeypatch).test_client()
    base_url = "https://vera.test"
    registered = client.post("/api/v1/auth/register", base_url=base_url, json={
        "email": "new@example.test", "password": "LongEnoughPass!88"
    })
    me = client.get("/api/v1/auth/me", base_url=base_url)

    assert registered.status_code == 201
    assert me.status_code == 200
    assert me.get_json()["user"] == {"id": str(user_id), "email": "new@example.test"}
    assert me.get_json()["active_workspace_id"] is None
    assert me.get_json()["csrf_token"] == "csrf-value"
    assert looked_up == ["raw-session"]
