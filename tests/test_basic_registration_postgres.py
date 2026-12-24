"""Registration-only PostgreSQL checks; no invitation schema is required."""

from __future__ import annotations

import os
import re
import secrets
from urllib.parse import urlparse

import pytest
from sqlalchemy import create_engine, text

from app.auth.rate_limit import derive_account_bucket_hmac, derive_ip_bucket_hmac
from app.auth.sessions import hash_session_token
from app.auth.signup import register_user
from app.auth.passwords import hash_password_pgcrypto
from app.config import Settings


def _urls() -> tuple[str, str]:
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL", "").strip()
    app_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not admin_url or not app_url:
        pytest.skip("Both dedicated registration test database URLs are required")
    for raw, username in ((admin_url, "vera_test_admin"), (app_url, "vera_app")):
        parsed = urlparse(raw)
        if (parsed.scheme != "postgresql+psycopg" or parsed.username != username
                or parsed.hostname != "127.0.0.1" or parsed.port != 5432
                or parsed.path != "/vera_signup_test"):
            pytest.fail("Registration PostgreSQL tests require the verified local vera_signup_test target", pytrace=False)
    return admin_url, app_url


@pytest.fixture(scope="module")
def registration_db():
    admin_url, app_url = _urls()
    admin = create_engine(admin_url, pool_pre_ping=True)
    app = create_engine(app_url, pool_pre_ping=True)
    try:
        with admin.connect() as conn:
            db, user, superuser, can_set_owner, core_revision, registration_revision = conn.execute(text("""
                SELECT pg_catalog.current_database(), session_user,
                       (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user),
                       pg_catalog.pg_has_role(session_user, 'vera_test_owner', 'SET'),
                       (SELECT version_num FROM public.alembic_version),
                       (SELECT version_num FROM public.vera_registration_alembic_version)
            """)).one()
            assert (db, user, bool(superuser), bool(can_set_owner)) == (
                "vera_signup_test", "vera_test_admin", False, True
            )
            # Matches the supported core revisions in dba_basic_registration_security.sql.
            assert core_revision in {
                "0002a_rls_reader_users_columns", "0003_b03_data_foundation",
                "0004_b04_retrieval", "0005_b04_relationship_integrity",
            }
            assert registration_revision == "reg_0001_basic_registration"
        with app.connect() as conn:
            assert conn.execute(text("SELECT current_database(), session_user")).one() == (
                "vera_signup_test", "vera_app"
            )
        yield admin, app
    finally:
        admin.dispose()
        app.dispose()


def _settings() -> Settings:
    settings = Settings()
    settings.database_url = os.environ["TEST_DATABASE_URL"]
    settings.session_secret_key = secrets.token_urlsafe(40)
    settings.rate_limit_hmac_key = secrets.token_urlsafe(40)
    return settings


def _cleanup(admin, user_id, rate_keys=()) -> None:
    if user_id is None and not rate_keys:
        return
    with admin.begin() as conn:
        conn.execute(text("SET ROLE vera_test_owner"))
        if user_id is not None:
            conn.execute(text("DELETE FROM public.audit_logs WHERE actor_user_id = :uid"), {"uid": user_id})
            conn.execute(text("DELETE FROM public.users WHERE id = :uid"), {"uid": user_id})
        if rate_keys:
            conn.execute(text("DELETE FROM vera_security.basic_registration_rate_buckets WHERE bucket_hmac = ANY(:keys)"),
                         {"keys": list(rate_keys)})


@pytest.mark.pg
def test_pg_basic_registration_persists_normalized_bcrypt_user_without_workspace(registration_db):
    admin, app = registration_db
    suffix = secrets.token_hex(10)
    email = f"basic-{suffix}@example.test"
    password = "StrongRegistration!Pass99"
    client_ip = "192.0.2.71"
    settings = _settings()
    rate_keys = (derive_ip_bucket_hmac(client_ip, settings), derive_account_bucket_hmac(email, settings))
    user_id = None
    try:
        result = register_user(email_value=f" {email.upper()} ", password_value=password,
                               client_ip=client_ip, settings=settings, engine=app)
        assert result.outcome == "ok" and result.user_id is not None and result.raw_session_token
        user_id = result.user_id
        with admin.begin() as conn:
            conn.execute(text("SET ROLE vera_test_owner"))
            stored_email, stored_hash = conn.execute(text(
                "SELECT email, password_hash FROM public.users WHERE id = :uid"
            ), {"uid": user_id}).one()
            assert stored_email == email
            assert re.fullmatch(r"\$2[aby]\$12\$[./A-Za-z0-9]{53}", stored_hash)
            assert stored_hash != password
            assert conn.execute(text("""
                SELECT active_workspace_id IS NULL FROM vera_security.user_sessions
                WHERE user_id = :uid AND session_token_hash = :session_hash
            """), {"uid": user_id, "session_hash": hash_session_token(result.raw_session_token, settings)}).scalar_one()
            assert conn.execute(text("SELECT count(*) FROM public.workspace_memberships WHERE user_id = :uid"),
                                {"uid": user_id}).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM public.audit_logs WHERE actor_user_id = :uid AND action = 'account.registered' AND workspace_id IS NULL"),
                                {"uid": user_id}).scalar_one() == 1
        duplicate = register_user(email_value=email, password_value=password, client_ip=client_ip,
                                  settings=settings, engine=app)
        assert duplicate.outcome == "unavailable" and duplicate.user_id is None
    finally:
        _cleanup(admin, user_id, rate_keys)


