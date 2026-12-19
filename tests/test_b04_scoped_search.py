"""B04-T3 TDD tests for pre-ranking authorization scope, scoped lexical FTS, and scoped pgvector search."""

from __future__ import annotations

import uuid

import pytest

from app.retrieval.contracts import RetrievalQuery, RetrievalScope


def _make_query(skill: str = "PostgreSQL") -> RetrievalQuery:
    return RetrievalQuery(
        query_text="Has the candidate operated PostgreSQL backups and pgvector indexing in production?",
        skill=skill,
        aliases=("replication", "vacuum"),
    )


def test_resolve_authorized_scope_rejects_mixed_or_unauthorized_applications_as_whole():
    from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    uid = uuid.uuid4()
    app_ok = uuid.uuid4()
    app_bad = uuid.uuid4()
    src_active = uuid.uuid4()
    sv_id = uuid.uuid4()

    class _FakeRes:
        def __init__(self, rows):
            self._rows = list(rows)

        def one_or_none(self):
            return self._rows[0] if self._rows else None

        def all(self):
            return list(self._rows)

    class _MixedConn:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "set_config('app.current_" in sql or sql.startswith("RESET "):
                return _FakeRes([])
            if "FROM public.workspace_memberships" in sql:
                return _FakeRes([("recruiter", 3, True)])
            if "FROM public.jobs" in sql:
                return _FakeRes([(job_id, False)])
            if "FROM public.job_grants" in sql:
                return _FakeRes([])
            if "FROM public.applications" in sql:
                # Only app_ok exists in (ws_id, job_id); app_bad does not!
                return _FakeRes([(app_ok,)])
            if "FROM public.sources" in sql:
                return _FakeRes([(src_active, app_ok, sv_id)])
            raise AssertionError(f"Unexpected SQL: {sql}")

    # Mixed [app_ok, app_bad] MUST fail as a whole before any ranking happens
    with pytest.raises(RetrievalScopeError, match="unauthorized|scope|application|outside"):
        resolve_authorized_retrieval_scope(
            _MixedConn(),
            workspace_id=ws_id,
            job_id=job_id,
            application_ids=[app_ok, app_bad],
            user_id=uid,
            expected_permission_revision=3,
        )

    # Single authorized app returns exact active scope
    scope = resolve_authorized_retrieval_scope(
        _MixedConn(),
        workspace_id=ws_id,
        job_id=job_id,
        application_ids=[app_ok],
        user_id=uid,
        expected_permission_revision=3,
    )
    assert scope.workspace_id == ws_id
    assert scope.job_id == job_id
    assert scope.application_ids == (app_ok,)
    assert scope.source_ids == (src_active,)
    assert scope.source_version_ids == (sv_id,)
    assert scope.actor_user_id == uid
    assert scope.permission_revision == 3


def test_resolve_authorized_scope_rejects_restricted_job_without_grant_and_stale_perm_rev():
    from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    uid = uuid.uuid4()
    app_ok = uuid.uuid4()

    class _FakeRes:
        def __init__(self, rows):
            self._rows = list(rows)

        def one_or_none(self):
            return self._rows[0] if self._rows else None

        def all(self):
            return list(self._rows)

    class _RestrictedConn:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "set_config('app.current_" in sql or sql.startswith("RESET "):
                return _FakeRes([])
            if "FROM public.workspace_memberships" in sql:
                return _FakeRes([("owner", 5, True)])
            if "FROM public.jobs" in sql:
                return _FakeRes([(job_id, True)])  # is_restricted=True
            if "FROM public.job_grants" in sql:
                return _FakeRes([])  # Even owner has no job_grant!
            raise AssertionError(f"Unexpected SQL: {sql}")

    with pytest.raises(RetrievalScopeError):
        resolve_authorized_retrieval_scope(
            _RestrictedConn(),
            workspace_id=ws_id,
            job_id=job_id,
            application_ids=[app_ok],
            user_id=uid,
            expected_permission_revision=4,  # stale
        )

    with pytest.raises(RetrievalScopeError):
        resolve_authorized_retrieval_scope(
            _RestrictedConn(),
            workspace_id=ws_id,
            job_id=job_id,
            application_ids=[app_ok],
            user_id=uid,
            expected_permission_revision=5,
        )


