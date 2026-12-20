"""B02-T4 tests for Minimal Pilot Auth: passwords, rate limiting, CSRF, sessions, and /api/v1/auth/* endpoints."""

from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import os
import re
import secrets
import uuid
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from typing import Tuple
from urllib.parse import urlparse

import pytest

from app.auth import (
    auth_bp,
    passwords,
    rate_limit,
    sessions,
)
from app.auth.passwords import (
    MAX_PASSWORD_UTF8_BYTES,
    MIN_PASSWORD_LENGTH,
    PasswordValidationError,
    hash_password_pgcrypto,
    normalize_password_for_login,
    validate_new_password,
)
from app.auth.rate_limit import (
    derive_account_bucket_hmac,
    derive_ip_bucket_hmac,
    resolve_client_ip,
)
from app.auth.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    AuthConfigError,
    AuthLoginResult,
    SessionIdentity,
    dispose_auth_engines,
    generate_csrf_token,
    generate_opaque_token,
    hash_session_token,
    validate_auth_runtime_config,
    verify_csrf_token,
)
from app.config import Settings, get_settings

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _csprng_secret() -> str:
    return secrets.token_urlsafe(32)


def _valid_auth_settings(**overrides) -> Settings:
    params = {
        "database_url": "postgresql+psycopg://vera_app:placeholder@localhost:5432/vera_test",
        "session_secret_key": _csprng_secret(),
        "rate_limit_hmac_key": _csprng_secret(),
        "session_cookie_secure": True,
        "trusted_proxy_count": 0,
        "trusted_proxy_cidrs": "",
    }
    params.update(overrides)
    return Settings(**params)


def _require_pg_test_urls() -> Tuple[str, str]:
    from dotenv import load_dotenv

    load_dotenv()
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL", "").strip()
    app_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL / TEST_DATABASE_URL not configured; live PG verification pending")

    for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (os.environ.get(forbidden_key) or "").strip()
        if forbidden_val and app_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_URL must not alias {forbidden_key}", pytrace=False)
        if forbidden_val and admin_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}", pytrace=False)

    for label, url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg on non-_test DB for {label}: {db_name!r}", pytrace=False)
    return admin_url, app_url


def _parse_set_cookie_header(headers) -> dict[str, dict]:
    parsed: dict[str, dict] = {}
    for raw_cookie in headers.getlist("Set-Cookie"):
        jar = SimpleCookie()
        jar.load(raw_cookie)
        for name, morsel in jar.items():
            parsed[name] = {
                "value": morsel.value,
                "httponly": bool(morsel["httponly"]),
                "secure": bool(morsel["secure"]),
                "samesite": morsel["samesite"],
                "path": morsel["path"],
                "max_age": morsel["max-age"],
            }
    return parsed


# ---------------------------------------------------------------------------
# Offline Unit Tests: Passwords, Config Screening, HMAC, CSRF & Trusted Proxies
# ---------------------------------------------------------------------------


def test_password_normalization_null_byte_min_length_and_utf8_byte_bounds():
    decomposed = "ValidPass1!" + "e\u0301"
    composed = normalize_password_for_login(decomposed)
    assert composed == "ValidPass1!\u00e9"
    assert validate_new_password(decomposed) == composed

    # Reject non-strings and embedded null bytes
    for bad in (None, 12345, "", "ShortPass1!", "ValidPass\x001234"):
        with pytest.raises(PasswordValidationError):
            validate_new_password(bad)

    with pytest.raises(PasswordValidationError):
        normalize_password_for_login("ValidPass\x001234")

    # Enforce 72-byte UTF-8 cap (72 ASCII ok; multi-byte crossing 72 rejected)
    exact_72 = "A" * MAX_PASSWORD_UTF8_BYTES
    assert len(exact_72.encode("utf-8")) == 72
    assert validate_new_password(exact_72) == exact_72

    over_72_ascii = "A" * (MAX_PASSWORD_UTF8_BYTES + 1)
    over_72_multibyte = ("\u00e9" * 36) + "x"  # 36 * 2 + 1 = 73 UTF-8 bytes
    for over in (over_72_ascii, over_72_multibyte):
        with pytest.raises(PasswordValidationError):
            normalize_password_for_login(over)
        with pytest.raises(PasswordValidationError):
            validate_new_password(over)


