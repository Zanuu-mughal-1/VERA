"""Offline validation and service contracts for basic registration."""

from __future__ import annotations

import unicodedata
import uuid

import pytest

from app.auth.signup import normalize_email
from app.config import Settings


def test_signup_email_is_trimmed_lowercase_and_unicode_normalized():
    decomposed = "Cafe\u0301.Owner@Example.test"
    assert normalize_email(decomposed) == unicodedata.normalize("NFC", decomposed).lower()


@pytest.mark.parametrize("value", ["", "missing-at", "@example.test", "x@", "x y@example.test", "x\x00@example.test"])
def test_signup_email_rejects_malformed_or_controlled_values(value):
    with pytest.raises(ValueError):
        normalize_email(value)


@pytest.mark.parametrize("value", [
    ".user@example.test", "user.@example.test", "user..name@example.test",
    "user@.example.com", "user@example..com", "user@-example.com",
    "user@example-.com", "user@" + ("a" * 64) + ".test",
])
def test_signup_email_rejects_malformed_local_and_domain_forms(value):
    with pytest.raises(ValueError):
        normalize_email(value)


def test_signup_email_preserves_common_valid_local_formats():
    assert normalize_email("First.Last+tag_1@sub-domain.example.test") == (
        "first.last+tag_1@sub-domain.example.test"
    )


def test_signup_email_normalizes_internationalized_domain_to_idna_ascii():
    assert normalize_email("User@b\u00fccher.example.test") == "user@xn--bcher-kva.example.test"


class _Result:
    def __init__(self, row):
        self._row = row

    def one(self):
        return self._row


class _Connection:
    def __init__(self, *, rate_allowed=True):
        self.calls = []
        self.rate_sqls = []
        self.rate_allowed = rate_allowed
        self.last_params = None

    def execute(self, statement, params=None):
        sql = str(statement)
        if "basic_registration_consume_rate_limit" in sql:
            self.calls.append("rate")
            self.rate_sqls.append(sql)
            return _Result((self.rate_allowed, 0 if self.rate_allowed else 30))
        if "vera_security.register_user" in sql:
            self.calls.append("basic_registration")
            self.last_params = params
            if not params["email"] or params["password_hash"] is None:
                return _Result(("invalid", None))
            return _Result(("ok", uuid.uuid4()))
        raise AssertionError("Unexpected SQL in offline registration service test")


class _Transaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, *_args):
        self.connection.calls.append("commit")
        return False


class _Engine:
    def __init__(self, *, rate_allowed=True):
        self.connection = _Connection(rate_allowed=rate_allowed)

    def begin(self):
        return _Transaction(self.connection)


def _settings():
    settings = Settings()
    settings.database_url = "postgresql+psycopg://offline.invalid/test_test"
    settings.session_secret_key = "session-key-that-is-long-and-unique-123!"
    settings.rate_limit_hmac_key = "rate-limit-key-that-is-long-and-unique-456!"
    return settings


def test_basic_registration_normalizes_email_hashes_password_and_passes_no_workspace(monkeypatch):
    import app.auth.signup as signup

    engine = _Engine()
    bcrypt_costs = []
    monkeypatch.setattr(signup, "get_auth_engine", lambda _settings: engine)

    def fake_hash(_conn, _password, *, cost):
        bcrypt_costs.append(cost)
        engine.connection.calls.append("bcrypt")
        return "bcrypt-hash"
    monkeypatch.setattr(signup, "hash_password_pgcrypto", fake_hash)
    result = signup.register_user(email_value=" Person@Example.Test ", password_value="StrongEnough!Pass99",
                                  client_ip="192.0.2.5", settings=_settings())
    assert result.outcome == "ok" and result.workspace_id is None
    assert engine.connection.calls == ["rate", "commit", "bcrypt", "basic_registration", "commit"]
    assert engine.connection.last_params["email"] == "person@example.test"
    assert engine.connection.last_params["password_hash"] == "bcrypt-hash"
    assert "password" not in engine.connection.last_params
    assert "workspace" not in engine.connection.last_params
    assert bcrypt_costs == [12]