def test_lexical_search_expands_aliases_applies_scope_prefilter_and_caps_at_12():
    from app.retrieval.lexical import (
        build_postgres_tsquery_text,
        expand_lexical_terms,
        search_lexical_memory,
        search_lexical_postgres,
    )

    query = _make_query("PostgreSQL")
    terms = expand_lexical_terms(query)
    assert "postgres" in terms
    assert "psql" in terms
    tsq = build_postgres_tsquery_text(query)
    assert "postgres" in tsq and " | " in tsq

    ws_id = uuid.uuid4()
    other_ws = uuid.uuid4()
    job_id = uuid.uuid4()
    uid = uuid.uuid4()
    app_id = uuid.uuid4()
    other_app = uuid.uuid4()
    src_active = uuid.uuid4()
    src_revoked = uuid.uuid4()
    sv_id = uuid.uuid4()

    scope = RetrievalScope(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=None,
        application_ids=(app_id,),
        source_ids=(src_active,),
        source_version_ids=(sv_id,),
        actor_user_id=uid,
        permission_revision=1,
        is_restricted=False,
    )

    passages = []
    # 15 valid passages matching query in active source
    for idx in range(15):
        passages.append(
            {
                "id": uuid.uuid4(),
                "workspace_id": ws_id,
                "job_id": job_id,
                "application_id": app_id,
                "source_id": src_active,
                "source_version_id": sv_id,
                "passage_index": idx,
                "section_name": "Experience",
                "redacted_text": f"Managed PostgreSQL replication and backup #{idx} in production.",
                "status": "active",
                "is_withdrawn": False,
                "processing_state": "chunked",
            }
        )
    # Revoked source passage with super-high keyword density MUST be excluded before ranking
    passages.append(
        {
            "id": uuid.uuid4(),
            "workspace_id": ws_id,
            "job_id": job_id,
            "application_id": app_id,
            "source_id": src_revoked,
            "source_version_id": sv_id,
            "passage_index": 99,
            "section_name": "PostgreSQL",
            "redacted_text": "PostgreSQL PostgreSQL PostgreSQL postgres psql replication vacuum!",
            "status": "revoked",
            "is_withdrawn": False,
            "processing_state": "chunked",
        }
    )
    # Cross-workspace & cross-application noise
    passages.append(
        {
            "id": uuid.uuid4(),
            "workspace_id": other_ws,
            "job_id": job_id,
            "application_id": app_id,
            "source_id": src_active,
            "source_version_id": sv_id,
            "passage_index": 100,
            "section_name": "Experience",
            "redacted_text": "PostgreSQL postgres replication expert.",
            "status": "active",
            "is_withdrawn": False,
            "processing_state": "chunked",
        }
    )
    passages.append(
        {
            "id": uuid.uuid4(),
            "workspace_id": ws_id,
            "job_id": job_id,
            "application_id": other_app,
            "source_id": src_active,
            "source_version_id": sv_id,
            "passage_index": 101,
            "section_name": "Experience",
            "redacted_text": "PostgreSQL postgres replication expert.",
            "status": "active",
            "is_withdrawn": False,
            "processing_state": "chunked",
        }
    )

    hits = search_lexical_memory(passages, scope=scope, query=query)
    assert len(hits) == 12
    assert all(h.application_id == app_id for h in hits)
    assert all(h.source_id == src_active for h in hits)
    assert all(h.retriever == "lexical" for h in hits)
    assert [h.rank for h in hits] == list(range(1, 13))

    # Also verify PostgreSQL query helper binds scope filters and limit <= 12
    recorded = []

    class _PgLexConn:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            recorded.append((sql, dict(params or {})))

            class _R:
                def all(self_inner):
                    return [
                        (
                            passages[0]["id"],
                            src_active,
                            sv_id,
                            app_id,
                            0,
                            passages[0]["redacted_text"],
                            "Experience",
                            "experience",
                            1,
                            0,
                            0,
                            0,
                            len(passages[0]["redacted_text"]),
                            "resume",
                            1,
                            "b03.chunk.v1",
                            "a" * 64,
                            0.95,
                        )
                    ]

            return _R()

    pg_hits = search_lexical_postgres(_PgLexConn(), scope=scope, query=query)
    assert len(pg_hits) == 1
    sql_text, sql_params = recorded[0]
    assert "sp.workspace_id = :ws_id" in sql_text
    assert "sp.job_id = :job_id" in sql_text
    assert "sp.application_id = :app_id" in sql_text
    assert "s.status = 'active'" in sql_text
    assert "s.is_withdrawn IS FALSE" in sql_text
    assert "ts_rank_cd" in sql_text
    assert sql_params["top_k"] == 12