def test_validate_auth_runtime_config_screening_heuristics_and_b01_isolation():
    valid = _valid_auth_settings()
    validate_auth_runtime_config(valid)

    # Disclaimers explicitly note screening does not prove cryptographic entropy
    doc = " ".join((inspect.getdoc(validate_auth_runtime_config) or "").lower().split())
    assert "do not prove cryptographic entropy" in doc

    # Missing DATABASE_URL
    with pytest.raises(AuthConfigError):
        validate_auth_runtime_config(_valid_auth_settings(database_url=""))

    # Missing, short, low-diversity, placeholder, and duplicate secrets fail closed
    dup = _csprng_secret()
    weak_cases = [
        {"session_secret_key": ""},
        {"rate_limit_hmac_key": ""},
        {"session_secret_key": "short_token_under_32_chars"},
        {"session_secret_key": "aaaaabbbbbcccccdddddeeeeefffff11"},  # < 12 unique chars
        {"session_secret_key": "changeme-super-alpha-omega-1234567890!"},
        {"rate_limit_hmac_key": "my_secret_value_alpha_beta_gamma_delta_99"},
        {"session_secret_key": "sample_example_token_alpha_beta_gamma_99"},
        {"rate_limit_hmac_key": "not_real_password_alpha_beta_gamma_12345"},
        {"session_secret_key": "unit_test_value_alpha_beta_gamma_1234567"},
        {"session_secret_key": dup, "rate_limit_hmac_key": dup},
    ]
    for kwargs in weak_cases:
        with pytest.raises(AuthConfigError):
            validate_auth_runtime_config(_valid_auth_settings(**kwargs))

    # Offline B01 routes stay operational while /api/v1/auth/* returns 503 fail-closed
    from frontend.web_app import app

    get_settings(refresh=True)
    client = app.test_client()
    b01_cfg = client.get("/api/config")
    assert b01_cfg.status_code == 200

    for method, path in (
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/logout"),
        ("GET", "/api/v1/auth/me"),
        ("POST", "/api/v1/auth/workspace"),
    ):
        resp = client.open(path, method=method, json={})
        assert resp.status_code == 503
        body = resp.get_json()
        assert body["error"]["code"] == "AUTH_UNAVAILABLE"
        assert body["error"]["retryable"] is False
        assert body["error"]["trace_id"].startswith("tr_")


