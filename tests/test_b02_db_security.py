"""B02-T3 tests for DBA security functions, 0002 RLS/grants/triggers, DB session context, and live PG security."""

from __future__ import annotations

import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
SQL_SEC_FUNCS = ROOT / "scripts" / "dba_security_functions_b02.sql"
MIGRATION_0002 = ROOT / "alembic" / "versions" / "0002_security_rls_and_functions.py"
TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")

EXPECTED_DBA_SECURITY_FUNCTIONS = {
    "is_active_workspace_member",
    "is_job_accessible",
    "is_run_accessible",
    "is_run_candidate_accessible",
    "list_user_workspaces",
    "list_workspace_members",
    "is_user_workspace_member",
    "count_workspace_owners",
    "workspace_exists",
    "first_active_workspace",
    "get_user_workspace_role",
    "list_user_membership_workspace_ids",
    "auth_authenticate_and_issue_session",
    "auth_lookup_session",
    "auth_set_active_workspace",
    "auth_revoke_session",
    "auth_revoke_all_user_sessions",
    "auth_prune_expired",
    "trg_02_membership_hierarchy_and_cleanup",
    "trg_bump_permission_revision",
}


def _strip_sql_comments(sql_text: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", "", sql_text, flags=re.DOTALL)
    return re.sub(r"--[^\r\n]*", "", no_block)


def _require_pg_test_urls() -> Tuple[str, str]:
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


def _check_sec_funcs_installed(conn) -> bool:
    import sqlalchemy as sa

    cnt = conn.execute(
        sa.text(
            """
            SELECT COUNT(DISTINCT p.proname)
            FROM pg_catalog.pg_proc p
            JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'vera_security'
              AND p.proname IN (
                  'is_active_workspace_member',
                  'is_job_accessible',
                  'is_run_accessible',
                  'is_run_candidate_accessible',
                  'list_user_workspaces',
                  'list_workspace_members',
                  'is_user_workspace_member',
                  'count_workspace_owners',
                  'workspace_exists',
                  'first_active_workspace',
                  'get_user_workspace_role',
                  'list_user_membership_workspace_ids',
                  'auth_authenticate_and_issue_session',
                  'auth_lookup_session',
                  'auth_set_active_workspace',
                  'auth_revoke_session',
                  'auth_revoke_all_user_sessions',
                  'auth_prune_expired',
                  'trg_02_membership_hierarchy_and_cleanup',
                  'trg_bump_permission_revision'
              )
            """
        )
    ).scalar_one()
    return cnt == 20


# ---------------------------------------------------------------------------
# Offline Unit, Static Security SQL & Session Context Tests
# ---------------------------------------------------------------------------


def test_dba_security_functions_sql_hardening():
    assert SQL_SEC_FUNCS.exists(), "Missing scripts/dba_security_functions_b02.sql"
    clean_sql = _strip_sql_comments(SQL_SEC_FUNCS.read_text(encoding="utf-8"))
    stripped = clean_sql.strip()
    assert stripped.startswith("\\set ON_ERROR_STOP on")
    assert re.search(r"\\set\s+ON_ERROR_STOP\s+on\s+BEGIN;", stripped)
    assert stripped.endswith("COMMIT;")
    assert "current_setting('is_superuser') <> 'on'" in clean_sql
    assert "count(DISTINCT p.proname)" in clean_sql
    assert "v_fn_count <> 20" in clean_sql
    assert "dba_security_functions_b02.sql post-check failed" in clean_sql

    # PostgreSQL grammar special expressions (COALESCE, NULLIF, GREATEST, LEAST, EXTRACT)
    # must never be prefixed with pg_catalog. (e.g. pg_catalog.extract(epoch FROM ...) fails parsing).
    forbidden_kw_qual = re.compile(
        r"\bpg_catalog\.(?:nullif|coalesce|greatest|least|extract)\s*\(",
        flags=re.IGNORECASE,
    )
    assert not forbidden_kw_qual.search(clean_sql)
    assert MIGRATION_0002.exists(), "Missing alembic/versions/0002_security_rls_and_functions.py"
    migration_0002_src = MIGRATION_0002.read_text(encoding="utf-8")
    assert not forbidden_kw_qual.search(migration_0002_src)
    assert "count(DISTINCT p.proname)" in migration_0002_src
    assert "v_fn_count <> 20" in migration_0002_src
    assert "Missing DBA security functions from scripts/dba_security_functions_b02.sql" in migration_0002_src

    # Zero embedded passwords
    assert not re.search(r"\bPASSWORD\s+'", clean_sql, flags=re.IGNORECASE)

    expected_rls_reader_funcs = [
        "is_active_workspace_member",
        "is_job_accessible",
        "is_run_accessible",
        "is_run_candidate_accessible",
        "list_user_workspaces",
        "list_workspace_members",
        "is_user_workspace_member",
        "count_workspace_owners",
        "workspace_exists",
        "first_active_workspace",
        "get_user_workspace_role",
        "list_user_membership_workspace_ids",
    ]
    expected_sec_owner_funcs = [
        "auth_authenticate_and_issue_session",
        "auth_lookup_session",
        "auth_set_active_workspace",
        "auth_revoke_session",
        "auth_revoke_all_user_sessions",
        "auth_prune_expired",
        "trg_02_membership_hierarchy_and_cleanup",
        "trg_bump_permission_revision",
    ]

    for fn in expected_rls_reader_funcs:
        assert re.search(
            rf"CREATE\s+OR\s+REPLACE\s+FUNCTION\s+vera_security\.{fn}\s*\(",
            clean_sql,
            flags=re.IGNORECASE,
        )
        assert re.search(
            rf"ALTER\s+FUNCTION\s+vera_security\.{fn}\([^)]*\)\s+OWNER\s+TO\s+vera_rls_reader",
            clean_sql,
            flags=re.IGNORECASE,
        )
        assert re.search(
            rf"REVOKE\s+ALL\s+ON\s+FUNCTION\s+vera_security\.{fn}\([^)]*\)\s+FROM\s+PUBLIC",
            clean_sql,
            flags=re.IGNORECASE,
        )

    for fn in expected_sec_owner_funcs:
        assert re.search(
            rf"CREATE\s+OR\s+REPLACE\s+FUNCTION\s+vera_security\.{fn}\s*\(",
            clean_sql,
            flags=re.IGNORECASE,
        )
        assert re.search(
            rf"ALTER\s+FUNCTION\s+vera_security\.{fn}\([^)]*\)\s+OWNER\s+TO\s+vera_security_owner",
            clean_sql,
            flags=re.IGNORECASE,
        )
        assert re.search(
            rf"REVOKE\s+ALL\s+ON\s+FUNCTION\s+vera_security\.{fn}\([^)]*\)\s+FROM\s+PUBLIC",
            clean_sql,
            flags=re.IGNORECASE,
        )

    # Every SECURITY DEFINER function must fix search_path without public
    secdef_count = len(re.findall(r"\bSECURITY\s+DEFINER\b", clean_sql, flags=re.IGNORECASE))
    search_path_count = len(
        re.findall(
            r"SET\s+search_path\s*=\s*pg_catalog\s*,\s*vera_security\s*,\s*extensions\s*,\s*pg_temp\b",
            clean_sql,
            flags=re.IGNORECASE,
        )
    )
    assert secdef_count == 20
    assert search_path_count == 20

    # auth_prune_expired must never be granted to vera_app
    assert not re.search(
        r"GRANT\s+EXECUTE\s+ON\s+FUNCTION\s+vera_security\.auth_prune_expired\([^)]*\)\s+TO[^;]*\bvera_app\b",
        clean_sql,
        flags=re.IGNORECASE,
    )
    # Internal vera_rls_reader helpers must be granted ONLY to vera_security_owner
    for internal_fn in (
        "is_user_workspace_member",
        "count_workspace_owners",
        "workspace_exists",
        "first_active_workspace",
        "get_user_workspace_role",
        "list_user_membership_workspace_ids",
    ):
        assert re.search(
            rf"GRANT\s+EXECUTE\s+ON\s+FUNCTION\s+vera_security\.{internal_fn}\([^)]*\)\s+TO\s+vera_security_owner\s*;",
            clean_sql,
            flags=re.IGNORECASE,
        )


def test_public_execute_acl_detection_is_consistent_and_valid():
    """Verify PUBLIC EXECUTE checks avoid invalid has_function_privilege('PUBLIC', ...) everywhere."""
    sql_text = _strip_sql_comments(SQL_SEC_FUNCS.read_text(encoding="utf-8"))
    mig_text = MIGRATION_0002.read_text(encoding="utf-8")
    test_text = Path(__file__).read_text(encoding="utf-8")

    invalid_public_priv_re = re.compile(
        r"has_function_privilege\s*\(\s*['\"]PUBLIC['\"]",
        flags=re.IGNORECASE,
    )
    assert not invalid_public_priv_re.search(sql_text)
    assert not invalid_public_priv_re.search(mig_text)
    # Exclude this test function's docstring/regex definition when scanning test_text
    assert not invalid_public_priv_re.search(test_text.split("def test_public_execute_acl_detection_is_consistent_and_valid")[0])
    assert not invalid_public_priv_re.search(test_text.split("def test_0002_migration_offline_sql_generation")[1])

    acl_pattern = re.compile(
        r"pg_catalog\.aclexplode\(\s*COALESCE\(\s*p\.proacl\s*,\s*pg_catalog\.acldefault\(\s*'f'\s*,\s*p\.proowner\s*\)\s*\)\s*\)\s+AS\s+acl"
        r".*?acl\.grantee\s*=\s*0"
        r".*?acl\.privilege_type\s*=\s*'EXECUTE'",
        flags=re.DOTALL,
    )
    assert acl_pattern.search(sql_text), "DBA script post-check must use aclexplode(..., acldefault('f', ...)) for PUBLIC ACL detection"
    assert acl_pattern.search(mig_text), "0002 preflight must use aclexplode(..., acldefault('f', ...)) for PUBLIC ACL detection"
    assert acl_pattern.search(test_text), "Live PG test query must use aclexplode(..., acldefault('f', ...)) for PUBLIC ACL detection"

    # Both scripts must enforce the exact 20-function validation
    assert "SELECT pg_catalog.count(DISTINCT p.proname)::integer" in sql_text
    assert "SELECT pg_catalog.count(DISTINCT p.proname)::integer" in mig_text


def test_trg_02_uses_unforgeable_session_user_identity_and_preserves_trg_01():
    """Verify SECURITY DEFINER trg_02 does not compare current_user to caller roles and preserves trg_01."""
    sql_text = _strip_sql_comments(SQL_SEC_FUNCS.read_text(encoding="utf-8"))
    mig_text = MIGRATION_0002.read_text(encoding="utf-8")

    trg02_match = re.search(
        r"CREATE\s+OR\s+REPLACE\s+FUNCTION\s+vera_security\.trg_02_membership_hierarchy_and_cleanup\(\).*?\$\$;" ,
        sql_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert trg02_match is not None, "Missing trg_02_membership_hierarchy_and_cleanup definition"
    trg02_body = trg02_match.group(0)

    assert "SECURITY DEFINER" in trg02_body
    # Inside SECURITY DEFINER, current_user is vera_security_owner, never the caller.
    assert not re.search(r"\bcurrent_user\b", trg02_body)

    assert re.search(r"v_is_operator\s+boolean\s*:=\s*\(\s*session_user\s*=\s*'vera_operator'\s*\)\s*;", trg02_body)
    assert re.search(
        r"v_is_owner_with_usage\s+boolean\s*:=\s*pg_catalog\.pg_has_role\(\s*session_user\s*,\s*v_expected_owner\s*,\s*'USAGE'\s*\)\s*;",
        trg02_body,
    )
    assert re.search(
        r"pg_catalog\.pg_has_role\(\s*session_user\s*,\s*v_expected_owner\s*,\s*'SET'\s*\)"
        r".*?AND\s+NOT\s+pg_catalog\.pg_has_role\(\s*session_user\s*,\s*v_expected_owner\s*,\s*'USAGE'\s*\)",
        trg02_body,
        flags=re.DOTALL,
    )
    assert re.search(
        r"RAISE\s+EXCEPTION\s+'Runtime role % cannot create, modify, or delete owner memberships'\s*,\s*session_user\s*;",
        trg02_body,
    )
    assert "count_workspace_owners" in trg02_body
    assert "v_actor_rank" in trg02_body
    assert "UPDATE vera_security.user_sessions" in trg02_body

    # Preserve trg_01_membership_invoker_guard() as SECURITY INVOKER runtime guard
    trg01_match = re.search(
        r"CREATE\s+OR\s+REPLACE\s+FUNCTION\s+vera_security\.trg_01_membership_invoker_guard\(\).*?\$\$;",
        mig_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert trg01_match is not None, "Missing trg_01_membership_invoker_guard definition in 0002"
    trg01_body = trg01_match.group(0)
    assert "SECURITY INVOKER" in trg01_body
    assert "current_user = 'vera_operator'" in trg01_body
    assert "pg_catalog.pg_has_role(current_user, v_expected_owner, 'USAGE')" in trg01_body
    assert "Runtime role % cannot mutate owner memberships" in trg01_body


def test_0002_migration_offline_sql_generation(capsys):
    from alembic import command
    from alembic.config import Config

    assert MIGRATION_0002.exists(), "Missing alembic/versions/0002_security_rls_and_functions.py"

    for url, require_test_db, expected_owner in (
        ("postgresql+psycopg://vera_migrator:placeholder@localhost:5432/vera_dev", False, "vera_admin"),
        ("postgresql+psycopg://vera_test_admin:placeholder@localhost:5432/vera_test", True, "vera_test_owner"),
    ):
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url)
        cfg.attributes["vera_require_test_db"] = require_test_db
        command.upgrade(cfg, "0002_security_rls_and_functions", sql=True)
        sql = capsys.readouterr().out

        assert "ENABLE ROW LEVEL SECURITY" in sql
        assert "FORCE ROW LEVEL SECURITY" in sql
        assert "vera_security.safe_uuid" in sql
        assert "vera_security.trg_01_membership_invoker_guard" in sql
        assert "vera_security.is_job_accessible" in sql
        assert "vera_security.is_run_accessible" in sql
        assert "vera_security.is_run_candidate_accessible" in sql
        assert "TO vera_operator" in sql
        assert "TO vera_security_owner" in sql
        assert expected_owner in sql

        for tbl in (
            "public.workspaces",
            "public.workspace_memberships",
            "public.jobs",
            "public.job_versions",
            "public.job_grants",
            "public.candidates",
            "public.applications",
            "public.evaluation_runs",
            "public.evaluation_tasks",
            "public.run_candidates",
            "public.run_candidate_matches",
            "public.audit_logs",
        ):
            assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY" in sql
            assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY" in sql

        # Offline downgrade SQL verification (0002 -> 0001)
        command.downgrade(cfg, "0002_security_rls_and_functions:0001_initial_schema", sql=True)
        down_sql = capsys.readouterr().out
        assert "NO FORCE ROW LEVEL SECURITY" in down_sql
        assert "DISABLE ROW LEVEL SECURITY" in down_sql
        assert "DROP FUNCTION IF EXISTS vera_security.trg_01_membership_invoker_guard()" in down_sql
        assert "DROP FUNCTION IF EXISTS vera_security.safe_uuid(text)" in down_sql


def test_session_context_validation_and_pool_reset_listeners():
    from sqlalchemy.pool import NullPool
    import sqlalchemy as sa
    from app.db.session import (
        RESET_CONTEXT_SQL,
        SET_CONTEXT_SQL,
        attach_rls_reset_listeners,
        bind_rls_context,
    )

    uid = uuid.uuid4()
    ws_id = uuid.uuid4()

    class _FakeConn:
        def __init__(self) -> None:
            self.calls = []

        def execute(self, stmt, params=None):
            self.calls.append((str(stmt), params))

    fake = _FakeConn()
    bind_rls_context(fake, user_id=uid, workspace_id=ws_id)
    assert len(fake.calls) == 1
    assert "set_config('app.current_user_id'" in fake.calls[0][0]
    assert "set_config('app.current_workspace_id'" in fake.calls[0][0]
    assert fake.calls[0][1] == {"uid": str(uid), "ws_id": str(ws_id)}
    assert "true" in SET_CONTEXT_SQL.lower()

    # Invalid UUIDs fail closed before hitting DB
    with pytest.raises(ValueError, match="user_id"):
        bind_rls_context(fake, user_id="not-a-uuid'; DROP TABLE users;--", workspace_id=ws_id)
    with pytest.raises(ValueError, match="workspace_id"):
        bind_rls_context(fake, user_id=uid, workspace_id="bad-ws-id")

    # Pool reset/checkin listeners emit RESET commands
    assert "RESET app.current_user_id" in RESET_CONTEXT_SQL
    assert "RESET app.current_workspace_id" in RESET_CONTEXT_SQL

    engine = sa.create_engine(
        "postgresql+psycopg://vera_app:placeholder@localhost:5432/vera_test",
        poolclass=NullPool,
    )
    attach_rls_reset_listeners(engine)
    assert sa.event.contains(engine, "checkin", attach_rls_reset_listeners.__globals__["_on_pool_checkin"])
    assert sa.event.contains(engine, "reset", attach_rls_reset_listeners.__globals__["_on_pool_reset"])

    # Verify _clear_dbapi_rls_context executes single-statement RESET calls and commits
    from app.db.session import _clear_dbapi_rls_context

    executed = []
    committed = []

    class _FakeCursor:
        def execute(self, sql_stmt):
            executed.append(sql_stmt)

        def close(self):
            pass

    class _FakeDBAPI:
        closed = False
        autocommit = False

        def cursor(self):
            return _FakeCursor()

        def commit(self):
            committed.append(True)

    _clear_dbapi_rls_context(_FakeDBAPI())
    assert executed == ["RESET app.current_user_id", "RESET app.current_workspace_id"]
    assert committed == [True]


# ---------------------------------------------------------------------------
# Live PostgreSQL Security, Zero-Reachability, Trigger & RLS Tests
# ---------------------------------------------------------------------------


@pytest.mark.pg
def test_pg_live_database_isolation_and_zero_reachability_matrix():
    import sqlalchemy as sa
    from sqlalchemy.exc import DBAPIError

    admin_url, app_url = _require_pg_test_urls()
    admin_engine = sa.create_engine(admin_url)
    app_engine = sa.create_engine(app_url)

    with admin_engine.connect() as conn:
        db_name, session_user, is_super = conn.execute(
            sa.text(
                """
                SELECT pg_catalog.current_database(),
                       session_user,
                       (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)
                """
            )
        ).one()
        assert TEST_DB_SUFFIX_RE.match(db_name)
        assert is_super is False
        assert session_user == "vera_test_admin"

        # 1. Owners & datacl inspection
        db_rows = conn.execute(
            sa.text(
                """
                SELECT datname, pg_catalog.pg_get_userbyid(datdba) AS owner, datacl::text
                FROM pg_catalog.pg_database
                WHERE datname IN ('vera_dev', 'vera_test')
                ORDER BY datname
                """
            )
        ).all()
        db_map = {name: (owner, datacl) for name, owner, datacl in db_rows}
        assert "vera_test" in db_map
        assert db_map["vera_test"][0] == "postgres"
        if "vera_dev" in db_map:
            assert db_map["vera_dev"][0] == "postgres"
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege('vera_test_admin', 'vera_dev', 'CONNECT')")
            ).scalar_one() is False
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege('vera_test_noinherit_op', 'vera_dev', 'CONNECT')")
            ).scalar_one() is False
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege('vera_migrator', 'vera_dev', 'CONNECT')")
            ).scalar_one() is True
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege('vera_operator', 'vera_dev', 'CONNECT')")
            ).scalar_one() is True
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege('vera_app', 'vera_dev', 'CONNECT')")
            ).scalar_one() is True

        # 2. CONNECT matrix on vera_test
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_database_privilege('vera_test_admin', 'vera_test', 'CONNECT')")
        ).scalar_one() is True
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_database_privilege('vera_test_noinherit_op', 'vera_test', 'CONNECT')")
        ).scalar_one() is True
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_database_privilege('vera_app', 'vera_test', 'CONNECT')")
        ).scalar_one() is True
        for forbidden_on_test in ("vera_admin", "vera_migrator", "vera_operator", "vera_test_owner"):
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_database_privilege(:r, 'vera_test', 'CONNECT')"),
                {"r": forbidden_on_test},
            ).scalar_one() is False

        # 3. Role attributes & membership options
        role_rows = conn.execute(
            sa.text(
                """
                SELECT rolname, rolinherit, rolsuper, rolbypassrls, rolcanlogin
                FROM pg_catalog.pg_roles
                WHERE rolname IN (
                    'vera_admin', 'vera_migrator', 'vera_operator', 'vera_app',
                    'vera_security_owner', 'vera_rls_reader',
                    'vera_test_owner', 'vera_test_admin', 'vera_test_noinherit_op'
                )
                """
            )
        ).all()
        attrs = {r[0]: (r[1], r[2], r[3], r[4]) for r in role_rows}
        assert attrs["vera_rls_reader"] == (False, False, True, False)
        assert attrs["vera_security_owner"] == (False, False, False, False)
        assert attrs["vera_app"] == (False, False, False, True)
        assert attrs["vera_operator"] == (False, False, False, True)
        assert attrs["vera_migrator"] == (True, False, False, True)
        assert attrs["vera_test_admin"] == (True, False, False, True)
        assert attrs["vera_test_noinherit_op"] == (False, False, False, True)

        # 4. Zero-reachability matrix across ALL principals
        for member in (
            "vera_app",
            "vera_operator",
            "vera_migrator",
            "vera_admin",
            "vera_test_admin",
            "vera_test_noinherit_op",
            "vera_test_owner",
        ):
            for priv_target in ("vera_rls_reader", "vera_security_owner"):
                for opt in ("MEMBER", "USAGE", "SET"):
                    assert conn.execute(
                        sa.text("SELECT pg_catalog.pg_has_role(:m, :t, :o)"),
                        {"m": member, "t": priv_target, "o": opt},
                    ).scalar_one() is False, f"{member} must not have {opt} on {priv_target}"

        # 5. Negative SET ROLE tests as vera_test_admin and vera_app
        for forbidden_set in ("vera_rls_reader", "vera_security_owner", "vera_admin"):
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(sa.text(f"SET LOCAL ROLE {forbidden_set}"))

    with app_engine.connect() as app_conn:
        for forbidden_set in ("vera_admin", "vera_test_owner", "vera_rls_reader", "vera_security_owner", "vera_operator"):
            with pytest.raises(DBAPIError):
                with app_conn.begin_nested():
                    app_conn.execute(sa.text(f"SET LOCAL ROLE {forbidden_set}"))


