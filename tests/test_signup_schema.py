"""Offline contracts for basic registration schema and DBA setup."""

from pathlib import Path


def test_registration_migration_is_independent_and_has_narrow_owner_privileges():
    root = Path(__file__).resolve().parents[1]
    source = (root / "alembic_registration" / "versions" / "0001_basic_registration.py").read_text(encoding="utf-8")
    config = (root / "alembic-registration.ini").read_text(encoding="utf-8")
    env = (root / "alembic_registration" / "env.py").read_text(encoding="utf-8")
    assert 'revision = "reg_0001_basic_registration"' in source
    assert 'down_revision = None' in source
    assert "0002a_rls_reader_users_columns" in source
    assert "0003_b03_data_foundation" in source
    assert "0004_b04_retrieval" in source
    assert "0005_b04_relationship_integrity" in source
    assert "pg_catalog.current_database() <> 'vera_signup_test'" in source
    assert "vera.registration_allow_db" in source
    assert "GRANT EXECUTE ON FUNCTION vera_security.is_active_workspace_member(uuid) TO vera_security_owner" not in source
    assert "REVOKE EXECUTE ON FUNCTION vera_security.is_active_workspace_member(uuid) FROM vera_security_owner" not in source
    assert "vera_registration_alembic_version" in env
    assert 'TARGET_DATABASE = "vera_signup_test"' in env
    assert 'parsed.drivername != "postgresql+psycopg"' in env
    assert 'parsed.host != "127.0.0.1"' in env
    assert 'parsed.port != 5432' in env
    assert 'parsed.database != TARGET_DATABASE' in env
    assert 'parsed.username != "vera_test_admin"' in env
    assert "if db != TARGET_DATABASE:" in env
    assert "confirm_db" in env
    assert "Test credentials or *_test databases are prohibited for dev/prod" in env
    assert "workspace_invitations" not in source and "membership_write_capabilities" not in source
    assert "basic_registration_rate_buckets" in source
    assert "INSERT (scope, bucket_hmac, attempt_count, window_started_at, updated_at)" in source
    assert "script_location = alembic_registration" in config


def test_basic_registration_dba_script_has_only_required_routines_and_permissions():
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts" / "dba_basic_registration_security.sql").read_text(encoding="utf-8")
    assert "CREATE OR REPLACE FUNCTION vera_security.register_user(" in source
    assert "CREATE OR REPLACE FUNCTION vera_security.basic_registration_consume_rate_limit(" in source
    assert "CREATE OR REPLACE FUNCTION vera_security.record_audit_event(" not in source
    assert "SET search_path = pg_catalog, vera_security, extensions" in source
    assert "GRANT EXECUTE ON FUNCTION vera_security.record_audit_event(" not in source
    assert "GRANT CREATE ON SCHEMA vera_security" not in source
    assert "must run as a PostgreSQL superuser" in source
    assert "INSERT INTO public.workspaces" not in source
    assert "INSERT INTO public.workspace_memberships" not in source
    assert "workspace_invitations" not in source
    assert "vera_security.is_active_workspace_member" not in source
    assert "pg_catalog.current_database() <> 'vera_signup_test'" in source
    assert "vera.registration_allow_db" in source
    assert "0002a_rls_reader_users_columns" in source
    assert "0005_b04_relationship_integrity" in source


def test_basic_registration_sql_checks_every_explicit_rate_limit_insert_column():
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts" / "dba_basic_registration_security.sql").read_text(encoding="utf-8")
    for column in ("scope", "bucket_hmac", "attempt_count", "window_started_at", "updated_at"):
        assert f"'vera_security.basic_registration_rate_buckets', '{column}', 'INSERT'" in source


def test_database_registration_email_validation_rejects_malformed_local_and_domain_forms():
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts" / "dba_basic_registration_security.sql").read_text(encoding="utf-8")
    assert "p_email !~ '^[^[:space:]@.][^[:space:]@]*@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.)+" in source
    assert "pg_catalog.split_part(p_email, '@', 1) ~ '\\.\\.'" in source
    assert "pg_catalog.split_part(p_email, '@', 1) ~ '\\.$'" in source