@pytest.mark.pg
def test_pg_basic_registration_rolls_back_user_when_session_insert_fails(registration_db):
    admin, app = registration_db
    suffix = secrets.token_hex(10)
    first_email = f"rollback-owner-{suffix}@example.test"
    rejected_email = f"rollback-rejected-{suffix}@example.test"
    password_hash = None
    known_session_hash = secrets.token_hex(32)
    first_id = None
    settings = _settings()
    try:
        with app.begin() as conn:
            password_hash = hash_password_pgcrypto(conn, "StrongRegistration!Pass99", cost=12)
            outcome, first_id = conn.execute(text("""
                SELECT outcome, user_id FROM vera_security.register_user(
                    :email, :password_hash, :session_hash, :csrf
                )
            """), {"email": first_email, "password_hash": password_hash,
                   "session_hash": known_session_hash, "csrf": "c" * 40}).one()
            assert outcome == "ok"
        with app.begin() as conn:
            outcome, second_id = conn.execute(text("""
                SELECT outcome, user_id FROM vera_security.register_user(
                    :email, :password_hash, :session_hash, :csrf
                )
            """), {"email": rejected_email, "password_hash": password_hash,
                   "session_hash": known_session_hash, "csrf": "d" * 40}).one()
            assert outcome == "unavailable" and second_id is None
        with admin.begin() as conn:
            conn.execute(text("SET ROLE vera_test_owner"))
            assert conn.execute(text("SELECT count(*) FROM public.users WHERE email = :email"),
                                {"email": rejected_email}).scalar_one() == 0
    finally:
        _cleanup(admin, first_id)


@pytest.mark.pg
def test_pg_basic_registration_app_role_has_no_direct_account_or_rate_writes(registration_db):
    _admin, app = registration_db
    with app.connect() as conn:
        for table in ("public.users", "vera_security.user_sessions",
                      "vera_security.basic_registration_rate_buckets"):
            assert conn.execute(text("""
                SELECT NOT pg_catalog.has_table_privilege(current_user, :table, 'INSERT')
                   AND NOT pg_catalog.has_table_privilege(current_user, :table, 'UPDATE')
                   AND NOT pg_catalog.has_table_privilege(current_user, :table, 'DELETE')
                   AND NOT pg_catalog.has_table_privilege(current_user, :table, 'TRUNCATE')
                   AND NOT pg_catalog.has_any_column_privilege(current_user, :table, 'INSERT')
                   AND NOT pg_catalog.has_any_column_privilege(current_user, :table, 'UPDATE')
            """), {"table": table}).scalar_one(), table


@pytest.mark.pg
def test_pg_basic_registration_routines_have_exact_security_properties(registration_db):
    _admin, app = registration_db
    expected = {
        "basic_registration_consume_rate_limit": "vera_security.basic_registration_consume_rate_limit(text,text)",
        "register_user": "vera_security.register_user(text,text,text,text)",
    }
    with app.connect() as conn:
        for name, signature in expected.items():
            row = conn.execute(text("""
                SELECT pg_catalog.pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig,
                       pg_catalog.has_function_privilege(current_user, p.oid, 'EXECUTE'),
                       EXISTS (SELECT 1 FROM pg_catalog.aclexplode(
                           COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))) a
                           WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')
                FROM pg_catalog.pg_proc p WHERE p.oid = pg_catalog.to_regprocedure(:signature)
            """), {"signature": signature}).one()
            owner, security_definer, config, app_execute, public_execute = row
            assert owner == "vera_security_owner", name
            assert security_definer is True, name
            assert "search_path=pg_catalog, vera_security, extensions" in (config or []), name
            assert app_execute is True and public_execute is False, name


@pytest.mark.pg
def test_pg_basic_registration_rate_limits_count_attempts_and_enforce_both_scopes(registration_db):
    admin, app = registration_db
    settings = _settings()
    suffix = secrets.token_hex(12)
    rate_keys = set()

    def consume(ip: str, email: str) -> bool:
        ip_key = derive_ip_bucket_hmac(ip, settings)
        email_key = derive_account_bucket_hmac(email, settings)
        rate_keys.update((ip_key, email_key))
        with app.begin() as conn:
            allowed, _retry = conn.execute(text("""
                SELECT allowed, retry_after_seconds
                FROM vera_security.basic_registration_consume_rate_limit(:ip_hmac, :email_hmac)
            """), {"ip_hmac": ip_key, "email_hmac": email_key}).one()
        return bool(allowed)

    try:
        ip = "192.0.2.240"
        for index in range(10):
            assert consume(ip, f"ip-scope-{suffix}-{index}@example.test") is True
        assert consume(ip, f"ip-scope-over-{suffix}@example.test") is False

        email = f"email-scope-{suffix}@example.test"
        for index in range(3):
            assert consume(f"192.0.2.{index + 20}", email) is True
        assert consume("192.0.2.29", email) is False
    finally:
        with admin.begin() as conn:
            conn.execute(text("SET ROLE vera_test_owner"))
            conn.execute(text("""
                DELETE FROM vera_security.basic_registration_rate_buckets
                WHERE bucket_hmac = ANY(:keys)
            """), {"keys": list(rate_keys)})