def test_opaque_tokens_hmac_digest_and_no_flask_session_or_jwt():
    s1 = _valid_auth_settings()
    s2 = _valid_auth_settings()

    t1 = generate_opaque_token()
    t2 = generate_opaque_token()
    assert t1 != t2
    # base64url(32 random bytes) -> 43 chars without '=' padding, 256 bits decoded
    padded = t1 + "=" * (-len(t1) % 4)
    assert len(base64.urlsafe_b64decode(padded)) == 32

    digest1 = hash_session_token(t1, s1)
    assert re.fullmatch(r"[0-9a-f]{64}", digest1)
    assert digest1 != t1
    assert digest1 == hmac.new(
        s1.session_secret_key.encode("utf-8"), t1.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    # Rotating SESSION_SECRET_KEY produces a completely different digest (invalidating old sessions)
    assert hash_session_token(t1, s2) != digest1

    csrf1 = generate_csrf_token()
    csrf2 = generate_csrf_token()
    assert csrf1 != csrf2
    assert verify_csrf_token(csrf1, csrf1) is True
    assert verify_csrf_token(csrf1, csrf2) is False
    assert verify_csrf_token(csrf1, "") is False
    assert verify_csrf_token(csrf1, None) is False

    # Verify app/auth/ never imports flask.session, jwt, or itsdangerous, nor queries password_hash
    for mod in (passwords, rate_limit, sessions):
        src = inspect.getsource(mod)
        assert "flask.session" not in src
        assert "itsdangerous" not in src
        assert "import jwt" not in src
        assert "password_hash" not in src

    import app.auth as auth_pkg

    pkg_src = inspect.getsource(auth_pkg)
    assert "flask.session" not in pkg_src
    assert "itsdangerous" not in pkg_src
    assert "import jwt" not in pkg_src
    assert "password_hash" not in pkg_src


def test_trusted_proxy_resolution_and_hmac_buckets():
    # trusted_proxy_count = 0 ignores XFF even with CIDRs configured
    s_off = _valid_auth_settings(trusted_proxy_count=0, trusted_proxy_cidrs="10.0.0.0/8")
    assert resolve_client_ip("10.0.0.5", "198.51.100.77", s_off) == "10.0.0.5"

    # Empty or invalid CIDRs ignore XFF cleanly
    s_empty_cidr = _valid_auth_settings(trusted_proxy_count=1, trusted_proxy_cidrs="")
    assert resolve_client_ip("10.0.0.5", "198.51.100.77", s_empty_cidr) == "10.0.0.5"
    s_bad_cidr = _valid_auth_settings(trusted_proxy_count=1, trusted_proxy_cidrs="not-a-cidr")
    assert resolve_client_ip("10.0.0.5", "198.51.100.77", s_bad_cidr) == "10.0.0.5"

    # Untrusted remote_addr cannot spoof XFF
    s_one = _valid_auth_settings(trusted_proxy_count=1, trusted_proxy_cidrs="10.0.0.0/8, 172.16.0.0/12")
    assert resolve_client_ip("203.0.113.10", "198.51.100.77", s_one) == "203.0.113.10"

    # Trusted proxy right-to-left resolution strips up to trusted_proxy_count trusted hops
    assert resolve_client_ip("10.0.0.5", "198.51.100.77", s_one) == "198.51.100.77"
    assert resolve_client_ip("10.0.0.5", "1.2.3.4, 198.51.100.77", s_one) == "198.51.100.77"
    assert resolve_client_ip("10.0.0.5", "198.51.100.77, 172.16.1.9", s_one) == "198.51.100.77"
    # More trusted hops in header than trusted_proxy_count stops after stripping trusted_proxy_count
    assert resolve_client_ip("10.0.0.5", "198.51.100.77, 172.16.1.2, 10.0.0.9", s_one) == "172.16.1.2"

    # 2 trusted hops parses both trusted proxies right-to-left
    s_two = _valid_auth_settings(trusted_proxy_count=2, trusted_proxy_cidrs="10.0.0.0/8, 172.16.0.0/12")
    assert resolve_client_ip("10.0.0.5", "1.2.3.4, 198.51.100.77, 172.16.1.2, 10.0.0.9", s_two) == "198.51.100.77"

    # Malformed XFF fails closed to remote_addr
    assert resolve_client_ip("10.0.0.5", "198.51.100.77, bad-ip", s_one) == "10.0.0.5"
    assert resolve_client_ip("10.0.0.5", "198.51.100.77, ", s_one) == "10.0.0.5"

    # IPv4-mapped IPv6 normalization
    assert resolve_client_ip("::ffff:10.0.0.5", "::ffff:198.51.100.44", s_one) == "198.51.100.44"

    # Bucket HMAC derivation normalizes email case & stays key-isolated
    s_other = _valid_auth_settings()
    assert derive_account_bucket_hmac("  User@Example.COM ", s_one) == derive_account_bucket_hmac(
        "user@example.com", s_one
    )
    assert derive_ip_bucket_hmac("198.51.100.44", s_one) != derive_ip_bucket_hmac("198.51.100.44", s_other)


def test_auth_endpoints_csrf_cookies_uniform_errors_and_controlled_rollback(monkeypatch):
    from frontend.web_app import app

    s = _valid_auth_settings(session_cookie_secure=True)
    monkeypatch.setenv("DATABASE_URL", s.database_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", s.session_secret_key)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", s.rate_limit_hmac_key)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    get_settings(refresh=True)

    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    issued_raw = _csprng_secret()
    issued_csrf = _csprng_secret()
    active_sessions: dict[str, SessionIdentity] = {}

    def _fake_auth(**kwargs):
        email = kwargs["email"].strip().lower()
        pw = kwargs["password"]
        if email == "locked@example.com":
            return AuthLoginResult(outcome="locked", retry_after_seconds=420)
        if email == "pilot@example.com" and pw == "PilotStrongPass!99":
            active_sessions[issued_raw] = SessionIdentity(
                user_id=uid,
                email="pilot@example.com",
                active_workspace_id=ws_id,
                csrf_token=issued_csrf,
                expires_at=datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc),
                permission_revision=3,
                workspace_role="admin",
            )
            return AuthLoginResult(
                outcome="ok",
                raw_token=issued_raw,
                csrf_token=issued_csrf,
                user_id=uid,
                email="pilot@example.com",
                active_workspace_id=ws_id,
            )
        return AuthLoginResult(outcome="invalid_credentials")

    def _fake_lookup(raw_tok, _settings, **_kw):
        lookup_calls.append(raw_tok)
        return active_sessions.get(raw_tok)

    def _fake_revoke(raw_tok, csrf_tok, _settings, **_kw):
        ident = active_sessions.get(raw_tok)
        if ident and hmac.compare_digest(ident.csrf_token, csrf_tok or ""):
            active_sessions.pop(raw_tok, None)
            return True
        return False

    lookup_calls: list[str] = []
    monkeypatch.setattr("app.auth.authenticate_and_issue_session", _fake_auth)
    monkeypatch.setattr("app.auth.lookup_session", _fake_lookup)
    monkeypatch.setattr("app.auth.revoke_session", _fake_revoke)

    # Test /api/v1/* auth, GET/HEAD, CSRF & fail-closed rollback on an isolated Flask instance
    # with a protected non-auth probe route, keeping shared frontend.web_app.app untouched for B01 checks.
    from flask import Flask
    from app.auth import register_auth_blueprint

    probe_app = Flask("test_t4_probe_app")
    probe_rule = "/api/v1/_test_t4_probe"

    @probe_app.route(probe_rule, methods=["GET", "POST"])
    def _test_t4_probe():
        return {"ok": True}, 200

    register_auth_blueprint(probe_app)

    client = app.test_client()
    probe_client = probe_app.test_client()

    # 1. Uniform 401 across bad credentials, non-existent email, >72-byte, and null-byte passwords;
    #    also verify public POST /api/v1/auth/login remains accessible without session & skips lookup_session
    client.set_cookie(SESSION_COOKIE_NAME, "stale-cookie-should-not-lookup")
    r_bad_user = client.post("/api/v1/auth/login", json={"email": "missing@example.com", "password": "wrong"})
    r_bad_pw = client.post("/api/v1/auth/login", json={"email": "pilot@example.com", "password": "wrong"})
    r_over72 = client.post("/api/v1/auth/login", json={"email": "pilot@example.com", "password": "A" * 73})
    r_nullbyte = client.post("/api/v1/auth/login", json={"email": "pilot@example.com", "password": "Pilot\x00Pass123!"})
    assert len(lookup_calls) == 0
    for r in (r_bad_user, r_bad_pw, r_over72, r_nullbyte):
        assert r.status_code == 401
        assert r.get_json()["error"]["code"] == "INVALID_CREDENTIALS"
        assert r.get_json()["error"]["message"] == r_bad_user.get_json()["error"]["message"]

    # Unauthenticated GET / HEAD / POST on protected non-auth & auth routes fail 401 (CSRF cannot bypass)
    client.delete_cookie(SESSION_COOKIE_NAME)
    for bad_method, bad_path in (
        ("GET", "/api/v1/auth/me"),
        ("HEAD", "/api/v1/auth/me"),
        ("GET", probe_rule),
        ("HEAD", probe_rule),
        ("POST", probe_rule),
    ):
        r_unauth = probe_client.open(bad_path, method=bad_method, headers={"X-CSRF-Token": issued_csrf}, json={})
        assert r_unauth.status_code == 401
        if bad_method != "HEAD":
            assert r_unauth.get_json()["error"]["code"] == "UNAUTHENTICATED"

    # Forged/malformed session cookie fails 401 across protected GET, HEAD, and mutating routes
    probe_client.set_cookie(SESSION_COOKIE_NAME, "forged-or-malformed-token!@#")
    assert probe_client.get(probe_rule).status_code == 401
    assert probe_client.head(probe_rule).status_code == 401
    assert probe_client.post(probe_rule, headers={"X-CSRF-Token": issued_csrf}, json={}).status_code == 401
    probe_client.delete_cookie(SESSION_COOKIE_NAME)

    # 2. 429 lockout includes Retry-After
    r_lock = client.post("/api/v1/auth/login", json={"email": "locked@example.com", "password": "wrong"})
    assert r_lock.status_code == 429
    assert r_lock.headers["Retry-After"] == "420"
    assert r_lock.get_json()["error"]["retryable"] is True

    # 3. Successful login sets exact opaque cookie attributes and Cache-Control: no-store
    r_ok = client.post("/api/v1/auth/login", json={"email": "pilot@example.com", "password": "PilotStrongPass!99"})
    assert r_ok.status_code == 200
    assert r_ok.headers["Cache-Control"] == "no-store"
    body = r_ok.get_json()
    assert body["csrf_token"] == issued_csrf
    assert body["active_workspace_id"] == str(ws_id)
    assert body["expires_in"] == SESSION_TTL_SECONDS

    cookies = _parse_set_cookie_header(r_ok.headers)
    assert SESSION_COOKIE_NAME in cookies
    sc = cookies[SESSION_COOKIE_NAME]
    assert sc["value"] == issued_raw
    assert sc["httponly"] is True
    assert sc["secure"] is True
    assert sc["samesite"] == "Lax"
    assert sc["path"] == "/"
    assert int(sc["max_age"]) == SESSION_TTL_SECONDS
    assert "session" not in cookies  # zero flask.session cookie

    # 4. Mutating /api/v1/ routes require valid X-CSRF-Token (403 on missing or forged CSRF);
    #    GET & HEAD work with valid session without CSRF; missing/invalid workspace_id returns 422
    r_logout_no_csrf = client.post("/api/v1/auth/logout")
    assert r_logout_no_csrf.status_code == 403
    assert r_logout_no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    r_logout_forged_csrf = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "forged-csrf-token"})
    assert r_logout_forged_csrf.status_code == 403
    assert r_logout_forged_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    for bad_ws_body in ({}, {"workspace_id": 123}, {"workspace_id": "not-a-uuid"}):
        r_bad_ws = client.post(
            "/api/v1/auth/workspace",
            json=bad_ws_body,
            headers={"X-CSRF-Token": issued_csrf},
        )
        assert r_bad_ws.status_code == 422
        assert r_bad_ws.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # Non-auth /api/v1/* GET and HEAD pass without CSRF; POST enforces CSRF
    probe_client.set_cookie(SESSION_COOKIE_NAME, issued_raw)
    assert probe_client.get(probe_rule).status_code == 200
    assert probe_client.head(probe_rule).status_code == 200

    r_no_csrf = probe_client.post(probe_rule, json={})
    assert r_no_csrf.status_code == 403
    assert r_no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    r_forged_csrf = probe_client.post(probe_rule, json={}, headers={"X-CSRF-Token": "wrong-csrf"})
    assert r_forged_csrf.status_code == 403
    assert r_forged_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

    r_good_csrf = probe_client.post(probe_rule, json={}, headers={"X-CSRF-Token": issued_csrf})
    assert r_good_csrf.status_code == 200

    # 5. GET / HEAD /api/v1/auth/me works without CSRF
    r_me = client.get("/api/v1/auth/me")
    assert r_me.status_code == 200
    assert r_me.get_json()["permission_revision"] == 3
    assert client.head("/api/v1/auth/me").status_code == 200

    # 6. Fail-closed rollback disables ALL /api/v1/* routes (auth and non-auth -> 503 AUTH_DISABLED)
    #    with zero auth/CSRF bypass, while legacy B01 routes stay 200
    probe_app.config["VERA_AUTH_ENABLED"] = False
    for m, p in (("POST", "/api/v1/auth/login"), ("GET", "/api/v1/auth/me"), ("GET", probe_rule), ("POST", probe_rule)):
        r_dis = probe_client.open(p, method=m, json={})
        assert r_dis.status_code == 503
        assert r_dis.get_json()["error"]["code"] == "AUTH_DISABLED"

    app.config["VERA_AUTH_ENABLED"] = False
    try:
        r_disabled = client.get("/api/v1/auth/me")
        assert r_disabled.status_code == 503
        assert r_disabled.get_json()["error"]["code"] == "AUTH_DISABLED"
        r_b01_still_up = client.get("/api/config")
        assert r_b01_still_up.status_code == 200
    finally:
        app.config["VERA_AUTH_ENABLED"] = True

    # 7. Logout revokes session & clears cookie; replay rejected with 401
    r_logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": issued_csrf})
    assert r_logout.status_code == 200
    assert r_logout.get_json() == {"logged_out": True}
    assert client.get("/api/v1/auth/me").status_code == 401


