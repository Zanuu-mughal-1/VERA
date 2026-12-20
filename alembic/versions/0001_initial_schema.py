"""Initial VERA B02 15-table schema, composite FKs, and immutable job_versions trigger.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def _preflight_bootstrap_prereqs() -> None:
    """Fail closed unless DBA bootstrap (schemas, pgcrypto, dev/test schema owner) ran first."""
    op.execute(
        r"""
        DO $$
        DECLARE
            v_db text := pg_catalog.current_database();
            v_expected_owner text;
            v_ext_schema text;
            v_sec_owner text;
            v_pub_owner text;
        BEGIN
            IF v_db ~ '^.*_test$' THEN
                v_expected_owner := 'vera_test_owner';
            ELSE
                v_expected_owner := 'vera_admin';
            END IF;

            IF current_user IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION '0001_initial_schema on % must execute under SET ROLE % (current_user=%)',
                    v_db, v_expected_owner, current_user;
            END IF;

            SELECT n.nspname
            INTO v_ext_schema
            FROM pg_catalog.pg_extension e
            JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = 'pgcrypto';

            IF v_ext_schema IS DISTINCT FROM 'extensions' THEN
                RAISE EXCEPTION 'Missing prerequisite extension pgcrypto in schema extensions (found: %)', COALESCE(v_ext_schema, 'MISSING');
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_sec_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'vera_security';

            IF v_sec_owner IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION 'Schema vera_security must exist and be owned by % (found: %)', v_expected_owner, COALESCE(v_sec_owner, 'MISSING');
            END IF;

            SELECT pg_catalog.pg_get_userbyid(nspowner)
            INTO v_pub_owner
            FROM pg_catalog.pg_namespace
            WHERE nspname = 'public';

            IF v_pub_owner IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION 'Schema public must be owned by % (found: %)', v_expected_owner, COALESCE(v_pub_owner, 'MISSING');
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _preflight_bootstrap_prereqs()

    # 1. public.users
    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
        schema="public",
    )

    # 2. public.workspaces
    op.create_table(
        "workspaces",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("permission_revision", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint("permission_revision >= 1", name=op.f("ck_workspaces_permission_revision_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("slug", name=op.f("uq_workspaces_slug")),
        schema="public",
    )

    # 3. public.workspace_memberships
    op.create_table(
        "workspace_memberships",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'recruiter', 'hiring_manager', 'interviewer', 'viewer')",
            name=op.f("ck_workspace_memberships_role_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["public.workspaces.id"],
            name=op.f("fk_workspace_memberships_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["public.users.id"],
            name=op.f("fk_workspace_memberships_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_memberships")),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_memberships_ws_user"),
        schema="public",
    )
    op.create_index(
        op.f("ix_workspace_memberships_user_id"),
        "workspace_memberships",
        ["user_id"],
        unique=False,
        schema="public",
    )

    # 4. vera_security.auth_login_attempts
    op.create_table(
        "auth_login_attempts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("bucket_key_hmac", sa.String(length=64), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "first_failed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint("scope IN ('ip', 'account')", name=op.f("ck_auth_login_attempts_scope_valid")),
        sa.CheckConstraint("failed_count >= 0", name=op.f("ck_auth_login_attempts_failed_count_non_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_login_attempts")),
        sa.UniqueConstraint("bucket_key_hmac", "scope", name="uq_auth_login_attempts_bucket_scope"),
        schema="vera_security",
    )
    op.create_index(
        "ix_auth_login_attempts_updated_at",
        "auth_login_attempts",
        ["updated_at"],
        unique=False,
        schema="vera_security",
    )

    # 5. vera_security.user_sessions
    op.create_table(
        "user_sessions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("session_token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now() + interval '8 hours'"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "session_token_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_user_sessions_token_hash_hex64"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["public.users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["active_workspace_id"],
            ["public.workspaces.id"],
            name=op.f("fk_user_sessions_active_workspace_id_workspaces"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["active_workspace_id", "user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_user_sessions_active_membership",
            ondelete="RESTRICT",
            match="SIMPLE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("session_token_hash", name=op.f("uq_user_sessions_session_token_hash")),
        schema="vera_security",
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"], unique=False, schema="vera_security")
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"], unique=False, schema="vera_security")

    # 6. public.jobs
    op.create_table(
        "jobs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), server_default=sa.text("'open'"), nullable=False),
        sa.Column("is_restricted", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("current_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('open', 'paused', 'closed', 'archived')",
            name=op.f("ck_jobs_status_valid"),
        ),
        sa.CheckConstraint("current_version >= 1", name=op.f("ck_jobs_current_version_positive")),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["public.workspaces.id"],
            name=op.f("fk_jobs_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["public.users.id"],
            name=op.f("fk_jobs_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
        sa.UniqueConstraint("workspace_id", "id", name="uq_jobs_ws_id"),
        schema="public",
    )
    op.create_index("ix_jobs_workspace_id", "jobs", ["workspace_id"], unique=False, schema="public")

    # 7. public.job_versions
    op.create_table(
        "job_versions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'draft'"), nullable=False),
        sa.Column("role_title", sa.String(length=255), nullable=False),
        sa.Column("seniority", sa.String(length=100), nullable=True),
        sa.Column("minimum_experience_years", sa.Float(), nullable=True),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column(
            "responsibilities_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "requirements_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("jd_sha256", sa.String(length=64), nullable=False),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_job_versions_version_positive")),
        sa.CheckConstraint("status IN ('draft', 'approved')", name=op.f("ck_job_versions_status_valid")),
        sa.CheckConstraint(
            "(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) "
            "OR (status = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL)",
            name=op.f("ck_job_versions_approval_fields_consistent"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_job_versions_ws_job",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["public.users.id"],
            name=op.f("fk_job_versions_approved_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_versions")),
        sa.UniqueConstraint("workspace_id", "job_id", "version", name="uq_job_versions_ws_job_version"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_job_versions_ws_id"),
        schema="public",
    )

    # Immutability trigger on public.job_versions (draft -> approved allowed once; zero DELETE)
    op.execute(
        """
        CREATE FUNCTION public.prevent_job_version_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'public.job_versions rows cannot be deleted';
            END IF;

            IF OLD.status <> 'draft' THEN
                RAISE EXCEPTION 'Approved public.job_versions row (%) is immutable', OLD.id;
            END IF;

            IF NEW.status <> 'approved' OR NEW.approved_by IS NULL OR NEW.approved_at IS NULL THEN
                RAISE EXCEPTION 'Draft job_version (%) may only transition to approved with approved_by and approved_at', OLD.id;
            END IF;

            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
               OR NEW.job_id IS DISTINCT FROM OLD.job_id
               OR NEW.version IS DISTINCT FROM OLD.version
               OR NEW.role_title IS DISTINCT FROM OLD.role_title
               OR NEW.seniority IS DISTINCT FROM OLD.seniority
               OR NEW.minimum_experience_years IS DISTINCT FROM OLD.minimum_experience_years
               OR NEW.location IS DISTINCT FROM OLD.location
               OR NEW.responsibilities_json IS DISTINCT FROM OLD.responsibilities_json
               OR NEW.requirements_json IS DISTINCT FROM OLD.requirements_json
               OR NEW.jd_sha256 IS DISTINCT FROM OLD.jd_sha256
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Immutable job_version (%) fields cannot be modified during approval', OLD.id;
            END IF;

            RETURN NEW;
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_job_version_mutation
        BEFORE UPDATE OR DELETE ON public.job_versions
        FOR EACH ROW
        EXECUTE FUNCTION public.prevent_job_version_mutation();
        """
    )

    # 8. public.job_grants
    op.create_table(
        "job_grants",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_role", sa.String(length=32), nullable=False),
        sa.Column("can_export", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("granted_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "job_role IN ('job_recruiter', 'hiring_manager', 'interviewer', 'job_viewer')",
            name=op.f("ck_job_grants_job_role_valid"),
        ),
        sa.CheckConstraint(
            "NOT (job_role = 'interviewer' AND can_export = true)",
            name=op.f("ck_job_grants_interviewer_cannot_export"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_job_grants_ws_job",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_job_grants_ws_member",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["public.users.id"],
            name=op.f("fk_job_grants_granted_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_grants")),
        sa.UniqueConstraint("workspace_id", "job_id", "user_id", name="uq_job_grants_ws_job_user"),
        schema="public",
    )

    # 9. public.candidates
    op.create_table(
        "candidates",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("synthetic_label", sa.String(length=64), nullable=False),
        sa.Column("external_ref_hmac", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "external_ref_hmac IS NULL OR external_ref_hmac ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_candidates_external_ref_hmac_hex64"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["public.workspaces.id"],
            name=op.f("fk_candidates_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candidates")),
        sa.UniqueConstraint("workspace_id", "id", name="uq_candidates_ws_id"),
        sa.UniqueConstraint("workspace_id", "synthetic_label", name="uq_candidates_ws_label"),
        schema="public",
    )
    op.create_index(
        "uq_candidates_ws_ext_ref_hmac",
        "candidates",
        ["workspace_id", "external_ref_hmac"],
        unique=True,
        postgresql_where=sa.text("external_ref_hmac IS NOT NULL"),
        schema="public",
    )

    # 10. public.applications
    op.create_table(
        "applications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage", sa.String(length=32), server_default=sa.text("'submitted'"), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("display_label", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "stage IN ('submitted', 'screened', 'shortlisted', 'interviewing', 'offer', 'hired', 'rejected', 'withdrawn')",
            name=op.f("ck_applications_stage_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_applications_ws_job",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "candidate_id"],
            ["public.candidates.workspace_id", "public.candidates.id"],
            name="fk_applications_ws_candidate",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "owner_user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_applications_ws_owner_member",
            ondelete="SET NULL",
            match="SIMPLE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_applications")),
        sa.UniqueConstraint("workspace_id", "job_id", "candidate_id", name="uq_applications_ws_job_cand"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_applications_ws_id"),
        schema="public",
    )

    # 11. public.evaluation_runs
    op.create_table(
        "evaluation_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("triggered_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column(
            "config_snapshot_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("total_submitted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_reviewed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_evaluation_runs_request_fp_hex64"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'partial', 'failed')",
            name=op.f("ck_evaluation_runs_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_evaluation_runs_ws_job",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_version_id"],
            ["public.job_versions.workspace_id", "public.job_versions.id"],
            name="fk_evaluation_runs_ws_job_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["triggered_by"],
            ["public.users.id"],
            name=op.f("fk_evaluation_runs_triggered_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_runs")),
        sa.UniqueConstraint(
            "workspace_id", "job_version_id", "idempotency_key", name="uq_eval_runs_ws_jv_idempotency"
        ),
        sa.UniqueConstraint("workspace_id", "id", name="uq_eval_runs_ws_id"),
        schema="public",
    )

    # 12. public.evaluation_tasks
    op.create_table(
        "evaluation_tasks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("state", sa.String(length=24), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("lease_generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'claimed', 'completed', 'failed')",
            name=op.f("ck_evaluation_tasks_state_valid"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_evaluation_tasks_attempts_non_negative")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_evaluation_tasks_max_attempts_positive")),
        sa.CheckConstraint(
            "lease_generation >= 0", name=op.f("ck_evaluation_tasks_lease_generation_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["public.evaluation_runs.workspace_id", "public.evaluation_runs.id"],
            name="fk_evaluation_tasks_ws_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_tasks")),
        schema="public",
    )
    op.create_index(
        "ix_evaluation_tasks_claim_scan",
        "evaluation_tasks",
        ["state", "lease_expires_at"],
        unique=False,
        schema="public",
    )

    # 13. public.run_candidates
    op.create_table(
        "run_candidates",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_label", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'ranked'"), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("verdict", sa.String(length=32), nullable=True),
        sa.Column(
            "breakdown_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "flag_kinds_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "candidate_label ~ '^CAND-[0-9]{3,}$'",
            name=op.f("ck_run_candidates_candidate_label_format"),
        ),
        sa.CheckConstraint(
            "status IN ('ranked', 'needs_attention', 'failed')",
            name=op.f("ck_run_candidates_status_valid"),
        ),
        sa.CheckConstraint("rank IS NULL OR rank >= 1", name=op.f("ck_run_candidates_rank_positive")),
        sa.CheckConstraint(
            "verdict IS NULL OR verdict IN ('Strong Match', 'Moderate Match', 'Weak Match', 'Disqualified')",
            name=op.f("ck_run_candidates_verdict_valid"),
        ),
        sa.CheckConstraint(
            "(status = 'ranked' AND rank IS NOT NULL AND score IS NOT NULL) "
            "OR (status IN ('needs_attention', 'failed') AND rank IS NULL)",
            name=op.f("ck_run_candidates_rank_matches_status"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["public.evaluation_runs.workspace_id", "public.evaluation_runs.id"],
            name="fk_run_candidates_ws_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "application_id"],
            ["public.applications.workspace_id", "public.applications.id"],
            name="fk_run_candidates_ws_app",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_run_candidates")),
        sa.UniqueConstraint("workspace_id", "run_id", "application_id", name="uq_run_candidates_ws_run_app"),
        sa.UniqueConstraint("workspace_id", "run_id", "candidate_label", name="uq_run_candidates_ws_run_lbl"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_run_candidates_ws_id"),
        schema="public",
    )

    # 14. public.run_candidate_matches
    op.create_table(
        "run_candidate_matches",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requirement_id", sa.String(length=128), nullable=False),
        sa.Column("skill", sa.String(length=200), nullable=False),
        sa.Column("strength", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=True),
        sa.Column("verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("years_claimed", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "strength IN ('NOT_FOUND', 'MENTIONED', 'PROJECT_EVIDENCE', 'PROFESSIONAL_EVIDENCE', 'STRONG_PRODUCTION_EVIDENCE')",
            name=op.f("ck_run_candidate_matches_strength_valid"),
        ),
        sa.CheckConstraint(
            "source IS NULL OR source IN ('resume', 'github', 'portfolio', 'linkedin')",
            name=op.f("ck_run_candidate_matches_source_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "run_candidate_id"],
            ["public.run_candidates.workspace_id", "public.run_candidates.id"],
            name="fk_run_candidate_matches_ws_rc",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_run_candidate_matches")),
        sa.UniqueConstraint(
            "workspace_id",
            "run_candidate_id",
            "requirement_id",
            name="uq_run_candidate_matches_ws_rc_req",
        ),
        schema="public",
    )

    # 15. public.audit_logs
    op.create_table(
        "audit_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("pg_catalog.now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["public.workspaces.id"],
            name=op.f("fk_audit_logs_workspace_id_workspaces"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["public.users.id"],
            name=op.f("fk_audit_logs_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
        schema="public",
    )
    op.create_index(
        "ix_audit_logs_workspace_created",
        "audit_logs",
        ["workspace_id", "created_at"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_index("ix_audit_logs_workspace_created", table_name="audit_logs", schema="public")
    op.drop_table("audit_logs", schema="public")

    op.drop_table("run_candidate_matches", schema="public")
    op.drop_table("run_candidates", schema="public")

    op.drop_index("ix_evaluation_tasks_claim_scan", table_name="evaluation_tasks", schema="public")
    op.drop_table("evaluation_tasks", schema="public")
    op.drop_table("evaluation_runs", schema="public")
    op.drop_table("applications", schema="public")

    op.drop_index("uq_candidates_ws_ext_ref_hmac", table_name="candidates", schema="public")
    op.drop_table("candidates", schema="public")
    op.drop_table("job_grants", schema="public")

    op.execute("DROP TRIGGER IF EXISTS trg_prevent_job_version_mutation ON public.job_versions;")
    op.execute("DROP FUNCTION IF EXISTS public.prevent_job_version_mutation();")
    op.drop_table("job_versions", schema="public")

    op.drop_index("ix_jobs_workspace_id", table_name="jobs", schema="public")
    op.drop_table("jobs", schema="public")

    op.drop_index("ix_user_sessions_expires_at", table_name="user_sessions", schema="vera_security")
    op.drop_index("ix_user_sessions_user_id", table_name="user_sessions", schema="vera_security")
    op.drop_table("user_sessions", schema="vera_security")

    op.drop_index("ix_auth_login_attempts_updated_at", table_name="auth_login_attempts", schema="vera_security")
    op.drop_table("auth_login_attempts", schema="vera_security")

    op.drop_index(op.f("ix_workspace_memberships_user_id"), table_name="workspace_memberships", schema="public")
    op.drop_table("workspace_memberships", schema="public")
    op.drop_table("workspaces", schema="public")
    op.drop_table("users", schema="public")
