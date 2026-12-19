"""Create B04 retrieval FTS column, derived passage_embeddings pgvector table, RLS, and purge updates.

Revision ID: 0004_b04_retrieval
Revises: 0003_b03_data_foundation
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_b04_retrieval"
down_revision = "0003_b03_data_foundation"
branch_labels = None
depends_on = None


def _preflight_b04() -> None:
    op.execute(
        r"""
        DO $$
        DECLARE
            v_db text := pg_catalog.current_database();
            v_expected_owner text := CASE WHEN v_db ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
            v_vec_schema text;
        BEGIN
            IF current_user IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION '0004 must execute under SET ROLE % on % (current_user=%)',
                    v_expected_owner, v_db, current_user;
            END IF;

            IF NOT pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE') THEN
                RAISE EXCEPTION 'session_user % lacks USAGE on %', session_user, v_expected_owner;
            END IF;

            IF pg_catalog.to_regprocedure('vera_security.is_job_accessible(uuid, uuid)') IS NULL
               OR pg_catalog.to_regprocedure('public.purge_revoked_source_passages(uuid, uuid)') IS NULL THEN
                RAISE EXCEPTION 'Missing prerequisite 0002/0003 security functions';
            END IF;

            SELECT n.nspname
            INTO v_vec_schema
            FROM pg_catalog.pg_extension e
            JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = 'vector';

            IF v_vec_schema IS DISTINCT FROM 'public' THEN
                RAISE EXCEPTION 'Missing prerequisite pgvector extension in schema public (found: %); superuser must run scripts/dba_bootstrap_b04_pgvector.sql first',
                    COALESCE(v_vec_schema, 'MISSING');
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _preflight_b04()

    # 1. Scoped lexical search support on existing B03 public.source_passages
    op.execute(
        r"""
        ALTER TABLE public.source_passages
            ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
                pg_catalog.to_tsvector(
                    'english',
                    COALESCE(section_title, '') || ' ' || redacted_text
                )
            ) STORED;

        CREATE INDEX ix_source_passages_tsv
            ON public.source_passages
            USING gin (tsv);
        """
    )

    op.create_unique_constraint(
        "uq_source_passages_ws_job_id",
        "source_passages",
        ["workspace_id", "job_id", "id"],
        schema="public",
    )

    # 2. Derived passage_embeddings table (references redacted B03 passages only)
    op.execute(
        r"""
        CREATE TABLE public.passage_embeddings (
            id uuid DEFAULT extensions.gen_random_uuid() NOT NULL,
            workspace_id uuid NOT NULL,
            job_id uuid NOT NULL,
            source_id uuid NOT NULL,
            source_version_id uuid NOT NULL,
            application_id uuid NOT NULL,
            passage_id uuid NOT NULL,
            embedding_model varchar(128) NOT NULL,
            embedding_dimensions integer NOT NULL,
            preprocessing_version varchar(64) NOT NULL,
            index_version varchar(64) NOT NULL,
            is_active boolean DEFAULT false NOT NULL,
            redacted_text_sha256 varchar(64) NOT NULL,
            embedding public.vector(384) NOT NULL,
            created_at timestamp with time zone DEFAULT pg_catalog.now() NOT NULL,
            CONSTRAINT pk_passage_embeddings PRIMARY KEY (id),
            CONSTRAINT ck_passage_embeddings_embedding_dimensions_fixed CHECK (embedding_dimensions = 384),
            CONSTRAINT ck_passage_embeddings_embedding_model_nonempty CHECK (length(trim(embedding_model)) > 0),
            CONSTRAINT ck_passage_embeddings_preprocessing_version_nonempty CHECK (length(trim(preprocessing_version)) > 0),
            CONSTRAINT ck_passage_embeddings_index_version_nonempty CHECK (length(trim(index_version)) > 0),
            CONSTRAINT ck_passage_embeddings_redacted_sha_hex CHECK (redacted_text_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT fk_passage_embeddings_ws_job_src
                FOREIGN KEY (workspace_id, job_id, source_id)
                REFERENCES public.sources (workspace_id, job_id, id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_passage_embeddings_ws_job_passage
                FOREIGN KEY (workspace_id, job_id, passage_id)
                REFERENCES public.source_passages (workspace_id, job_id, id)
                ON DELETE CASCADE,
            CONSTRAINT uq_passage_embeddings_ws_pas_model_prep_idx
                UNIQUE (workspace_id, passage_id, embedding_model, preprocessing_version, index_version)
        );

        CREATE INDEX ix_passage_embeddings_ws_app_active
            ON public.passage_embeddings (workspace_id, application_id, is_active, embedding_model, index_version);

        CREATE INDEX ix_passage_embeddings_hnsw_cosine
            ON public.passage_embeddings
            USING hnsw (embedding public.vector_cosine_ops)
            WHERE is_active IS TRUE;
        """
    )

    # 3. Privileges, FORCE ROW LEVEL SECURITY, and active-source read isolation
    op.execute(
        r"""
        REVOKE ALL ON public.passage_embeddings
            FROM PUBLIC, vera_operator, vera_security_owner, vera_rls_reader;

        GRANT SELECT, INSERT, UPDATE, DELETE ON public.passage_embeddings TO vera_app;

        ALTER TABLE public.passage_embeddings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.passage_embeddings FORCE ROW LEVEL SECURITY;

        CREATE POLICY pe_app_select ON public.passage_embeddings
            FOR SELECT TO vera_app
            USING (
                vera_security.is_job_accessible(workspace_id, job_id)
                AND EXISTS (
                    SELECT 1
                    FROM public.sources s
                    WHERE s.workspace_id = passage_embeddings.workspace_id
                      AND s.job_id = passage_embeddings.job_id
                      AND s.id = passage_embeddings.source_id
                      AND s.status = 'active'
                      AND s.is_withdrawn IS FALSE
                )
            );

        CREATE POLICY pe_app_insert ON public.passage_embeddings
            FOR INSERT TO vera_app
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        CREATE POLICY pe_app_update ON public.passage_embeddings
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        CREATE POLICY pe_app_delete ON public.passage_embeddings
            FOR DELETE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id));

        DO $$
        DECLARE
            v_owner_role text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
        BEGIN
            EXECUTE pg_catalog.format('GRANT ALL ON public.passage_embeddings TO %I', v_owner_role);
            EXECUTE pg_catalog.format('CREATE POLICY owner_select ON public.passage_embeddings FOR SELECT TO %I USING (true)', v_owner_role);
            EXECUTE pg_catalog.format('CREATE POLICY owner_insert ON public.passage_embeddings FOR INSERT TO %I WITH CHECK (true)', v_owner_role);
            EXECUTE pg_catalog.format('CREATE POLICY owner_update ON public.passage_embeddings FOR UPDATE TO %I USING (true) WITH CHECK (true)', v_owner_role);
            EXECUTE pg_catalog.format('CREATE POLICY owner_delete ON public.passage_embeddings FOR DELETE TO %I USING (true)', v_owner_role);
        END
        $$;
        """
    )

    # 4. Update purge_revoked_source_passages so embeddings and passages purge cleanly together
    op.execute(
        r"""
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

            DELETE FROM public.passage_embeddings pe
            WHERE pe.workspace_id = p_workspace_id
              AND pe.source_id = p_source_id;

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


def downgrade() -> None:
    # Restore 0003 purge_revoked_source_passages before dropping passage_embeddings
    op.execute(
        r"""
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

        DO $$
        DECLARE
            v_pol record;
        BEGIN
            FOR v_pol IN
                SELECT schemaname, tablename, policyname
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND tablename = 'passage_embeddings'
            LOOP
                EXECUTE pg_catalog.format(
                    'DROP POLICY IF EXISTS %I ON %I.%I',
                    v_pol.policyname, v_pol.schemaname, v_pol.tablename
                );
            END LOOP;
        END
        $$;

        ALTER TABLE public.passage_embeddings NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE public.passage_embeddings DISABLE ROW LEVEL SECURITY;

        DROP INDEX IF EXISTS public.ix_passage_embeddings_hnsw_cosine;
        DROP INDEX IF EXISTS public.ix_passage_embeddings_ws_app_active;
        DROP TABLE public.passage_embeddings;
        """
    )

    op.drop_constraint("uq_source_passages_ws_job_id", "source_passages", schema="public", type_="unique")

    op.execute(
        r"""
        DROP INDEX IF EXISTS public.ix_source_passages_tsv;
        ALTER TABLE public.source_passages DROP COLUMN tsv;
        """
    )