def test_basic_registration_uses_its_own_rate_limit_routine(monkeypatch):
    import app.auth.signup as signup

    engine = _Engine()
    monkeypatch.setattr(signup, "get_auth_engine", lambda _settings: engine)
    monkeypatch.setattr(signup, "hash_password_pgcrypto", lambda *_args, **_kwargs: "bcrypt-hash")
    result = signup.register_user(email_value="person@example.test", password_value="StrongEnough!Pass99",
                                  client_ip="192.0.2.5", settings=_settings())
    assert result.outcome == "ok"
    assert "basic_registration_consume_rate_limit" in engine.connection.rate_sqls[0]


def test_registration_rate_limit_denial_prevents_bcrypt(monkeypatch):
    import app.auth.signup as signup

    engine = _Engine(rate_allowed=False)
    monkeypatch.setattr(signup, "get_auth_engine", lambda _settings: engine)
    monkeypatch.setattr(signup, "hash_password_pgcrypto", lambda *_args, **_kwargs: engine.connection.calls.append("bcrypt"))
    result = signup.register_user(email_value="person@example.test", password_value="StrongEnough!Pass99",
                                  client_ip="192.0.2.6", settings=_settings())
    assert result.outcome == "rate_limited"
    assert result.retry_after_seconds == 30
    assert engine.connection.calls == ["rate", "commit"]


@pytest.mark.parametrize("email_value,password_value", [(None, "StrongEnough!Pass99"),
                                                          ("person@example.test", None),
                                                          ("bad-email", "StrongEnough!Pass99"),
                                                          ("person@example.test", "short"),
                                                          ("person@example.test", "StrongEnough!Pass99\x00"),
                                                          ("person@example.test", "A" * 73),
                                                          ("person@example.test", "é" * 36 + "x")])
def test_basic_registration_invalid_fields_do_not_hash_or_persist(monkeypatch, email_value, password_value):
    import app.auth.signup as signup

    engine = _Engine()
    monkeypatch.setattr(signup, "get_auth_engine", lambda _settings: engine)
    monkeypatch.setattr(signup, "hash_password_pgcrypto", lambda *_args, **_kwargs: engine.connection.calls.append("bcrypt"))
    result = signup.register_user(email_value=email_value, password_value=password_value,
                                  client_ip="192.0.2.7", settings=_settings())
    assert result.outcome == "invalid"
    assert engine.connection.calls == ["rate", "commit", "basic_registration", "commit"]


@pytest.mark.parametrize(
    ("login_input", "expected_email"),
    [
        ("  Person@Example.COM ", "person@example.com"),
        ("  Cafe\u0301.Owner@Example.test ", "caf\u00e9.owner@example.test"),
        ("User@b\u00fccher.example.test", "user@xn--bcher-kva.example.test"),
        ("User@bu\u0308cher.example.test", "user@xn--bcher-kva.example.test"),
        ("user@xn--bcher-kva.example.test", "user@xn--bcher-kva.example.test"),
    ],
)
def test_login_email_normalization_matches_registration_nfc_and_idna(monkeypatch, login_input, expected_email):
    import app.auth.sessions as sessions

    captured = {}

    class _LoginConn:
        def execute(self, statement, params=None):
            sql = str(statement)
            if "auth_authenticate_and_issue_session" in sql:
                captured["email"] = params["email"]
                return _Result(("invalid_credentials", None, None, 0))
            raise AssertionError("Unexpected SQL in offline login normalization test")

    class _LoginTx:
        def __enter__(self):
            return _LoginConn()

        def __exit__(self, *_args):
            return False

    class _LoginEngine:
        def begin(self):
            return _LoginTx()

    monkeypatch.setattr(sessions, "get_auth_engine", lambda _s: _LoginEngine())
    assert sessions._normalize_email(login_input) == expected_email
    if "@" in expected_email and not expected_email.startswith("person"):
        assert normalize_email(login_input) == expected_email

    res = sessions.authenticate_and_issue_session(
        email=login_input,
        password="StrongEnough!Pass99",
        ip_hmac="a" * 64,
        acct_hmac="b" * 64,
        settings=_settings(),
    )
    assert res.outcome == "invalid_credentials"
    assert captured["email"] == expected_email


def test_login_email_normalization_handles_invalid_and_control_inputs_without_raising():
    import app.auth.sessions as sessions

    assert sessions._normalize_email("  not-an-email  ") == "not-an-email"
    assert sessions._normalize_email("user@.bad.test") == "user@.bad.test"
    assert sessions._normalize_email("bad\x00@example.test") == ""
    assert sessions._normalize_email("bad email@example.test") == ""
    assert sessions._normalize_email(None) == ""