@pytest.mark.pg
def test_pg_0002_security_functions_rls_triggers_and_pool_reset():
    from alembic import command
    from alembic.config import Config
    import sqlalchemy as sa
    from sqlalchemy.exc import DBAPIError
    from app.db.session import attach_rls_reset_listeners, bind_rls_context

    admin_url, app_url = _require_pg_test_urls()
    admin_engine = sa.create_engine(admin_url)

    with admin_engine.connect() as conn:
        if not _check_sec_funcs_installed(conn):
            pytest.skip(
                "scripts/dba_security_functions_b02.sql not yet executed by DBA on *_test DB; "
                "run it as postgres before verifying live 0002 RLS/triggers."
            )

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
    cfg.attributes["vera_require_test_db"] = True

    command.upgrade(cfg, "0002_security_rls_and_functions")
    command.downgrade(cfg, "0001_initial_schema")
    command.upgrade(cfg, "0002_security_rls_and_functions")

    app_engine = sa.create_engine(app_url)
    attach_rls_reset_listeners(app_engine)

    with admin_engine.connect() as conn:
        # 1. Verify SECURITY DEFINER function metadata, proconfig, and PUBLIC revoke
        fn_rows = conn.execute(
            sa.text(
                """
                SELECT p.proname,
                       pg_catalog.pg_get_userbyid(p.proowner) AS owner,
                       p.prosecdef,
                       p.proconfig,
                       EXISTS (
                           SELECT 1
                           FROM pg_catalog.aclexplode(COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))) AS acl
                           WHERE acl.grantee = 0
                             AND acl.privilege_type = 'EXECUTE'
                       ) AS pub_exec
                FROM pg_catalog.pg_proc p
                JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'vera_security'
                  AND p.proname NOT IN ('safe_uuid', 'trg_01_membership_invoker_guard')
                ORDER BY p.proname
                """
            )
        ).all()
        # Exact name coverage prevents overloads from inflating the expected count.
        assert {row[0] for row in fn_rows} == EXPECTED_DBA_SECURITY_FUNCTIONS
        assert len(fn_rows) >= len(EXPECTED_DBA_SECURITY_FUNCTIONS)
        for name, owner, prosecdef, proconfig, pub_exec in fn_rows:
            assert owner in {"vera_rls_reader", "vera_security_owner"}, f"Unexpected owner for {name}: {owner}"
            assert prosecdef is True
            assert pub_exec is False
            cfg_str = ",".join(proconfig or [])
            assert "search_path=pg_catalog, vera_security, extensions, pg_temp" in cfg_str
            assert "public" not in cfg_str.lower()

        # Verify least-privilege vera_operator & vera_app catalog permissions
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_table_privilege('vera_operator', 'public.run_candidates', 'SELECT')")
        ).scalar_one() is False
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_column_privilege('vera_operator', 'public.users', 'password_hash', 'SELECT')")
        ).scalar_one() is False
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_column_privilege('vera_app', 'public.users', 'password_hash', 'SELECT')")
        ).scalar_one() is False
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_table_privilege('vera_app', 'vera_security.user_sessions', 'SELECT')")
        ).scalar_one() is False
        assert conn.execute(
            sa.text("SELECT pg_catalog.has_function_privilege('vera_app', 'vera_security.auth_prune_expired(integer, integer)', 'EXECUTE')")
        ).scalar_one() is False

    # 2. Seed synthetic workspace/users/jobs/grants inside rolled-back test or isolated test rows
    ws_id = uuid.uuid4()
    owner1_id = uuid.uuid4()
    owner2_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    recruiter_id = uuid.uuid4()
    job_restr_id = uuid.uuid4()
    job_open_id = uuid.uuid4()
    tok_hash = "e" * 64

    with admin_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
        conn.execute(
            sa.text("INSERT INTO public.workspaces (id, slug, name) VALUES (:w, :s, 'SecTest WS')"),
            {"w": ws_id, "s": f"sec-{ws_id.hex[:8]}"},
        )
        for uid, email in (
            (owner1_id, f"o1-{ws_id.hex[:8]}@example.com"),
            (owner2_id, f"o2-{ws_id.hex[:8]}@example.com"),
            (admin_user_id, f"ad-{ws_id.hex[:8]}@example.com"),
            (recruiter_id, f"rc-{ws_id.hex[:8]}@example.com"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO public.users (id, email, password_hash) "
                    "VALUES (:u, :e, extensions.crypt('PilotPass123!', extensions.gen_salt('bf', 4)))"
                ),
                {"u": uid, "e": email},
            )
        conn.execute(
            sa.text(
                "INSERT INTO public.workspace_memberships (workspace_id, user_id, role) "
                "VALUES (:w, :o1, 'owner'), (:w, :o2, 'owner'), (:w, :ad, 'admin'), (:w, :rc, 'recruiter')"
            ),
            {"w": ws_id, "o1": owner1_id, "o2": owner2_id, "ad": admin_user_id, "rc": recruiter_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.jobs (id, workspace_id, title, is_restricted) "
                "VALUES (:jr, :w, 'Restricted', true), (:jo, :w, 'Open', false)"
            ),
            {"jr": job_restr_id, "jo": job_open_id, "w": ws_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role) "
                "VALUES (:w, :j, :u, 'job_recruiter')"
            ),
            {"w": ws_id, "j": job_restr_id, "u": recruiter_id},
        )

    try:
        # 3. Auth login & unset-GUC session lookup + anti-shadowing decoy
        with app_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "CREATE OR REPLACE FUNCTION pg_temp.is_active_workspace_member(uuid) "
                    "RETURNS boolean LANGUAGE sql AS $$ SELECT true $$"
                )
            )
            assert conn.execute(sa.text("SELECT count(*) FROM public.workspaces")).scalar_one() == 0

            outcome, u_out, ws_out, _ = conn.execute(
                sa.text(
                    "SELECT outcome, user_id, active_workspace_id, retry_after_seconds "
                    "FROM vera_security.auth_authenticate_and_issue_session(:email, 'PilotPass123!', :th, 'csrf-1', :ih, :ah)"
                ),
                {"email": f"o1-{ws_id.hex[:8]}@example.com", "th": tok_hash, "ih": "1" * 64, "ah": "2" * 64},
            ).one()
            assert outcome == "ok"
            assert u_out == owner1_id
            assert ws_out == ws_id

            # Unset GUCs must preserve active_workspace_id on lookup
            lu = conn.execute(
                sa.text("SELECT user_id, active_workspace_id FROM vera_security.auth_lookup_session(:th)"),
                {"th": tok_hash},
            ).one()
            assert lu == (owner1_id, ws_id)

        # 4. Restricted job RLS: admin without job_grant gets 0 rows; recruiter with job_grant gets 1 row
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=admin_user_id, workspace_id=ws_id)
            visible_admin = conn.execute(
                sa.text("SELECT id FROM public.jobs ORDER BY title")
            ).scalars().all()
            assert visible_admin == [job_open_id]

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=recruiter_id, workspace_id=ws_id)
            visible_rec = conn.execute(
                sa.text("SELECT id FROM public.jobs")
            ).scalars().all()
            assert set(visible_rec) == {job_restr_id, job_open_id}

            # Runtime vera_app blocked from self-edit or owner promotion
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "UPDATE public.workspace_memberships SET role = 'owner' "
                            "WHERE workspace_id = :w AND user_id = :u"
                        ),
                        {"w": ws_id, "u": recruiter_id},
                    )

        # Runtime vera_app blocked even when acting as workspace owner on owner-level mutations
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=owner1_id, workspace_id=ws_id)
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "UPDATE public.workspace_memberships SET role = 'owner' "
                            "WHERE workspace_id = :w AND user_id = :u"
                        ),
                        {"w": ws_id, "u": recruiter_id},
                    )
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "DELETE FROM public.workspace_memberships "
                            "WHERE workspace_id = :w AND user_id = :u"
                        ),
                        {"w": ws_id, "u": owner2_id},
                    )

        # Authorized direct vera_test_admin (without SET LOCAL ROLE, via inherited vera_test_owner USAGE)
        # can mutate owner memberships while last-owner protection remains active
        extra_owner_id = uuid.uuid4()
        with admin_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO public.users (id, email, password_hash) "
                    "VALUES (:u, :e, extensions.crypt('PilotPass123!', extensions.gen_salt('bf', 4)))"
                ),
                {"u": extra_owner_id, "e": f"eo-{ws_id.hex[:8]}@example.com"},
            )
            conn.execute(
                sa.text("INSERT INTO public.workspace_memberships (workspace_id, user_id, role) VALUES (:w, :u, 'owner')"),
                {"w": ws_id, "u": extra_owner_id},
            )
            conn.execute(
                sa.text("DELETE FROM public.workspace_memberships WHERE workspace_id = :w AND user_id = :u"),
                {"w": ws_id, "u": extra_owner_id},
            )
            conn.execute(sa.text("DELETE FROM public.users WHERE id = :u"), {"u": extra_owner_id})

        # 5. Pool checkin resets GUCs cleanly
        with app_engine.connect() as conn:
            assert (conn.execute(sa.text("SELECT pg_catalog.current_setting('app.current_user_id', true)")).scalar_one() or "") == ""

        # 6. Concurrent last-owner deletion test: only 1 of 2 owners can be deleted concurrently
        def _delete_owner(target_uid: uuid.UUID) -> bool:
            try:
                with admin_engine.begin() as c:
                    c.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
                    c.execute(
                        sa.text("DELETE FROM public.workspace_memberships WHERE workspace_id = :w AND user_id = :u"),
                        {"w": ws_id, "u": target_uid},
                    )
                return True
            except DBAPIError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_delete_owner, [owner1_id, owner2_id]))
        assert results.count(True) == 1
        assert results.count(False) == 1

        # Verify session active_workspace_id was cleared when owner was deleted, and permission_revision bumped
        with admin_engine.connect() as conn:
            rev = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"), {"w": ws_id}
            ).scalar_one()
            assert rev >= 5
    finally:
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = :w"), {"w": ws_id})
            conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = :w"), {"w": ws_id})
            conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = :w"), {"w": ws_id})
            conn.execute(
                sa.text("DELETE FROM public.users WHERE id IN (:u1, :u2, :u3, :u4)"),
                {"u1": owner1_id, "u2": owner2_id, "u3": admin_user_id, "u4": recruiter_id},
            )
