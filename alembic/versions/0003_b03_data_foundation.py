"""Create B03 data foundation tables, immutability triggers, FORCE RLS, and purge tasks.

Revision ID: 0003_b03_data_foundation

Revises: 0002a_rls_reader_users_columns
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_b03_data_foundation"
down_revision = "0002a_rls_reader_users_columns"

branch_labels = None
depends_on = None


def _preflight_b02_security() -> None:
    op.execute(
        r"""
        DO $$
        DECLARE
            v_db text := pg_catalog.current_database();
            v_expected_owner text := CASE WHEN v_db ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
        BEGIN
            IF current_user IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION '0003 must execute under SET ROLE % on % (current_user=%)',
                    v_expected_owner, v_db, current_user;
            END IF;

            IF NOT pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE') THEN
                RAISE EXCEPTION 'session_user % lacks USAGE on %', session_user, v_expected_owner;
            END IF;

            IF pg_catalog.to_regprocedure('vera_security.is_job_accessible(uuid, uuid)') IS NULL
               OR pg_catalog.to_regprocedure('vera_security.trg_bump_permission_revision()') IS NULL THEN
                RAISE EXCEPTION 'Missing prerequisite 0002 security functions';
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _preflight_b02_security()

    # Composite unique target on public.applications so sources bind strictly to (workspace_id, job_id, application_id)
    op.create_unique_constraint(
        "uq_applications_ws_job_id",
        "applications",
        ["workspace_id", "job_id", "id"],
        schema="public",
    )

    # 1. public.sources
    op.create_table(
        "sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("source_key", sa.String(length=128), nullable=False),
        sa.Column("current_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'active'"), nullable=False),
        sa.Column("is_withdrawn", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('resume', 'github', 'portfolio', 'linkedin', 'other_external')",
            name=op.f("ck_sources_kind_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'withdrawn', 'revoked', 'purged')",
            name=op.f("ck_sources_status_valid"),
        ),
        sa.CheckConstraint("current_version >= 0", name=op.f("ck_sources_current_version_non_negative")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id", "application_id"],
            ["public.applications.workspace_id", "public.applications.job_id", "public.applications.id"],
            name="fk_sources_ws_job_app",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["public.users.id"],
            name=op.f("fk_sources_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        sa.UniqueConstraint(
            "workspace_id", "application_id", "kind", "source_key", name="uq_sources_ws_app_kind_key"
        ),
        sa.UniqueConstraint("workspace_id", "job_id", "id", name="uq_sources_ws_job_id"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_sources_ws_id"),
        schema="public",
    )
    op.create_index(
        "ix_sources_ws_app_status",
        "sources",
        ["workspace_id", "application_id", "status"],
        unique=False,
        schema="public",
    )

    # 2. public.source_versions
    op.create_table(
        "source_versions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("origin_ref_hmac", sa.String(length=64), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extraction_version", sa.String(length=64), nullable=False),
        sa.Column("redaction_version", sa.String(length=64), nullable=False),
        sa.Column("chunking_version", sa.String(length=64), nullable=False),
        sa.Column(
            "processing_state", sa.String(length=24), server_default=sa.text("'registered'"), nullable=False
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("redacted_text", sa.Text(), nullable=True),
        sa.Column("redacted_text_sha256", sa.String(length=64), nullable=True),
        sa.Column(
            "location_map_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "source_metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('resume', 'github', 'portfolio', 'linkedin', 'other_external')",
            name=op.f("ck_source_versions_kind_valid"),
        ),
        sa.CheckConstraint(
            "processing_state IN ('registered', 'prepared', 'chunked', 'needs_attention', 'failed', 'purged')",
            name=op.f("ck_source_versions_processing_state_valid"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_source_versions_version_positive")),
        sa.CheckConstraint("byte_size >= 0", name=op.f("ck_source_versions_byte_size_non_negative")),
        sa.CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_versions_content_sha256_hex64")),
        sa.CheckConstraint(
            "redacted_text_sha256 IS NULL OR redacted_text_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_source_versions_redacted_sha256_hex64"),
        ),
        sa.CheckConstraint(
            "origin_ref_hmac IS NULL OR origin_ref_hmac ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_source_versions_origin_ref_hmac_hex64"),
        ),
        sa.CheckConstraint("page_count IS NULL OR page_count >= 1", name=op.f("ck_source_versions_page_count_positive")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id"],
            ["public.sources.workspace_id", "public.sources.job_id", "public.sources.id"],
            name="fk_source_versions_ws_job_src",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_versions")),
        sa.UniqueConstraint("workspace_id", "source_id", "version", name="uq_source_versions_ws_src_ver"),
        sa.UniqueConstraint("workspace_id", "source_id", "content_sha256", name="uq_source_versions_ws_src_sha"),
        sa.UniqueConstraint("workspace_id", "job_id", "id", name="uq_source_versions_ws_job_id"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_source_versions_ws_id"),
        schema="public",
    )

    # 3. public.source_passages
    op.create_table(
        "source_passages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("redaction_version", sa.String(length=64), nullable=False),
        sa.Column("chunking_version", sa.String(length=64), nullable=False),
        sa.Column("passage_index", sa.Integer(), nullable=False),
        sa.Column("section_kind", sa.String(length=64), nullable=False),
        sa.Column("section_title", sa.String(length=255), nullable=True),
        sa.Column("redacted_text", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.String(length=64), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("paragraph_start", sa.Integer(), nullable=True),
        sa.Column("paragraph_end", sa.Integer(), nullable=True),
        sa.Column("heading_path", sa.String(length=512), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column(
            "locator_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.CheckConstraint("passage_index >= 0", name=op.f("ck_source_passages_passage_index_non_negative")),
        sa.CheckConstraint("char_start >= 0", name=op.f("ck_source_passages_char_start_non_negative")),
        sa.CheckConstraint("char_end > char_start", name=op.f("ck_source_passages_char_range_non_empty")),
        sa.CheckConstraint("token_count >= 1", name=op.f("ck_source_passages_token_count_positive")),
        sa.CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_passages_text_sha256_hex64")),
        sa.CheckConstraint(
            "page_number IS NULL OR page_number >= 1", name=op.f("ck_source_passages_page_number_positive")
        ),
        sa.CheckConstraint("page_start IS NULL OR page_start >= 1", name=op.f("ck_source_passages_page_start_positive")),
        sa.CheckConstraint(
            "page_end IS NULL OR (page_start IS NOT NULL AND page_end >= page_start)",
            name=op.f("ck_source_passages_page_range_valid"),
        ),
        sa.CheckConstraint(
            "paragraph_start IS NULL OR paragraph_start >= 0",
            name=op.f("ck_source_passages_paragraph_start_non_negative"),
        ),
        sa.CheckConstraint(
            "paragraph_end IS NULL OR (paragraph_start IS NOT NULL AND paragraph_end >= paragraph_start)",
            name=op.f("ck_source_passages_paragraph_range_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_version_id"],
            [
                "public.source_versions.workspace_id",
                "public.source_versions.job_id",
                "public.source_versions.id",
            ],
            name="fk_source_passages_ws_job_sv",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_passages")),
        sa.UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "chunking_version",
            "passage_index",
            name="uq_source_passages_ws_sv_chunk_idx",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "chunking_version",
            "char_start",
            "char_end",
            name="uq_source_passages_ws_sv_chunk_span",
        ),
        schema="public",
    )
    op.create_index(
        "ix_source_passages_ws_app",
        "source_passages",
        ["workspace_id", "application_id"],
        unique=False,
        schema="public",
    )

    # 4. public.source_purge_tasks
    op.create_table(
        "source_purge_tasks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("extensions.gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.String(length=128), server_default=sa.text("'source_deleted'"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=24), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("lease_generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_objects_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("purged_passages_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("purged_versions_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("pg_catalog.now()"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'claimed', 'completed', 'failed')",
            name=op.f("ck_source_purge_tasks_state_valid"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_source_purge_tasks_attempts_non_negative")),
        sa.CheckConstraint("max_attempts >= 1", name=op.f("ck_source_purge_tasks_max_attempts_positive")),
        sa.CheckConstraint("lease_generation >= 0", name=op.f("ck_source_purge_tasks_lease_generation_non_negative")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id"],
            ["public.sources.workspace_id", "public.sources.job_id", "public.sources.id"],
            name="fk_source_purge_tasks_ws_job_src",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["public.users.id"],
            name=op.f("fk_source_purge_tasks_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_purge_tasks")),
        sa.UniqueConstraint(
            "workspace_id", "source_id", "idempotency_key", name="uq_source_purge_tasks_ws_src_idem"
        ),
        schema="public",
    )
    op.create_index(
        "ix_source_purge_tasks_claim_scan",
        "source_purge_tasks",
        ["state", "lease_expires_at"],
        unique=False,
        schema="public",
    )

    # 5. Immutability & delete-protection triggers (non-PII audit/tombstone safety)
    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION public.prevent_source_delete()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF pg_catalog.current_database() ~ '^.*_test$'
               AND current_user = 'vera_test_owner' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'Direct DELETE on public.% is prohibited; use revocation and purge tasks', TG_TABLE_NAME
                USING ERRCODE = 'check_violation';
        END
        $$;

        CREATE TRIGGER trg_prevent_sources_delete
            BEFORE DELETE ON public.sources
            FOR EACH ROW EXECUTE FUNCTION public.prevent_source_delete();

        CREATE OR REPLACE FUNCTION public.prevent_source_version_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF pg_catalog.current_database() ~ '^.*_test$'
                   AND current_user = 'vera_test_owner' THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'public.source_versions rows cannot be deleted directly'
                    USING ERRCODE = 'check_violation';
            END IF;

            IF OLD.processing_state = 'purged' THEN
                RAISE EXCEPTION 'Purged public.source_versions row (%) is permanently sealed', OLD.id
                    USING ERRCODE = 'check_violation';
            END IF;

            -- Transition to purged is allowed to scrub derived content while preserving non-PII identity/audit columns
            IF NEW.processing_state = 'purged' THEN
                IF NEW.id IS DISTINCT FROM OLD.id
                   OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
                   OR NEW.job_id IS DISTINCT FROM OLD.job_id
                   OR NEW.source_id IS DISTINCT FROM OLD.source_id
                   OR NEW.application_id IS DISTINCT FROM OLD.application_id
                   OR NEW.version IS DISTINCT FROM OLD.version
                   OR NEW.kind IS DISTINCT FROM OLD.kind
                   OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
                   OR NEW.byte_size IS DISTINCT FROM OLD.byte_size
                   OR NEW.mime_type IS DISTINCT FROM OLD.mime_type
                   OR NEW.captured_at IS DISTINCT FROM OLD.captured_at
                   OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                    RAISE EXCEPTION 'Immutable identity fields cannot change during source_version purge (%)' , OLD.id
                        USING ERRCODE = 'check_violation';
                END IF;
                IF NEW.redacted_text IS NOT NULL
                   OR NEW.redacted_text_sha256 IS NOT NULL
                   OR NEW.object_key IS NOT NULL
                   OR NEW.purged_at IS NULL
                   OR NEW.location_map_json IS DISTINCT FROM '{}'::jsonb
                   OR NEW.source_metadata_json IS DISTINCT FROM '{}'::jsonb THEN
                    RAISE EXCEPTION 'Purge transition on source_version (%) must scrub text, object_key, and metadata', OLD.id
                        USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END IF;

            -- Once prepared or chunked, all content, locators, and hashes are immutable
            IF OLD.processing_state IN ('prepared', 'chunked') THEN
                IF NEW.id IS DISTINCT FROM OLD.id
                   OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
                   OR NEW.job_id IS DISTINCT FROM OLD.job_id
                   OR NEW.source_id IS DISTINCT FROM OLD.source_id
                   OR NEW.application_id IS DISTINCT FROM OLD.application_id
                   OR NEW.version IS DISTINCT FROM OLD.version
                   OR NEW.kind IS DISTINCT FROM OLD.kind
                   OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
                   OR NEW.object_key IS DISTINCT FROM OLD.object_key
                   OR NEW.byte_size IS DISTINCT FROM OLD.byte_size
                   OR NEW.mime_type IS DISTINCT FROM OLD.mime_type
                   OR NEW.origin_ref_hmac IS DISTINCT FROM OLD.origin_ref_hmac
                   OR NEW.captured_at IS DISTINCT FROM OLD.captured_at
                   OR NEW.extraction_version IS DISTINCT FROM OLD.extraction_version
                   OR NEW.redaction_version IS DISTINCT FROM OLD.redaction_version
                   OR NEW.page_count IS DISTINCT FROM OLD.page_count
                   OR NEW.redacted_text IS DISTINCT FROM OLD.redacted_text
                   OR NEW.redacted_text_sha256 IS DISTINCT FROM OLD.redacted_text_sha256
                   OR NEW.location_map_json IS DISTINCT FROM OLD.location_map_json
                   OR NEW.source_metadata_json IS DISTINCT FROM OLD.source_metadata_json
                   OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                    RAISE EXCEPTION 'Immutable public.source_versions row (%) cannot modify prepared content or identity', OLD.id
                        USING ERRCODE = 'check_violation';
                END IF;
                IF OLD.processing_state = 'chunked' AND NEW.processing_state IS DISTINCT FROM 'chunked' THEN
                    RAISE EXCEPTION 'Chunked public.source_versions row (%) cannot revert processing_state', OLD.id
                        USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END IF;

            -- Initial registration -> prepared / chunked / needs_attention / failed preserves identity columns
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
               OR NEW.job_id IS DISTINCT FROM OLD.job_id
               OR NEW.source_id IS DISTINCT FROM OLD.source_id
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.version IS DISTINCT FROM OLD.version
               OR NEW.kind IS DISTINCT FROM OLD.kind
               OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Immutable public.source_versions identity fields cannot change (%)', OLD.id
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $$;

        CREATE TRIGGER trg_prevent_source_version_mutation
            BEFORE UPDATE OR DELETE ON public.source_versions
            FOR EACH ROW EXECUTE FUNCTION public.prevent_source_version_mutation();

        CREATE TRIGGER trg_03_bump_perm_rev_sources
            AFTER UPDATE OF status, is_withdrawn ON public.sources
            FOR EACH ROW
            WHEN (OLD.status IS DISTINCT FROM NEW.status OR OLD.is_withdrawn IS DISTINCT FROM NEW.is_withdrawn)
            EXECUTE FUNCTION vera_security.trg_bump_permission_revision();

        CREATE OR REPLACE FUNCTION public.purge_revoked_source_passages(
            p_workspace_id uuid,
            p_source_id uuid
        )
        RETURNS integer
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            v_uid uuid;
            v_ctx_ws uuid;
            v_deleted integer := 0;
        BEGIN
            IF p_workspace_id IS NULL OR p_source_id IS NULL THEN
                RETURN 0;
            END IF;

            BEGIN
                v_uid := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
                v_ctx_ws := NULLIF(pg_catalog.current_setting('app.current_workspace_id', true), '')::uuid;
            EXCEPTION WHEN invalid_text_representation THEN
                RAISE EXCEPTION 'Invalid RLS context for source passage purge'
                    USING ERRCODE = 'insufficient_privilege';
            END;

            IF v_uid IS NULL OR v_ctx_ws IS NULL OR v_ctx_ws IS DISTINCT FROM p_workspace_id THEN
                RAISE EXCEPTION 'Cross-workspace or unbound passage purge denied'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;

            IF NOT EXISTS (
                SELECT 1
                FROM public.workspace_memberships wm
                JOIN public.users u ON u.id = wm.user_id
                WHERE wm.workspace_id = p_workspace_id
                  AND wm.user_id = v_uid
                  AND wm.is_active IS TRUE
                  AND u.is_active IS TRUE
            ) THEN
                RAISE EXCEPTION 'Active workspace membership required for passage purge'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;

            IF NOT EXISTS (
                SELECT 1
                FROM public.sources s
                JOIN public.jobs j ON j.workspace_id = s.workspace_id AND j.id = s.job_id
                WHERE s.workspace_id = p_workspace_id
                  AND s.id = p_source_id
                  AND s.status IN ('revoked', 'purged')
                  AND (
                      j.is_restricted IS FALSE
                      OR EXISTS (
                          SELECT 1
                          FROM public.job_grants g
                          WHERE g.workspace_id = p_workspace_id
                            AND g.job_id = s.job_id
                            AND g.user_id = v_uid
                      )
                  )
            ) THEN
                RAISE EXCEPTION 'Source % is not revoked/purged or not accessible for passage purge', p_source_id
                    USING ERRCODE = 'insufficient_privilege';
            END IF;

            DELETE FROM public.source_passages sp
            WHERE sp.workspace_id = p_workspace_id
              AND sp.source_id = p_source_id;
            GET DIAGNOSTICS v_deleted = ROW_COUNT;
            RETURN v_deleted;
        END
        $$;

        REVOKE ALL ON FUNCTION public.purge_revoked_source_passages(uuid, uuid) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.purge_revoked_source_passages(uuid, uuid) TO vera_app;
        """
    )

    # 6. Privileges, ENABLE + FORCE ROW LEVEL SECURITY, and RLS policies
    op.execute(
        r"""
        REVOKE ALL ON public.sources, public.source_versions, public.source_passages, public.source_purge_tasks
            FROM PUBLIC, vera_operator, vera_security_owner, vera_rls_reader;

        GRANT SELECT, INSERT, UPDATE ON public.sources, public.source_versions, public.source_purge_tasks TO vera_app;
        GRANT SELECT, INSERT, DELETE ON public.source_passages TO vera_app;

        ALTER TABLE public.sources ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.sources FORCE ROW LEVEL SECURITY;

        ALTER TABLE public.source_versions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.source_versions FORCE ROW LEVEL SECURITY;

        ALTER TABLE public.source_passages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.source_passages FORCE ROW LEVEL SECURITY;

        ALTER TABLE public.source_purge_tasks ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.source_purge_tasks FORCE ROW LEVEL SECURITY;

        -- public.sources
        CREATE POLICY src_app_select ON public.sources
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY src_app_insert ON public.sources
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY src_app_update ON public.sources
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- public.source_versions
        CREATE POLICY sv_app_select ON public.source_versions
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY sv_app_insert ON public.source_versions
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY sv_app_update ON public.source_versions
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- public.source_passages: SELECT immediately blocks revoked/withdrawn/purged sources; DELETE allows worker purge
        CREATE POLICY sp_app_select ON public.source_passages
            FOR SELECT TO vera_app
            USING (
                vera_security.is_job_accessible(workspace_id, job_id)
                AND EXISTS (
                    SELECT 1
                    FROM public.sources s
                    WHERE s.workspace_id = source_passages.workspace_id
                      AND s.job_id = source_passages.job_id
                      AND s.id = source_passages.source_id
                      AND s.status = 'active'
                      AND s.is_withdrawn IS FALSE
                )
            );
        CREATE POLICY sp_app_insert ON public.source_passages
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY sp_app_delete ON public.source_passages
            FOR DELETE TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));

        -- public.source_purge_tasks
        CREATE POLICY spt_app_select ON public.source_purge_tasks
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY spt_app_insert ON public.source_purge_tasks
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY spt_app_update ON public.source_purge_tasks
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- Schema-owner policies (vera_admin on dev/prod; vera_test_owner on *_test)
        DO $$
        DECLARE
            v_owner_role text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
            v_tbl text;
        BEGIN
            FOREACH v_tbl IN ARRAY ARRAY['sources', 'source_versions', 'source_passages', 'source_purge_tasks']
            LOOP
                EXECUTE pg_catalog.format('GRANT ALL ON public.%I TO %I', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_select ON public.%I FOR SELECT TO %I USING (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_insert ON public.%I FOR INSERT TO %I WITH CHECK (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_update ON public.%I FOR UPDATE TO %I USING (true) WITH CHECK (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_delete ON public.%I FOR DELETE TO %I USING (true)', v_tbl, v_owner_role);
            END LOOP;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        r"""
        DROP FUNCTION IF EXISTS public.purge_revoked_source_passages(uuid, uuid);
        DROP TRIGGER IF EXISTS trg_03_bump_perm_rev_sources ON public.sources;
        DROP TRIGGER IF EXISTS trg_prevent_source_version_mutation ON public.source_versions;
        DROP FUNCTION IF EXISTS public.prevent_source_version_mutation();
        DROP TRIGGER IF EXISTS trg_prevent_sources_delete ON public.sources;
        DROP FUNCTION IF EXISTS public.prevent_source_delete();

        DO $$
        DECLARE
            v_pol record;
        BEGIN
            FOR v_pol IN
                SELECT schemaname, tablename, policyname
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND tablename IN ('sources', 'source_versions', 'source_passages', 'source_purge_tasks')
            LOOP
                EXECUTE pg_catalog.format(
                    'DROP POLICY IF EXISTS %I ON %I.%I',
                    v_pol.policyname, v_pol.schemaname, v_pol.tablename
                );
            END LOOP;
        END
        $$;
        """
    )

    for tbl in ("source_purge_tasks", "source_passages", "source_versions", "sources"):
        op.execute(f"ALTER TABLE public.{tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_source_purge_tasks_claim_scan", table_name="source_purge_tasks", schema="public")
    op.drop_table("source_purge_tasks", schema="public")

    op.drop_index("ix_source_passages_ws_app", table_name="source_passages", schema="public")
    op.drop_table("source_passages", schema="public")

    op.drop_table("source_versions", schema="public")

    op.drop_index("ix_sources_ws_app_status", table_name="sources", schema="public")
    op.drop_table("sources", schema="public")

    op.drop_constraint("uq_applications_ws_job_id", "applications", schema="public", type_="unique")
