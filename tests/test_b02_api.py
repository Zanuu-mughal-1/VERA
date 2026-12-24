"""B02-T7 tests: Versioned Workspace API (/api/v1/...), Minimal Pilot Auth integration,
writer-role draft guards, expected_version 409, idempotent runs, upload bounds, top_n
presentation, signed cursor pagination, export permissions, permission_revision invalidation,
error contract, and legacy B01 preservation.
"""

from __future__ import annotations

import io
import os
import re
import secrets
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest
from flask import Flask

from app.api.v1 import MAX_BATCH_FILES, MAX_UPLOAD_BYTES, _READ_CACHE, decode_app_cursor, encode_app_cursor, v1_bp
from app.auth.sessions import SESSION_COOKIE_NAME, SESSION_TTL_SECONDS, dispose_auth_engines
from app.config import Settings, get_settings

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _csprng() -> str:
    return secrets.token_urlsafe(32)


def _make_pdf_bytes(text_body: str = "Senior Python Engineer with 6 years production PostgreSQL experience.") -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text_body)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(text_body: str) -> bytes:
    from docx import Document

    doc = Document()
    for para in text_body.splitlines():
        if para.strip():
            doc.add_paragraph(para.strip())
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _require_pg_api_urls() -> tuple[str, str]:
    from dotenv import load_dotenv

    load_dotenv()
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL", "").strip()
    app_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL / TEST_DATABASE_URL not configured; live PG verification pending")

    for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (os.environ.get(forbidden_key) or "").strip()
        if forbidden_val and app_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_URL must not alias {forbidden_key}", pytrace=False)
        if forbidden_val and admin_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}", pytrace=False)

    for label, url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg on non-_test DB for {label}: {db_name!r}", pytrace=False)
    return admin_url, app_url


def _assert_error_envelope(resp, expected_status: int, expected_code: str | None = None) -> dict:
    assert resp.status_code == expected_status
    body = resp.get_json()
    assert isinstance(body, dict) and isinstance(body.get("error"), dict)
    err = body["error"]
    assert {"code", "message", "retryable", "trace_id"} <= set(err.keys())
    assert isinstance(err["trace_id"], str) and err["trace_id"].startswith("tr_")
    assert isinstance(err["retryable"], bool)
    if expected_code is not None:
        assert err["code"] == expected_code
    return err


# ---------------------------------------------------------------------------
# Offline Flask Client & Security Contract Tests
# ---------------------------------------------------------------------------


def test_weak_or_missing_secrets_fail_closed_503_and_block_standalone_reviews(monkeypatch):
    from frontend.web_app import app as web_app

    client = web_app.test_client()

    # 1. Missing DATABASE_URL / secrets -> all /api/v1/* routes fail closed 503
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SESSION_SECRET_KEY", "")
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", "")
    get_settings(refresh=True)

    for method, path in (
        ("POST", "/api/v1/auth/login"),
        ("GET", "/api/v1/workspaces"),
        ("GET", "/api/v1/jobs"),
        ("GET", f"/api/v1/runs/{uuid.uuid4()}"),
    ):
        resp = client.open(path, method=method, json={})
        _assert_error_envelope(resp, 503, "AUTH_UNAVAILABLE")

    # 2. Weak / placeholder / duplicate secrets -> fail closed 503
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    same_key = _csprng()
    for bad_sec, bad_rl in (
        ("short-key", _csprng()),
        ("a" * 40, _csprng()),
        ("changeme-" + _csprng(), _csprng()),
        (same_key, same_key),
    ):
        monkeypatch.setenv("SESSION_SECRET_KEY", bad_sec)
        monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", bad_rl)
        get_settings(refresh=True)
        resp = client.get("/api/v1/workspaces")
        _assert_error_envelope(resp, 503, "AUTH_UNAVAILABLE")

    assert client.get("/api/config").get_json()["configured"] is False
    assert client.get("/api/sample-jd").status_code == 410
    assert client.post("/api/evaluate", data={"provider": "mock"}).status_code == 410


def test_unauthenticated_v1_requests_require_session_and_reject_forged_cookies(monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    for method, path in (
        ("GET", "/api/v1/workspaces"),
        ("GET", "/api/v1/jobs"),
        ("POST", "/api/v1/jobs"),
        ("POST", f"/api/v1/jobs/{uuid.uuid4()}/versions"),
        ("POST", f"/api/v1/jobs/{uuid.uuid4()}/approve"),
        ("POST", f"/api/v1/jobs/{uuid.uuid4()}/runs"),
        ("GET", f"/api/v1/runs/{uuid.uuid4()}"),
        ("GET", f"/api/v1/jobs/{uuid.uuid4()}/applications"),
        ("GET", f"/api/v1/runs/{uuid.uuid4()}/export"),
    ):
        resp = client.open(path, method=method)
        _assert_error_envelope(resp, 401, "UNAUTHENTICATED")

    # Client-supplied X-User-Id / X-Workspace-Id headers cannot bypass auth
    client.set_cookie(SESSION_COOKIE_NAME, "forged-client-token")
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: None, raising=False)
    forged_resp = client.get(
        "/api/v1/jobs",
        headers={"X-User-Id": str(uuid.uuid4()), "X-Workspace-Id": str(uuid.uuid4())},
    )
    _assert_error_envelope(forged_resp, 401, "UNAUTHENTICATED")


def test_upload_over_50mb_rejected_with_413_error_envelope(monkeypatch):
    from app.auth.sessions import SessionIdentity
    from datetime import datetime, timezone

    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    csrf = _csprng()
    monkeypatch.setattr(
        "app.auth.lookup_session",
        lambda *_a, **_kw: SessionIdentity(
            user_id=uuid.uuid4(),
            email="u@example.com",
            active_workspace_id=uuid.uuid4(),
            csrf_token=csrf,
            expires_at=datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc),
            permission_revision=1,
            workspace_role="owner",
        ),
    )
    client.set_cookie(SESSION_COOKIE_NAME, "dummy-token")
    oversized = client.post(
        f"/api/v1/jobs/{uuid.uuid4()}/runs",
        data={
            "job_version_id": str(uuid.uuid4()),
            "idempotency_key": "too-big",
            "resumes": (io.BytesIO(b"x" * (MAX_UPLOAD_BYTES + 1024)), "big.pdf"),
        },
        headers={"X-CSRF-Token": csrf},
    )
    _assert_error_envelope(oversized, 413, "PAYLOAD_TOO_LARGE")


def test_integrity_protected_cursor_roundtrip_and_tamper_rejection():
    s = Settings(
        database_url="postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
        session_secret_key=_csprng(),
        rate_limit_hmac_key=_csprng(),
    )
    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    app_id = uuid.uuid4()
    cursor = encode_app_cursor(
        workspace_id=ws_id,
        job_id=job_id,
        created_at_iso="2026-12-16T12:00:00+00:00",
        app_id=app_id,
        filters_digest="abc",
        settings=s,
    )
    decoded = decode_app_cursor(
        cursor,
        workspace_id=ws_id,
        job_id=job_id,
        filters_digest="abc",
        settings=s,
    )
    assert decoded[1] == app_id

    # Tampered character, wrong job_id, or changed filters reject cleanly
    tampered = ("A" if cursor[0] != "A" else "B") + cursor[1:]
    with pytest.raises(ValueError):
        decode_app_cursor(tampered, workspace_id=ws_id, job_id=job_id, filters_digest="abc", settings=s)
    with pytest.raises(ValueError):
        decode_app_cursor(cursor, workspace_id=ws_id, job_id=uuid.uuid4(), filters_digest="abc", settings=s)
    with pytest.raises(ValueError):
        decode_app_cursor(cursor, workspace_id=ws_id, job_id=job_id, filters_digest="xyz", settings=s)


def test_terminal_only_read_cache_skips_queued_and_running_statuses():
    from app.api.v1 import _READ_CACHE, _TERMINAL_READ_CACHE, _TerminalOnlyReadCache
    from app.services.persistence import PersistenceReadCache

    backing = PersistenceReadCache(maxsize=16)
    cache = _TerminalOnlyReadCache(backing)
    assert isinstance(cache, PersistenceReadCache)
    assert isinstance(_TERMINAL_READ_CACHE, PersistenceReadCache)

    k_args = dict(
        workspace_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        job_version_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        permission_revision=1,
        user_id=uuid.uuid4(),
        can_export=False,
    )
    assert cache.make_key(**k_args) == PersistenceReadCache.make_key(**k_args)

    cache.set(("run", "q1"), {"status": "queued", "candidates": []})
    cache.set(("run", "r1"), {"status": "running", "candidates": []})
    assert cache.get(("run", "q1")) is None
    assert cache.get(("run", "r1")) is None
    assert len(backing._store) == 0

    # Even if a non-terminal entry somehow existed in backing store, get() must ignore it.
    backing.set(("run", "stale"), {"status": "queued", "candidates": []})
    assert cache.get(("run", "stale")) is None

    for term_status in ("completed", "partial", "failed"):
        key = ("run", term_status)
        payload = {"status": term_status, "candidates": [{"candidate": "x"}]}
        cache.set(key, payload)
        assert cache.get(key) == payload
    assert len(backing._store) == 4
    cache.clear()
    assert len(backing._store) == 0
    _READ_CACHE.clear()


