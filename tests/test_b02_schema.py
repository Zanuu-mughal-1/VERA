"""B02-T2 tests for DBA bootstrap scripts, 15-table metadata, Alembic guards, and PostgreSQL 0001."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
SQL_BOOTSTRAP = ROOT / "scripts" / "dba_bootstrap_b02.sql"
SQL_TEST_ROLES = ROOT / "scripts" / "dba_bootstrap_test_roles_b02.sql"
TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _validate_test_db_url(raw_url: str, fallback_check: Optional[Dict[str, str]] = None) -> str:
    """Strictly require an explicit *_test database URL without falling back to dev/prod URLs."""
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("TEST_DATABASE_ADMIN_URL must be explicitly set (no fallback to DATABASE_ADMIN_URL/DATABASE_URL)")
    if fallback_check:
        for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
            if url == (fallback_check.get(forbidden_key) or "").strip() and url:
                raise ValueError(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}")
    parsed = urlparse(url)
    db_name = parsed.path.lstrip("/")
    if not TEST_DB_SUFFIX_RE.match(db_name):
        raise ValueError(f"Refusing destructive @pytest.mark.pg operation on non-_test database: {db_name!r}")
    return url


def _require_pg_test_admin_url() -> str:
    raw = os.environ.get("TEST_DATABASE_ADMIN_URL", "").strip()
    if not raw:
        pytest.skip("TEST_DATABASE_ADMIN_URL is not configured; live PostgreSQL verification pending provisioning")
    try:
        return _validate_test_db_url(raw, fallback_check=dict(os.environ))
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)


# ---------------------------------------------------------------------------
# Offline Static Metadata, DBA SQL & Alembic Guard Tests
# ---------------------------------------------------------------------------


def _strip_sql_comments(sql_text: str) -> str:
    """Remove single-line and block SQL comments so structural assertions cannot match comments."""
    no_block = re.sub(r"/\*.*?\*/", "", sql_text, flags=re.DOTALL)
    return re.sub(r"--[^\r\n]*", "", no_block)


def _extract_role_attribute_clauses(sql_clean: str, role_name: str) -> List[str]:
    pattern = re.compile(
        rf"\b(?:CREATE|ALTER)\s+ROLE\s+{re.escape(role_name)}\b(?:\s+WITH)?\s+([^;]+);",
        flags=re.IGNORECASE,
    )
    return [m.group(1) for m in pattern.finditer(sql_clean)]


def test_dba_bootstrap_scripts_exist_and_contain_no_passwords():
    assert SQL_BOOTSTRAP.exists(), "Missing scripts/dba_bootstrap_b02.sql"
    assert SQL_TEST_ROLES.exists(), "Missing scripts/dba_bootstrap_test_roles_b02.sql"

    bootstrap_sql = _strip_sql_comments(SQL_BOOTSTRAP.read_text(encoding="utf-8"))
    test_roles_sql = _strip_sql_comments(SQL_TEST_ROLES.read_text(encoding="utf-8"))

    # Never embed passwords, secret literals, or CLI -v password tokens in SQL scripts
    for sql_text in (bootstrap_sql, test_roles_sql):
        assert not re.search(r"\bPASSWORD\s+'", sql_text, flags=re.IGNORECASE)
        assert not re.search(r":[A-Za-z0-9_]*pw\b", sql_text, flags=re.IGNORECASE)
        assert "app_pw" not in sql_text
        assert "migrator_pw" not in sql_text
        assert "operator_pw" not in sql_text
        assert "test_mig_pw" not in sql_text
        # Transactional & superuser fail-closed wrapper
        stripped = sql_text.strip()
        assert stripped.startswith("BEGIN;")
        assert stripped.endswith("COMMIT;")
        assert "current_setting('is_superuser') <> 'on'" in sql_text
        assert "RAISE EXCEPTION" in sql_text


def test_dba_bootstrap_role_attributes_allowlist_and_transitive_reachability():
    bootstrap_clean = _strip_sql_comments(SQL_BOOTSTRAP.read_text(encoding="utf-8"))
    test_roles_clean = _strip_sql_comments(SQL_TEST_ROLES.read_text(encoding="utf-8"))

    # 1. Verify exact role attribute vectors in BOTH CREATE and ALTER ROLE (idempotency parity)
    expected_bootstrap_roles = {
        "vera_admin": {"NOLOGIN", "INHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_security_owner": {"NOLOGIN", "NOINHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_rls_reader": {"NOLOGIN", "NOINHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "BYPASSRLS"},
        "vera_migrator": {"LOGIN", "INHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_operator": {"LOGIN", "NOINHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_app": {"LOGIN", "NOINHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
    }
    for role_name, expected_attrs in expected_bootstrap_roles.items():
        clauses = _extract_role_attribute_clauses(bootstrap_clean, role_name)
        assert len(clauses) == 2, f"Expected CREATE and ALTER ROLE idempotent clauses for {role_name}"
        for clause in clauses:
            tokens = {tok.upper() for tok in clause.split()}
            assert expected_attrs.issubset(tokens), f"{role_name} missing attrs {expected_attrs - tokens}"

    # 2. Verify test-role attribute vectors: vera_test_owner (NOLOGIN), vera_test_admin (INHERIT), vera_test_noinherit_op (NOINHERIT)
    expected_test_roles = {
        "vera_test_owner": {"NOLOGIN", "INHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_test_admin": {"LOGIN", "INHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
        "vera_test_noinherit_op": {"LOGIN", "NOINHERIT", "NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOBYPASSRLS"},
    }
    for role_name, expected_attrs in expected_test_roles.items():
        clauses = _extract_role_attribute_clauses(test_roles_clean, role_name)
        assert len(clauses) == 2, f"Expected CREATE and ALTER ROLE idempotent clauses for {role_name}"
        for clause in clauses:
            tokens = {tok.upper() for tok in clause.split()}
            assert expected_attrs.issubset(tokens), f"{role_name} missing attrs {expected_attrs - tokens}"

    # 3. Verify strict separation between dev vera_admin and test vera_test_owner
    assert re.search(
        r"GRANT\s+vera_admin\s+TO\s+vera_migrator\s+WITH\s+ADMIN\s+FALSE\s*,\s*INHERIT\s+TRUE\s*,\s*SET\s+TRUE",
        bootstrap_clean,
        flags=re.IGNORECASE,
    )
    for forbidden_admin_grantee in ("vera_operator", "vera_app", "vera_test_owner", "vera_test_admin", "vera_test_noinherit_op"):
        assert not re.search(
            rf"GRANT\s+vera_admin\s+TO\s+{forbidden_admin_grantee}\b",
            bootstrap_clean + "\n" + test_roles_clean,
            flags=re.IGNORECASE,
        )
    assert not re.search(r"GRANT\s+vera_(?:rls_reader|security_owner)\s+TO\b", bootstrap_clean, flags=re.IGNORECASE)
    assert not re.search(r"GRANT\s+vera_(?:rls_reader|security_owner)\s+TO\b", test_roles_clean, flags=re.IGNORECASE)

    assert re.search(
        r"GRANT\s+vera_test_owner\s+TO\s+vera_test_admin\s+WITH\s+ADMIN\s+FALSE\s*,\s*INHERIT\s+TRUE\s*,\s*SET\s+TRUE",
        test_roles_clean,
        flags=re.IGNORECASE,
    )
    assert re.search(
        r"GRANT\s+vera_test_owner\s+TO\s+vera_test_noinherit_op\s+WITH\s+ADMIN\s+FALSE\s*,\s*INHERIT\s+FALSE\s*,\s*SET\s+TRUE",
        test_roles_clean,
        flags=re.IGNORECASE,
    )

    # 4. Enforce exclusive allowlist (vera_migrator ONLY in vera_admin), recursive closure, and ZERO REVOKE ... CASCADE
    assert re.search(
        r"WHERE\s+r\.rolname\s*=\s*'vera_admin'\s+AND\s+m\.rolname\s*<>\s*'vera_migrator'",
        bootstrap_clean,
        flags=re.IGNORECASE,
    )
    reach_admin_match = re.search(
        r"WITH\s+RECURSIVE\s+reach_admin.*?RAISE\s+EXCEPTION",
        bootstrap_clean,
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert reach_admin_match is not None
    assert "WHERE m.rolname <> 'vera_migrator'" in reach_admin_match.group(0)
    for forbidden_test_role in ("vera_test_admin", "vera_test_noinherit_op", "vera_test_owner"):
        assert forbidden_test_role not in reach_admin_match.group(0)
    assert "m.rolname NOT IN ('vera_test_admin', 'vera_test_noinherit_op')" in test_roles_clean
    assert re.search(r"WITH\s+RECURSIVE\b", test_roles_clean, flags=re.IGNORECASE)
    assert not re.search(r"\bREVOKE\b[^;]*\bCASCADE\b", bootstrap_clean, flags=re.IGNORECASE)
    assert not re.search(r"\bREVOKE\b[^;]*\bCASCADE\b", test_roles_clean, flags=re.IGNORECASE)


def test_dba_bootstrap_database_connect_and_schema_isolation():
    bootstrap_clean = _strip_sql_comments(SQL_BOOTSTRAP.read_text(encoding="utf-8"))
    test_roles_clean = _strip_sql_comments(SQL_TEST_ROLES.read_text(encoding="utf-8"))

    # Database CONNECT & schema isolation: parse _test vs non-_test branches without stopping at inner IF
    bootstrap_raw = SQL_BOOTSTRAP.read_text(encoding="utf-8")
    db_section = bootstrap_raw.split("-- 4. Database-level CONNECT isolation")[1].split(
        "-- 5. Dedicated schemas"
    )[0]
    db_if_match = re.search(
        r"IF\s+v_db\s+LIKE\s+'%\\_test'\s+ESCAPE\s+'\\'\s+THEN(.*?)ELSE(.*)END\s+IF;",
        db_section,
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert db_if_match is not None, "Missing separate _test and non-_test CONNECT branches"
    test_branch, dev_branch = db_if_match.group(1), db_if_match.group(2)

    assert "REVOKE ALL ON DATABASE %I FROM PUBLIC" in bootstrap_clean
    assert "REVOKE ALL ON DATABASE %I FROM vera_admin, vera_security_owner, vera_rls_reader" in bootstrap_clean
    assert "rolcanlogin IS TRUE" in test_branch
    assert "rolname NOT IN ('vera_app', 'vera_test_admin', 'vera_test_noinherit_op')" in test_branch
    assert "GRANT CONNECT, TEMP ON DATABASE %I TO vera_app" in test_branch
    assert "vera_migrator" not in test_branch
    assert "vera_operator" not in test_branch

    assert "rolcanlogin IS TRUE" in dev_branch
    assert "rolname NOT IN ('vera_migrator', 'vera_operator', 'vera_app')" in dev_branch
    assert "GRANT CONNECT, TEMP ON DATABASE %I TO vera_migrator, vera_operator, vera_app" in dev_branch
    assert "REVOKE ALL ON DATABASE %I FROM vera_test_owner" in dev_branch
    assert "vera_test_admin" not in dev_branch

    # Test-role script fail-closed _test guard, CONNECT isolation & vera_test_owner schema ownership
    assert "IF v_db NOT LIKE '%\\_test' ESCAPE '\\' THEN" in test_roles_clean
    assert "REVOKE ALL ON DATABASE %I FROM PUBLIC" in test_roles_clean
    assert "rolname NOT IN ('vera_test_admin', 'vera_test_noinherit_op', 'vera_app')" in test_roles_clean
    assert (
        "GRANT CONNECT, TEMP ON DATABASE %I TO vera_test_admin, vera_test_noinherit_op, vera_app"
        in test_roles_clean
    )
    assert "ALTER SCHEMA public OWNER TO vera_test_owner" in test_roles_clean
    assert "ALTER SCHEMA vera_security OWNER TO vera_test_owner" in test_roles_clean
    assert "REVOKE ALL ON SCHEMA public FROM PUBLIC" in test_roles_clean
    assert "REVOKE ALL ON SCHEMA vera_security FROM PUBLIC" in test_roles_clean
    assert "REVOKE ALL ON SCHEMA public FROM vera_admin" in test_roles_clean
    assert "REVOKE ALL ON SCHEMA vera_security FROM vera_admin" in test_roles_clean

    # Main bootstrap schema lock: non-_test owns public/vera_security as vera_admin and revokes test roles
    assert "v_schema_owner := 'vera_admin'" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA extensions FROM PUBLIC" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA vera_security FROM PUBLIC" in bootstrap_clean
    assert "ALTER SCHEMA public OWNER TO %I" in bootstrap_clean
    assert "ALTER SCHEMA vera_security OWNER TO %I" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA public FROM PUBLIC" in bootstrap_clean
    assert "GRANT USAGE, CREATE ON SCHEMA public TO vera_admin" in bootstrap_clean
    assert "GRANT USAGE, CREATE ON SCHEMA vera_security TO vera_admin" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_owner" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_admin" in bootstrap_clean
    assert "REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_noinherit_op" in bootstrap_clean


def test_schema_contains_exact_15_tables_and_qualified_fks():
    from app.db.models import Base

    tables = Base.metadata.tables
    expected_vera_security = {
        "vera_security.auth_login_attempts",
        "vera_security.user_sessions",
    }
    expected_public = {
        "public.users",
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
    }
    assert set(tables.keys()) == (expected_vera_security | expected_public)
    assert len(tables) == 15

    for table_name, table in tables.items():
        for fk in table.foreign_keys:
            target_table = fk.column.table.fullname
            assert "." in target_table, f"Unqualified FK target in {table_name}: {target_table}"
            assert target_table.startswith(("public.", "vera_security."))


def test_schema_zero_pii_zero_raw_resume_and_zero_rag_columns():
    from app.db.models import Base

    banned_columns = {
        "raw_resume",
        "resume_bytes",
        "resume_text",
        "raw_text",
        "parsed_text",
        "redacted_text",
        "blinded_text",
        "quote",
        "evidence_quote",
        "verbatim_quote",
        "context",
        "verify_with_recruiter",
        "reasoning",
        "name",
        "email",
        "phone",
        "location",
        "candidate_name",
        "full_name",
        "display_name",
        "contact_name",
        "address",
        "raw_contact",
        "embedding",
        "vector",
    }
    allowed_exceptions = {
        ("public.users", "email"),
        ("public.workspaces", "name"),
        ("public.job_versions", "location"),
    }

    for full_name, table in Base.metadata.tables.items():
        for col in table.columns:
            col_lower = col.name.lower()
            if col_lower in banned_columns:
                assert (full_name, col_lower) in allowed_exceptions, (
                    f"Prohibited column {full_name}.{col.name} violates data-minimization/RAG boundary"
                )


def test_schema_critical_server_defaults():
    from app.db.models import Base

    t = Base.metadata.tables

    def _default_sql(table_key: str, col_name: str) -> str:
        sd = t[table_key].c[col_name].server_default
        assert sd is not None, f"Missing server_default on {table_key}.{col_name}"
        return str(sd.arg.text if hasattr(sd.arg, "text") else sd.arg).lower()

    assert "8 hours" in _default_sql("vera_security.user_sessions", "expires_at")
    assert _default_sql("public.workspaces", "permission_revision") == "1"
    assert _default_sql("public.jobs", "is_restricted") == "true"
    assert _default_sql("public.jobs", "current_version") == "1"
    assert _default_sql("public.job_versions", "status") == "'draft'"
    assert _default_sql("public.job_grants", "can_export") == "false"
    assert _default_sql("public.applications", "stage") == "'submitted'"
    assert _default_sql("public.evaluation_tasks", "state") == "'queued'"
    assert _default_sql("public.evaluation_tasks", "attempts") == "0"
    assert _default_sql("public.evaluation_tasks", "max_attempts") == "3"
    assert _default_sql("public.evaluation_tasks", "lease_generation") == "0"
    assert _default_sql("public.run_candidates", "status") == "'ranked'"
    assert "[]" in _default_sql("public.run_candidates", "flag_kinds_json")
    assert _default_sql("public.run_candidate_matches", "verified") == "false"
    assert "{}" in _default_sql("public.audit_logs", "metadata_json")


def test_test_db_guard_rejects_non_test_databases_and_aliases():
    with pytest.raises(ValueError, match="no fallback"):
        _validate_test_db_url("")
    with pytest.raises(ValueError, match="non-_test"):
        _validate_test_db_url("postgresql+psycopg://vera_migrator:pw@localhost:5432/vera_dev")
    with pytest.raises(ValueError, match="non-_test"):
        _validate_test_db_url("postgresql+psycopg://postgres:pw@localhost:5432/postgres")
    with pytest.raises(ValueError, match="must not alias DATABASE_ADMIN_URL"):
        _validate_test_db_url(
            "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_test",
            fallback_check={"DATABASE_ADMIN_URL": "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_test"},
        )
    assert (
        _validate_test_db_url("postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_test")
        .endswith("/vera_test")
    )


def test_alembic_env_url_and_role_guards():
    from app.db import assert_allowed_migration_session, resolve_alembic_database_url

    # Default resolves strictly from DATABASE_MIGRATION_URL (never DATABASE_ADMIN_URL/DATABASE_URL)
    env_dev = {
        "DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_dev",
        "DATABASE_ADMIN_URL": "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_dev",
        "DATABASE_MIGRATION_URL": "postgresql+psycopg://vera_migrator:pw@localhost:5432/vera_dev",
        "TEST_DATABASE_ADMIN_URL": "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_test",
    }
    url, is_test = resolve_alembic_database_url(target=None, env=env_dev)
    assert url == env_dev["DATABASE_MIGRATION_URL"]
    assert is_test is False

    # Never fall back to DATABASE_ADMIN_URL or DATABASE_URL when DATABASE_MIGRATION_URL is unset
    with pytest.raises(RuntimeError, match="DATABASE_MIGRATION_URL"):
        resolve_alembic_database_url(
            target=None,
            env={
                "DATABASE_URL": env_dev["DATABASE_URL"],
                "DATABASE_ADMIN_URL": env_dev["DATABASE_ADMIN_URL"],
            },
        )

    # -x target=test reads TEST_DATABASE_ADMIN_URL and enforces ^.*_test$
    test_url, is_test = resolve_alembic_database_url(target="test", env=env_dev)
    assert test_url == env_dev["TEST_DATABASE_ADMIN_URL"]
    assert is_test is True

    with pytest.raises(RuntimeError, match="non-_test"):
        resolve_alembic_database_url(
            target="test",
            env={"TEST_DATABASE_ADMIN_URL": "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_dev"},
        )

    # Session role guard rejects vera_operator, vera_app, test roles on dev, dev admin reach on test, superusers, bypassrls
    with pytest.raises(RuntimeError, match="cannot execute migrations"):
        assert_allowed_migration_session(
            session_user="vera_operator",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=False,
            has_target_set=False,
            has_dev_admin_reach=False,
            current_db="vera_dev",
            require_test_db=False,
        )
    with pytest.raises(RuntimeError, match="cannot execute migrations"):
        assert_allowed_migration_session(
            session_user="vera_test_admin",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=False,
            current_db="vera_dev",
            require_test_db=False,
        )
    with pytest.raises(RuntimeError, match="vera_admin"):
        assert_allowed_migration_session(
            session_user="vera_test_admin",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=True,
            current_db="vera_test",
            require_test_db=True,
        )
    with pytest.raises(RuntimeError, match="cannot execute test migrations"):
        assert_allowed_migration_session(
            session_user="vera_migrator",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=True,
            current_db="vera_test",
            require_test_db=True,
        )
    with pytest.raises(RuntimeError, match="SUPERUSER"):
        assert_allowed_migration_session(
            session_user="postgres",
            rolsuper=True,
            rolbypassrls=True,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=True,
            current_db="vera_dev",
            require_test_db=False,
        )
    assert (
        assert_allowed_migration_session(
            session_user="vera_migrator",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=True,
            current_db="vera_dev",
            require_test_db=False,
        )
        == "vera_admin"
    )
    assert (
        assert_allowed_migration_session(
            session_user="vera_test_admin",
            rolsuper=False,
            rolbypassrls=False,
            has_target_usage=True,
            has_target_set=True,
            has_dev_admin_reach=False,
            current_db="vera_test",
            require_test_db=True,
        )
        == "vera_test_owner"
    )


def test_alembic_0001_offline_sql_generation(capsys):
    from alembic import command
    from alembic.config import Config
    from app.db import TEST_DB_SUFFIX_RE

    for url, require_test_db in (
        ("postgresql+psycopg://vera_migrator:placeholder@localhost:5432/vera_dev", False),
        ("postgresql+psycopg://vera_test_admin:placeholder@localhost:5432/vera_test", True),
    ):
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url)
        cfg.attributes["vera_require_test_db"] = require_test_db
        command.upgrade(cfg, "0001_initial_schema", sql=True)
        sql = capsys.readouterr().out

        # Must never emit broken Python-unescaped ESCAPE '' or backslash LIKE literals
        assert "ESCAPE ''" not in sql
        assert "LIKE" not in sql.split("DO $$")[1].split("$$;")[0]

        preflight_block = sql.split("DO $$")[1].split("$$;")[0]
        suffix_match = re.search(
            r"IF\s+v_db\s*~\s*'([^']+)'\s+THEN\s+v_expected_owner\s*:=\s*'vera_test_owner';\s*ELSE\s+v_expected_owner\s*:=\s*'vera_admin';\s*END\s+IF;",
            preflight_block,
            flags=re.DOTALL,
        )
        assert suffix_match is not None, f"Unexpected preflight owner check SQL:\n{preflight_block}"
        sql_regex = re.compile(suffix_match.group(1))
        assert sql_regex.pattern == TEST_DB_SUFFIX_RE.pattern

        # Verify dev vs test owner detection parity
        for test_db_name in ("vera_test", "ci_run_test", "_test"):
            assert sql_regex.match(test_db_name) is not None
        for non_test_db_name in ("vera_dev", "vera_test_2", "veraxtest", "test_db", "vera_prod"):
            assert sql_regex.match(non_test_db_name) is None

        assert "prevent_job_version_mutation" in sql
        assert "CREATE TABLE vera_security.user_sessions" in sql
        assert "CREATE TABLE public.evaluation_tasks" in sql
        assert "CREATE TABLE public.run_candidate_matches" in sql
        assert "MATCH SIMPLE" in sql
        assert sql.count("CREATE TABLE ") == 16  # 15 tables + alembic_version

    # Reject non-_test URL when offline test mode is requested
    bad_cfg = Config(str(ROOT / "alembic.ini"))
    bad_cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+psycopg://vera_migrator:placeholder@localhost:5432/vera_dev",
    )
    bad_cfg.attributes["vera_require_test_db"] = True
    with pytest.raises(RuntimeError, match="non-_test"):
        command.upgrade(bad_cfg, "0001_initial_schema", sql=True)


def test_alembic_config_handles_percent_encoded_passwords(capsys):
    from alembic import command
    from alembic.config import Config

    encoded_url = "postgresql+psycopg://vera_test_admin:pw%23%2A%40123@localhost:5432/vera_test"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", encoded_url.replace("%", "%%"))
    assert cfg.get_main_option("sqlalchemy.url") == encoded_url
    cfg.attributes["vera_require_test_db"] = True
    command.upgrade(cfg, "0001_initial_schema", sql=True)
    assert "CREATE TABLE public.users" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Live PostgreSQL Integration & Security Tests (@pytest.mark.pg)
# ---------------------------------------------------------------------------


@pytest.mark.pg
def test_pg_alembic_0001_roundtrip_ownership_and_isolation():
    from alembic import command
    from alembic.config import Config
    import sqlalchemy as sa

    test_admin_url = _require_pg_test_admin_url()
    engine = sa.create_engine(test_admin_url)

    with engine.connect() as conn:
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
        assert is_super is False, "Tests must NEVER run as PostgreSQL SUPERUSER"
        assert session_user == "vera_test_admin"

        # Least-privilege role & dev/test admin isolation assertions
        for role_a, role_b in (
            ("vera_operator", "vera_admin"),
            ("vera_app", "vera_admin"),
            ("vera_test_admin", "vera_admin"),
            ("vera_test_noinherit_op", "vera_admin"),
            ("vera_test_owner", "vera_admin"),
            ("vera_migrator", "vera_test_owner"),
            ("vera_test_admin", "vera_rls_reader"),
            ("vera_test_admin", "vera_security_owner"),
        ):
            for opt in ("MEMBER", "USAGE", "SET"):
                has_priv = conn.execute(
                    sa.text("SELECT pg_catalog.pg_has_role(:a, :b, :opt)"),
                    {"a": role_a, "b": role_b, "opt": opt},
                ).scalar_one()
                assert has_priv is False, f"{role_a} must NOT have {opt} on {role_b}"

        assert conn.execute(
            sa.text("SELECT rolinherit FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_noinherit_op'")
        ).scalar_one() is False

        if conn.execute(sa.text("SELECT 1 FROM pg_catalog.pg_database WHERE datname = 'vera_dev'")).scalar():
            for test_role in ("vera_test_admin", "vera_test_noinherit_op", "vera_test_owner"):
                assert conn.execute(
                    sa.text("SELECT pg_catalog.has_database_privilege(:r, 'vera_dev', 'CONNECT')"),
                    {"r": test_role},
                ).scalar_one() is False

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", test_admin_url.replace("%", "%%"))
    cfg.attributes["vera_require_test_db"] = True

    command.upgrade(cfg, "0001_initial_schema")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0001_initial_schema")

    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                """
                SELECT schemaname, tablename, tableowner
                FROM pg_catalog.pg_tables
                WHERE schemaname IN ('public', 'vera_security')
                ORDER BY schemaname, tablename
                """
            )
        ).all()
        owned = {f"{s}.{t}": owner for s, t, owner in rows}
        assert len(owned) >= 16  # 15 domain/security tables + alembic_version
        for tbl, owner in owned.items():
            assert owner == "vera_test_owner", f"Expected {tbl} owned by vera_test_owner in *_test DB, got {owner}"


@pytest.mark.pg
def test_pg_0001_defaults_job_version_lock_and_composite_fks():
    import uuid
    import sqlalchemy as sa
    from sqlalchemy.exc import DBAPIError, IntegrityError

    test_admin_url = _require_pg_test_admin_url()
    engine = sa.create_engine(test_admin_url)

    with engine.connect() as conn:
        trans = conn.begin()
        try:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            ws1 = uuid.uuid4()
            ws2 = uuid.uuid4()
            u1 = uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO public.workspaces (id, slug, name) VALUES (:id1, :s1, 'WS1'), (:id2, :s2, 'WS2')"
                ),
                {"id1": ws1, "s1": f"ws1-{ws1.hex[:8]}", "id2": ws2, "s2": f"ws2-{ws2.hex[:8]}"},
            )
            conn.execute(
                sa.text("INSERT INTO public.users (id, email, password_hash) VALUES (:u, :e, 'hash')"),
                {"u": u1, "e": f"u-{u1.hex[:8]}@example.com"},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO public.workspace_memberships (workspace_id, user_id, role) VALUES (:w, :u, 'owner')"
                ),
                {"w": ws1, "u": u1},
            )
            # MATCH SIMPLE NULL active_workspace_id succeeds; mismatched workspace fails FK
            conn.execute(
                sa.text(
                    "INSERT INTO vera_security.user_sessions (id, user_id, active_workspace_id, session_token_hash, csrf_token) "
                    "VALUES (:id, :u, NULL, :h, 'csrf')"
                ),
                {"id": uuid.uuid4(), "u": u1, "h": "a" * 64},
            )
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "INSERT INTO vera_security.user_sessions (id, user_id, active_workspace_id, session_token_hash, csrf_token) "
                            "VALUES (:id, :u, :w, :h, 'csrf')"
                        ),
                        {"id": uuid.uuid4(), "u": u1, "w": ws2, "h": "b" * 64},
                    )

            # jobs.is_restricted defaults true; job_versions defaults draft and locks once approved
            j1 = uuid.uuid4()
            jv1 = uuid.uuid4()
            conn.execute(
                sa.text("INSERT INTO public.jobs (id, workspace_id, title) VALUES (:j, :w, 'AI Eng')"),
                {"j": j1, "w": ws1},
            )
            assert conn.execute(
                sa.text("SELECT is_restricted FROM public.jobs WHERE id = :j"), {"j": j1}
            ).scalar_one() is True

            conn.execute(
                sa.text(
                    "INSERT INTO public.job_versions (id, workspace_id, job_id, version, role_title, jd_sha256) "
                    "VALUES (:jv, :w, :j, 1, 'AI Eng', :sha)"
                ),
                {"jv": jv1, "w": ws1, "j": j1, "sha": "c" * 64},
            )
            # Approve once succeeds
            conn.execute(
                sa.text(
                    "UPDATE public.job_versions SET status = 'approved', approved_by = :u, approved_at = pg_catalog.now() "
                    "WHERE id = :jv"
                ),
                {"u": u1, "jv": jv1},
            )
            # Mutating or deleting approved version fails trigger
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text("UPDATE public.job_versions SET role_title = 'Tampered' WHERE id = :jv"),
                        {"jv": jv1},
                    )
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(sa.text("DELETE FROM public.job_versions WHERE id = :jv"), {"jv": jv1})

            # Durable candidate + cross-workspace composite FK rejection + needs_attention + evaluation_tasks
            cand1 = uuid.uuid4()
            app1 = uuid.uuid4()
            run1 = uuid.uuid4()
            conn.execute(
                sa.text("INSERT INTO public.candidates (id, workspace_id, synthetic_label) VALUES (:c, :w, 'C-001')"),
                {"c": cand1, "w": ws1},
            )
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "INSERT INTO public.applications (id, workspace_id, job_id, candidate_id, display_label) "
                            "VALUES (:a, :w2, :j, :c, 'APP-001')"
                        ),
                        {"a": uuid.uuid4(), "w2": ws2, "j": j1, "c": cand1},
                    )
            conn.execute(
                sa.text(
                    "INSERT INTO public.applications (id, workspace_id, job_id, candidate_id, display_label) "
                    "VALUES (:a, :w, :j, :c, 'APP-001')"
                ),
                {"a": app1, "w": ws1, "j": j1, "c": cand1},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO public.evaluation_runs (id, workspace_id, job_id, job_version_id, idempotency_key, request_fingerprint, provider, model) "
                    "VALUES (:r, :w, :j, :jv, 'idem-1', :fp, 'mock', 'mock-heuristic')"
                ),
                {"r": run1, "w": ws1, "j": j1, "jv": jv1, "fp": "d" * 64},
            )
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "INSERT INTO public.evaluation_runs (id, workspace_id, job_id, job_version_id, idempotency_key, request_fingerprint, provider, model) "
                            "VALUES (:r, :w, :j, :jv, 'idem-1', :fp, 'mock', 'mock-heuristic')"
                        ),
                        {"r": uuid.uuid4(), "w": ws1, "j": j1, "jv": jv1, "fp": "e" * 64},
                    )
            task1 = uuid.uuid4()
            conn.execute(
                sa.text(
                    "INSERT INTO public.evaluation_tasks (id, workspace_id, run_id, trace_id) "
                    "VALUES (:t, :w, :r, 'tr_001')"
                ),
                {"t": task1, "w": ws1, "r": run1},
            )
            assert conn.execute(
                sa.text("SELECT lease_generation FROM public.evaluation_tasks WHERE id = :t"), {"t": task1}
            ).scalar_one() == 0
            conn.execute(
                sa.text(
                    "INSERT INTO public.run_candidates (id, workspace_id, run_id, application_id, candidate_label, status, rank, error_code) "
                    "VALUES (:rc, :w, :r, :a, 'CAND-001', 'needs_attention', NULL, 'scanned_pdf')"
                ),
                {"rc": uuid.uuid4(), "w": ws1, "r": run1, "a": app1},
            )
        finally:
            trans.rollback()
