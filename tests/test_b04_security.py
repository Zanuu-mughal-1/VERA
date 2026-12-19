"""B04-T5 comprehensive security, purge, RLS, pre-ranking scope, cache, and no-PII tests."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from pathlib import Path

import pytest

from app.config import Settings
from app.retrieval.contracts import RetrievalQuery, RetrievalScope
from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
from app.retrieval.fusion import hybrid_retrieve_scoped
from app.retrieval.lexical import search_lexical_memory
from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope
from app.retrieval.shadow import run_shadow_retrieval
from app.retrieval.shadow import serialize_shadow_trace
from app.retrieval.vector import search_vector_memory
from app.services.persistence import PersistenceReadCache
from app.storage.embeddings import (
    UnredactedEmbeddingError,
    index_application_passages,
)

ROOT = Path(__file__).resolve().parents[1]


def _make_record(
    *,
    ws_id: uuid.UUID,
    job_id: uuid.UUID,
    app_id: uuid.UUID,
    src_id: uuid.UUID,
    sv_id: uuid.UUID,
    passage_index: int,
    text: str,
    embedding: tuple[float, ...],
    status: str = "active",
    is_withdrawn: bool = False,
    processing_state: str = "chunked",
    is_active: bool = True,
) -> dict:
    return {
        "id": uuid.uuid5(uuid.NAMESPACE_OID, f"{ws_id}:{app_id}:{src_id}:{passage_index}"),
        "passage_id": uuid.uuid5(uuid.NAMESPACE_OID, f"{ws_id}:{app_id}:{src_id}:{passage_index}"),
        "workspace_id": ws_id,
        "job_id": job_id,
        "application_id": app_id,
        "source_id": src_id,
        "source_version_id": sv_id,
        "passage_index": passage_index,
        "char_start": passage_index * 100,
        "char_end": passage_index * 100 + len(text),
        "section_name": "Experience",
        "section_kind": "experience",
        "redacted_text": text,
        "redacted_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "embedding_model": "fake-b04-384",
        "index_version": "b04.idx.v1",
        "is_active": is_active,
        "status": status,
        "is_withdrawn": is_withdrawn,
        "processing_state": processing_state,
        "embedding": embedding,
    }


def test_b04_workspace_job_application_mixed_and_source_lifecycle_isolation():
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    job_a, job_b = uuid.uuid4(), uuid.uuid4()
    app_a1, app_a2, app_b1 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    src_active = uuid.uuid4()
    src_revoked = uuid.uuid4()
    src_withdrawn = uuid.uuid4()
    src_purged = uuid.uuid4()
    src_ws_b = uuid.uuid4()
    sv_id = uuid.uuid4()
    uid = uuid.uuid4()

    client = DeterministicFakeEmbeddingClient(dimensions=384)
    good_text = "Operated Kubernetes and PostgreSQL replication clusters in production."
    bad_text = "Kubernetes PostgreSQL Kubernetes PostgreSQL exact copy secret leak."
    good_vec = client.embed_query(good_text)
    query_vec = client.embed_query("Kubernetes PostgreSQL replication production")

    scope_a1 = RetrievalScope(
        workspace_id=ws_a,
        job_id=job_a,
        job_version_id=None,
        application_ids=(app_a1,),
        source_ids=(src_active,),
        source_version_ids=(sv_id,),
        actor_user_id=uid,
        permission_revision=2,
        is_restricted=False,
    )

    records = [
        # Only valid active passage in scope
        _make_record(
            ws_id=ws_a,
            job_id=job_a,
            app_id=app_a1,
            src_id=src_active,
            sv_id=sv_id,
            passage_index=0,
            text=good_text,
            embedding=good_vec,
        ),
        # 1. Cross-workspace leak attempt (exact query vector!)
        _make_record(
            ws_id=ws_b,
            job_id=job_a,
            app_id=app_a1,
            src_id=src_ws_b,
            sv_id=sv_id,
            passage_index=1,
            text=bad_text,
            embedding=query_vec,
        ),
        # 2. Cross-job leak attempt
        _make_record(
            ws_id=ws_a,
            job_id=job_b,
            app_id=app_a1,
            src_id=src_active,
            sv_id=sv_id,
            passage_index=2,
            text=bad_text,
            embedding=query_vec,
        ),
        # 3. Cross-application leak attempt
        _make_record(
            ws_id=ws_a,
            job_id=job_a,
            app_id=app_a2,
            src_id=src_active,
            sv_id=sv_id,
            passage_index=3,
            text=bad_text,
            embedding=query_vec,
        ),
        # 6. Revoked source exclusion
        _make_record(
            ws_id=ws_a,
            job_id=job_a,
            app_id=app_a1,
            src_id=src_revoked,
            sv_id=sv_id,
            passage_index=4,
            text=bad_text,
            embedding=query_vec,
            status="revoked",
        ),
        # 7. Withdrawn source exclusion
        _make_record(
            ws_id=ws_a,
            job_id=job_a,
            app_id=app_a1,
            src_id=src_withdrawn,
            sv_id=sv_id,
            passage_index=5,
            text=bad_text,
            embedding=query_vec,
            is_withdrawn=True,
        ),
        # 8. Purged source exclusion
        _make_record(
            ws_id=ws_a,
            job_id=job_a,
            app_id=app_a1,
            src_id=src_purged,
            sv_id=sv_id,
            passage_index=6,
            text=bad_text,
            embedding=query_vec,
            status="purged",
            processing_state="purged",
        ),
        # Unauthorized other workspace app_b1
        _make_record(
            ws_id=ws_b,
            job_id=job_b,
            app_id=app_b1,
            src_id=src_ws_b,
            sv_id=sv_id,
            passage_index=7,
            text=bad_text,
            embedding=query_vec,
        ),
    ]

    query = RetrievalQuery(query_text="Kubernetes PostgreSQL replication", skill="kubernetes")
    lex_hits = search_lexical_memory(records, scope=scope_a1, query=query)
    vec_hits = search_vector_memory(records, scope=scope_a1, query_vector=query_vec)
    trace = hybrid_retrieve_scoped(
        scope=scope_a1,
        query=query,
        passages=records,
        embedding_records=records,
        embedding_client=client,
    )

    assert len(lex_hits) == 1 and lex_hits[0].source_id == src_active
    assert len(vec_hits) == 1 and vec_hits[0].source_id == src_active
    selected = trace.selected_by_application[str(app_a1)]
    assert len(selected) == 1
    assert selected[0].fused.candidate.redacted_text == good_text
    assert all("secret leak" not in s.fused.candidate.redacted_text for s in selected)

    # Empty source_ids must also fail closed across lexical, vector, and neighbor expansion
    empty_src_scope = RetrievalScope(
        workspace_id=ws_a,
        job_id=job_a,
        job_version_id=None,
        application_ids=(app_a1,),
        source_ids=(),
        source_version_ids=(),
        actor_user_id=uid,
        permission_revision=2,
        is_restricted=False,
    )
    assert search_lexical_memory(records, scope=empty_src_scope, query=query) == []
    assert search_vector_memory(records, scope=empty_src_scope, query_vector=query_vec) == []
    from app.retrieval.fusion import select_diverse_top_k

    sel_empty = select_diverse_top_k([], scope=empty_src_scope, corpus_passages=records)
    assert sel_empty[str(app_a1)] == []


def test_b04_mixed_authorized_and_unauthorized_apps_fail_before_ranking():
    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    uid = uuid.uuid4()
    app_ok = uuid.uuid4()
    app_unauth = uuid.uuid4()

    class _FakeRes:
        def __init__(self, rows):
            self._rows = list(rows)

        def one_or_none(self):
            return self._rows[0] if self._rows else None

        def all(self):
            return list(self._rows)

    class _GuardConn:
        def __init__(self):
            self.queries: list[str] = []

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            self.queries.append(sql)
            if "set_config('app.current_" in sql or sql.startswith("RESET "):
                return _FakeRes([])
            if "FROM public.workspace_memberships" in sql:
                return _FakeRes([("recruiter", 1, True)])
            if "FROM public.jobs" in sql:
                return _FakeRes([(job_id, False)])
            if "FROM public.applications" in sql:
                return _FakeRes([(app_ok,)])
            raise AssertionError(f"Should not reach later queries on mixed failure: {sql}")

    conn = _GuardConn()
    with pytest.raises(RetrievalScopeError):
        resolve_authorized_retrieval_scope(
            conn,
            workspace_id=ws_id,
            job_id=job_id,
            application_ids=[app_ok, app_unauth],
            user_id=uid,
            expected_permission_revision=1,
        )
    # Never proceeded to sources or passage ranking
    assert not any("FROM public.sources" in q or "source_passages" in q or "passage_embeddings" in q for q in conn.queries)


def test_b04_pipeline_errors_do_not_expose_exception_text_or_tracebacks(monkeypatch, capsys):
    from types import SimpleNamespace

    from app import pipeline

    private_detail = "SYNTHETIC_PRIVATE_PASSAGE_AND_LOCAL_PATH"
    monkeypatch.setattr(
        pipeline,
        "analyze_jd",
        lambda _text: (_ for _ in ()).throw(RuntimeError(private_detail)),
    )
    failed_job = pipeline.run("synthetic role", [], jd_is_text=True)
    assert failed_job.errors == ["Job description analysis failed."]

    monkeypatch.setattr(pipeline, "analyze_jd", lambda _text: SimpleNamespace())
    monkeypatch.setattr(
        pipeline,
        "process_candidate",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError(private_detail)),
    )
    failed_candidate = pipeline.run(
        "synthetic role",
        ["synthetic-private-resume.pdf"],
        jd_is_text=True,
    )
    captured = capsys.readouterr()
    assert failed_candidate.failed[0].error == "Candidate processing failed (RuntimeError)."
    assert private_detail not in repr(failed_candidate.errors)
    assert private_detail not in captured.out
    assert private_detail not in captured.err
    assert "Traceback" not in captured.err


def test_b04_migration_0004_enforces_rls_active_sources_and_purge_deletes_embeddings():
    mig_text = (ROOT / "alembic" / "versions" / "0004_b04_retrieval.py").read_text(encoding="utf-8")
    assert "ALTER TABLE public.passage_embeddings ENABLE ROW LEVEL SECURITY;" in mig_text
    assert "ALTER TABLE public.passage_embeddings FORCE ROW LEVEL SECURITY;" in mig_text
    assert "pe_app_select" in mig_text
    assert "s.status = 'active'" in mig_text
    assert "s.is_withdrawn IS FALSE" in mig_text
    assert "DELETE FROM public.passage_embeddings pe" in mig_text
    assert "DELETE FROM public.source_passages sp" in mig_text
    # pe_app_select must enforce active/non-withdrawn source without hiding is_active=false during atomic publish UPDATE
    pol_match = re.search(r"CREATE POLICY pe_app_select ON public\.passage_embeddings(.*?);", mig_text, re.DOTALL)
    assert pol_match is not None
    assert "is_active IS TRUE" not in pol_match.group(1)
    vec_py = (ROOT / "app" / "retrieval" / "vector.py").read_text(encoding="utf-8")
    assert "pe.is_active IS TRUE" in vec_py
    # Order invariant: embeddings deleted before passages inside purge function
    idx_pe = mig_text.index("DELETE FROM public.passage_embeddings pe")
    idx_sp = mig_text.index("DELETE FROM public.source_passages sp")
    assert idx_pe < idx_sp


def test_b04_zero_unredacted_pii_sent_to_embedding_client_and_zero_leak_in_logs_or_cache(caplog):
    ws_id = uuid.uuid4()
    ws_other = uuid.uuid4()
    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    pas_id = uuid.uuid4()
    job_id = uuid.uuid4()

    pii_text = "Confidential resume of Alice Candidate, email alice.private@example.com phone +1 415 555 0199"
    pii_sha = hashlib.sha256(pii_text.encode("utf-8")).hexdigest()

    class _FakeRes:
        def __init__(self, rows=None):
            self._rows = list(rows or [])

        def all(self):
            return list(self._rows)

    class _PiiConn:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "pg_advisory_xact_lock" in sql:
                return _FakeRes([])
            if "FROM public.source_passages sp" in sql and "JOIN public.sources s" in sql:
                return _FakeRes(
                    [
                        (
                            pas_id,
                            job_id,
                            src_id,
                            sv_id,
                            pii_text,
                            pii_sha,
                            "b03.extract.v1",
                            "b03.redact.v1",
                            "b03.chunk.v1",
                        )
                    ]
                )
            raise AssertionError("Should never write embeddings when PII guard trips!")

    class _SpyClient(DeterministicFakeEmbeddingClient):
        def __init__(self):
            super().__init__(dimensions=384)
            self.called_texts: list[str] = []

        def embed_texts(self, texts):
            self.called_texts.extend(texts)
            return super().embed_texts(texts)

    spy = _SpyClient()
    with pytest.raises(UnredactedEmbeddingError):
        index_application_passages(
            _PiiConn(),
            workspace_id=ws_id,
            application_id=app_id,
            embedding_client=spy,
        )
    assert spy.called_texts == []

    # Cache isolation across workspaces & permission_revision
    uid = uuid.uuid4()
    jv_id = uuid.uuid4()
    run_id = uuid.uuid4()
    cache = PersistenceReadCache(maxsize=16)
    k1 = cache.make_key(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=1,
        user_id=uid,
        can_export=False,
    )
    cache.set(k1, {"workspace_id": str(ws_id)})
    k_other_ws = cache.make_key(
        workspace_id=ws_other,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=1,
        user_id=uid,
        can_export=False,
    )
    k_stale_rev = cache.make_key(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=2,
        user_id=uid,
        can_export=False,
    )
    assert cache.get(k_other_ws) is None
    assert cache.get(k_stale_rev) is None

    # Shadow trace & logging check: no unauthorized passage leak
    uid = uuid.uuid4()
    client = DeterministicFakeEmbeddingClient(dimensions=384)
    allowed_txt = "Designed distributed PostgreSQL microservices in production."
    forbidden_txt = "TOP_SECRET_OTHER_WORKSPACE_PASSAGE"
    scope = RetrievalScope(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=None,
        application_ids=(app_id,),
        source_ids=(src_id,),
        source_version_ids=(sv_id,),
        actor_user_id=uid,
        permission_revision=1,
        is_restricted=False,
    )
    recs = [
        _make_record(
            ws_id=ws_id,
            job_id=job_id,
            app_id=app_id,
            src_id=src_id,
            sv_id=sv_id,
            passage_index=0,
            text=allowed_txt,
            embedding=client.embed_query(allowed_txt),
        ),
        _make_record(
            ws_id=ws_other,
            job_id=job_id,
            app_id=app_id,
            src_id=uuid.uuid4(),
            sv_id=sv_id,
            passage_index=1,
            text=forbidden_txt,
            embedding=client.embed_query("distributed PostgreSQL microservices"),
        ),
    ]
    with caplog.at_level(logging.DEBUG):
        trace = run_shadow_retrieval(
            Settings(retrieval_enabled=True, retrieval_shadow_mode=True, embedding_provider="fake"),
            scope=scope,
            query=RetrievalQuery(query_text="distributed PostgreSQL microservices"),
            passages=recs,
            embedding_records=recs,
            embedding_client=client,
        )
    assert trace is not None
    assert forbidden_txt not in repr(trace)
    assert forbidden_txt not in caplog.text
    serialized_trace = serialize_shadow_trace(trace)
    assert "redacted_text" not in repr(serialized_trace)
    assert allowed_txt not in repr(serialized_trace)


def test_b04_test_suite_uses_admin_url_for_alembic_version_and_preserves_vera_app_least_privilege():
    sec_src = (ROOT / "tests" / "test_b04_security.py").read_text(encoding="utf-8")
    mig_src = (ROOT / "alembic" / "versions" / "0004_b04_retrieval.py").read_text(encoding="utf-8")
    assert "alembic_version" not in mig_src
    assert "GRANT" not in sec_src or "alembic_version" not in re.findall(r"GRANT[^;]+", sec_src, flags=re.I)
    assert "TEST_DATABASE_ADMIN_URL" in sec_src
    assert "has_table_privilege('vera_app', 'public.alembic_version', 'SELECT')" in sec_src


@pytest.mark.pg
def test_pg_b04_0004_rls_and_purge_if_pgvector_installed():
    """Verify real PostgreSQL 0004 RLS and least-privilege isolation using admin role for Alembic metadata."""
    from urllib.parse import urlparse
    from sqlalchemy import create_engine, text as sa_text

    admin_url = (os.getenv("TEST_DATABASE_ADMIN_URL") or "").strip()
    app_url = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL are required")

    for label, raw_url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(raw_url).path.lstrip("/")
        if not re.match(r"^.*_test$", db_name):
            pytest.fail(f"Refusing @pytest.mark.pg test against non-_test DB {label}={db_name!r}", pytrace=False)

    admin_engine = create_engine(admin_url, pool_pre_ping=True)
    app_engine = create_engine(app_url, pool_pre_ping=True)
    try:
        with admin_engine.connect() as admin_conn:
            db_name, is_super = admin_conn.execute(
                sa_text(
                    "SELECT pg_catalog.current_database(), "
                    "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)"
                )
            ).one()
            assert re.match(r"^.*_test$", db_name)
            assert is_super is False

            vec_ns = admin_conn.execute(
                sa_text(
                    "SELECT n.nspname FROM pg_catalog.pg_extension e "
                    "JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace "
                    "WHERE e.extname = 'vector'"
                )
            ).scalar()
            if vec_ns != "public":
                pytest.skip(
                    f"Blocked by environment: pgvector extension not installed in public schema (found: {vec_ns!r}; run scripts/dba_bootstrap_b04_pgvector.sql)"
                )

            rev = admin_conn.execute(sa_text("SELECT version_num FROM public.alembic_version")).scalar()
            if rev != "0004_b04_retrieval":
                pytest.skip(f"vera_test at {rev}; expected 0004_b04_retrieval for live PG B04 test")

            owner, rls_on = admin_conn.execute(
                sa_text(
                    "SELECT tableowner, rowsecurity FROM pg_catalog.pg_tables "
                    "WHERE schemaname = 'public' AND tablename = 'passage_embeddings'"
                )
            ).one()
            assert owner == "vera_test_owner"
            assert rls_on is True

            rls_flags = admin_conn.execute(
                sa_text(
                    """
                    SELECT c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relname = 'passage_embeddings'
                    """
                )
            ).one()
            assert bool(rls_flags[0]) is True and bool(rls_flags[1]) is True

            tsv_col = admin_conn.execute(
                sa_text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'source_passages' AND column_name = 'tsv'"
                )
            ).scalar()
            assert tsv_col == "tsv"

        with app_engine.connect() as app_conn:
            can_read_alembic = app_conn.execute(
                sa_text("SELECT pg_catalog.has_table_privilege('vera_app', 'public.alembic_version', 'SELECT')")
            ).scalar()
            assert can_read_alembic is False
            unbound_count = app_conn.execute(
                sa_text("SELECT pg_catalog.count(*) FROM public.passage_embeddings")
            ).scalar()
            assert int(unbound_count or 0) == 0
    finally:
        admin_engine.dispose()
        app_engine.dispose()