def test_strict_json_boolean_parsing_and_rejection_of_non_booleans(monkeypatch):
    from datetime import datetime, timezone
    from app.api.v1 import _parse_optional_json_bool
    from app.auth.rbac import PreGucGateResult, ValidationRbacError, WorkspaceContext
    from app.auth.sessions import SessionIdentity

    # Helper contract: native bools + documented defaults work; strings/ints/None fail loudly
    assert _parse_optional_json_bool({"flag": True}, "flag", default=False) is True
    assert _parse_optional_json_bool({"flag": False}, "flag", default=True) is False
    assert _parse_optional_json_bool({}, "flag", default=True) is True
    assert _parse_optional_json_bool({}, "flag", default=False) is False
    for bad_val in ("true", "false", "1", "0", 0, 1, None, [], {}):
        with pytest.raises(ValidationRbacError):
            _parse_optional_json_bool({"flag": bad_val}, "flag", default=False)

    # Endpoint-level checks: "false" / "true" / 0 / 1 / null MUST return 422 VALIDATION_ERROR
    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    csrf = _csprng()
    ident = SessionIdentity(
        user_id=uid,
        email="owner@example.com",
        active_workspace_id=ws_id,
        csrf_token=csrf,
        expires_at=datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc),
        permission_revision=1,
        workspace_role="owner",
    )
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: ident, raising=False)
    monkeypatch.setattr(
        "app.api.v1.verify_and_bind_workspace_context",
        lambda *_a, **_kw: PreGucGateResult(
            session=ident,
            workspace=WorkspaceContext(workspace_id=ws_id, role="owner", is_active=True, permission_revision=1),
            job_grant=None,
        ),
    )

    class _FakeRowResult:
        def __init__(self, row=None):
            self._row = row

        def one_or_none(self):
            return self._row

        def scalar_one_or_none(self):
            return self._row[0] if isinstance(self._row, tuple) else self._row

    class _FakeConn:
        def execute(self, stmt, _params=None):
            sql = str(stmt)
            if "FROM public.workspace_memberships" in sql:
                return _FakeRowResult(("viewer", True))
            if "SELECT id, title, status, is_restricted" in sql:
                return _FakeRowResult((job_id, "Role", "open", False, 1, None, None))
            if "SELECT is_restricted FROM public.jobs" in sql:
                return _FakeRowResult((False,))
            return _FakeRowResult(None)

    class _FakeBegin:
        def __enter__(self):
            return _FakeConn()

        def __exit__(self, *_args):
            return False

    class _FakeEngine:
        def begin(self):
            return _FakeBegin()

    monkeypatch.setattr("app.api.v1.get_auth_engine", lambda *_a, **_kw: _FakeEngine())
    client.set_cookie(SESSION_COOKIE_NAME, "valid-tok")
    headers = {"X-CSRF-Token": csrf}

    for bad_bool in ("false", "true", 0, 1, None):
        r_job_restr = client.post(
            "/api/v1/jobs",
            json={"title": "Role", "is_restricted": bad_bool},
            headers=headers,
        )
        _assert_error_envelope(r_job_restr, 422, "VALIDATION_ERROR")

        r_job_exp = client.post(
            "/api/v1/jobs",
            json={"title": "Role", "creator_can_export": bad_bool},
            headers=headers,
        )
        _assert_error_envelope(r_job_exp, 422, "VALIDATION_ERROR")

        r_patch_job = client.patch(
            f"/api/v1/jobs/{job_id}",
            json={"is_restricted": bad_bool},
            headers=headers,
        )
        _assert_error_envelope(r_patch_job, 422, "VALIDATION_ERROR")

        r_grant = client.post(
            f"/api/v1/jobs/{job_id}/grants",
            json={"user_id": str(uuid.uuid4()), "job_role": "job_viewer", "can_export": bad_bool},
            headers=headers,
        )
        _assert_error_envelope(r_grant, 422, "VALIDATION_ERROR")

        r_mem = client.patch(
            f"/api/v1/workspaces/{ws_id}/memberships/{uuid.uuid4()}",
            json={"is_active": bad_bool},
            headers=headers,
        )
        _assert_error_envelope(r_mem, 422, "VALIDATION_ERROR")


def test_list_job_grants_authorization_scoping_and_minimal_payload(monkeypatch):
    from datetime import datetime, timezone
    from app.auth.rbac import JobGrantContext, PreGucGateResult, WorkspaceContext
    from app.auth.sessions import SessionIdentity

    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    target_id = uuid.uuid4()
    csrf = _csprng()
    now_dt = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    state = {"ws_role": "owner", "is_restricted": False, "grant": None, "queries": []}

    ident = SessionIdentity(
        user_id=actor_id,
        email="owner@example.com",
        active_workspace_id=ws_id,
        csrf_token=csrf,
        expires_at=now_dt,
        permission_revision=3,
        workspace_role="owner",
    )
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: ident, raising=False)
    monkeypatch.setattr(
        "app.api.v1.verify_and_bind_workspace_context",
        lambda *_a, **_kw: PreGucGateResult(
            session=ident,
            workspace=WorkspaceContext(
                workspace_id=ws_id,
                role=state["ws_role"],
                is_active=True,
                permission_revision=3,
            ),
            job_grant=state["grant"],
        ),
    )

    class _FakeRows:
        def __init__(self, rows):
            self._rows = rows

        def one_or_none(self):
            return self._rows[0] if self._rows else None

        def scalar_one_or_none(self):
            return self._rows[0][0] if self._rows else None

        def all(self):
            return list(self._rows)

    class _FakeConn:
        def execute(self, stmt, params=None):
            sql = str(stmt)
            state["queries"].append((sql, dict(params or {})))
            if "SELECT is_restricted FROM public.jobs" in sql:
                return _FakeRows([(state["is_restricted"],)])
            if "FROM public.job_grants" in sql:
                assert params == {"ws_id": ws_id, "job_id": job_id}
                assert "WHERE workspace_id = :ws_id AND job_id = :job_id" in sql
                return _FakeRows(
                    [
                        (target_id, "hiring_manager", True, actor_id, now_dt, now_dt),
                    ]
                )
            return _FakeRows([])

    class _FakeBegin:
        def __enter__(self):
            return _FakeConn()

        def __exit__(self, *_args):
            return False

    class _FakeEngine:
        def begin(self):
            return _FakeBegin()

    monkeypatch.setattr("app.api.v1.get_auth_engine", lambda *_a, **_kw: _FakeEngine())
    client.set_cookie(SESSION_COOKIE_NAME, "valid-tok")

    # 1. Workspace owner/admin can list grants on an open job without a personal job grant.
    for role in ("owner", "admin"):
        state.update({"ws_role": role, "is_restricted": False, "grant": None, "queries": []})
        resp = client.get(f"/api/v1/jobs/{job_id}/grants")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body == {
            "workspace_id": str(ws_id),
            "job_id": str(job_id),
            "permission_revision": 3,
            "grants": [
                {
                    "user_id": str(target_id),
                    "job_role": "hiring_manager",
                    "can_export": True,
                    "granted_by": str(actor_id),
                    "created_at": now_dt.isoformat(),
                    "updated_at": now_dt.isoformat(),
                }
            ],
        }
        assert "email" not in body["grants"][0]
        assert "password" not in resp.get_data(as_text=True).lower()

    # 2. Hiring manager with job grant can list grants on a restricted job.
    state.update(
        {
            "ws_role": "viewer",
            "is_restricted": True,
            "grant": JobGrantContext(job_id=job_id, job_role="hiring_manager", can_export=False),
            "queries": [],
        }
    )
    hm_resp = client.get(f"/api/v1/jobs/{job_id}/grants")
    assert hm_resp.status_code == 200
    assert len(hm_resp.get_json()["grants"]) == 1

    # 3. Unauthorized viewer / recruiter cannot list grants on an open job (403).
    for unauth_role, grant_role in (("viewer", "job_viewer"), ("recruiter", "job_recruiter")):
        state.update(
            {
                "ws_role": unauth_role,
                "is_restricted": False,
                "grant": JobGrantContext(job_id=job_id, job_role=grant_role, can_export=False),
                "queries": [],
            }
        )
        denied = client.get(f"/api/v1/jobs/{job_id}/grants")
        _assert_error_envelope(denied, 403, "FORBIDDEN")

    # 4. Restricted job without grant returns 404 anti-enumeration (even for workspace owner).
    state.update({"ws_role": "owner", "is_restricted": True, "grant": None, "queries": []})
    missing = client.get(f"/api/v1/jobs/{job_id}/grants")
    _assert_error_envelope(missing, 404, "NOT_FOUND")

    # 5. Invalid job UUID rejected with 422.
    bad_id = client.get("/api/v1/jobs/not-a-uuid/grants")
    _assert_error_envelope(bad_id, 422, "VALIDATION_ERROR")