# ---------------------------------------------------------------------------
# Live PostgreSQL Security Tests (@pytest.mark.pg, vera_app + vera_test_owner)
# ---------------------------------------------------------------------------


@pytest.mark.pg
def test_pg_minimal_pilot_auth_lifecycle_lockout_csrf_and_key_rotation(monkeypatch):
    import sqlalchemy as sa
    from frontend.web_app import app

    admin_url, app_url = _require_pg_test_urls()
    admin_engine = sa.create_engine(admin_url)

    sec_key_1 = _csprng_secret()
    sec_key_2 = _csprng_secret()
    rl_key_1 = _csprng_secret()
    rl_key_2 = _csprng_secret()

    ws1_id = uuid.uuid4()
    ws2_id = uuid.uuid4()
    ws_other_id = uuid.uuid4()
    active_uid = uuid.uuid4()
    inactive_uid = uuid.uuid4()
    user_pw_decomposed = "PilotAuthPass#e\u03012026!"
    user_pw_nfc = "PilotAuthPass#\u00e92026!"
    active_email = f"auth-{ws1_id.hex[:8]}@example.com"
    inactive_email = f"inact-{ws1_id.hex[:8]}@example.com"
    unknown_email = f"nobody-{ws1_id.hex[:6]}@example.com"
    cleanup_buckets: list[str] = []

    with admin_engine.connect() as conn:
        db_name, is_super = conn.execute(
            sa.text(
                "SELECT pg_catalog.current_database(), "
                "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)"
            )
        ).one()
        assert TEST_DB_SUFFIX_RE.match(db_name)
        assert is_super is False

        # Ensure 0002_security_rls_and_functions is active on *_test if an earlier 0001 roundtrip test
        # (tests/test_b02_schema.py) left vera_test downgraded to 0001_initial_schema.
        current_rev = conn.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalar_one_or_none()
    if current_rev != "0002_security_rls_and_functions":
        from pathlib import Path
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0002_security_rls_and_functions")

    with admin_engine.begin() as conn:
        # Verify vera_app holds zero direct SELECT access on public.users.password_hash
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_column_privilege('vera_app', 'public.users', 'password_hash', 'SELECT')")
        ).scalar_one() is False

        conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
        for ws, slug, name in (
            (ws1_id, f"a1-{ws1_id.hex[:8]}", "Auth WS 1"),
            (ws2_id, f"a2-{ws2_id.hex[:8]}", "Auth WS 2"),
            (ws_other_id, f"a3-{ws_other_id.hex[:8]}", "Auth WS Other"),
        ):
            conn.execute(
                sa.text("INSERT INTO public.workspaces (id, slug, name) VALUES (:w, :s, :n)"),
                {"w": ws, "s": slug, "n": name},
            )

        active_hash = hash_password_pgcrypto(conn, user_pw_nfc, cost=4)
        inactive_hash = hash_password_pgcrypto(conn, user_pw_nfc, cost=4)
        conn.execute(
            sa.text("INSERT INTO public.users (id, email, password_hash, is_active) VALUES (:u, :e, :h, true)"),
            {"u": active_uid, "e": active_email, "h": active_hash},
        )
        conn.execute(
            sa.text("INSERT INTO public.users (id, email, password_hash, is_active) VALUES (:u, :e, :h, false)"),
            {"u": inactive_uid, "e": inactive_email, "h": inactive_hash},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.workspace_memberships (workspace_id, user_id, role) "
                "VALUES (:w1, :u, 'admin'), (:w2, :u, 'owner')"
            ),
            {"w1": ws1_id, "w2": ws2_id, "u": active_uid},
        )

    dispose_auth_engines()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_1)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", rl_key_1)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
    get_settings(refresh=True)

    try:
        client = app.test_client()
        trusted_env = {"REMOTE_ADDR": "10.0.0.2"}
        client_xff = {"X-Forwarded-For": "198.51.100.25"}

        # 1. Wrong password, unknown email, inactive account, >72-byte, and null-byte passwords return uniform 401
        rl_s1 = _valid_auth_settings(rate_limit_hmac_key=rl_key_1)
        cleanup_buckets.extend([
            derive_ip_bucket_hmac("198.51.100.11", rl_s1),
            derive_ip_bucket_hmac("198.51.100.12", rl_s1),
            derive_ip_bucket_hmac("198.51.100.13", rl_s1),
            derive_ip_bucket_hmac("198.51.100.14", rl_s1),
            derive_account_bucket_hmac(unknown_email, rl_s1),
            derive_account_bucket_hmac(inactive_email, rl_s1),
            derive_account_bucket_hmac(active_email, rl_s1),
        ])
        r_unknown = client.post(
            "/api/v1/auth/login",
            json={"email": unknown_email, "password": user_pw_decomposed},
            headers={"X-Forwarded-For": "198.51.100.11"},
            environ_base=trusted_env,
        )
        r_inactive = client.post(
            "/api/v1/auth/login",
            json={"email": inactive_email, "password": user_pw_decomposed},
            headers={"X-Forwarded-For": "198.51.100.12"},
            environ_base=trusted_env,
        )
        r_over72 = client.post(
            "/api/v1/auth/login",
            json={"email": active_email, "password": "A" * 73},
            headers={"X-Forwarded-For": "198.51.100.13"},
            environ_base=trusted_env,
        )
        r_null = client.post(
            "/api/v1/auth/login",
            json={"email": active_email, "password": "Pilot\x00BadPass123!"},
            headers={"X-Forwarded-For": "198.51.100.14"},
            environ_base=trusted_env,
        )
        for bad_resp in (r_unknown, r_inactive, r_over72, r_null):
            assert bad_resp.status_code == 401
            assert bad_resp.get_json()["error"]["code"] == "INVALID_CREDENTIALS"
            assert bad_resp.get_json()["error"]["message"] == r_unknown.get_json()["error"]["message"]

        # 2. End-to-end NFC-decomposed password login issues opaque token stored only as HMAC-SHA256 + 8h expiry
        r_login = client.post(
            "/api/v1/auth/login",
            json={"email": active_email, "password": user_pw_decomposed},
            headers=client_xff,
            environ_base=trusted_env,
        )
        assert r_login.status_code == 200
        login_data = r_login.get_json()
        csrf_1 = login_data["csrf_token"]
        assert login_data["user"] == {"id": str(active_uid), "email": active_email}
        assert login_data["active_workspace_id"] in {str(ws1_id), str(ws2_id)}
        cookies = _parse_set_cookie_header(r_login.headers)
        raw_token_1 = cookies[SESSION_COOKIE_NAME]["value"]
        expected_hash = hash_session_token(raw_token_1, _valid_auth_settings(session_secret_key=sec_key_1))
        assert expected_hash != raw_token_1

        # Verify DB row via vera_test_owner: hashed token stored, raw token absent, ~8h expiry
        with admin_engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT session_token_hash, csrf_token, "
                    "EXTRACT(epoch FROM (expires_at - created_at))::integer "
                    "FROM vera_security.user_sessions WHERE user_id = :u"
                ),
                {"u": active_uid},
            ).one()
            assert row[0] == expected_hash
            assert row[0] != raw_token_1
            assert row[1] == csrf_1
            assert 28700 <= row[2] <= 28900

        # 3. GET / HEAD /api/v1/auth/me validates session without CSRF; forged cookie -> 401
        r_me = client.get("/api/v1/auth/me")
        assert r_me.status_code == 200
        assert r_me.get_json()["csrf_token"] == csrf_1
        assert client.head("/api/v1/auth/me").status_code == 200

        forged_client = app.test_client()
        forged_client.set_cookie(SESSION_COOKIE_NAME, "forged-pg-cookie-value-!@#")
        assert forged_client.get("/api/v1/auth/me").status_code == 401
        assert forged_client.post("/api/v1/auth/workspace", json={"workspace_id": str(ws2_id)}, headers={"X-CSRF-Token": csrf_1}).status_code == 401

        # 4. CSRF check (missing & forged) + invalid workspace_id (422) + non-member workspace -> 404
        r_bad_csrf = client.post("/api/v1/auth/workspace", json={"workspace_id": str(ws2_id)})
        assert r_bad_csrf.status_code == 403
        assert r_bad_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

        r_forged_csrf = client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(ws2_id)},
            headers={"X-CSRF-Token": "forged-csrf-token"},
        )
        assert r_forged_csrf.status_code == 403
        assert r_forged_csrf.get_json()["error"]["code"] == "CSRF_INVALID"

        r_bad_ws = client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": "invalid-uuid"},
            headers={"X-CSRF-Token": csrf_1},
        )
        assert r_bad_ws.status_code == 422
        assert r_bad_ws.get_json()["error"]["code"] == "VALIDATION_ERROR"

        r_switch_denied = client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(ws_other_id)},
            headers={"X-CSRF-Token": csrf_1},
        )
        assert r_switch_denied.status_code == 404

        target_ws = ws2_id if login_data["active_workspace_id"] == str(ws1_id) else ws1_id
        r_switch_ok = client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(target_ws)},
            headers={"X-CSRF-Token": csrf_1},
        )
        assert r_switch_ok.status_code == 200
        assert r_switch_ok.get_json()["active_workspace_id"] == str(target_ws)

        # 5. Rotating RATE_LIMIT_HMAC_KEY preserves active session
        monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", rl_key_2)
        get_settings(refresh=True)
        assert client.get("/api/v1/auth/me").status_code == 200

        # 6. Rotating SESSION_SECRET_KEY immediately invalidates active session (401); restoring restores
        monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_2)
        get_settings(refresh=True)
        assert client.get("/api/v1/auth/me").status_code == 401
        monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_1)
        get_settings(refresh=True)
        assert client.get("/api/v1/auth/me").status_code == 200

        # 7. Fresh login regenerates CSRF token (anti-fixation)
        r_login_2 = client.post(
            "/api/v1/auth/login",
            json={"email": active_email, "password": user_pw_decomposed},
            headers=client_xff,
            environ_base=trusted_env,
        )
        assert r_login_2.status_code == 200
        csrf_2 = r_login_2.get_json()["csrf_token"]
        assert csrf_2 != csrf_1

        # 8. Logout revokes session & old CSRF cannot be reused
        r_logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_2})
        assert r_logout.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(ws1_id)},
            headers={"X-CSRF-Token": csrf_2},
        ).status_code == 401

        # 9. Server-side expired session rejection
        r_login_3 = client.post(
            "/api/v1/auth/login",
            json={"email": active_email, "password": user_pw_decomposed},
            headers=client_xff,
            environ_base=trusted_env,
        )
        assert r_login_3.status_code == 200
        raw_token_3 = _parse_set_cookie_header(r_login_3.headers)[SESSION_COOKIE_NAME]["value"]
        hash_3 = hash_session_token(raw_token_3, _valid_auth_settings(session_secret_key=sec_key_1))
        with admin_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE vera_security.user_sessions SET expires_at = pg_catalog.now() - interval '1 minute' "
                    "WHERE session_token_hash = :th"
                ),
                {"th": hash_3},
            )
        assert client.get("/api/v1/auth/me").status_code == 401

        # 10. Durable brute-force lockout & spoofed XFF rejection from untrusted remote_addr
        untrusted_env = {"REMOTE_ADDR": "203.0.113.88"}
        rl_s2 = _valid_auth_settings(rate_limit_hmac_key=rl_key_2)
        cleanup_buckets.extend([
            derive_ip_bucket_hmac("203.0.113.88", rl_s2),
            derive_account_bucket_hmac(active_email, rl_s2),
        ])
        for attempt in range(5):
            # Attacker varies X-Forwarded-For on every request from untrusted peer IP -> still hits same IP bucket
            resp = client.post(
                "/api/v1/auth/login",
                json={"email": active_email, "password": f"WrongPass-{attempt}"},
                headers={"X-Forwarded-For": f"198.51.100.{100 + attempt}"},
                environ_base=untrusted_env,
            )
            if attempt < 4:
                assert resp.status_code == 401
            else:
                assert resp.status_code == 429
                assert int(resp.headers["Retry-After"]) >= 1
    finally:
        dispose_auth_engines()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(
                sa.text("DELETE FROM public.workspaces WHERE id IN (:w1, :w2, :w3)"),
                {"w1": ws1_id, "w2": ws2_id, "w3": ws_other_id},
            )
            conn.execute(
                sa.text("DELETE FROM public.users WHERE id IN (:u1, :u2)"),
                {"u1": active_uid, "u2": inactive_uid},
            )
            if cleanup_buckets:
                conn.execute(
                    sa.text("DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:b)"),
                    {"b": cleanup_buckets},
                )
