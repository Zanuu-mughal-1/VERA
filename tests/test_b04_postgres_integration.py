"""Database-backed B04 retrieval and embedding publication tests (vera_test only)."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DataError, IntegrityError


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _PgWorld:
    admin_engine: Any
    app_engine: Any
    actor_id: uuid.UUID
    workspace_id: uuid.UUID
    other_workspace_id: uuid.UUID
    job_id: uuid.UUID
    other_job_id: uuid.UUID
    other_workspace_job_id: uuid.UUID
    app_id: uuid.UUID
    second_app_id: uuid.UUID
    other_job_app_id: uuid.UUID
    other_workspace_app_id: uuid.UUID
    source_ids: tuple[uuid.UUID, ...]
    active_source_id: uuid.UUID
    second_source_id: uuid.UUID
    index_version: str


@pytest.fixture
def b04_pg_world(tmp_path):
    """Create isolated synthetic records as vera_test_owner; always remove them."""

    admin_url = (os.getenv("TEST_DATABASE_ADMIN_URL") or "").strip()
    app_url = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL are required")

    for label, url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = url.rsplit("/", 1)[-1].split("?", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]*_test", db_name):
            pytest.fail(f"Refusing B04 integration fixture outside a *_test database ({label})")

    admin_engine = create_engine(admin_url, pool_pre_ping=True)
    app_engine = create_engine(app_url, pool_pre_ping=True)
    token = uuid.uuid4().hex[:10]
    index_version = f"b04.pg.{token}"
    actor_id = uuid.uuid4()
    workspace_id, other_workspace_id = uuid.uuid4(), uuid.uuid4()
    job_id, other_job_id, other_workspace_job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    app_id, second_app_id = uuid.uuid4(), uuid.uuid4()
    other_job_app_id, other_workspace_app_id = uuid.uuid4(), uuid.uuid4()
    source_ids = tuple(uuid.uuid4() for _ in range(4))
    active_source_id, revoked_source_id, withdrawn_source_id, second_source_id = source_ids
    other_job_source_id, other_workspace_source_id = uuid.uuid4(), uuid.uuid4()

    try:
        with admin_engine.connect() as conn:
            db_name, current_user, is_super = conn.execute(
                text(
                    "SELECT pg_catalog.current_database(), current_user, "
                    "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)"
                )
            ).one()
            if not re.fullmatch(r"[A-Za-z0-9_-]*_test", db_name):
                pytest.fail("Admin connection did not resolve to a *_test database")
            if current_user != "vera_test_admin" or is_super:
                pytest.fail("B04 fixture setup requires non-superuser vera_test_admin")
            vector_schema = conn.execute(
                text(
                    "SELECT n.nspname FROM pg_catalog.pg_extension e "
                    "JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace "
                    "WHERE e.extname = 'vector'"
                )
            ).scalar_one_or_none()
            revision = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one_or_none()
            if vector_schema != "public" or revision != "0005_b04_relationship_integrity":
                pytest.skip("vera_test must already have public.vector and revision 0005_b04_relationship_integrity")

        try:
            with admin_engine.begin() as conn:
                conn.execute(text("SET LOCAL ROLE vera_test_owner"))
                for ws_id, slug, name in (
                    (workspace_id, f"b04-pg-{token}", "B04 synthetic retrieval workspace"),
                    (other_workspace_id, f"b04-pg-other-{token}", "B04 synthetic other workspace"),
                ):
                    conn.execute(
                        text("INSERT INTO public.workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
                        {"id": ws_id, "slug": slug, "name": name},
                    )
                conn.execute(
                    text("INSERT INTO public.users (id, email, password_hash) VALUES (:id, :email, 'test-only')"),
                    {"id": actor_id, "email": f"b04-{token}@example.invalid"},
                )
                conn.execute(
                    text(
                        "INSERT INTO public.workspace_memberships (workspace_id, user_id, role) "
                        "VALUES (:ws, :uid, 'owner'), (:other_ws, :uid, 'owner')"
                    ),
                    {"ws": workspace_id, "other_ws": other_workspace_id, "uid": actor_id},
                )
                for ws_id, jid, title in (
                    (workspace_id, job_id, "B04 test job"),
                    (workspace_id, other_job_id, "B04 other job"),
                    (other_workspace_id, other_workspace_job_id, "B04 other workspace job"),
                ):
                    conn.execute(
                        text(
                            "INSERT INTO public.jobs (id, workspace_id, title, is_restricted) "
                            "VALUES (:id, :ws, :title, false)"
                        ),
                        {"id": jid, "ws": ws_id, "title": title},
                    )

                candidate_ids = [uuid.uuid4() for _ in range(4)]
                app_rows = (
                    (workspace_id, job_id, app_id, candidate_ids[0], "CAND-901"),
                    (workspace_id, job_id, second_app_id, candidate_ids[1], "CAND-902"),
                    (workspace_id, other_job_id, other_job_app_id, candidate_ids[2], "CAND-903"),
                    (other_workspace_id, other_workspace_job_id, other_workspace_app_id, candidate_ids[3], "CAND-904"),
                )
                for ws_id, jid, aid, cid, label in app_rows:
                    conn.execute(
                        text("INSERT INTO public.candidates (id, workspace_id, synthetic_label) VALUES (:id, :ws, :label)"),
                        {"id": cid, "ws": ws_id, "label": label},
                    )
                    conn.execute(
                        text(
                            "INSERT INTO public.applications (id, workspace_id, job_id, candidate_id, display_label) "
                            "VALUES (:id, :ws, :job, :candidate, :label)"
                        ),
                        {"id": aid, "ws": ws_id, "job": jid, "candidate": cid, "label": label},
                    )

                source_rows = (
                    (active_source_id, workspace_id, job_id, app_id, 2, "active", False, "active"),
                    (revoked_source_id, workspace_id, job_id, app_id, 1, "revoked", False, "revoked"),
                    (withdrawn_source_id, workspace_id, job_id, app_id, 1, "active", True, "withdrawn"),
                    (second_source_id, workspace_id, job_id, second_app_id, 1, "active", False, "second-app"),
                    (other_job_source_id, workspace_id, other_job_id, other_job_app_id, 1, "active", False, "other-job"),
                    (other_workspace_source_id, other_workspace_id, other_workspace_job_id, other_workspace_app_id, 1, "active", False, "other-ws"),
                )
                for sid, ws_id, jid, aid, current_version, status, withdrawn, suffix in source_rows:
                    conn.execute(
                        text(
                            "INSERT INTO public.sources "
                            "(id, workspace_id, job_id, application_id, kind, source_key, current_version, status, is_withdrawn) "
                            "VALUES (:id, :ws, :job, :app, 'resume', :key, :version, :status, :withdrawn)"
                        ),
                        {
                            "id": sid, "ws": ws_id, "job": jid, "app": aid,
                            "key": f"b04-test-{token}-{suffix}", "version": current_version,
                            "status": status, "withdrawn": withdrawn,
                        },
                    )
                inserted_source_ids = set(
                    conn.execute(
                        text("SELECT id FROM public.sources WHERE workspace_id = ANY(:ids)"),
                        {"ids": [workspace_id, other_workspace_id]},
                    ).scalars()
                )
                assert {row[0] for row in source_rows} <= inserted_source_ids

                passage_records: list[
                    tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, int, str]
                ] = []
                source_version_ids: dict[tuple[uuid.UUID, int], uuid.UUID] = {}

                def add_version_and_passage(
                    *, sid: uuid.UUID, ws_id: uuid.UUID, jid: uuid.UUID, aid: uuid.UUID,
                    version: int, passage_index: int, passage_text: str,
                ) -> None:
                    sv_key = (sid, version)
                    sv_id = source_version_ids.get(sv_key)
                    if sv_id is None:
                        sv_id = uuid.uuid4()
                        source_version_ids[sv_key] = sv_id
                        content_hash = _sha(f"{token}:{sid}:{version}")
                        conn.execute(
                            text(
                                "INSERT INTO public.source_versions "
                                "(id, workspace_id, job_id, source_id, application_id, version, kind, content_sha256, "
                                "byte_size, mime_type, extraction_version, redaction_version, chunking_version, processing_state, "
                                "redacted_text, redacted_text_sha256) "
                                "VALUES (:id, :ws, :job, :src, :app, :version, 'resume', :sha, :size, 'text/plain', "
                                "'b03.extract.test', 'b03.redact.test', 'b03.chunk.test', 'chunked', :body, :sha)"
                            ),
                            {
                                "id": sv_id, "ws": ws_id, "job": jid, "src": sid, "app": aid,
                                "version": version, "sha": content_hash, "size": len(passage_text.encode("utf-8")),
                                "body": passage_text,
                            },
                        )
                    passage_id = uuid.uuid4()
                    passage_records.append((passage_id, ws_id, jid, sid, sv_id, aid, passage_index, passage_text))

                add_version_and_passage(
                    sid=active_source_id, ws_id=workspace_id, jid=job_id, aid=app_id,
                    version=1, passage_index=0, passage_text="Kafka old-version passage must never be returned.",
                )
                add_version_and_passage(
                    sid=active_source_id, ws_id=workspace_id, jid=job_id, aid=app_id,
                    version=2, passage_index=0, passage_text="Operated Kafka production consumers with reliable recovery.",
                )
                add_version_and_passage(
                    sid=active_source_id, ws_id=workspace_id, jid=job_id, aid=app_id,
                    version=2, passage_index=1, passage_text="Maintained Kafka production consumer monitoring and alerts.",
                )
                for sid, text_value in (
                    (revoked_source_id, "Kafka revoked source must never be returned."),
                    (withdrawn_source_id, "Kafka withdrawn source must never be returned."),
                    (second_source_id, "Kafka operations in another application remain isolated."),
                    (other_job_source_id, "Kafka evidence in another job remains isolated."),
                    (other_workspace_source_id, "Kafka evidence in another workspace remains isolated."),
                ):
                    if sid == second_source_id:
                        ws_id, jid, aid = workspace_id, job_id, second_app_id
                    elif sid == other_job_source_id:
                        ws_id, jid, aid = workspace_id, other_job_id, other_job_app_id
                    elif sid in {revoked_source_id, withdrawn_source_id}:
                        ws_id, jid, aid = workspace_id, job_id, app_id
                    else:
                        ws_id, jid, aid = other_workspace_id, other_workspace_job_id, other_workspace_app_id
                    add_version_and_passage(
                        sid=sid, ws_id=ws_id, jid=jid, aid=aid,
                        version=1, passage_index=0, passage_text=text_value,
                    )

                for passage_id, ws_id, jid, sid, sv_id, aid, passage_index, passage_text in passage_records:
                    conn.execute(
                        text(
                            "INSERT INTO public.source_passages "
                            "(id, workspace_id, job_id, source_id, source_version_id, application_id, redaction_version, "
                            "chunking_version, passage_index, section_kind, section_title, redacted_text, text_sha256, "
                            "char_start, char_end, token_count) "
                            "VALUES (:id, :ws, :job, :src, :sv, :app, 'b03.redact.test', 'b03.chunk.test', :idx, "
                            "'experience', 'Experience', :body, :sha, :start, :end, :tokens)"
                        ),
                        {
                            "id": passage_id, "ws": ws_id, "job": jid, "src": sid, "sv": sv_id, "app": aid,
                            "idx": passage_index, "body": passage_text, "sha": _sha(passage_text),
                            "start": passage_index * 1000,
                            "end": passage_index * 1000 + len(passage_text),
                            "tokens": len(passage_text.split()),
                        },
                    )

                # Exercise the production indexer against actual vera_test records.
                from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
                from app.storage.embeddings import index_application_passages

                index_application_passages(
                    conn,
                    workspace_id=workspace_id,
                    application_id=app_id,
                    embedding_client=DeterministicFakeEmbeddingClient(),
                    index_version=index_version,
                )

            yield _PgWorld(
                admin_engine=admin_engine,
                app_engine=app_engine,
                actor_id=actor_id,
                workspace_id=workspace_id,
                other_workspace_id=other_workspace_id,
                job_id=job_id,
                other_job_id=other_job_id,
                other_workspace_job_id=other_workspace_job_id,
                app_id=app_id,
                second_app_id=second_app_id,
                other_job_app_id=other_job_app_id,
                other_workspace_app_id=other_workspace_app_id,
                source_ids=source_ids + (other_job_source_id, other_workspace_source_id),
                active_source_id=active_source_id,
                second_source_id=second_source_id,
                index_version=index_version,
            )
        finally:
            # Source retention triggers permit fixture deletion under vera_test_owner.
            with admin_engine.begin() as conn:
                conn.execute(text("SET LOCAL ROLE vera_test_owner"))
                conn.execute(text("DELETE FROM public.passage_embeddings WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.source_passages WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.source_versions WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.sources WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.applications WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.candidates WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.jobs WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.audit_logs WHERE workspace_id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                # Deleting the parent workspace cascades its memberships after the
                # workspace no longer exists, which preserves the last-owner guard.
                conn.execute(text("DELETE FROM public.workspaces WHERE id = ANY(:ids)"), {"ids": [workspace_id, other_workspace_id]})
                conn.execute(text("DELETE FROM public.users WHERE id = :id"), {"id": actor_id})
    finally:
        admin_engine.dispose()
        app_engine.dispose()


@pytest.mark.pg
def test_pg_b04_source_ingestion_invokes_production_indexer(b04_pg_world, tmp_path):
    from app.config import Settings
    from app.db.session import bind_rls_context
    from app.storage.sources import register_and_ingest_source

    world = b04_pg_world
    settings = Settings(
        retrieval_enabled=True,
        retrieval_shadow_mode=False,
        embedding_provider="fake",
        embedding_model="fake-b04-384",
        embedding_dimensions=384,
        source_storage_root=str(tmp_path / "b04-source-objects"),
    )
    with world.app_engine.begin() as conn:
        bind_rls_context(conn, user_id=world.actor_id, workspace_id=world.workspace_id)
        result = register_and_ingest_source(
            conn,
            workspace_id=world.workspace_id,
            application_id=world.app_id,
            kind="other_external",
            source_key=f"b04-runtime-index-{uuid.uuid4().hex}",
            raw_bytes=b"Experience\nOperated Kafka production consumers with replay and monitoring.",
            mime_type="text/plain",
            actor_user_id=world.actor_id,
            settings=settings,
            storage_root=tmp_path / "b04-source-objects",
        )
        assert result.processing_state == "chunked"
        assert result.retrieval_index_status == "indexed"
        indexed = conn.execute(
            text(
                "SELECT count(*) FROM public.passage_embeddings "
                "WHERE workspace_id = :ws AND application_id = :app "
                "AND source_id = :source AND is_active IS TRUE "
                "AND index_version = 'b04.idx.v1'"
            ),
            {"ws": world.workspace_id, "app": world.app_id, "source": result.source_id},
        ).scalar_one()
        assert indexed == result.passage_count


@pytest.mark.pg
def test_pg_b04_lexical_vector_hybrid_and_scope_isolation(b04_pg_world):
    from app.retrieval.contracts import RetrievalQuery
    from app.config import Settings
    from app.retrieval.fusion import (
        deduplicate_overlapping_spans,
        hybrid_retrieve_postgres_scoped,
        reciprocal_rank_fusion,
        select_diverse_top_k,
    )
    from app.retrieval.lexical import search_lexical_postgres
    from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope
    from app.retrieval.vector import search_vector_postgres
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient

    world = b04_pg_world
    query = RetrievalQuery(query_text="Kafka production consumer", skill="Kafka")
    index_version = world.index_version

    with world.app_engine.begin() as conn:
        scope = resolve_authorized_retrieval_scope(
            conn,
            workspace_id=world.workspace_id,
            job_id=world.job_id,
            application_ids=[world.app_id, world.second_app_id],
            user_id=world.actor_id,
        )
        lexical = search_lexical_postgres(conn, scope=scope, query=query)
        assert lexical
        assert all(hit.application_id in {world.app_id, world.second_app_id} for hit in lexical)
        assert all(hit.source_id in {world.active_source_id, world.second_source_id} for hit in lexical)
        assert not any("old-version" in hit.redacted_text for hit in lexical)
        assert not any("revoked" in hit.redacted_text or "withdrawn" in hit.redacted_text for hit in lexical)

        client = DeterministicFakeEmbeddingClient()
        vector = search_vector_postgres(
            conn,
            scope=scope,
            query_vector=client.embed_query("Kafka production consumer"),
            embedding_model=client.model_name,
            index_version=index_version,
        )
        assert vector
        assert all(hit.application_id == world.app_id for hit in vector)
        assert all(hit.source_id == world.active_source_id for hit in vector)
        assert not any("old-version" in hit.redacted_text for hit in vector)
        assert search_vector_postgres(
            conn,
            scope=scope,
            query_vector=client.embed_query("Kafka production consumer"),
            embedding_model=client.model_name,
            index_version="b04.inactive-or-stale",
        ) == []

        inactive_rows = conn.begin_nested()
        try:
            conn.execute(
                text(
                    "UPDATE public.passage_embeddings SET is_active = false "
                    "WHERE workspace_id = :ws AND application_id = :app"
                ),
                {"ws": world.workspace_id, "app": world.app_id},
            )
            assert search_vector_postgres(
                conn,
                scope=scope,
                query_vector=client.embed_query("Kafka production consumer"),
                embedding_model=client.model_name,
                index_version=index_version,
            ) == []
        finally:
            inactive_rows.rollback()

        fused = reciprocal_rank_fusion(lexical, vector)
        selected = select_diverse_top_k(
            deduplicate_overlapping_spans(fused),
            scope=scope,
            budget_per_app=6,
        )
        assert selected[str(world.app_id)]
        assert selected[str(world.second_app_id)]
        assert all(len(items) <= 6 for items in selected.values())

        hybrid_trace = hybrid_retrieve_postgres_scoped(
            conn,
            scope=scope,
            query=query,
            embedding_client=client,
            index_version=index_version,
        )
        assert hybrid_trace.lexical_count > 0
        assert hybrid_trace.vector_count > 0
        assert hybrid_trace.selected_by_application[str(world.app_id)]
        assert hybrid_trace.selected_by_application[str(world.second_app_id)]

        from app.retrieval.shadow import run_shadow_retrieval_postgres

        shadow_trace = run_shadow_retrieval_postgres(
            Settings(retrieval_enabled=True, retrieval_shadow_mode=True),
            conn=conn,
            scope=scope,
            query=query,
            embedding_client=client,
            index_version=index_version,
        )
        assert shadow_trace is not None
        assert shadow_trace.selected_by_application[str(world.app_id)]

        empty_scope = resolve_authorized_retrieval_scope(
            conn,
            workspace_id=world.workspace_id,
            job_id=world.job_id,
            application_ids=[world.second_app_id],
            user_id=world.actor_id,
        )
        assert search_vector_postgres(
            conn,
            scope=empty_scope,
            query_vector=client.embed_query("Kafka production consumer"),
            embedding_model=client.model_name,
            index_version=index_version,
        ) == []
        assert search_lexical_postgres(
            conn,
            scope=scope,
            query=RetrievalQuery(query_text="zzqvnotaterm"),
        ) == []

        with pytest.raises(RetrievalScopeError):
            resolve_authorized_retrieval_scope(
                conn,
                workspace_id=world.workspace_id,
                job_id=world.job_id,
                application_ids=[world.app_id, world.other_job_app_id],
                user_id=world.actor_id,
            )
        with pytest.raises(RetrievalScopeError):
            resolve_authorized_retrieval_scope(
                conn,
                workspace_id=world.workspace_id,
                job_id=world.job_id,
                application_ids=[world.other_workspace_app_id],
                user_id=world.actor_id,
            )


@pytest.mark.pg
def test_pg_b04_vector_rejects_embedding_pointing_to_another_application_passage(b04_pg_world):
    from app.db.session import bind_rls_context
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
    from app.retrieval.scope import resolve_authorized_retrieval_scope
    from app.retrieval.safety import format_pgvector_literal
    from app.retrieval.vector import search_vector_postgres

    world = b04_pg_world
    client = DeterministicFakeEmbeddingClient()

    with world.app_engine.begin() as conn:
        bind_rls_context(conn, user_id=world.actor_id, workspace_id=world.workspace_id)
        scope = resolve_authorized_retrieval_scope(
            conn,
            workspace_id=world.workspace_id,
            job_id=world.job_id,
            application_ids=[world.app_id],
            user_id=world.actor_id,
        )
        assert scope.source_ids == (world.active_source_id,)
        assert len(scope.source_version_ids) == 1

        other_passage = conn.execute(
            text(
                "SELECT id, source_id, source_version_id, application_id, redacted_text, text_sha256 "
                "FROM public.source_passages "
                "WHERE workspace_id = :ws AND job_id = :job AND application_id = :app "
                "AND source_id = :source ORDER BY passage_index LIMIT 1"
            ),
            {
                "ws": world.workspace_id,
                "job": world.job_id,
                "app": world.second_app_id,
                "source": world.second_source_id,
            },
        ).one()
        assert other_passage[3] == world.second_app_id
        other_text = str(other_passage[4])
        vec_literal = format_pgvector_literal(client.embed_query(other_text), expected_dim=384)

        # This row deliberately claims Application A's source/version/application
        # while pointing to Application B's passage. The composite FK must reject it.
        with pytest.raises(IntegrityError) as mismatch_error:
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO public.passage_embeddings ("
                        "workspace_id, job_id, source_id, source_version_id, application_id, passage_id, "
                        "embedding_model, embedding_dimensions, preprocessing_version, index_version, "
                        "is_active, redacted_text_sha256, embedding) VALUES ("
                        ":ws, :job, :source, :source_version, :app, :passage, :model, 384, "
                        ":preprocessing, :index_version, true, :sha, CAST(:embedding AS public.vector(384)))"
                    ),
                    {
                        "ws": world.workspace_id,
                        "job": world.job_id,
                        "source": world.active_source_id,
                        "source_version": scope.source_version_ids[0],
                        "app": world.app_id,
                        "passage": other_passage[0],
                        "model": client.model_name,
                        "preprocessing": "b03.extract.v1+b03.redact.v1+b03.chunk.test",
                        "index_version": world.index_version,
                        "sha": other_passage[5],
                        "embedding": vec_literal,
                    },
                )
        assert mismatch_error.value.orig.diag.constraint_name == "fk_passage_embeddings_ws_job_passage"

        hits = search_vector_postgres(
            conn,
            scope=scope,
            query_vector=client.embed_query(other_text),
            embedding_model=client.model_name,
            index_version=world.index_version,
        )
        assert not any(hit.passage_id == other_passage[0] for hit in hits)
        assert not any(hit.redacted_text == other_text for hit in hits)


@pytest.mark.pg
def test_pg_b04_unauthorized_user_cannot_read_or_retrieve_evidence(b04_pg_world):
    from app.config import Settings
    from app.db.session import bind_rls_context
    from app.retrieval.contracts import RetrievalQuery, RetrievalScope
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
    from app.retrieval.fusion import hybrid_retrieve_postgres_scoped
    from app.retrieval.lexical import search_lexical_postgres
    from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope
    from app.retrieval.shadow import run_shadow_retrieval_postgres
    from app.retrieval.vector import search_vector_postgres

    world = b04_pg_world
    outsider_id = uuid.uuid4()  # Deliberately has no row or workspace membership.
    query = RetrievalQuery(query_text="Kafka production consumer", skill="Kafka")
    client = DeterministicFakeEmbeddingClient()
    forged_scope = RetrievalScope(
        workspace_id=world.workspace_id,
        job_id=world.job_id,
        job_version_id=None,
        application_ids=(world.app_id,),
        source_ids=(world.active_source_id,),
        source_version_ids=(),
        actor_user_id=outsider_id,
        permission_revision=1,
        is_restricted=False,
    )

    with world.app_engine.begin() as conn:
        with pytest.raises(RetrievalScopeError):
            resolve_authorized_retrieval_scope(
                conn,
                workspace_id=world.workspace_id,
                job_id=world.job_id,
                application_ids=[world.app_id],
                user_id=outsider_id,
            )

    with world.app_engine.begin() as conn:
        bind_rls_context(conn, user_id=outsider_id, workspace_id=world.workspace_id)
        direct_passages = conn.execute(
            text(
                "SELECT count(*) FROM public.source_passages "
                "WHERE workspace_id = :ws AND source_id = :source"
            ),
            {"ws": world.workspace_id, "source": world.active_source_id},
        ).scalar_one()
        direct_embeddings = conn.execute(
            text(
                "SELECT count(*) FROM public.passage_embeddings "
                "WHERE workspace_id = :ws AND source_id = :source"
            ),
            {"ws": world.workspace_id, "source": world.active_source_id},
        ).scalar_one()
        assert direct_passages == 0
        assert direct_embeddings == 0

        assert search_lexical_postgres(conn, scope=forged_scope, query=query) == []
        assert search_vector_postgres(
            conn,
            scope=forged_scope,
            query_vector=client.embed_query("Kafka production consumer"),
            embedding_model=client.model_name,
            index_version=world.index_version,
        ) == []
        assert hybrid_retrieve_postgres_scoped(
            conn,
            scope=forged_scope,
            query=query,
            embedding_client=client,
            index_version=world.index_version,
        ).selected_by_application[str(world.app_id)] == ()

        shadow = run_shadow_retrieval_postgres(
            Settings(retrieval_enabled=True, retrieval_shadow_mode=True),
            conn=conn,
            scope=forged_scope,
            query=query,
            embedding_client=client,
            index_version=world.index_version,
        )
        assert shadow is not None
        assert shadow.selected_by_application[str(world.app_id)] == ()


@pytest.mark.pg
def test_pg_b04_source_purge_deletes_passages_and_embeddings(b04_pg_world):
    from app.db.session import bind_rls_context

    world = b04_pg_world
    with world.app_engine.begin() as conn:
        bind_rls_context(conn, user_id=world.actor_id, workspace_id=world.workspace_id)
        before = conn.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM public.source_passages WHERE workspace_id = :ws AND source_id = :source), "
                "(SELECT count(*) FROM public.passage_embeddings WHERE workspace_id = :ws AND source_id = :source)"
            ),
            {"ws": world.workspace_id, "source": world.active_source_id},
        ).one()
        assert before[0] > 0 and before[1] > 0

        conn.execute(
            text(
                "UPDATE public.sources SET status = 'revoked', is_withdrawn = true "
                "WHERE workspace_id = :ws AND id = :source"
            ),
            {"ws": world.workspace_id, "source": world.active_source_id},
        )
        deleted_passages = conn.execute(
            text("SELECT public.purge_revoked_source_passages(:ws, :source)"),
            {"ws": world.workspace_id, "source": world.active_source_id},
        ).scalar_one()
        assert deleted_passages == before[0]

    with world.admin_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE vera_test_owner"))
        remaining = conn.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM public.source_passages WHERE workspace_id = :ws AND source_id = :source), "
                "(SELECT count(*) FROM public.passage_embeddings WHERE workspace_id = :ws AND source_id = :source)"
            ),
            {"ws": world.workspace_id, "source": world.active_source_id},
        ).one()
        assert remaining == (0, 0)


@pytest.mark.pg
def test_pg_b04_index_publication_rolls_back_partial_insert_and_activation(b04_pg_world):
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
    from app.storage.embeddings import index_application_passages

    world = b04_pg_world
    client = DeterministicFakeEmbeddingClient()
    with world.admin_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE vera_test_owner"))
        active_before = conn.execute(
            text(
                "SELECT index_version, count(1) FROM public.passage_embeddings "
                "WHERE workspace_id = :ws AND application_id = :app AND is_active IS TRUE "
                "GROUP BY index_version ORDER BY index_version"
            ),
            {"ws": world.workspace_id, "app": world.app_id},
        ).all()
        assert len(active_before) == 1

        class _FailSecondInsert:
            def __init__(self, connection):
                self.connection = connection
                self.inserts = 0

            def begin_nested(self):
                return self.connection.begin_nested()

            def execute(self, statement, params=None):
                if str(statement).lstrip().startswith("INSERT INTO public.passage_embeddings"):
                    self.inserts += 1
                    if self.inserts == 2:
                        invalid_params = dict(params or {})
                        invalid_params["src_id"] = uuid.uuid4()
                        return self.connection.execute(statement, invalid_params)
                return self.connection.execute(statement, params or {})

        with pytest.raises(IntegrityError):
            index_application_passages(
                _FailSecondInsert(conn),
                workspace_id=world.workspace_id,
                application_id=world.app_id,
                embedding_client=client,
                index_version="b04.pg.failed-insert",
            )
        assert conn.execute(
            text("SELECT count(1) FROM public.passage_embeddings WHERE workspace_id = :ws AND index_version = 'b04.pg.failed-insert'"),
            {"ws": world.workspace_id},
        ).scalar_one() == 0
        assert conn.execute(
            text("SELECT index_version, count(1) FROM public.passage_embeddings WHERE workspace_id = :ws AND application_id = :app AND is_active IS TRUE GROUP BY index_version ORDER BY index_version"),
            {"ws": world.workspace_id, "app": world.app_id},
        ).all() == active_before

        class _FailActivation:
            def __init__(self, connection):
                self.connection = connection

            def begin_nested(self):
                return self.connection.begin_nested()

            def execute(self, statement, params=None):
                sql = str(statement).lstrip()
                if sql.startswith("UPDATE public.passage_embeddings") and "SET is_active = true" in sql:
                    # Raise a real PostgreSQL error after the deactivation update.
                    return self.connection.execute(text("SELECT 1 / 0"))
                return self.connection.execute(statement, params or {})

        with pytest.raises(DataError, match="division by zero"):
            index_application_passages(
                _FailActivation(conn),
                workspace_id=world.workspace_id,
                application_id=world.app_id,
                embedding_client=client,
                index_version="b04.pg.failed-activation",
            )
        assert conn.execute(
            text("SELECT count(1) FROM public.passage_embeddings WHERE workspace_id = :ws AND index_version = 'b04.pg.failed-activation'"),
            {"ws": world.workspace_id},
        ).scalar_one() == 0
        assert conn.execute(
            text("SELECT index_version, count(1) FROM public.passage_embeddings WHERE workspace_id = :ws AND application_id = :app AND is_active IS TRUE GROUP BY index_version ORDER BY index_version"),
            {"ws": world.workspace_id, "app": world.app_id},
        ).all() == active_before


@pytest.mark.pg
def test_pg_b04_concurrent_indexing_serializes_application_publication(b04_pg_world):
    """Concurrent indexers for one app must not overlap or leave multiple active snapshots."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock
    from time import sleep

    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
    from app.storage.embeddings import index_application_passages

    world = b04_pg_world
    delegate = DeterministicFakeEmbeddingClient()
    starts = Barrier(2)
    guard = Lock()
    active_calls = 0
    max_active_calls = 0

    class _TrackingClient:
        dimensions = delegate.dimensions
        model_name = delegate.model_name

        def embed_texts(self, texts):
            nonlocal active_calls, max_active_calls
            with guard:
                active_calls += 1
                max_active_calls = max(max_active_calls, active_calls)
            try:
                # Give a second unguarded indexer time to enter its embedding call.
                sleep(0.1)
                return delegate.embed_texts(texts)
            finally:
                with guard:
                    active_calls -= 1

    client = _TrackingClient()

    def _index(index_version):
        with world.admin_engine.connect() as conn:
            with conn.begin():
                conn.execute(text("SET LOCAL ROLE vera_test_owner"))
                starts.wait(timeout=10)
                return index_application_passages(
                    conn,
                    workspace_id=world.workspace_id,
                    application_id=world.app_id,
                    embedding_client=client,
                    index_version=index_version,
                )

    versions = ("b04.pg.concurrent-a", "b04.pg.concurrent-b")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_index, versions))

    assert all(result.activated for result in results)
    assert max_active_calls == 1

    with world.admin_engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE vera_test_owner"))
        active_versions = conn.execute(
            text(
                "SELECT index_version, count(*) FROM public.passage_embeddings "
                "WHERE workspace_id = :ws AND application_id = :app AND is_active IS TRUE "
                "GROUP BY index_version"
            ),
            {"ws": world.workspace_id, "app": world.app_id},
        ).all()
        eligible_passages = conn.execute(
            text(
                "SELECT count(*) FROM public.source_passages sp "
                "JOIN public.sources s ON s.workspace_id = sp.workspace_id "
                "AND s.job_id = sp.job_id AND s.id = sp.source_id "
                "JOIN public.source_versions sv ON sv.workspace_id = sp.workspace_id "
                "AND sv.job_id = sp.job_id AND sv.id = sp.source_version_id "
                "WHERE sp.workspace_id = :ws AND sp.application_id = :app "
                "AND s.status = 'active' AND s.is_withdrawn IS FALSE "
                "AND sv.version = s.current_version AND sv.processing_state = 'chunked'"
            ),
            {"ws": world.workspace_id, "app": world.app_id},
        ).scalar_one()

    assert len(active_versions) == 1
    assert active_versions[0][1] == eligible_passages