def test_list_job_runs_authorization_scoping_pagination_and_minimal_payload(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.auth.rbac import JobGrantContext, PreGucGateResult, WorkspaceContext
    from app.auth.sessions import SessionIdentity

    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    jv_id = uuid.uuid4()
    run_1 = uuid.uuid4()
    run_2 = uuid.uuid4()
    actor_id = uuid.uuid4()
    csrf = _csprng()
    t1 = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    t2 = t1 - timedelta(minutes=5)

    state = {"ws_role": "owner", "is_restricted": False, "grant": None, "rows": []}

    ident = SessionIdentity(
        user_id=actor_id,
        email="owner@example.com",
        active_workspace_id=ws_id,
        csrf_token=csrf,
        expires_at=t1,
        permission_revision=4,
        workspace_role="owner",
    )
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: ident, raising=False)
    monkeypatch.setattr(
        "app.api.v1.verify_and_bind_workspace_context",
        lambda *_a, **_kw: PreGucGateResult(
            session=ident,
            workspace=WorkspaceContext(
                workspace_id=ws_id,
                role=state["ws_role"],
                is_active=True,
                permission_revision=4,
            ),
            job_grant=state["grant"],
        ),
    )

    class _FakeRows:
        def __init__(self, rows):
            self._rows = rows

        def one_or_none(self):
            return self._rows[0] if self._rows else None

        def scalar_one_or_none(self):
            return self._rows[0][0] if self._rows else None

        def all(self):
            return list(self._rows)

    class _FakeConn:
        def execute(self, stmt, params=None):
            sql = str(stmt)
            if "SELECT is_restricted FROM public.jobs" in sql:
                return _FakeRows([(state["is_restricted"],)])
            if "FROM public.evaluation_runs" in sql:
                assert params["ws_id"] == ws_id
                assert params["job_id"] == job_id
                assert "workspace_id = :ws_id AND job_id = :job_id" in sql
                assert "ORDER BY created_at DESC, id DESC" in sql
                return _FakeRows(state["rows"])
            return _FakeRows([])

    class _FakeBegin:
        def __enter__(self):
            return _FakeConn()

        def __exit__(self, *_args):
            return False

    class _FakeEngine:
        def begin(self):
            return _FakeBegin()

    monkeypatch.setattr("app.api.v1.get_auth_engine", lambda *_a, **_kw: _FakeEngine())
    client.set_cookie(SESSION_COOKIE_NAME, "valid-tok")

    # 1. Lists runs with minimal payload and pagination cursor when limit + 1 rows returned
    state["rows"] = [
        (run_1, jv_id, "completed", "mock", "mock-heuristic", 3, 2, 1, t1, t1),
        (run_2, jv_id, "queued", "mock", "mock-heuristic", 1, 0, 0, t2, None),
    ]
    resp = client.get(f"/api/v1/jobs/{job_id}/runs?limit=1")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["workspace_id"] == str(ws_id)
    assert body["job_id"] == str(job_id)
    assert body["permission_revision"] == 4
    assert body["has_more"] is True
    assert isinstance(body["next_cursor"], str) and body["next_cursor"]
    assert len(body["runs"]) == 1
    assert body["runs"][0] == {
        "run_id": str(run_1),
        "job_version_id": str(jv_id),
        "status": "completed",
        "provider": "mock",
        "model": "mock-heuristic",
        "total_submitted": 3,
        "total_reviewed": 2,
        "failed_count": 1,
        "created_at": t1.isoformat(),
        "completed_at": t1.isoformat(),
        "status_url": f"/api/v1/runs/{run_1}",
    }
    raw_text = resp.get_data(as_text=True)
    for forbidden in ("idempotency_key", "request_fingerprint", "claim_token"):
        assert forbidden not in raw_text

    # 1b. Second page round-trip via returned cursor returns next run with has_more=False
    cursor_page1 = body["next_cursor"]
    state["rows"] = [
        (run_2, jv_id, "queued", "mock", "mock-heuristic", 1, 0, 0, t2, None),
    ]
    resp2 = client.get(f"/api/v1/jobs/{job_id}/runs?limit=1&cursor={cursor_page1}")
    assert resp2.status_code == 200
    body2 = resp2.get_json()
    assert body2["has_more"] is False
    assert body2["next_cursor"] is None
    assert [r["run_id"] for r in body2["runs"]] == [str(run_2)]
    assert body["runs"][0]["run_id"] != body2["runs"][0]["run_id"]

    # 2. Empty run history returns empty list cleanly
    state["rows"] = []
    empty_resp = client.get(f"/api/v1/jobs/{job_id}/runs")
    assert empty_resp.status_code == 200
    assert empty_resp.get_json()["runs"] == []
    assert empty_resp.get_json()["has_more"] is False
    assert empty_resp.get_json()["next_cursor"] is None

    # 3. Restricted job without grant returns 404 anti-enumeration
    state.update({"is_restricted": True, "grant": None})
    _assert_error_envelope(client.get(f"/api/v1/jobs/{job_id}/runs"), 404, "NOT_FOUND")

    # 4. Restricted job with valid grant succeeds
    state.update(
        {
            "is_restricted": True,
            "grant": JobGrantContext(job_id=job_id, job_role="job_viewer", can_export=False),
        }
    )
    assert client.get(f"/api/v1/jobs/{job_id}/runs").status_code == 200

    # 5. Invalid job_id, limit, and tampered cursor rejected with 422
    _assert_error_envelope(client.get("/api/v1/jobs/not-a-uuid/runs"), 422, "VALIDATION_ERROR")
    _assert_error_envelope(client.get(f"/api/v1/jobs/{job_id}/runs?limit=0"), 422, "VALIDATION_ERROR")
    _assert_error_envelope(client.get(f"/api/v1/jobs/{job_id}/runs?limit=101"), 422, "VALIDATION_ERROR")
    _assert_error_envelope(client.get(f"/api/v1/jobs/{job_id}/runs?cursor=tampered"), 422, "VALIDATION_ERROR")


def test_duplicate_file_batch_validation_and_storage_traversal_guards(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from app.auth.sessions import SessionIdentity
    from app.services.run_uploads import (
        RunStorageError,
        RunUploadIntegrityError,
        _resolve_safe_member_path,
        get_upload_root,
    )

    # Storage root outside public web root (frontend/)
    with pytest.raises(RunStorageError):
        get_upload_root(Path(__file__).resolve().parents[1] / "frontend" / "static")

    run_dir = tmp_path / "ws" / "run"
    run_dir.mkdir(parents=True)
    for bad_name in ("../evil.pdf", "sub/item_001.pdf", "item_001.txt", "manifest.json", "a\x00.pdf"):
        with pytest.raises(RunUploadIntegrityError):
            _resolve_safe_member_path(run_dir, bad_name)

    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    csrf = _csprng()
    ident = SessionIdentity(
        user_id=uuid.uuid4(),
        email="u@example.com",
        active_workspace_id=uuid.uuid4(),
        csrf_token=csrf,
        expires_at=datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc),
        permission_revision=1,
        workspace_role="owner",
    )
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: ident, raising=False)
    client.set_cookie(SESSION_COOKIE_NAME, "tok")
    headers = {"X-CSRF-Token": csrf}

    pdf_dup = _make_pdf_bytes()
    # 1. Duplicate identical files without external_refs -> 422
    r_dup_no_ref = client.post(
        f"/api/v1/jobs/{uuid.uuid4()}/runs",
        data={
            "job_version_id": str(uuid.uuid4()),
            "idempotency_key": "dup-no-ref",
            "resumes": [(io.BytesIO(pdf_dup), "a.pdf"), (io.BytesIO(pdf_dup), "b.pdf")],
        },
        headers=headers,
    )
    _assert_error_envelope(r_dup_no_ref, 422, "VALIDATION_ERROR")

    # 2. Duplicate external_refs -> 422
    r_dup_ref = client.post(
        f"/api/v1/jobs/{uuid.uuid4()}/runs",
        data={
            "job_version_id": str(uuid.uuid4()),
            "idempotency_key": "dup-same-ref",
            "external_refs": ["EXT-1", "EXT-1"],
            "resumes": [(io.BytesIO(pdf_dup), "a.pdf"), (io.BytesIO(pdf_dup), "b.pdf")],
        },
        headers=headers,
    )
    _assert_error_envelope(r_dup_ref, 422, "VALIDATION_ERROR")

    # 3. Empty uploaded resume -> 422
    r_empty = client.post(
        f"/api/v1/jobs/{uuid.uuid4()}/runs",
        data={
            "job_version_id": str(uuid.uuid4()),
            "idempotency_key": "empty-file",
            "resumes": [(io.BytesIO(b""), "empty.pdf")],
        },
        headers=headers,
    )
    _assert_error_envelope(r_empty, 422, "VALIDATION_ERROR")

    # 4. Invalid enrich form boolean -> 422
    r_bad_enrich = client.post(
        f"/api/v1/jobs/{uuid.uuid4()}/runs",
        data={
            "job_version_id": str(uuid.uuid4()),
            "idempotency_key": "bad-enrich",
            "enrich": "definitely-not-bool",
            "resumes": [(io.BytesIO(pdf_dup), "a.pdf")],
        },
        headers=headers,
    )
    _assert_error_envelope(r_bad_enrich, 422, "VALIDATION_ERROR")

    def submit_single(**kwargs):
        return client.post(
            f"/api/v1/jobs/{uuid.uuid4()}/runs",
            data={"job_version_id": str(uuid.uuid4()), "idempotency_key": "check-provider",
                  "resumes": [(io.BytesIO(pdf_dup), "a.pdf")], **kwargs},
            headers=headers,
        )

    _assert_error_envelope(submit_single(provider="mock"), 503, "AI_UNAVAILABLE")
    monkeypatch.setattr(get_settings(), "openai_api_key", "unit-test-only")
    _assert_error_envelope(submit_single(), 422, "VALIDATION_ERROR")
    _assert_error_envelope(submit_single(confirm_paid="true", provider="mock"), 422, "VALIDATION_ERROR")



