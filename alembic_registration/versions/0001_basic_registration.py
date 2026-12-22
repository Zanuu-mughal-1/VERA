"""Registration-only private rate buckets and security-owner write grants."""

from __future__ import annotations

from alembic import op

revision = "reg_0001_basic_registration"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF pg_catalog.current_database() <> 'vera_signup_test'
               AND pg_catalog.current_setting('vera.registration_allow_db', true) IS DISTINCT FROM pg_catalog.current_database() THEN
                RAISE EXCEPTION 'Basic registration migration is restricted to vera_signup_test unless explicitly authorized for current_database()';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM public.alembic_version
                           WHERE version_num IN (
                               '0002a_rls_reader_users_columns',
                               '0003_b03_data_foundation',
                               '0004_b04_retrieval',
                               '0005_b04_relationship_integrity'
                           )) THEN
                RAISE EXCEPTION 'Basic registration stream requires a supported core Alembic revision (0002a_rls_reader_users_columns through 0005_b04_relationship_integrity)';
            END IF;
            IF pg_catalog.to_regclass('public.users') IS NULL
               OR pg_catalog.to_regclass('vera_security.user_sessions') IS NULL
               OR pg_catalog.to_regclass('public.audit_logs') IS NULL
               OR NOT EXISTS (
                   SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'users' AND column_name IN ('id', 'email', 'password_hash')
                   HAVING pg_catalog.count(*) = 3
               )
               OR NOT EXISTS (
                   SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'vera_security' AND table_name = 'user_sessions'
                     AND column_name IN ('user_id', 'session_token_hash', 'csrf_token')
                   HAVING pg_catalog.count(*) = 3
               )
               OR NOT EXISTS (
                   SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'audit_logs'
                     AND column_name IN ('workspace_id', 'actor_user_id', 'action', 'resource_type', 'resource_id', 'trace_id', 'metadata_json')
                   HAVING pg_catalog.count(*) = 7
               )
               OR pg_catalog.to_regprocedure('vera_security.is_active_workspace_member(uuid)') IS NULL THEN
                RAISE EXCEPTION 'Required core tables, columns, or helper functions for basic registration are missing';
            END IF;
            IF pg_catalog.to_regclass('vera_security.basic_registration_rate_buckets') IS NOT NULL THEN
                RAISE EXCEPTION 'Basic registration rate table already exists; refusing to adopt or overwrite it';
            END IF;
        END $$
    """)
    op.execute("""
        CREATE TABLE vera_security.basic_registration_rate_buckets (
            id uuid NOT NULL DEFAULT extensions.gen_random_uuid(),
            scope text NOT NULL CHECK (scope IN ('ip', 'email')),
            bucket_hmac text NOT NULL CHECK (bucket_hmac ~ '^[0-9a-f]{64}$'),
            attempt_count bigint NOT NULL DEFAULT 1 CHECK (attempt_count >= 1),
            window_started_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
            updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
            CONSTRAINT pk_basic_registration_rate_buckets PRIMARY KEY (id),
            CONSTRAINT uq_basic_registration_rate_bucket UNIQUE (scope, bucket_hmac)
        )
    """)
    op.execute("CREATE INDEX ix_basic_registration_rate_window ON vera_security.basic_registration_rate_buckets (window_started_at)")
    op.execute("REVOKE ALL ON vera_security.basic_registration_rate_buckets FROM PUBLIC, vera_app")
    op.execute("""
        GRANT SELECT (id, scope, bucket_hmac, attempt_count, window_started_at),
              INSERT (scope, bucket_hmac, attempt_count, window_started_at, updated_at),
              UPDATE (attempt_count, window_started_at, updated_at), DELETE
        ON vera_security.basic_registration_rate_buckets TO vera_security_owner
    """)
    op.execute("GRANT INSERT (email, password_hash) ON public.users TO vera_security_owner")
    op.execute("GRANT INSERT (workspace_id, actor_user_id, action, resource_type, resource_id, trace_id, metadata_json) ON public.audit_logs TO vera_security_owner")
    op.execute("CREATE POLICY audit_basic_registration_owner_insert ON public.audit_logs FOR INSERT TO vera_security_owner WITH CHECK (workspace_id IS NULL OR vera_security.is_active_workspace_member(workspace_id))")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF pg_catalog.to_regprocedure('vera_security.basic_registration_consume_rate_limit(text,text)') IS NOT NULL
               OR pg_catalog.to_regprocedure('vera_security.register_user(text,text,text,text)') IS NOT NULL
               OR pg_catalog.to_regprocedure('vera_security.record_audit_event(uuid,uuid,text,text,text,text,jsonb)') IS NOT NULL THEN
                RAISE EXCEPTION 'Remove basic registration routines with the DBA procedure before downgrade';
            END IF;
            IF EXISTS (SELECT 1 FROM vera_security.basic_registration_rate_buckets) THEN
                RAISE EXCEPTION 'Refusing downgrade while registration rate-limit history remains';
            END IF;
        END $$
    """)
    op.execute("DROP POLICY IF EXISTS audit_basic_registration_owner_insert ON public.audit_logs")
    op.execute("REVOKE INSERT (email, password_hash) ON public.users FROM vera_security_owner")
    op.execute("REVOKE INSERT (workspace_id, actor_user_id, action, resource_type, resource_id, trace_id, metadata_json) ON public.audit_logs FROM vera_security_owner")
    op.execute("REVOKE SELECT (id, scope, bucket_hmac, attempt_count, window_started_at), INSERT (scope, bucket_hmac, attempt_count, window_started_at, updated_at), UPDATE (attempt_count, window_started_at, updated_at), DELETE ON vera_security.basic_registration_rate_buckets FROM vera_security_owner")
    op.execute("DROP TABLE vera_security.basic_registration_rate_buckets")
