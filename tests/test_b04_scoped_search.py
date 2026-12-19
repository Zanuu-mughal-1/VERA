"""B04-T3 TDD tests for pre-ranking authorization scope, scoped lexical FTS, and scoped pgvector search."""

from __future__ import annotations

import uuid

import pytest

from app.retrieval.contracts import RetrievalScope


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