# ---------------------------------------------------------------------------
# Live PostgreSQL End-to-End Workspace API Tests (@pytest.mark.pg, *_test DB)
# ---------------------------------------------------------------------------


@pytest.mark.pg
@pytest.mark.usefixtures("offline_evaluation")
def test_pg_v1_end_to_end_auth_rbac_jobs_runs_pagination_top_n_exports_and_revisions(monkeypatch, tmp_path):
    import hashlib
    import sqlalchemy as sa
    from app.services import run_uploads
    from app.services.run_uploads import run_next_queued_task
    from frontend.web_app import app as web_app
    from scripts.bootstrap_b02 import assert_operator_session, bootstrap_workspace_and_owner
    from scripts.provision_user_b02 import assign_workspace_member, create_workspace, provision_user

    admin_url, app_url = _require_pg_api_urls()
    admin_engine = sa.create_engine(admin_url)

    with admin_engine.connect() as conn:
        db_name, is_super = conn.execute(
            sa.text(
                "SELECT pg_catalog.current_database(), "
                "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)"
            )
        ).one()
        assert TEST_DB_SUFFIX_RE.match(db_name)
        assert is_super is False
        current_rev = conn.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalar_one_or_none()
    if current_rev != "0002_security_rls_and_functions":
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0002_security_rls_and_functions")

    dispose_auth_engines()
    sec_key_1 = _csprng()
    rl_key = _csprng()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_1)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", rl_key)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    settings = get_settings(refresh=True)
    upload_root = tmp_path / "b02_durable_uploads"
    web_app.config["VERA_UPLOAD_ROOT"] = str(upload_root)

    slug = f"t7-{uuid.uuid4().hex[:8]}"
    other_slug = f"t7-other-{uuid.uuid4().hex[:8]}"
    hm_email = f"hm-{slug}@example.com"
    rec_email = f"rec-{slug}@example.com"
    view_email = f"vw-{slug}@example.com"
    int_email = f"int-{slug}@example.com"
    outsider_email = f"out-{slug}@example.com"
    pw = "VersionedApiPilotPass#1"

    ws_id = None
    other_ws_id = None
    user_ids: list[uuid.UUID] = []

    try:
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            boot = bootstrap_workspace_and_owner(
                conn,
                workspace_slug=slug,
                workspace_name="T7 API WS",
                owner_email=hm_email,
                owner_password=pw,
                bcrypt_cost=4,
            )
            ws_id = boot.workspace_id
            hm_uid = boot.owner_user_id
            other_ws_id = create_workspace(conn, slug=other_slug, name="Other T7 WS")

            rec_uid = provision_user(conn, email=rec_email, password=pw, bcrypt_cost=4)
            view_uid = provision_user(conn, email=view_email, password=pw, bcrypt_cost=4)
            int_uid = provision_user(conn, email=int_email, password=pw, bcrypt_cost=4)
            out_uid = provision_user(conn, email=outsider_email, password=pw, bcrypt_cost=4)
            user_ids.extend([hm_uid, rec_uid, view_uid, int_uid, out_uid])

            assign_workspace_member(conn, workspace_id=ws_id, user_id=rec_uid, role="recruiter")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=view_uid, role="viewer")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=int_uid, role="interviewer")
            assign_workspace_member(conn, workspace_id=other_ws_id, user_id=out_uid, role="owner")

        def _login_client(email: str, password: str = pw, *, secure_transport: bool = True):
            c = web_app.test_client()
            kw = {"base_url": "https://localhost"} if secure_transport else {}
            r = c.post("/api/v1/auth/login", json={"email": email, "password": password}, **kw)
            return c, r

        # 1. Login cookie attributes (HttpOnly, Secure, SameSite=Lax, Path=/, Max-Age=28800) + CSRF
        hm_client, hm_login_resp = _login_client(hm_email)
        assert hm_login_resp.status_code == 200
        set_cookie_hdr = "; ".join(hm_login_resp.headers.getlist("Set-Cookie"))
        assert f"{SESSION_COOKIE_NAME}=" in set_cookie_hdr
        assert "HttpOnly" in set_cookie_hdr
        assert "Secure" in set_cookie_hdr
        assert "SameSite=Lax" in set_cookie_hdr
        assert "Path=/" in set_cookie_hdr
        assert f"Max-Age={SESSION_TTL_SECONDS}" in set_cookie_hdr

        hm_csrf = hm_login_resp.get_json()["csrf_token"]
        hm_headers = {"X-CSRF-Token": hm_csrf}

        # /api/v1/workspaces lists active workspace, /auth/workspace validates membership
        ws_list = hm_client.get("/api/v1/workspaces", base_url="https://localhost")
        assert ws_list.status_code == 200
        assert any(w["workspace_id"] == str(ws_id) for w in ws_list.get_json()["workspaces"])

        # Trying to switch into unauthorized other_ws_id fails 404
        sw_fail = hm_client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(other_ws_id)},
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(sw_fail, 404, "NOT_FOUND")

        sw_ok = hm_client.post(
            "/api/v1/auth/workspace",
            json={"workspace_id": str(ws_id)},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert sw_ok.status_code == 200

        # Workspace memberships GET / POST / PATCH / DELETE + anti-escalation 403
        mem_get = hm_client.get(f"/api/v1/workspaces/{ws_id}/memberships", base_url="https://localhost")
        assert mem_get.status_code == 200
        assert len(mem_get.get_json()["memberships"]) == 4

        out_mem_404 = hm_client.get(
            f"/api/v1/workspaces/{other_ws_id}/memberships",
            base_url="https://localhost",
        )
        _assert_error_envelope(out_mem_404, 404, "NOT_FOUND")

        # Missing CSRF on mutating endpoint fails 403
        no_csrf = hm_client.post("/api/v1/jobs", json={"title": "Blocked"}, base_url="https://localhost")
        _assert_error_envelope(no_csrf, 403, "CSRF_INVALID")

        # 2. Create restricted job (201, is_restricted=True, v1 draft)
        job_resp = hm_client.post(
            "/api/v1/jobs",
            json={
                "title": "Senior AI Engineer",
                "role_title": "Senior AI Engineer",
                "responsibilities": ["Build verified evidence pipelines"],
                "requirements": [
                    {
                        "id": "req_python",
                        "skill": "Python",
                        "kind": "must_have",
                        "weight": 15,
                        "aliases": ["py"],
                    }
                ],
                "is_restricted": True,
                "creator_job_role": "hiring_manager",
                "creator_can_export": True,
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert job_resp.status_code == 201
        job_data = job_resp.get_json()
        job_id = job_data["job_id"]
        v1_id = job_data["job_version_id"]
        assert job_data["is_restricted"] is True
        assert job_data["version"] == 1
        assert job_data["status"] == "draft"

        # Grant rec (job_recruiter, can_export=False), view (job_viewer, can_export=True), int (interviewer)
        for uid, jrole, can_exp in (
            (rec_uid, "job_recruiter", False),
            (view_uid, "job_viewer", True),
            (int_uid, "interviewer", False),
        ):
            gr = hm_client.post(
                f"/api/v1/jobs/{job_id}/grants",
                json={"user_id": str(uid), "job_role": jrole, "can_export": can_exp},
                headers=hm_headers,
                base_url="https://localhost",
            )
            assert gr.status_code in (200, 201)

        # Cross-workspace outsider gets 404 anti-enumeration
        out_client, out_login = _login_client(outsider_email)
        assert out_login.status_code == 200
        out_get = out_client.get(f"/api/v1/jobs/{job_id}", base_url="https://localhost")
        _assert_error_envelope(out_get, 404, "NOT_FOUND")

        # PATCH /jobs/{id} updates title metadata (allowed for writer, denied 403 for viewer)
        patch_job = hm_client.patch(
            f"/api/v1/jobs/{job_id}",
            json={"title": "Senior AI & Security Engineer"},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert patch_job.status_code == 200
        assert patch_job.get_json()["title"] == "Senior AI & Security Engineer"

        # GET /jobs lists only accessible jobs for caller
        jobs_list = hm_client.get("/api/v1/jobs", base_url="https://localhost")
        assert jobs_list.status_code == 200
        assert any(j["job_id"] == job_id for j in jobs_list.get_json()["jobs"])

        # Writer-role denial on POST /jobs/{id}/versions: job_viewer & interviewer -> 403
        view_client, view_login = _login_client(view_email)
        int_client, int_login = _login_client(int_email)
        rec_client, rec_login = _login_client(rec_email)
        view_hdr = {"X-CSRF-Token": view_login.get_json()["csrf_token"]}
        int_hdr = {"X-CSRF-Token": int_login.get_json()["csrf_token"]}
        rec_hdr = {"X-CSRF-Token": rec_login.get_json()["csrf_token"]}

        for bad_client, bad_hdr in ((view_client, view_hdr), (int_client, int_hdr)):
            ver_deny = bad_client.post(
                f"/api/v1/jobs/{job_id}/versions",
                json={"role_title": "Unauthorized Draft", "expected_version": 1},
                headers=bad_hdr,
                base_url="https://localhost",
            )
            _assert_error_envelope(ver_deny, 403, "FORBIDDEN")

        # Job recruiter CAN create draft v2; stale expected_version returns 409
        stale_draft = rec_client.post(
            f"/api/v1/jobs/{job_id}/versions",
            json={"role_title": "Stale Draft", "expected_version": 99},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(stale_draft, 409, "CONFLICT")

        # Unapproved draft v1 cannot start an evaluation run -> 422
        res_dir = Path(__file__).resolve().parents[1] / "data" / "resumes"
        pdf_1 = (res_dir / "candidate_001.pdf").read_bytes()
        docx_2 = _make_docx_bytes(
            "Candidate Profile\n"
            "6+ years of production Python backend engineering with FastAPI, Flask, "
            "PostgreSQL, Docker, CI/CD, and AWS cloud infrastructure.\n"
            "Led distributed API platforms, database migrations, and microservice deployments."
        )
        pdf_3 = _make_pdf_bytes("Short scanned")  # < 200 chars -> needs_attention

        draft_run = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": f"draft-run-{uuid.uuid4().hex[:6]}",
                "resumes": (io.BytesIO(pdf_1), "r1.pdf"),
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(draft_run, 422, "VALIDATION_ERROR")

        # Hiring-manager-only approval + stale expected_version -> 409
        rec_approve = rec_client.post(
            f"/api/v1/jobs/{job_id}/approve",
            json={"expected_version": 1, "job_version_id": v1_id},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(rec_approve, 403, "FORBIDDEN")

        hm_stale_approve = hm_client.post(
            f"/api/v1/jobs/{job_id}/approve",
            json={"expected_version": 99, "job_version_id": v1_id},
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(hm_stale_approve, 409, "CONFLICT")

        hm_approve = hm_client.post(
            f"/api/v1/jobs/{job_id}/approve",
            json={"expected_version": 1, "job_version_id": v1_id},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert hm_approve.status_code == 200
        assert hm_approve.get_json()["status"] == "approved"

        # 3. Upload validation: invalid extension (.txt), > 50 files, > 50MB
        bad_ext = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": "bad-ext",
                "resumes": (io.BytesIO(b"hello"), "notes.txt"),
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(bad_ext, 422, "VALIDATION_ERROR")

        too_many = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": "too-many",
                "resumes": [(io.BytesIO(pdf_1), f"r{i}.pdf") for i in range(MAX_BATCH_FILES + 1)],
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(too_many, 422, "VALIDATION_ERROR")

        # 4. Idempotent run submission (202), duplicate returns same run, mismatch returns 409
        # Submit BOTH .pdf and .docx plus traversal-looking filename (safely stored deterministically)
        idem_key = f"run-idem-{uuid.uuid4().hex[:8]}"
        run_resp = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": idem_key,
                "provider": "mock",
                "enrich": "false",
                "top_n": "1",
                "resumes": [
                    (io.BytesIO(pdf_1), "../../cand1.pdf"),
                    (io.BytesIO(docx_2), "cand2.docx"),
                    (io.BytesIO(pdf_3), "cand3_scanned.pdf"),
                ],
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert run_resp.status_code == 202
        run_body = run_resp.get_json()
        run_id = run_body["run_id"]
        task_id = run_body["task_id"]
        assert run_body["status_url"] == f"/api/v1/runs/{run_id}"
        assert run_body["created"] is True

        # Durable upload bundle MUST already exist on disk outside frontend/ with non-PII item names
        run_upload_dir = upload_root / str(ws_id) / str(run_id)
        assert (run_upload_dir / "manifest.json").is_file()
        assert (run_upload_dir / "item_001.pdf").read_bytes() == pdf_1
        assert (run_upload_dir / "item_002.docx").read_bytes() == docx_2
        assert (run_upload_dir / "item_003.pdf").read_bytes() == pdf_3
        assert "cand1.pdf" not in (run_upload_dir / "manifest.json").read_text(encoding="utf-8")

        # Same key + same files + same options -> existing run (and ZERO duplicate files)
        run_dup = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": idem_key,
                "provider": "mock",
                "enrich": "false",
                "top_n": "1",
                "resumes": [
                    (io.BytesIO(pdf_1), "cand1.pdf"),
                    (io.BytesIO(docx_2), "cand2.docx"),
                    (io.BytesIO(pdf_3), "cand3_scanned.pdf"),
                ],
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert run_dup.status_code == 202
        assert run_dup.get_json()["run_id"] == run_id
        assert run_dup.get_json()["created"] is False
        assert len(list((upload_root / str(ws_id)).iterdir())) == 1

        # Same key + different top_n -> 409 Conflict
        run_mismatch = hm_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": idem_key,
                "provider": "mock",
                "enrich": "false",
                "top_n": "5",
                "resumes": [
                    (io.BytesIO(pdf_1), "cand1.pdf"),
                    (io.BytesIO(docx_2), "cand2.docx"),
                    (io.BytesIO(pdf_3), "cand3_scanned.pdf"),
                ],
            },
            headers=hm_headers,
            base_url="https://localhost",
        )
        _assert_error_envelope(run_mismatch, 409, "CONFLICT")

        # Regression test: polling GET /runs/{id} and GET /runs/{id}/export while non-terminal ('queued')
        # must NOT poison _READ_CACHE before worker execution completes.
        _READ_CACHE.clear()

        pre_poll = hm_client.get(f"/api/v1/runs/{run_id}", base_url="https://localhost")
        assert pre_poll.status_code == 200
        pre_poll_body = pre_poll.get_json()
        assert pre_poll_body["status"] == "queued"
        assert pre_poll_body["task"]["state"] == "queued"
        assert pre_poll_body["total_reviewed"] == 0
        assert pre_poll_body["candidates"] == []

        pre_export = view_client.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost")
        assert pre_export.status_code == 200
        pre_export_body = pre_export.get_json()
        assert pre_export_body["status"] == "queued"
        assert pre_export_body["candidates"] == []
        assert len(_READ_CACHE._store) == 0

        # Execute the queued task via REAL worker loader (NO manually supplied temp files!)
        # Verify the exact API-uploaded bytes (by SHA-256) reach execute_and_commit_task.
        expected_hashes = [
            hashlib.sha256(pdf_1).hexdigest(),
            hashlib.sha256(docx_2).hexdigest(),
            hashlib.sha256(pdf_3).hexdigest(),
        ]
        observed_worker_hashes: list[str] = []
        orig_exec = run_uploads.execute_and_commit_task

        def _spy_execute_and_commit_task(*args, **kwargs):
            for rp in kwargs["resume_paths"]:
                observed_worker_hashes.append(hashlib.sha256(Path(rp).read_bytes()).hexdigest())
            return orig_exec(*args, **kwargs)

        monkeypatch.setattr(run_uploads, "execute_and_commit_task", _spy_execute_and_commit_task)
        dispose_auth_engines()  # simulate separate/restarted worker engine boundary

        worker_engine = sa.create_engine(app_url)
        try:
            exec_res = run_next_queued_task(
                worker_engine,
                actor_user_id=hm_uid,
                workspace_id=ws_id,
                worker_id="t7-real-worker",
                lease_seconds=60.0,
                upload_root=upload_root,
            )
            assert exec_res is not None
            assert str(exec_res.run_id) == run_id
            assert str(exec_res.task_id) == task_id
            assert observed_worker_hashes == expected_hashes
            assert exec_res.total_reviewed == 2
            assert exec_res.failed_count == 1
            assert not run_upload_dir.exists()  # cleaned up after terminal commit
        finally:
            worker_engine.dispose()

        # 5. GET /runs/{id} exposes task metadata & API-level top_n=1 slicing without dropping total_reviewed
        status_resp = hm_client.get(f"/api/v1/runs/{run_id}", base_url="https://localhost")
        assert status_resp.status_code == 200
        status_body = status_resp.get_json()
        assert status_body["task"]["state"] == "completed"
        assert status_body["task"]["attempts"] == 1
        assert status_body["task"]["max_attempts"] == 3
        assert "claim_token" not in status_body["task"]
        assert status_body["total_reviewed"] == 2
        assert status_body["failed_count"] == 1
        assert status_body["top_n"] == 1
        ranked_shown = [c for c in status_body["candidates"] if c["status"] == "ranked"]
        assert len(ranked_shown) == 1

        # Override ?top_n=2 returns both ranked candidates (proving underlying B01 ranking intact)
        status_top2 = hm_client.get(f"/api/v1/runs/{run_id}?top_n=2", base_url="https://localhost")
        assert status_top2.status_code == 200
        assert len([c for c in status_top2.get_json()["candidates"] if c["status"] == "ranked"]) == 2

        # 5b. GET /jobs/{id}/runs returns job-scoped evaluation run history
        runs_hist = hm_client.get(f"/api/v1/jobs/{job_id}/runs", base_url="https://localhost")
        assert runs_hist.status_code == 200
        runs_body = runs_hist.get_json()
        assert runs_body["job_id"] == job_id
        assert runs_body["workspace_id"] == str(ws_id)
        assert any(
            r["run_id"] == run_id and r["status"] == "partial" and r["total_reviewed"] == 2 and r["failed_count"] == 1
            for r in runs_body["runs"]
        )
        assert "idempotency_key" not in runs_hist.get_data(as_text=True)
        assert "request_fingerprint" not in runs_hist.get_data(as_text=True)

        # 6. GET /jobs/{id}/applications: cursor pagination (limit=1..100), filters, includes needs_attention
        for invalid_lim in (0, -1, 101):
            bad_limit = hm_client.get(
                f"/api/v1/jobs/{job_id}/applications?limit={invalid_lim}",
                base_url="https://localhost",
            )
            _assert_error_envelope(bad_limit, 422, "VALIDATION_ERROR")

        # Full single-item traversal proving zero omissions and zero duplicates
        single_ids: list[str] = []
        next_cur = None
        for _ in range(5):
            q = f"/api/v1/jobs/{job_id}/applications?limit=1" + (f"&cursor={next_cur}" if next_cur else "")
            pg = hm_client.get(q, base_url="https://localhost")
            assert pg.status_code == 200
            pg_body = pg.get_json()
            assert len(pg_body["applications"]) == 1
            single_ids.append(pg_body["applications"][0]["application_id"])
            if not pg_body["has_more"]:
                break
            next_cur = pg_body["next_cursor"]
        assert len(single_ids) == 3 and len(set(single_ids)) == 3

        page1 = hm_client.get(f"/api/v1/jobs/{job_id}/applications?limit=2", base_url="https://localhost")
        assert page1.status_code == 200
        p1_body = page1.get_json()
        assert len(p1_body["applications"]) == 2
        assert p1_body["has_more"] is True and p1_body["next_cursor"]

        # Tampered cursor & filter-mismatch cursor both fail 422
        tampered_c = ("A" if p1_body["next_cursor"][0] != "A" else "B") + p1_body["next_cursor"][1:]
        bad_c = hm_client.get(f"/api/v1/jobs/{job_id}/applications?limit=2&cursor={tampered_c}", base_url="https://localhost")
        _assert_error_envelope(bad_c, 422, "VALIDATION_ERROR")
        mismatch_c = hm_client.get(
            f"/api/v1/jobs/{job_id}/applications?limit=2&status=needs_attention&cursor={p1_body['next_cursor']}",
            base_url="https://localhost",
        )
        _assert_error_envelope(mismatch_c, 422, "VALIDATION_ERROR")

        page2 = hm_client.get(
            f"/api/v1/jobs/{job_id}/applications?limit=2&cursor={p1_body['next_cursor']}",
            base_url="https://localhost",
        )
        assert page2.status_code == 200
        p2_body = page2.get_json()
        assert len(p2_body["applications"]) == 1
        assert p2_body["has_more"] is False
        all_app_ids = {a["application_id"] for a in p1_body["applications"] + p2_body["applications"]}
        assert len(all_app_ids) == 3

        attn_only = hm_client.get(
            f"/api/v1/jobs/{job_id}/applications?status=needs_attention",
            base_url="https://localhost",
        )
        assert attn_only.status_code == 200
        assert len(attn_only.get_json()["applications"]) == 1
        assert attn_only.get_json()["applications"][0]["latest_status"] == "needs_attention"

        screened_owned = hm_client.get(
            f"/api/v1/jobs/{job_id}/applications?stage=screened&owner={hm_uid}",
            base_url="https://localhost",
        )
        assert screened_owned.status_code == 200
        assert len(screened_owned.get_json()["applications"]) == 2

        # 7. Exports: can_export=True succeeds without raw PII/quotes; can_export=False / interviewer -> 403
        exp_ok = view_client.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost")
        assert exp_ok.status_code == 200
        exp_ok_body = exp_ok.get_json()
        assert exp_ok_body["status"] == "partial"
        assert len(exp_ok_body["candidates"]) >= 2
        assert len(_READ_CACHE._store) >= 1
        exp_text = exp_ok.get_data(as_text=True).lower()
        assert "aarav" not in exp_text and "quote" not in exp_text and "raw_resume" not in exp_text

        for no_exp_client in (rec_client, int_client):
            exp_deny = no_exp_client.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost")
            _assert_error_envelope(exp_deny, 403, "FORBIDDEN")

        # 8. Immediate permission_revision invalidation when grant changes + DELETE grant + stale expected header 403
        view_me = view_client.get("/api/v1/auth/me", base_url="https://localhost")
        assert view_me.status_code == 200
        stale_rev = view_me.get_json()["permission_revision"]
        rev_upd = hm_client.post(
            f"/api/v1/jobs/{job_id}/grants",
            json={"user_id": str(view_uid), "job_role": "job_viewer", "can_export": False},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert rev_upd.status_code in (200, 201)

        # Immediately denied export without re-login!
        exp_revoked = view_client.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost")
        _assert_error_envelope(exp_revoked, 403, "FORBIDDEN")

        # Passing stale X-Expected-Permission-Revision fails 403
        stale_hdr_resp = view_client.get(
            f"/api/v1/runs/{run_id}",
            headers={"X-Expected-Permission-Revision": str(stale_rev)},
            base_url="https://localhost",
        )
        _assert_error_envelope(stale_hdr_resp, 403, "FORBIDDEN")

        # DELETE grant revokes restricted-job access -> 404 anti-enumeration
        del_grant = hm_client.delete(
            f"/api/v1/jobs/{job_id}/grants/{view_uid}",
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert del_grant.status_code == 200
        after_del = view_client.get(f"/api/v1/jobs/{job_id}", base_url="https://localhost")
        _assert_error_envelope(after_del, 404, "NOT_FOUND")

        # Recruiter cannot remove/assign admin/owner membership -> 403; hm can update/remove recruiter membership
        rec_esc = rec_client.patch(
            f"/api/v1/workspaces/{ws_id}/memberships/{hm_uid}",
            json={"role": "viewer"},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(rec_esc, 403, "FORBIDDEN")
        rm_int = hm_client.delete(
            f"/api/v1/workspaces/{ws_id}/memberships/{int_uid}",
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert rm_int.status_code == 200
        re_add_int = hm_client.post(
            f"/api/v1/workspaces/{ws_id}/memberships",
            json={"user_id": str(int_uid), "role": "viewer"},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert re_add_int.status_code == 201
        upd_int = hm_client.patch(
            f"/api/v1/workspaces/{ws_id}/memberships/{int_uid}",
            json={"role": "interviewer"},
            headers=hm_headers,
            base_url="https://localhost",
        )
        assert upd_int.status_code == 200
        assert upd_int.get_json()["role"] == "interviewer"

        # 9. Logout immediate DB revocation + SESSION_SECRET_KEY rotation invalidates cookies
        logout_resp = rec_client.post("/api/v1/auth/logout", headers=rec_hdr, base_url="https://localhost")
        assert logout_resp.status_code == 200
        after_logout = rec_client.get("/api/v1/auth/me", base_url="https://localhost")
        _assert_error_envelope(after_logout, 401, "UNAUTHENTICATED")

        # Rotate SESSION_SECRET_KEY -> hm_client session cookie becomes invalid immediately (401)
        monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
        get_settings(refresh=True)
        after_rot = hm_client.get("/api/v1/auth/me", base_url="https://localhost")
        _assert_error_envelope(after_rot, 401, "UNAUTHENTICATED")

        # 10. Rate limit 429 + Retry-After on brute-force login
        monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_1)
        get_settings(refresh=True)
        for attempt_idx in range(11):
            rl_resp = web_app.test_client().post(
                "/api/v1/auth/login",
                json={"email": hm_email, "password": "WrongPassword123!"},
                base_url="https://localhost",
            )
            if rl_resp.status_code == 429:
                _assert_error_envelope(rl_resp, 429, "RATE_LIMITED")
                assert int(rl_resp.headers["Retry-After"]) >= 1
                break
        else:
            pytest.fail("Expected 429 RATE_LIMITED with Retry-After after repeated failed logins")
    finally:
        web_app.config.pop("VERA_UPLOAD_ROOT", None)
        _READ_CACHE.clear()
        dispose_auth_engines()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            ws_del = [w for w in (ws_id, other_ws_id) if w is not None]
            if ws_del:
                conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.run_candidate_matches WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.run_candidates WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.evaluation_tasks WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.evaluation_runs WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("ALTER TABLE public.job_versions DISABLE TRIGGER trg_prevent_job_version_mutation"))
                try:
                    conn.execute(sa.text("DELETE FROM public.job_versions WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                finally:
                    conn.execute(sa.text("ALTER TABLE public.job_versions ENABLE TRIGGER trg_prevent_job_version_mutation"))
                conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = ANY(:ws)"), {"ws": ws_del})
            if user_ids:
                conn.execute(
                    sa.text("DELETE FROM public.audit_logs WHERE resource_id = ANY(:rids)"),
                    {"rids": [str(u) for u in user_ids]},
                )
                conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:us)"), {"us": user_ids})
            from app.auth.rate_limit import derive_account_bucket_hmac, derive_ip_bucket_hmac

            buckets = [derive_ip_bucket_hmac("127.0.0.1", settings)] + [
                derive_account_bucket_hmac(em, settings)
                for em in (hm_email, rec_email, view_email, int_email, outsider_email)
            ]
            conn.execute(
                sa.text("DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:bs)"),
                {"bs": buckets},
            )
        admin_engine.dispose()


@pytest.mark.pg
@pytest.mark.usefixtures("offline_evaluation")
def test_pg_upload_storage_failure_restart_recovery_duplicate_batches_and_creator_grants(monkeypatch, tmp_path):
    import hashlib
    import time
    import sqlalchemy as sa
    from app.db.session import bind_rls_context
    from app.services.persistence import claim_next_task
    from app.services.run_uploads import (
        RunStorageError,
        RunUploadIntegrityError,
        load_verified_run_bundle,
        run_next_queued_task,
    )
    from frontend.web_app import app as web_app
    from scripts.bootstrap_b02 import assert_operator_session, bootstrap_workspace_and_owner
    from scripts.provision_user_b02 import assign_workspace_member, provision_user

    admin_url, app_url = _require_pg_api_urls()
    admin_engine = sa.create_engine(admin_url)

    dispose_auth_engines()
    _READ_CACHE.clear()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    settings = get_settings(refresh=True)

    upload_root = tmp_path / "b02_uploads_recovery"
    web_app.config["VERA_UPLOAD_ROOT"] = str(upload_root)

    slug = f"t7r-{uuid.uuid4().hex[:8]}"
    owner_email = f"own-{slug}@example.com"
    rec_email = f"rec-{slug}@example.com"
    pw = "RecoveryPilotPass#1"
    ws_id = None
    user_ids: list[uuid.UUID] = []

    try:
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            boot = bootstrap_workspace_and_owner(
                conn,
                workspace_slug=slug,
                workspace_name="T7 Recovery WS",
                owner_email=owner_email,
                owner_password=pw,
                bcrypt_cost=4,
            )
            ws_id = boot.workspace_id
            owner_uid = boot.owner_user_id
            rec_uid = provision_user(conn, email=rec_email, password=pw, bcrypt_cost=4)
            user_ids.extend([owner_uid, rec_uid])
            assign_workspace_member(conn, workspace_id=ws_id, user_id=rec_uid, role="recruiter")

        def _login(email: str):
            c = web_app.test_client()
            r = c.post("/api/v1/auth/login", json={"email": email, "password": pw}, base_url="https://localhost")
            assert r.status_code == 200
            return c, {"X-CSRF-Token": r.get_json()["csrf_token"]}

        owner_client, owner_hdr = _login(owner_email)
        rec_client, rec_hdr = _login(rec_email)

        # 1. Creator self-grant least privilege:
        # - Omitting creator_can_export defaults to False even for owner.
        default_job = owner_client.post(
            "/api/v1/jobs",
            json={
                "title": "Platform Engineer",
                "role_title": "Platform Engineer",
                "requirements": [{"id": "req_py", "skill": "Python", "kind": "must_have", "weight": 15, "aliases": ["py"]}],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        assert default_job.status_code == 201
        job_id = default_job.get_json()["job_id"]
        jv_id = default_job.get_json()["job_version_id"]
        job_det = owner_client.get(f"/api/v1/jobs/{job_id}", base_url="https://localhost")
        assert job_det.status_code == 200
        assert job_det.get_json()["grant"]["job_role"] == "hiring_manager"
        assert job_det.get_json()["grant"]["can_export"] is False

        # - Workspace recruiter cannot self-escalate to hiring_manager or creator_can_export=True
        rec_esc_role = rec_client.post(
            "/api/v1/jobs",
            json={"title": "Escalated Role", "creator_job_role": "hiring_manager"},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(rec_esc_role, 403, "FORBIDDEN")

        rec_esc_exp = rec_client.post(
            "/api/v1/jobs",
            json={"title": "Escalated Export", "creator_can_export": True},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(rec_esc_exp, 403, "FORBIDDEN")

        # - Recruiter default grant is job_recruiter + can_export=False (403 on approve)
        rec_ok_job = rec_client.post(
            "/api/v1/jobs",
            json={"title": "Recruiter Job"},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        assert rec_ok_job.status_code == 201
        rec_job_id = rec_ok_job.get_json()["job_id"]
        rec_job_det = rec_client.get(f"/api/v1/jobs/{rec_job_id}", base_url="https://localhost").get_json()
        assert rec_job_det["grant"] == {"job_role": "job_recruiter", "can_export": False}
        rec_self_approve = rec_client.post(
            f"/api/v1/jobs/{rec_job_id}/approve",
            json={"expected_version": 1},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(rec_self_approve, 403, "FORBIDDEN")

        # Approve owner's job v1 + enable export
        assert (
            owner_client.post(
                f"/api/v1/jobs/{job_id}/approve",
                json={"expected_version": 1, "job_version_id": jv_id},
                headers=owner_hdr,
                base_url="https://localhost",
            ).status_code
            == 200
        )
        assert (
            owner_client.post(
                f"/api/v1/jobs/{job_id}/grants",
                json={"user_id": str(owner_uid), "job_role": "hiring_manager", "can_export": True},
                headers=owner_hdr,
                base_url="https://localhost",
            ).status_code
            in (200, 201)
        )
        grants_list_resp = owner_client.get(f"/api/v1/jobs/{job_id}/grants", base_url="https://localhost")
        assert grants_list_resp.status_code == 200
        grants_list_body = grants_list_resp.get_json()
        assert grants_list_body["job_id"] == job_id
        assert grants_list_body["workspace_id"] == str(ws_id)
        assert any(
            g["user_id"] == str(owner_uid) and g["job_role"] == "hiring_manager" and g["can_export"] is True
            for g in grants_list_body["grants"]
        )
        rec_grants_denied = rec_client.get(f"/api/v1/jobs/{job_id}/grants", base_url="https://localhost")
        _assert_error_envelope(rec_grants_denied, 404, "NOT_FOUND")

        res_dir = Path(__file__).resolve().parents[1] / "data" / "resumes"
        pdf_1 = (res_dir / "candidate_001.pdf").read_bytes()

        # 2. Storage failure must fail closed (503) and roll back DB (zero queued runs/tasks committed)
        monkeypatch.setattr(
            "app.api.v1.persist_run_upload_bundle",
            lambda **_kw: (_ for _ in ()).throw(RunStorageError("Simulated disk failure")),
        )
        fail_idem = f"fail-store-{uuid.uuid4().hex[:6]}"
        store_fail_resp = owner_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": jv_id,
                "idempotency_key": fail_idem,
                "provider": "mock",
                "enrich": "false",
                "resumes": [(io.BytesIO(pdf_1), "cand1.pdf")],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        err_body = _assert_error_envelope(store_fail_resp, 503, "BACKEND_ERROR")
        assert err_body["retryable"] is True

        app_engine = sa.create_engine(app_url)
        try:
            with app_engine.connect() as conn:
                bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_id)
                row_cnt = conn.execute(
                    sa.text(
                        "SELECT count(*) FROM public.evaluation_runs "
                        "WHERE workspace_id = :w AND idempotency_key = :k"
                    ),
                    {"w": ws_id, "k": fail_idem},
                ).scalar_one()
                assert row_cnt == 0
        finally:
            app_engine.dispose()

        # Restore real storage helper
        from app.services.run_uploads import persist_run_upload_bundle as real_persist

        monkeypatch.setattr("app.api.v1.persist_run_upload_bundle", real_persist)

        # 3. Duplicate identical files: without external_refs -> 422; WITH distinct external_refs -> succeeds + recovers after crash
        dup_no_ref = owner_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": jv_id,
                "idempotency_key": "dup-no-ext",
                "provider": "mock",
                "enrich": "false",
                "resumes": [(io.BytesIO(pdf_1), "a.pdf"), (io.BytesIO(pdf_1), "b.pdf")],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        _assert_error_envelope(dup_no_ref, 422, "VALIDATION_ERROR")

        dup_ok_idem = f"dup-ok-{uuid.uuid4().hex[:8]}"
        dup_ok = owner_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": jv_id,
                "idempotency_key": dup_ok_idem,
                "provider": "mock",
                "enrich": "false",
                "external_refs": ["DUP-EXT-1", "DUP-EXT-2"],
                "resumes": [(io.BytesIO(pdf_1), "a.pdf"), (io.BytesIO(pdf_1), "b.pdf")],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        assert dup_ok.status_code == 202
        dup_run_id = dup_ok.get_json()["run_id"]
        dup_task_id = dup_ok.get_json()["task_id"]

        # Verify DB transaction failure AFTER persist_run_upload_bundle cleans up only aborted run
        aborted_run_id = uuid.uuid4()
        from app.services.run_uploads import StagedUploadItem, cleanup_run_upload_bundle

        real_persist(
            workspace_id=ws_id,
            job_id=uuid.UUID(job_id),
            job_version_id=uuid.UUID(jv_id),
            run_id=aborted_run_id,
            task_id=uuid.uuid4(),
            actor_user_id=owner_uid,
            provider="mock",
            model="mock-heuristic",
            enrich=False,
            top_n=10,
            request_fingerprint="0" * 64,
            items=[
                StagedUploadItem(
                    index=1,
                    suffix=".pdf",
                    sha256=hashlib.sha256(pdf_1).hexdigest(),
                    data=pdf_1,
                    application_id=uuid.uuid4(),
                    candidate_label="CAND-001",
                )
            ],
            upload_root=upload_root,
        )
        assert (upload_root / str(ws_id) / str(aborted_run_id)).is_dir()
        cleanup_run_upload_bundle(workspace_id=ws_id, run_id=aborted_run_id, upload_root=upload_root)
        assert not (upload_root / str(ws_id) / str(aborted_run_id)).exists()
        assert (upload_root / str(ws_id) / str(dup_run_id) / "item_001.pdf").is_file()

        # Idempotent resubmission returns same run_id and created=False with zero extra files
        dup_retry = owner_client.post(
            f"/api/v1/jobs/{job_id}/runs",
            data={
                "job_version_id": jv_id,
                "idempotency_key": dup_ok_idem,
                "provider": "mock",
                "enrich": "false",
                "external_refs": ["DUP-EXT-1", "DUP-EXT-2"],
                "resumes": [(io.BytesIO(pdf_1), "a.pdf"), (io.BytesIO(pdf_1), "b.pdf")],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        assert dup_retry.status_code == 202
        assert dup_retry.get_json()["run_id"] == dup_run_id
        assert dup_retry.get_json()["created"] is False

        # Hash integrity verification catches file tampering before worker runs
        tampered_dir = upload_root / str(ws_id) / str(dup_run_id)
        item2_path = tampered_dir / "item_002.pdf"
        orig_item2 = item2_path.read_bytes()
        item2_path.write_bytes(orig_item2 + b"\n%tampered")
        try:
            with pytest.raises(RunUploadIntegrityError):
                load_verified_run_bundle(
                    workspace_id=ws_id,
                    job_id=uuid.UUID(job_id),
                    job_version_id=uuid.UUID(jv_id),
                    run_id=uuid.UUID(dup_run_id),
                    expected_request_fingerprint=hashlib.sha256(b"mismatch").hexdigest(),
                    provider="mock",
                    model="mock-heuristic",
                    enrich=False,
                    top_n=10,
                    upload_root=upload_root,
                )
        finally:
            item2_path.write_bytes(orig_item2)

        # Simulate worker 1 claiming with short lease and crashing BEFORE commit (app restart)
        engine_1 = sa.create_engine(app_url)
        try:
            with engine_1.begin() as conn:
                bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_id)
                c1 = claim_next_task(conn, worker_id="crashed-worker-1", lease_seconds=0.3, workspace_id=ws_id)
                assert c1 is not None and str(c1.task_id) == dup_task_id
        finally:
            engine_1.dispose()

        time.sleep(0.45)

        # Fresh restarted worker engine reclaims expired lease and processes both identical files cleanly
        engine_2 = sa.create_engine(app_url)
        try:
            res = run_next_queued_task(
                engine_2,
                actor_user_id=owner_uid,
                workspace_id=ws_id,
                worker_id="recovered-worker-2",
                lease_seconds=60.0,
                upload_root=upload_root,
            )
            assert res is not None
            assert res.run_status == "completed"
            assert res.total_reviewed == 2
            assert res.failed_count == 0
            # No second duplicate task exists
            assert (
                run_next_queued_task(
                    engine_2,
                    actor_user_id=owner_uid,
                    workspace_id=ws_id,
                    worker_id="recovered-worker-2",
                    upload_root=upload_root,
                )
                is None
            )
        finally:
            engine_2.dispose()

        status_done = owner_client.get(f"/api/v1/runs/{dup_run_id}", base_url="https://localhost")
        assert status_done.status_code == 200
        s_body = status_done.get_json()
        assert s_body["status"] == "completed"
        assert s_body["task"]["attempts"] == 2
        assert len(s_body["candidates"]) == 2
        assert s_body["candidates"][0]["application_id"] != s_body["candidates"][1]["application_id"]
        exp_done = owner_client.get(f"/api/v1/runs/{dup_run_id}/export", base_url="https://localhost")
        assert exp_done.status_code == 200
        assert exp_done.get_json()["status"] == "completed"
    finally:
        web_app.config.pop("VERA_UPLOAD_ROOT", None)
        _READ_CACHE.clear()
        dispose_auth_engines()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            if ws_id is not None:
                conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.run_candidate_matches WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.run_candidates WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.evaluation_tasks WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.evaluation_runs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("ALTER TABLE public.job_versions DISABLE TRIGGER trg_prevent_job_version_mutation"))
                try:
                    conn.execute(sa.text("DELETE FROM public.job_versions WHERE workspace_id = :w"), {"w": ws_id})
                finally:
                    conn.execute(sa.text("ALTER TABLE public.job_versions ENABLE TRIGGER trg_prevent_job_version_mutation"))
                conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = :w"), {"w": ws_id})
            if user_ids:
                conn.execute(
                    sa.text("DELETE FROM public.audit_logs WHERE resource_id = ANY(:rids)"),
                    {"rids": [str(u) for u in user_ids]},
                )
                conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:us)"), {"us": user_ids})
        admin_engine.dispose()
