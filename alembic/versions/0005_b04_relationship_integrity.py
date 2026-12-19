"""Enforce source, version, application, and passage relationships for B04 embeddings.

Revision ID: 0005_b04_relationship_integrity
Revises: 0004_b04_retrieval
Create Date: 2026-12-19
"""

from __future__ import annotations

from alembic import op

revision = "0005_b04_relationship_integrity"
down_revision = "0004_b04_retrieval"
branch_labels = None
depends_on = None


def _preflight_relationships() -> None:
    op.execute(
        r"""
        DO $$
        DECLARE
            v_db text := pg_catalog.current_database();
            v_expected_owner text := CASE WHEN v_db ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
        BEGIN
            IF current_user IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION '0005 must execute under SET ROLE % on % (current_user=%)',
                    v_expected_owner, v_db, current_user;
            END IF;

            IF NOT pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE') THEN
                RAISE EXCEPTION 'session_user % lacks USAGE on %', session_user, v_expected_owner;
            END IF;

            IF EXISTS (
                SELECT 1
                FROM public.source_versions sv
                JOIN public.sources s
                  ON s.workspace_id = sv.workspace_id
                 AND s.job_id = sv.job_id
                 AND s.id = sv.source_id
                WHERE sv.application_id IS DISTINCT FROM s.application_id
            ) THEN
                RAISE EXCEPTION '0005 preflight found source_versions inconsistent with sources';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM public.source_passages sp
                JOIN public.source_versions sv
                  ON sv.workspace_id = sp.workspace_id
                 AND sv.job_id = sp.job_id
                 AND sv.id = sp.source_version_id
                WHERE sp.source_id IS DISTINCT FROM sv.source_id
                   OR sp.application_id IS DISTINCT FROM sv.application_id
            ) THEN
                RAISE EXCEPTION '0005 preflight found source_passages inconsistent with source_versions';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM public.passage_embeddings pe
                JOIN public.source_passages sp
                  ON sp.workspace_id = pe.workspace_id
                 AND sp.job_id = pe.job_id
                 AND sp.id = pe.passage_id
                WHERE pe.source_id IS DISTINCT FROM sp.source_id
                   OR pe.source_version_id IS DISTINCT FROM sp.source_version_id
                   OR pe.application_id IS DISTINCT FROM sp.application_id
            ) THEN
                RAISE EXCEPTION '0005 preflight found passage_embeddings inconsistent with source_passages';
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _preflight_relationships()

    # Each referenced tuple is unique because it includes that table's row ID.
    op.create_unique_constraint(
        "uq_sources_ws_job_id_app",
        "sources",
        ["workspace_id", "job_id", "id", "application_id"],
        schema="public",
    )
    op.create_unique_constraint(
        "uq_source_versions_ws_job_id_src_app",
        "source_versions",
        ["workspace_id", "job_id", "id", "source_id", "application_id"],
        schema="public",
    )
    op.create_unique_constraint(
        "uq_source_passages_ws_job_id_src_sv_app",
        "source_passages",
        ["workspace_id", "job_id", "id", "source_id", "source_version_id", "application_id"],
        schema="public",
    )

    # Bind every version and passage to the exact source/application tuple.
    op.create_foreign_key(
        "fk_source_versions_ws_job_src_app",
        "source_versions",
        "sources",
        ["workspace_id", "job_id", "source_id", "application_id"],
        ["workspace_id", "job_id", "id", "application_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_source_passages_ws_job_sv_src_app",
        "source_passages",
        "source_versions",
        ["workspace_id", "job_id", "source_version_id", "source_id", "application_id"],
        ["workspace_id", "job_id", "id", "source_id", "application_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="RESTRICT",
    )

    # Replace the old passage-only reference with a composite reference while
    # preserving its cascade behavior for source purge.
    op.drop_constraint(
        "fk_passage_embeddings_ws_job_passage",
        "passage_embeddings",
        schema="public",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_passage_embeddings_ws_job_passage",
        "passage_embeddings",
        "source_passages",
        ["workspace_id", "job_id", "passage_id", "source_id", "source_version_id", "application_id"],
        ["workspace_id", "job_id", "id", "source_id", "source_version_id", "application_id"],
        source_schema="public",
        referent_schema="public",
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_passage_embeddings_ws_job_passage",
        "passage_embeddings",
        schema="public",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_passage_embeddings_ws_job_passage",
        "passage_embeddings",
        "source_passages",
        ["workspace_id", "job_id", "passage_id"],
        ["workspace_id", "job_id", "id"],
        source_schema="public",
        referent_schema="public",
        ondelete="CASCADE",
    )
    op.drop_constraint(
        "fk_source_passages_ws_job_sv_src_app",
        "source_passages",
        schema="public",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_source_versions_ws_job_src_app",
        "source_versions",
        schema="public",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_source_passages_ws_job_id_src_sv_app",
        "source_passages",
        schema="public",
        type_="unique",
    )
    op.drop_constraint(
        "uq_source_versions_ws_job_id_src_app",
        "source_versions",
        schema="public",
        type_="unique",
    )
    op.drop_constraint(
        "uq_sources_ws_job_id_app",
        "sources",
        schema="public",
        type_="unique",
    )


__all__ = ["revision", "down_revision", "upgrade", "downgrade"]
