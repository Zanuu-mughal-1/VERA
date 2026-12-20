"""B03-T3 tests for durable source versioning, idempotent reindexing, T04 roundtrip, T07 immediate revocation & purge, and /api/v1 endpoints."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _require_pg_test_urls() -> tuple[str, str]:
    admin_url = (os.environ.get("TEST_DATABASE_ADMIN_URL") or "").strip()
    app_url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL are required for live @pytest.mark.pg tests")
    from urllib.parse import urlparse

    for label, u in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(u).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg test against non-_test DB {label}={db_name!r}", pytrace=False)
    return admin_url, app_url


def _ensure_test_db_at_0003(admin_engine, admin_url: str) -> None:
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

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

    if current_rev != "0003_b03_data_foundation":
        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0003_b03_data_foundation")


def _make_pdf_bytes(pages: List[str], *, metadata_author: str | None = None) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    if metadata_author:
        doc.set_metadata({"author": metadata_author})
    for page_text in pages:
        page = doc.new_page()
        y = 50
        for line in page_text.splitlines():
            page.insert_text((50, y), line, fontsize=10)
            y += 14
    try:
        return doc.tobytes()
    finally:
        doc.close()


def _make_docx_bytes(blocks: List[tuple[str, str]]) -> bytes:
    from docx import Document

    doc = Document()
    for style, text in blocks:
        if style == "Heading 1":
            doc.add_heading(text, level=1)
        elif style == "Heading 2":
            doc.add_heading(text, level=2)
        else:
            doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_b03_sources_module_zero_pgvector_or_ask_vera():
    import ast

    src_path = ROOT / "app" / "storage" / "sources.py"
    raw = src_path.read_text(encoding="utf-8")
    tree = ast.parse(raw, filename=str(src_path))
    joined = "\n".join(
        n.value.lower()
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    )
    for forbidden in ("pgvector", "ask_vera", "/citations/", "/questions", "create extension"):
        assert forbidden not in joined


def _make_offline_v1_client(monkeypatch):
    import secrets
    from contextlib import nullcontext
    from datetime import datetime, timezone
    from flask import Flask
    from app.api.v1 import v1_bp
    from app.auth.sessions import SESSION_COOKIE_NAME, SessionIdentity
    from app.config import get_settings

    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", secrets.token_urlsafe(32))
    get_settings(refresh=True)

    csrf = secrets.token_urlsafe(24)
    uid = uuid.uuid4()
    ws_id = uuid.uuid4()
    monkeypatch.setattr(
        "app.auth.lookup_session",
        lambda *_a, **_kw: SessionIdentity(
            user_id=uid,
            email="u@synthetic.vera.invalid",
            active_workspace_id=ws_id,
            csrf_token=csrf,
            expires_at=datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc),
            permission_revision=1,
            workspace_role="owner",
        ),
    )

    class _DummyEngine:
        def begin(self):
            return nullcontext(object())

    monkeypatch.setattr("app.api.v1.get_auth_engine", lambda *_a, **_kw: _DummyEngine())
    client.set_cookie(SESSION_COOKIE_NAME, "dummy-session-token")
    return app, client, {"X-CSRF-Token": csrf}, ws_id


def test_b03_source_upload_rejects_oversized_content_length_before_parsing(monkeypatch):
    from flask import request as flask_req
    from app.api.v1 import MAX_UPLOAD_BYTES

    app, client, csrf_hdrs, _ws_id = _make_offline_v1_client(monkeypatch)
    app_id = uuid.uuid4()

    # Werkzeug EnvironBuilder recalculates CONTENT_LENGTH from `data`, so override it on ingress
    @app.before_request
    def _force_cl_for_test():
        forced = flask_req.environ.get("HTTP_X_TEST_CONTENT_LENGTH")
        if forced is not None:
            flask_req.environ["CONTENT_LENGTH"] = forced

    called = {"files_or_json": False}

    def _boom(*_a, **_kw):
        called["files_or_json"] = True
        raise AssertionError("Body parser should not run when Content-Length exceeds limit")

    monkeypatch.setattr("flask.wrappers.Request.get_json", _boom)
    monkeypatch.setattr("werkzeug.wrappers.request.Request._load_form_data", _boom)

    resp_mp = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers={**csrf_hdrs, "X-Test-Content-Length": str(MAX_UPLOAD_BYTES + 1024)},
        content_type="multipart/form-data; boundary=----VeraTestBoundary",
        data=b"small-stub",
    )
    assert resp_mp.status_code == 413
    assert resp_mp.get_json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert called["files_or_json"] is False

    # JSON external registration exceeding 2 MB + envelope must fail 413 before request.get_json()
    resp_json_big = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers={**csrf_hdrs, "X-Test-Content-Length": str(3 * 1024 * 1024)},
        content_type="application/json",
        data=b"{invalid-not-even-parsed",
    )
    assert resp_json_big.status_code == 413
    assert resp_json_big.get_json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert called["files_or_json"] is False


def test_b03_external_json_request_max_content_length_enforced_with_and_without_cl(monkeypatch):
    from types import SimpleNamespace
    from flask import request as flask_req
    from app.api.v1 import MAX_EXTERNAL_REQUEST_BYTES, MAX_UPLOAD_BYTES
    from app.auth.rbac import WorkspaceContext
    from app.storage.sources import SourceIngestionResult

    app, client, csrf_hdrs, ws_id = _make_offline_v1_client(monkeypatch)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES  # Matches frontend/web_app.py 50 MB global config
    app_id = uuid.uuid4()
    job_id = uuid.uuid4()

    json_loads_calls = []
    orig_loads = app.json.loads

    def _spy_loads(s, *args, **kwargs):
        json_loads_calls.append(len(s))
        return orig_loads(s, *args, **kwargs)

    monkeypatch.setattr(app.json, "loads", _spy_loads)

    @app.before_request
    def _simulate_chunked_no_cl():
        if flask_req.environ.get("HTTP_X_CHUNKED_NO_CL") == "1":
            flask_req.environ.pop("CONTENT_LENGTH", None)
            flask_req.environ["wsgi.input_terminated"] = True

    monkeypatch.setattr("app.api.v1.verify_and_bind_workspace_context", lambda *_a, **_kw: SimpleNamespace(
        session=SimpleNamespace(user_id=uuid.uuid4()),
        workspace=WorkspaceContext(workspace_id=ws_id, role="owner", permission_revision=1, is_active=True),
        job_grant=None,
    ))
    monkeypatch.setattr("app.api.v1._load_application_job_flags", lambda *_a, **_kw: (job_id, False))
    monkeypatch.setattr(
        "app.api.v1.register_and_ingest_source",
        lambda _conn, **kw: SourceIngestionResult(
            source_id=uuid.uuid4(),
            source_version_id=uuid.uuid4(),
            workspace_id=ws_id,
            job_id=job_id,
            application_id=app_id,
            kind=kw["kind"],
            source_key=kw["source_key"],
            version=1,
            content_sha256="c" * 64,
            processing_state="chunked",
            error_code=None,
            page_count=1 if kw["kind"] == "resume" else None,
            passage_count=1,
            created=True,
        ),
    )

    oversized_json = json.dumps({"kind": "github", "text": "x" * (MAX_EXTERNAL_REQUEST_BYTES + 4096)}).encode("utf-8")

    # 1. Oversized JSON with real Content-Length rejected 413 before app.json.loads
    r_cl = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        content_type="application/json",
        data=oversized_json,
    )
    assert json_loads_calls == []
    assert r_cl.status_code == 413
    assert json.loads(r_cl.get_data(as_text=True))["error"]["code"] == "PAYLOAD_TOO_LARGE"

    # 2. Oversized chunked JSON WITHOUT Content-Length rejected by Flask 3.1 request.max_content_length before json.loads
    r_chunked = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers={**csrf_hdrs, "X-Chunked-No-CL": "1"},
        content_type="application/json",
        data=oversized_json,
    )
    assert json_loads_calls == []
    assert r_chunked.status_code == 413
    err_body = json.loads(r_chunked.get_data(as_text=True))
    assert err_body["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert "2 MB" in err_body["error"]["message"]

    # 3. Valid external JSON within limit succeeds and leaves global 50 MB limit unchanged
    r_ok_json = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        json={"kind": "github", "origin": "https://github.com/synth-eng", "text": "Valid summary"},
    )
    assert r_ok_json.status_code == 201
    assert len(json_loads_calls) == 1
    assert app.config["MAX_CONTENT_LENGTH"] == MAX_UPLOAD_BYTES

    # 4. Multipart resume larger than MAX_EXTERNAL_REQUEST_BYTES (e.g. 2.5 MB) still respects 50 MB limit
    pdf_header = _make_pdf_bytes(["Candidate Skills\nPython Kafka PostgreSQL distributed systems"])
    big_pdf = pdf_header + (b"\n%padding\n" * 300000)
    assert len(big_pdf) > MAX_EXTERNAL_REQUEST_BYTES
    assert len(big_pdf) < MAX_UPLOAD_BYTES
    r_ok_mp = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        data={"kind": "resume", "file": (io.BytesIO(big_pdf), "large_valid.pdf", "application/pdf")},
        content_type="multipart/form-data",
    )
    assert r_ok_mp.status_code == 201


def test_b03_source_upload_caps_stream_reads_without_content_length(monkeypatch):
    from werkzeug.datastructures import FileStorage
    from app.api.v1 import MAX_UPLOAD_BYTES, _read_bounded_upload

    _app, client, csrf_hdrs, _ws_id = _make_offline_v1_client(monkeypatch)
    app_id = uuid.uuid4()

    class _CountingLargeStream:
        def __init__(self, total_bytes: int):
            self._remaining = total_bytes
            self.bytes_read = 0

        def read(self, size: int = -1):
            if self._remaining <= 0:
                return b""
            n = self._remaining if (size is None or size < 0) else min(size, self._remaining)
            self._remaining -= n
            self.bytes_read += n
            return b"%PDF-" + b"A" * max(0, n - 5) if n >= 5 else b"A" * n

    huge_stream = _CountingLargeStream(MAX_UPLOAD_BYTES + 1024 * 1024)
    assert _read_bounded_upload(huge_stream, MAX_UPLOAD_BYTES) is None
    assert huge_stream.bytes_read == MAX_UPLOAD_BYTES + 1

    route_stream = _CountingLargeStream(MAX_UPLOAD_BYTES + 1024 * 1024)
    fs = FileStorage(stream=route_stream, filename="resume.pdf", content_type="application/pdf")
    monkeypatch.setattr("werkzeug.wrappers.request.Request._load_form_data", lambda _self: None)
    monkeypatch.setattr("werkzeug.wrappers.request.Request.files", property(lambda _self: {"file": fs}))
    monkeypatch.setattr("werkzeug.wrappers.request.Request.form", property(lambda _self: {"kind": "resume"}))

    resp = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        content_type="multipart/form-data; boundary=----VeraTestBoundary",
        data=b"",
    )
    assert resp.status_code == 413
    assert resp.get_json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert route_stream.bytes_read == MAX_UPLOAD_BYTES + 1


def test_b03_source_upload_validates_kind_mimetype_and_magic_bytes(monkeypatch):
    import zipfile
    from types import SimpleNamespace
    from app.auth.rbac import WorkspaceContext
    from app.storage.sources import SourceIngestionResult

    _app, client, csrf_hdrs, ws_id = _make_offline_v1_client(monkeypatch)
    app_id = uuid.uuid4()
    job_id = uuid.uuid4()

    valid_pdf = _make_pdf_bytes(["Candidate Skills\nPython Kafka PostgreSQL distributed systems"])
    valid_docx = _make_docx_bytes([("Normal", "Python Kafka PostgreSQL distributed systems")])
    plain_zip_buf = io.BytesIO()
    with zipfile.ZipFile(plain_zip_buf, "w") as zf:
        zf.writestr("hello.txt", "not a docx document")
    plain_zip = plain_zip_buf.getvalue()

    missing_doc_buf = io.BytesIO()
    with zipfile.ZipFile(missing_doc_buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
    zip_missing_word_doc = missing_doc_buf.getvalue()

    missing_ct_buf = io.BytesIO()
    with zipfile.ZipFile(missing_ct_buf, "w") as zf:
        zf.writestr("word/document.xml", "<document/>")
    zip_missing_content_types = missing_ct_buf.getvalue()

    malformed_zip = b"PK\x03\x04corrupted-truncated-zip-payload"

    # Reject non-resume kind on multipart upload
    r_kind = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        data={"kind": "github", "file": (io.BytesIO(valid_pdf), "resume.pdf", "application/pdf")},
        content_type="multipart/form-data",
    )
    assert r_kind.status_code == 422

    # Reject mismatched MIME types
    for bad_mime, fname, payload in (
        ("text/html", "resume.pdf", valid_pdf),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "resume.pdf", valid_pdf),
        ("application/pdf", "resume.docx", valid_docx),
        ("text/plain", "resume.docx", valid_docx),
    ):
        r_mime = client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=csrf_hdrs,
            data={"kind": "resume", "file": (io.BytesIO(payload), fname, bad_mime)},
            content_type="multipart/form-data",
        )
        assert r_mime.status_code == 422, (bad_mime, fname, r_mime.get_json())

    # Reject spoofed / incomplete content bytes for .pdf and .docx
    for fname, bad_bytes, ctype in (
        ("evil.pdf", b"<html><script>alert(1)</script></html>", "application/pdf"),
        ("evil.pdf", b"MZ\x90\x00not-a-pdf", "application/pdf"),
        ("evil.docx", b"not-a-zip-archive", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("evil.docx", plain_zip, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("missing_doc.docx", zip_missing_word_doc, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("missing_ct.docx", zip_missing_content_types, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("corrupt.docx", malformed_zip, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ):
        r_spoof = client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=csrf_hdrs,
            data={"kind": "resume", "file": (io.BytesIO(bad_bytes), fname, ctype)},
            content_type="multipart/form-data",
        )
        assert r_spoof.status_code == 422, (fname, r_spoof.get_json())

    # Valid %PDF- (with application/octet-stream) and valid .docx must reach persistence cleanly
    seen = []

    monkeypatch.setattr("app.api.v1.verify_and_bind_workspace_context", lambda *_a, **_kw: SimpleNamespace(
        session=SimpleNamespace(user_id=uuid.uuid4()),
        workspace=WorkspaceContext(workspace_id=ws_id, role="owner", permission_revision=1, is_active=True),
        job_grant=None,
    ))
    monkeypatch.setattr("app.api.v1._load_application_job_flags", lambda *_a, **_kw: (job_id, False))

    def _fake_ingest(_conn, **kwargs):
        seen.append(kwargs["mime_type"])
        return SourceIngestionResult(
            source_id=uuid.uuid4(),
            source_version_id=uuid.uuid4(),
            workspace_id=ws_id,
            job_id=job_id,
            application_id=app_id,
            kind=kwargs["kind"],
            source_key=kwargs["source_key"],
            version=1,
            content_sha256="a" * 64,
            processing_state="chunked",
            error_code=None,
            page_count=1 if kwargs["mime_type"] == "application/pdf" else None,
            passage_count=1,
            created=True,
        )

    monkeypatch.setattr("app.api.v1.register_and_ingest_source", _fake_ingest)

    r_ok_pdf = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        data={"kind": "resume", "file": (io.BytesIO(valid_pdf), "resume.pdf", "application/octet-stream")},
        content_type="multipart/form-data",
    )
    assert r_ok_pdf.status_code == 201
    r_ok_docx = client.post(
        f"/api/v1/applications/{app_id}/sources",
        headers=csrf_hdrs,
        data={"kind": "resume", "file": (io.BytesIO(valid_docx), "resume.docx")},
        content_type="multipart/form-data",
    )
    assert r_ok_docx.status_code == 201
    assert seen == [
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ]


def test_b03_external_source_url_validation_and_bypass_prevention(monkeypatch):
    from types import SimpleNamespace
    from app.auth.rbac import ValidationRbacError, WorkspaceContext
    from app.storage.sources import SourceIngestionResult, register_and_ingest_source

    _app, client, csrf_hdrs, ws_id = _make_offline_v1_client(monkeypatch)
    app_id = uuid.uuid4()
    job_id = uuid.uuid4()

    captured_origins = []
    monkeypatch.setattr("app.api.v1.verify_and_bind_workspace_context", lambda *_a, **_kw: SimpleNamespace(
        session=SimpleNamespace(user_id=uuid.uuid4()),
        workspace=WorkspaceContext(workspace_id=ws_id, role="owner", permission_revision=1, is_active=True),
        job_grant=None,
    ))
    monkeypatch.setattr("app.api.v1._load_application_job_flags", lambda *_a, **_kw: (job_id, False))

    def _fake_ingest(_conn, **kwargs):
        captured_origins.append((kwargs["kind"], kwargs["external_origin"]))
        return SourceIngestionResult(
            source_id=uuid.uuid4(),
            source_version_id=uuid.uuid4(),
            workspace_id=ws_id,
            job_id=job_id,
            application_id=app_id,
            kind=kwargs["kind"],
            source_key=kwargs["source_key"],
            version=1,
            content_sha256="b" * 64,
            processing_state="chunked",
            error_code=None,
            page_count=None,
            passage_count=1,
            created=True,
        )

    monkeypatch.setattr("app.api.v1.register_and_ingest_source", _fake_ingest)

    bad_payloads = [
        {"kind": "portfolio", "origin": "file:///etc/passwd", "text": "bio"},
        {"kind": "portfolio", "origin": "javascript:alert(1)", "text": "bio"},
        {"kind": "portfolio", "url": "data:text/html,<script>1</script>", "text": "bio"},
        {"kind": "portfolio", "origin": "https://user:secret@example.com/p", "text": "bio"},
        {"kind": "portfolio", "origin": "http://127.0.0.1:8080/internal", "text": "bio"},
        {"kind": "portfolio", "origin": "http://169.254.169.254/latest/meta-data", "text": "bio"},
        {"kind": "portfolio", "origin": "http://localhost:5000/admin", "text": "bio"},
        {"kind": "portfolio", "origin": "http://10.0.0.5/secret", "text": "bio"},
        {"kind": "portfolio", "origin": "http://metadata.internal/token", "text": "bio"},
        {"kind": "portfolio", "origin": "https://example.com\r\nX-Inject: 1", "text": "bio"},
        {"kind": "portfolio", "origin": "", "text": "bio"},
        # Secondary url bypass while origin looks valid
        {"kind": "github", "origin": "https://github.com/ok", "url": "javascript:alert(1)", "text": "bio"},
        # Untrusted nested payload origin bypass when top-level origin omitted
        {"kind": "portfolio", "payload": {"origin": "file:///etc/passwd", "bio": "hello"}},
        # Kind-host mismatch bypass
        {"kind": "github", "origin": "https://evil-phishing.example/user", "text": "bio"},
        {"kind": "linkedin", "origin": "https://evil-phishing.example/in/user", "text": "bio"},
        # Non-string fields & invalid payload type
        {"kind": "github", "source_key": {"bad": 1}, "text": "bio"},
        {"kind": "github", "payload": "raw-string-not-object"},
    ]
    for body in bad_payloads:
        resp = client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=csrf_hdrs,
            json=body,
        )
        assert resp.status_code == 422, (body, resp.get_json())
        assert resp.get_json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid external URLs and nested payload origin extraction
    good_payloads = [
        {"kind": "github", "origin": "https://github.com/synth-eng", "text": "Kafka work"},
        {"kind": "github", "payload": {"origin": "https://cand.github.io/site", "bio": "Systems"}},
        {"kind": "linkedin", "origin": "https://www.linkedin.com/in/synth-eng", "text": "Profile"},
        {"kind": "portfolio", "url": "https://portfolio.example.dev/projects", "text": "Projects"},
        {"kind": "other_external", "text": "Plain text summary without URL"},
    ]
    for body in good_payloads:
        resp = client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=csrf_hdrs,
            json=body,
        )
        assert resp.status_code == 201, (body, resp.get_json())

    assert captured_origins == [
        ("github", "https://github.com/synth-eng"),
        ("github", "https://cand.github.io/site"),
        ("linkedin", "https://www.linkedin.com/in/synth-eng"),
        ("portfolio", "https://portfolio.example.dev/projects"),
        ("other_external", None),
    ]

    # Direct storage helper must also fail closed on external_origin for resume or untrusted URL
    from app.config import Settings
    s = Settings(
        database_url="postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
        session_secret_key="x" * 32,
        rate_limit_hmac_key="y" * 32,
    )
    with pytest.raises(ValidationRbacError):
        register_and_ingest_source(
            object(),
            workspace_id=ws_id,
            application_id=app_id,
            kind="resume",
            source_key="res-1",
            raw_bytes=b"%PDF-1.4\n%%EOF",
            mime_type="application/pdf",
            actor_user_id=uuid.uuid4(),
            settings=s,
            external_origin="https://github.com/not-for-resume",
        )
    with pytest.raises(ValidationRbacError):
        register_and_ingest_source(
            object(),
            workspace_id=ws_id,
            application_id=app_id,
            kind="github",
            source_key="gh-1",
            raw_bytes=b"hello",
            mime_type="text/plain",
            actor_user_id=uuid.uuid4(),
            settings=s,
            external_origin="http://169.254.169.254/latest/meta-data",
        )


def test_b03_source_read_cache_freshness_revocation_and_workspace_isolation(monkeypatch, tmp_path):
    """Verify source & passage read caches refresh on new versions/reindex, block on revoke, and isolate workspaces."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from app.auth.rbac import ResourceNotFoundError, WorkspaceContext
    from app.config import Settings
    from app.services.persistence import PersistenceReadCache
    from app.storage.sources import (
        get_source_checked,
        get_source_passages_checked,
        register_and_ingest_source,
        reindex_source_version,
        request_source_purge,
    )

    ws1_id = uuid.uuid4()
    ws2_id = uuid.uuid4()
    job1_id = uuid.uuid4()
    job2_id = uuid.uuid4()
    app1_id = uuid.uuid4()
    app2_id = uuid.uuid4()
    user_id = uuid.uuid4()

    settings = Settings(
        database_url="postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
        session_secret_key="x" * 32,
        rate_limit_hmac_key="y" * 32,
        source_storage_root=str(tmp_path / "b03_cache_store"),
        retrieval_enabled=True,
    )

    indexed_application_ids = []
    index_should_fail = False

    class _IndexResult:
        activated = True

    monkeypatch.setattr(
        "app.retrieval.embeddings.get_embedding_client",
        lambda _settings: object(),
    )

    def _fake_index(_conn, *, workspace_id, application_id, embedding_client):
        assert embedding_client is not None
        indexed_application_ids.append((workspace_id, application_id))
        if index_should_fail:
            raise RuntimeError("synthetic provider/database failure")
        return _IndexResult()

    monkeypatch.setattr("app.storage.embeddings.index_application_passages", _fake_index)

    # Keep permission_revision fixed (e.g. 1) until revocation to prove version/reindex cache invalidation works
    # independently of permission_revision changes.
    perm_revs = {ws1_id: 1, ws2_id: 1}

    def _fake_verify_ws(_conn, *, target_workspace_id, job_id=None, **_kw):
        return SimpleNamespace(
            session=SimpleNamespace(user_id=user_id),
            workspace=WorkspaceContext(
                workspace_id=target_workspace_id,
                role="owner",
                permission_revision=perm_revs[target_workspace_id],
                is_active=True,
            ),
            job_grant=None,
        )

    monkeypatch.setattr("app.storage.sources.verify_and_bind_workspace_context", _fake_verify_ws)
    monkeypatch.setattr("app.storage.sources.record_audit_event", lambda *_a, **_kw: None)

    class _MemResult:
        def __init__(self, rows=None, scalar=None):
            self._rows = list(rows or [])
            self._scalar = scalar

        def one(self):
            assert len(self._rows) == 1, f"Expected 1 row, got {len(self._rows)}"
            return self._rows[0]

        def one_or_none(self):
            if not self._rows:
                return None
            assert len(self._rows) == 1
            return self._rows[0]

        def all(self):
            return list(self._rows)

        def scalar_one(self):
            if self._scalar is not None:
                return self._scalar
            return self._rows[0][0]

        def scalar_one_or_none(self):
            if self._scalar is not None:
                return self._scalar
            return self._rows[0][0] if self._rows else None

    class _MemSourceConn:
        def __init__(self):
            self._tick = 0
            self.applications = {
                (ws1_id, app1_id): job1_id,
                (ws2_id, app2_id): job2_id,
            }
            self.sources = {}  # (ws_id, src_id) -> dict
            self.versions = {}  # (ws_id, sv_id) -> dict
            self.passages = []  # list of dict
            self.purge_tasks = {}  # (ws_id, src_id, idem) -> dict

        @contextmanager
        def begin_nested(self):
            yield

        def _next_ts(self):
            self._tick += 1
            return datetime(2026, 12, 18, 9, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=self._tick)

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            p = dict(params or {})
            if sql.startswith("SELECT a.job_id FROM public.applications"):
                j = self.applications.get((p["ws_id"], p["app_id"]))
                return _MemResult([(j,)] if j else [])
            if sql.startswith("INSERT INTO public.sources "):
                for s in self.sources.values():
                    if (s["workspace_id"], s["application_id"], s["kind"], s["source_key"]) == (
                        p["ws_id"], p["app_id"], p["kind"], p["sk"]
                    ):
                        return _MemResult([])
                sid = uuid.uuid4()
                ts = self._next_ts()
                self.sources[(p["ws_id"], sid)] = {
                    "id": sid,
                    "workspace_id": p["ws_id"],
                    "job_id": p["job_id"],
                    "application_id": p["app_id"],
                    "kind": p["kind"],
                    "source_key": p["sk"],
                    "current_version": 0,
                    "status": "active",
                    "is_withdrawn": False,
                    "created_at": ts,
                    "updated_at": ts,
                }
                return _MemResult([])
            if "FROM public.sources WHERE workspace_id = :ws_id AND application_id = :app_id" in sql:
                for s in self.sources.values():
                    if (s["workspace_id"], s["application_id"], s["kind"], s["source_key"]) == (
                        p["ws_id"], p["app_id"], p["kind"], p["sk"]
                    ):
                        return _MemResult([(s["id"], s["current_version"], s["status"], s["is_withdrawn"])])
                return _MemResult([])
            if sql.startswith("SELECT id, version, processing_state, error_code, page_count FROM public.source_versions"):
                for sv in self.versions.values():
                    if (sv["workspace_id"], sv["source_id"], sv["content_sha256"]) == (
                        p["ws_id"], p["src_id"], p["sha"]
                    ):
                        return _MemResult([(sv["id"], sv["version"], sv["processing_state"], sv["error_code"], sv["page_count"])])
                return _MemResult([])
            if sql.startswith("SELECT COALESCE(MAX(version), 0) FROM public.source_versions"):
                vers = [sv["version"] for sv in self.versions.values() if sv["workspace_id"] == p["ws_id"] and sv["source_id"] == p["src_id"]]
                return _MemResult(scalar=max(vers) if vers else 0)
            if sql.startswith("INSERT INTO public.source_versions "):
                ts = self._next_ts()
                self.versions[(p["ws_id"], p["id"])] = {
                    "id": p["id"],
                    "workspace_id": p["ws_id"],
                    "job_id": p["job_id"],
                    "source_id": p["src_id"],
                    "application_id": p["app_id"],
                    "version": p["ver"],
                    "kind": p["kind"],
                    "content_sha256": p["sha"],
                    "object_key": p["obj_key"],
                    "byte_size": p["byte_size"],
                    "mime_type": p["mime"],
                    "captured_at": ts,
                    "retention_until": p["ret_until"],
                    "extraction_version": p["ext_ver"],
                    "redaction_version": p["red_ver"],
                    "chunking_version": p["chk_ver"],
                    "processing_state": p["proc_state"],
                    "error_code": p["err_code"],
                    "page_count": p["page_count"],
                    "redacted_text": p["red_text"],
                    "redacted_text_sha256": p["red_sha"],
                    "location_map_json": json.loads(p["loc_json"]),
                    "source_metadata_json": json.loads(p["meta_json"]),
                    "created_at": ts,
                }
                return _MemResult([])
            if sql.startswith("INSERT INTO public.source_passages "):
                self.passages.append(
                    {
                        "id": uuid.uuid4(),
                        "workspace_id": p["ws_id"],
                        "job_id": p["job_id"],
                        "source_id": p["src_id"],
                        "source_version_id": p["sv_id"],
                        "application_id": p["app_id"],
                        "redaction_version": p["red_ver"],
                        "chunking_version": p["chk_ver"],
                        "passage_index": p["p_idx"],
                        "section_kind": p["sec_kind"],
                        "section_title": p["sec_title"],
                        "redacted_text": p["r_txt"],
                        "text_sha256": p["t_sha"],
                        "char_start": p["c_start"],
                        "char_end": p["c_end"],
                        "page_number": p["p_num"],
                        "page_start": p["p_start"],
                        "page_end": p["p_end"],
                        "paragraph_start": p["para_start"],
                        "paragraph_end": p["para_end"],
                        "heading_path": p["h_path"],
                        "token_count": p["tok_cnt"],
                        "locator_json": json.loads(p["loc_json"]),
                        "created_at": self._next_ts(),
                    }
                )
                return _MemResult([])
            if sql.startswith("UPDATE public.sources SET current_version = :ver"):
                s = self.sources[(p["ws_id"], p["src_id"])]
                s["current_version"] = p["ver"]
                s["updated_at"] = self._next_ts()
                return _MemResult([])
            if sql.startswith("UPDATE public.sources SET updated_at ="):
                s = self.sources[(p["ws_id"], p["src_id"])]
                s["updated_at"] = self._next_ts()
                return _MemResult([])
            if sql.startswith("UPDATE public.source_versions SET chunking_version ="):
                sv = self.versions[(p["ws_id"], p["sv_id"])]
                sv["chunking_version"] = p["chk_ver"]
                sv["processing_state"] = p["proc_state"]
                return _MemResult([])
            if sql.startswith("SELECT s.job_id, s.application_id, s.kind, s.status, s.is_withdrawn, sv.id"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                if not s:
                    return _MemResult([])
                for sv in self.versions.values():
                    if sv["workspace_id"] == p["ws_id"] and sv["source_id"] == p["src_id"] and sv["version"] == p["ver"]:
                        return _MemResult([(
                            s["job_id"], s["application_id"], s["kind"], s["status"], s["is_withdrawn"],
                            sv["id"], sv["content_sha256"], sv["object_key"], sv["mime_type"],
                            sv["processing_state"], sv["redacted_text"],
                        )])
                return _MemResult([])
            if sql.startswith("SELECT count(*) FROM public.source_passages"):
                cnt = sum(
                    1 for sp in self.passages
                    if sp["workspace_id"] == p["ws_id"]
                    and sp["source_version_id"] == p["sv_id"]
                    and (
                        "AND chunking_version" not in sql
                        or sp["chunking_version"] == p["chk_ver"]
                    )
                )
                return _MemResult(scalar=cnt)
            if sql.startswith("DELETE FROM public.source_passages"):
                self.passages = [
                    sp for sp in self.passages
                    if not (
                        sp["workspace_id"] == p["ws_id"]
                        and sp["source_version_id"] == p["sv_id"]
                        and sp["chunking_version"] == p["chk_ver"]
                    )
                ]
                return _MemResult([])
            if sql.startswith("SELECT job_id, status, is_withdrawn FROM public.sources"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                return _MemResult([(s["job_id"], s["status"], s["is_withdrawn"])] if s else [])
            if sql.startswith("SELECT job_id, status, is_withdrawn, current_version, updated_at FROM public.sources"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                return _MemResult([(s["job_id"], s["status"], s["is_withdrawn"], s["current_version"], s["updated_at"])] if s else [])
            if sql.startswith("SELECT version, chunking_version, processing_state FROM public.source_versions"):
                rows = sorted(
                    [
                        (sv["version"], sv["chunking_version"], sv["processing_state"])
                        for sv in self.versions.values()
                        if sv["workspace_id"] == p["ws_id"]
                        and sv["source_id"] == p["src_id"]
                        and sv["processing_state"] != "purged"
                    ],
                    key=lambda r: r[0],
                )
                return _MemResult(rows)
            if sql.startswith("SELECT id, application_id, kind, source_key, current_version, status, created_at, updated_at FROM public.sources"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                if not s or s["status"] != "active" or s["is_withdrawn"]:
                    return _MemResult([])
                return _MemResult([(
                    s["id"], s["application_id"], s["kind"], s["source_key"],
                    s["current_version"], s["status"], s["created_at"], s["updated_at"],
                )])
            if sql.startswith("SELECT id, version, kind, content_sha256"):
                rows = sorted(
                    [
                        (
                            sv["id"], sv["version"], sv["kind"], sv["content_sha256"], sv["byte_size"],
                            sv["mime_type"], sv["captured_at"], sv["retention_until"],
                            sv["extraction_version"], sv["redaction_version"], sv["chunking_version"],
                            sv["processing_state"], sv["error_code"], sv["page_count"],
                            sv["redacted_text_sha256"], sv["location_map_json"],
                            sv["source_metadata_json"], sv["created_at"],
                        )
                        for sv in self.versions.values()
                        if sv["workspace_id"] == p["ws_id"]
                        and sv["source_id"] == p["src_id"]
                        and sv["processing_state"] != "purged"
                    ],
                    key=lambda r: r[1],
                )
                return _MemResult(rows)
            if sql.startswith("SELECT sv.chunking_version, sv.processing_state, COUNT(sp.id), MAX(sp.created_at)"):
                for sv in self.versions.values():
                    if (
                        sv["workspace_id"] == p["ws_id"]
                        and sv["source_id"] == p["src_id"]
                        and sv["version"] == p["ver"]
                        and sv["processing_state"] != "purged"
                    ):
                        sps = [
                            sp for sp in self.passages
                            if sp["workspace_id"] == p["ws_id"] and sp["source_version_id"] == sv["id"]
                        ]
                        max_c = max((sp["created_at"] for sp in sps), default=None)
                        return _MemResult([(sv["chunking_version"], sv["processing_state"], len(sps), max_c)])
                return _MemResult([])
            if sql.startswith("SELECT sv.id, sv.processing_state, sv.error_code"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                if not s or s["status"] != "active" or s["is_withdrawn"]:
                    return _MemResult([])
                for sv in self.versions.values():
                    if (
                        sv["workspace_id"] == p["ws_id"]
                        and sv["source_id"] == p["src_id"]
                        and sv["version"] == p["ver"]
                        and sv["processing_state"] != "purged"
                    ):
                        return _MemResult([(
                            sv["id"], sv["processing_state"], sv["error_code"],
                            sv["page_count"], sv["redacted_text"],
                            sv["redacted_text_sha256"], sv["location_map_json"],
                        )])
                return _MemResult([])
            if sql.startswith("SELECT id, passage_index, section_kind"):
                rows = sorted(
                    [
                        (
                            sp["id"], sp["passage_index"], sp["section_kind"], sp["section_title"],
                            sp["heading_path"], sp["redacted_text"], sp["text_sha256"],
                            sp["char_start"], sp["char_end"], sp["page_number"], sp["page_start"],
                            sp["page_end"], sp["paragraph_start"], sp["paragraph_end"],
                            sp["token_count"], sp["chunking_version"], sp["redaction_version"],
                            sp["locator_json"],
                        )
                        for sp in self.passages
                        if sp["workspace_id"] == p["ws_id"] and sp["source_version_id"] == p["sv_id"]
                    ],
                    key=lambda r: r[1],
                )
                return _MemResult(rows)
            if sql.startswith("SELECT job_id, status, is_withdrawn FROM public.sources"):
                s = self.sources.get((p["ws_id"], p["src_id"]))
                return _MemResult([(s["job_id"], s["status"], s["is_withdrawn"])] if s else [])
            if sql.startswith("UPDATE public.sources SET status = 'revoked'"):
                s = self.sources[(p["ws_id"], p["src_id"])]
                s["status"] = "revoked"
                s["is_withdrawn"] = True
                s["updated_at"] = self._next_ts()
                perm_revs[p["ws_id"]] += 1
                return _MemResult([])
            if sql.startswith("INSERT INTO public.source_purge_tasks"):
                k = (p["ws_id"], p["src_id"], p["idem"])
                if k in self.purge_tasks:
                    return _MemResult([])
                tid = uuid.uuid4()
                self.purge_tasks[k] = {"id": tid, "state": "queued"}
                return _MemResult([(tid,)])
            if sql.startswith("SELECT id, state FROM public.source_purge_tasks"):
                t = self.purge_tasks[(p["ws_id"], p["src_id"], p["idem"])]
                return _MemResult([(t["id"], t["state"])])
            raise AssertionError(f"Unhandled SQL in stub: {sql}")

    conn = _MemSourceConn()
    cache = PersistenceReadCache(maxsize=64)
    other_worker_cache = PersistenceReadCache(maxsize=64)

    # Seed workspace 1 source v1 and workspace 2 source v1
    r1 = register_and_ingest_source(
        conn,
        workspace_id=ws1_id,
        application_id=app1_id,
        kind="other_external",
        source_key="notes-ws1",
        raw_bytes=b"Workspace One Summary\nBuilt resilient Kafka workers in production.",
        mime_type="text/plain",
        actor_user_id=user_id,
        settings=settings,
        storage_root=tmp_path / "b03_cache_store",
    )
    r2 = register_and_ingest_source(
        conn,
        workspace_id=ws2_id,
        application_id=app2_id,
        kind="other_external",
        source_key="notes-ws2",
        raw_bytes=b"Workspace Two Summary\nOperated distributed PostgreSQL clusters.",
        mime_type="text/plain",
        actor_user_id=user_id,
        settings=settings,
        storage_root=tmp_path / "b03_cache_store",
    )
    assert indexed_application_ids == [(ws1_id, app1_id), (ws2_id, app2_id)]

    # An idempotent request retries a previously failed index without creating
    # another B03 source version or passage set.
    index_should_fail = True
    r1_failed_index = register_and_ingest_source(
        conn,
        workspace_id=ws1_id,
        application_id=app1_id,
        kind="other_external",
        source_key="notes-ws1",
        raw_bytes=b"Workspace One Summary\nBuilt resilient Kafka workers in production.",
        mime_type="text/plain",
        actor_user_id=user_id,
        settings=settings,
        storage_root=tmp_path / "b03_cache_store",
    )
    assert not r1_failed_index.created
    assert r1_failed_index.retrieval_index_status == "retry_required"
    assert r1_failed_index.retrieval_index_error == "RuntimeError"
    index_should_fail = False
    r1_retry = register_and_ingest_source(
        conn,
        workspace_id=ws1_id,
        application_id=app1_id,
        kind="other_external",
        source_key="notes-ws1",
        raw_bytes=b"Workspace One Summary\nBuilt resilient Kafka workers in production.",
        mime_type="text/plain",
        actor_user_id=user_id,
        settings=settings,
        storage_root=tmp_path / "b03_cache_store",
    )
    assert not r1_retry.created
    assert r1_retry.retrieval_index_status == "indexed"
    assert indexed_application_ids[-2:] == [(ws1_id, app1_id), (ws1_id, app1_id)]

    # Populate read caches for both ws1 and ws2
    src1_v1 = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        settings=settings,
        cache=cache,
    )
    assert src1_v1["current_version"] == 1
    assert len(src1_v1["versions"]) == 1

    pas1_v1 = get_source_passages_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        version=1,
        settings=settings,
        cache=cache,
    )
    orig_pid = pas1_v1["passages"][0]["passage_id"]

    # Pre-warm separate-worker cache before v2 registration and before forced reindex
    other_src1_v1 = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        settings=settings,
        cache=other_worker_cache,
    )
    assert other_src1_v1["current_version"] == 1
    other_pas1_v1 = get_source_passages_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        version=1,
        settings=settings,
        cache=other_worker_cache,
    )
    assert other_pas1_v1["passages"][0]["passage_id"] == orig_pid

    src2_v1 = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws2_id,
        source_id=r2.source_id,
        settings=settings,
        cache=cache,
    )
    assert src2_v1["source_key"] == "notes-ws2"

    # Cross-workspace isolation: ws2 cannot access ws1's source_id even when ws1 is cached
    with pytest.raises(ResourceNotFoundError):
        get_source_checked(
            conn,
            raw_token="t",
            method="GET",
            provided_csrf=None,
            workspace_id=ws2_id,
            source_id=r1.source_id,
            settings=settings,
            cache=cache,
        )

    # 1. Register v2 WITHOUT changing permission_revision -> get_source_checked must refresh via versioned key!
    r1_v2 = register_and_ingest_source(
        conn,
        workspace_id=ws1_id,
        application_id=app1_id,
        kind="other_external",
        source_key="notes-ws1",
        raw_bytes=b"Workspace One Updated Summary\nLed Go and Python distributed event pipelines.",
        mime_type="text/plain",
        actor_user_id=user_id,
        settings=settings,
        storage_root=tmp_path / "b03_cache_store",
    )
    assert r1_v2.version == 2
    assert perm_revs[ws1_id] == 1  # permission_revision unchanged

    src1_v2 = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        settings=settings,
        cache=cache,
    )
    assert src1_v2["current_version"] == 2
    assert len(src1_v2["versions"]) == 2

    other_src1_v2 = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        settings=settings,
        cache=other_worker_cache,
    )
    assert other_src1_v2["current_version"] == 2
    assert len(other_src1_v2["versions"]) == 2

    # Changing chunking_version without permission_revision bump also refreshes cache key
    assert src1_v2["versions"][0]["chunking_version"] == "b03.chunk.v1"
    conn.versions[(ws1_id, r1.source_version_id)]["chunking_version"] = "b03.chunk.v2"
    refreshed_chunk_ver = get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        settings=settings,
        cache=cache,
    )
    assert refreshed_chunk_ver["versions"][0]["chunking_version"] == "b03.chunk.v2"
    conn.versions[(ws1_id, r1.source_version_id)]["chunking_version"] = "b03.chunk.v1"

    # 2. Forced reindex WITHOUT changing permission_revision -> cached passages must refresh via versioned key
    reidx = reindex_source_version(
        conn,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        version=1,
        actor_user_id=user_id,
        force=True,
        storage_root=tmp_path / "b03_cache_store",
    )
    assert reidx.reindexed is True
    assert perm_revs[ws1_id] == 1  # permission_revision still unchanged

    pas1_after_reindex = get_source_passages_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        version=1,
        settings=settings,
        cache=cache,
    )
    assert pas1_after_reindex["passages"][0]["passage_id"] != orig_pid

    other_pas1_after_reindex = get_source_passages_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        version=1,
        settings=settings,
        cache=other_worker_cache,
    )
    assert other_pas1_after_reindex["passages"][0]["passage_id"] != orig_pid
    assert other_pas1_after_reindex["passages"][0]["passage_id"] == pas1_after_reindex["passages"][0]["passage_id"]

    # Workspace 2 cached entry must remain untouched and intact (no cross-workspace leak)
    ws2_keys = [k for k in cache._store if isinstance(k, tuple) and len(k) >= 2 and k[1] == str(ws2_id)]
    assert len(ws2_keys) == 1
    assert get_source_checked(
        conn,
        raw_token="t",
        method="GET",
        provided_csrf=None,
        workspace_id=ws2_id,
        source_id=r2.source_id,
        settings=settings,
        cache=cache,
    )["source_key"] == "notes-ws2"

    # 3. Revocation immediately prevents access even with warm caches (both via purge and without perm_rev bump)
    request_source_purge(
        conn,
        workspace_id=ws1_id,
        source_id=r1.source_id,
        actor_user_id=user_id,
        idempotency_key="revoke-cache-test",
    )
    with pytest.raises(ResourceNotFoundError):
        get_source_checked(
            conn,
            raw_token="t",
            method="GET",
            provided_csrf=None,
            workspace_id=ws1_id,
            source_id=r1.source_id,
            settings=settings,
            cache=cache,
        )
    with pytest.raises(ResourceNotFoundError):
        get_source_passages_checked(
            conn,
            raw_token="t",
            method="GET",
            provided_csrf=None,
            workspace_id=ws1_id,
            source_id=r1.source_id,
            version=1,
            settings=settings,
            cache=other_worker_cache,
        )
    # Even if permission_revision has not changed yet, live active-source check blocks revoked source before cache hit
    conn.sources[(ws2_id, r2.source_id)]["status"] = "revoked"
    with pytest.raises(ResourceNotFoundError):
        get_source_checked(
            conn,
            raw_token="t",
            method="GET",
            provided_csrf=None,
            workspace_id=ws2_id,
            source_id=r2.source_id,
            settings=settings,
            cache=cache,
        )


@pytest.mark.pg
def test_pg_b03_end_to_end_versioning_reindex_t04_t07_purge_and_api(monkeypatch, tmp_path):
    import secrets
    import sqlalchemy as sa
    from app.auth.sessions import dispose_auth_engines
    from app.config import get_settings
    from app.db.session import attach_rls_reset_listeners, bind_rls_context
    from app.storage.object_store import read_verified_source_object
    from app.storage.sources import (
        StaleLeaseError,
        claim_next_purge_task,
        execute_and_commit_purge_task,
        renew_purge_task_lease,
        run_next_purge_task,
    )
    from scripts.bootstrap_b02 import assert_operator_session, bootstrap_workspace_and_owner
    from scripts.provision_user_b02 import assign_workspace_member, provision_user

    dispose_auth_engines()
    admin_url, app_url = _require_pg_test_urls()
    admin_engine = sa.create_engine(admin_url)
    _ensure_test_db_at_0003(admin_engine, admin_url)

    session_key = secrets.token_urlsafe(32)
    rate_key = secrets.token_urlsafe(32)
    src_storage_root = tmp_path / "b03_sources"
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", session_key)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", rate_key)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("VERA_SOURCE_STORAGE_ROOT", str(src_storage_root))
    get_settings(refresh=True)

    app_engine = sa.create_engine(app_url)
    attach_rls_reset_listeners(app_engine)

    ws1_id = None
    ws2_id = None
    created_user_ids: list[uuid.UUID] = []

    try:
        pw = "B03-Synth-Pass!9876"
        owner1_email = f"b03-owner1-{uuid.uuid4().hex[:8]}@synthetic.vera.invalid"
        rec_email = f"b03-rec-{uuid.uuid4().hex[:8]}@synthetic.vera.invalid"
        adm_email = f"b03-adm-{uuid.uuid4().hex[:8]}@synthetic.vera.invalid"
        view_email = f"b03-view-{uuid.uuid4().hex[:8]}@synthetic.vera.invalid"
        owner2_email = f"b03-owner2-{uuid.uuid4().hex[:8]}@synthetic.vera.invalid"

        with admin_engine.begin() as op_conn:
            assert_operator_session(op_conn, allow_test_admin=True)
            boot1 = bootstrap_workspace_and_owner(
                op_conn,
                workspace_slug=f"b03-ws1-{uuid.uuid4().hex[:8]}",
                workspace_name="B03 Alpha Workspace",
                owner_email=owner1_email,
                owner_password=pw,
            )
            ws1_id = boot1.workspace_id
            created_user_ids.append(boot1.owner_user_id)

            rec_uid = provision_user(op_conn, email=rec_email, password=pw)
            created_user_ids.append(rec_uid)
            assign_workspace_member(op_conn, workspace_id=ws1_id, user_id=rec_uid, role="recruiter")

            adm_uid = provision_user(op_conn, email=adm_email, password=pw)
            created_user_ids.append(adm_uid)
            assign_workspace_member(op_conn, workspace_id=ws1_id, user_id=adm_uid, role="admin")

            view_uid = provision_user(op_conn, email=view_email, password=pw)
            created_user_ids.append(view_uid)
            assign_workspace_member(op_conn, workspace_id=ws1_id, user_id=view_uid, role="viewer")

            boot2 = bootstrap_workspace_and_owner(
                op_conn,
                workspace_slug=f"b03-ws2-{uuid.uuid4().hex[:8]}",
                workspace_name="B03 Beta Workspace",
                owner_email=owner2_email,
                owner_password=pw,
            )
            ws2_id = boot2.workspace_id
            created_user_ids.append(boot2.owner_user_id)

        from frontend.web_app import app as flask_app
        from app.api.v1 import _READ_CACHE

        _READ_CACHE.clear()
        flask_app.config["VERA_SOURCE_STORAGE_ROOT"] = str(src_storage_root)

        def _login(email: str, ws_id: uuid.UUID):
            client = flask_app.test_client()
            resp = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": pw, "workspace_id": str(ws_id)},
                base_url="https://localhost",
            )
            assert resp.status_code == 200
            data = resp.get_json()
            return client, {"X-CSRF-Token": data["csrf_token"]}

        owner1_client, owner1_csrf = _login(owner1_email, ws1_id)
        rec_client, rec_csrf = _login(rec_email, ws1_id)
        adm_client, _ = _login(adm_email, ws1_id)
        view_client, view_csrf = _login(view_email, ws1_id)
        ws2_client, _ = _login(owner2_email, ws2_id)

        # Workspace owner creates restricted job (gets hiring_manager grant) and grants rec_uid + view_uid
        job_resp = owner1_client.post(
            "/api/v1/jobs",
            headers=owner1_csrf,
            json={
                "title": "Data Engineer (B03)",
                "is_restricted": True,
                "requirements": [{"id": "req_k", "skill": "Kafka", "kind": "must_have", "weight": 30}],
            },
            base_url="https://localhost",
        )
        assert job_resp.status_code == 201
        job_id = uuid.UUID(job_resp.get_json()["job_id"])

        g_rec = owner1_client.post(
            f"/api/v1/jobs/{job_id}/grants",
            headers=owner1_csrf,
            json={"user_id": str(rec_uid), "job_role": "job_recruiter", "can_export": False},
            base_url="https://localhost",
        )
        assert g_rec.status_code in (200, 201)

        # Grant viewer_u job_viewer read-only grant
        g_resp = owner1_client.post(
            f"/api/v1/jobs/{job_id}/grants",
            headers=owner1_csrf,
            json={"user_id": str(view_uid), "job_role": "job_viewer", "can_export": False},
            base_url="https://localhost",
        )
        assert g_resp.status_code in (200, 201)

        # Create durable application via persistence
        from app.services.persistence import upsert_candidate_and_application

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=rec_uid, workspace_id=ws1_id)
            _, app_id = upsert_candidate_and_application(
                conn,
                workspace_id=ws1_id,
                job_id=job_id,
                synthetic_label=f"SYN-B03-{uuid.uuid4().hex[:8]}",
                display_label="CAND-001",
                owner_user_id=rec_uid,
            )

        # 1. Scanned short PDF -> needs_attention visible, 0 passages, replaced cleanly by v2
        scanned_pdf = _make_pdf_bytes(["Short scan"])
        r_scan = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            data={
                "kind": "resume",
                "source_key": "resume-primary",
                "file": (io.BytesIO(scanned_pdf), "scan.pdf"),
            },
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        assert r_scan.status_code == 201
        scan_body = r_scan.get_json()
        source_id = uuid.UUID(scan_body["source_id"])
        assert scan_body["version"] == 1
        assert scan_body["processing_state"] == "needs_attention"
        assert scan_body["error_code"] == "insufficient_extracted_text"
        assert scan_body["passage_count"] == 0

        # 2. Replace with full multi-page PDF -> v2 chunked, PII redacted, exact T04 round-trip
        pdf_v2 = _make_pdf_bytes(
            [
                (
                    "Jordan Vance\n"
                    "jordan.vance@example.com | +1-555-310-9911\n"
                    "Experience\n"
                    "Senior Data Engineer at CloudPulse (2022-02 - present)\n"
                    "- Operated a Kafka consumer in production and handled replay after outages.\n"
                    "- Tuned PostgreSQL partitioning for multi-tenant workloads."
                ),
                (
                    "Projects\n"
                    "Schema Registry Guard\n"
                    "- Implemented deterministic Python schema validation pipelines."
                ),
            ],
            metadata_author="Jordan Vance",
        )
        r_v2 = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            data={
                "kind": "resume",
                "source_key": "resume-primary",
                "file": (io.BytesIO(pdf_v2), "resume_v2.pdf"),
            },
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        assert r_v2.status_code == 201
        v2_body = r_v2.get_json()
        assert v2_body["source_id"] == str(source_id)
        assert v2_body["version"] == 2
        assert v2_body["processing_state"] == "chunked"
        assert v2_body["passage_count"] >= 2
        v2_sha = v2_body["content_sha256"]

        # 3. Idempotent re-upload of exact v2 bytes returns 200 without creating v3 or duplicates
        r_v2_dup = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            data={
                "kind": "resume",
                "source_key": "resume-primary",
                "file": (io.BytesIO(pdf_v2), "resume_v2_copy.pdf"),
            },
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        assert r_v2_dup.status_code == 200
        assert r_v2_dup.get_json()["version"] == 2
        assert r_v2_dup.get_json()["created"] is False

        # Verify raw restricted object is stored & matches SHA-256 while never exposed in API JSON
        assert "object_key" not in v2_body
        with admin_engine.connect() as conn:
            obj_key = conn.execute(
                sa.text("SELECT object_key FROM public.source_versions WHERE source_id = :s AND version = 2"),
                {"s": source_id},
            ).scalar_one()
        assert read_verified_source_object(
            object_key=obj_key,
            expected_sha256=v2_sha,
            storage_root=src_storage_root,
        ) == pdf_v2

        # 4. Idempotent reindexing creates zero duplicates
        r_reidx = rec_client.post(
            f"/api/v1/sources/{source_id}/versions/2/reindex",
            headers=rec_csrf,
            json={"force": True},
            base_url="https://localhost",
        )
        assert r_reidx.status_code == 200
        assert r_reidx.get_json()["passage_count"] == v2_body["passage_count"]

        # 5. DOCX source registration preserves heading/paragraph locators & never invents page numbers
        docx_bytes = _make_docx_bytes(
            [
                ("Heading 1", "Experience"),
                ("Heading 2", "Backend Lead @ DeltaCorp"),
                ("Normal", "Designed event-driven Kafka consumer groups and Python microservices with strict SLAs across production clusters."),
                ("Normal", "Mentored backend engineers on SQL query optimization and relational database isolation patterns."),
            ]
        )
        r_docx = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            data={
                "kind": "resume",
                "source_key": "resume-docx",
                "file": (io.BytesIO(docx_bytes), "resume.docx"),
            },
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        assert r_docx.status_code == 201
        docx_src_id = uuid.UUID(r_docx.get_json()["source_id"])
        docx_pass = rec_client.get(
            f"/api/v1/sources/{docx_src_id}/versions/1/passages",
            base_url="https://localhost",
        )
        assert docx_pass.status_code == 200
        for p in docx_pass.get_json()["passages"]:
            assert p["page_number"] is None
            assert p["page_start"] is None
            assert p["paragraph_start"] is not None

        # 5b. External summary registration (github) + GET /applications/{id}/sources list
        r_ext = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            json={
                "kind": "github",
                "source_key": "github-primary",
                "origin": "https://github.com/synth-eng",
                "payload": {
                    "origin": "https://github.com/synth-eng",
                    "bio": "Contact synth.eng@example.com",
                    "repositories": [
                        {
                            "name": "stream-consumer",
                            "summary": "Maintained production Kafka consumer groups with dead-letter recovery.",
                        }
                    ],
                },
            },
            base_url="https://localhost",
        )
        assert r_ext.status_code == 201
        ext_src_id = uuid.UUID(r_ext.get_json()["source_id"])

        list_resp = view_client.get(
            f"/api/v1/applications/{app_id}/sources",
            base_url="https://localhost",
        )
        assert list_resp.status_code == 200
        listed_ids = {s["source_id"] for s in list_resp.get_json()["sources"]}
        assert {str(source_id), str(docx_src_id), str(ext_src_id)}.issubset(listed_ids)

        # 6. Read & T04 round-trip highlight + populate cache as viewer_u
        pass_resp = view_client.get(
            f"/api/v1/sources/{source_id}/versions/2/passages",
            base_url="https://localhost",
        )
        assert pass_resp.status_code == 200
        pass_data = pass_resp.get_json()
        assert "Jordan" not in json.dumps(pass_data)
        target_p = next(p for p in pass_data["passages"] if "Kafka consumer" in p["redacted_text"])
        hl_resp = view_client.get(
            f"/api/v1/sources/{source_id}/versions/2/passages"
            f"?highlight_start={target_p['char_start']}&highlight_end={target_p['char_end']}",
            base_url="https://localhost",
        )
        assert hl_resp.status_code == 200
        assert hl_resp.get_json()["highlighted_text"] == target_p["redacted_text"]

        # Isolation & RBAC checks
        assert adm_client.get(f"/api/v1/sources/{source_id}", base_url="https://localhost").status_code == 404
        assert ws2_client.get(f"/api/v1/sources/{source_id}", base_url="https://localhost").status_code == 404
        assert view_client.delete(
            f"/api/v1/sources/{source_id}",
            headers=view_csrf,
            json={"idempotency_key": "view-del-1"},
            base_url="https://localhost",
        ).status_code == 403

        # 7. T07 DELETE /sources/{id} -> immediate revocation + cache invalidation + idempotent 202 + lease-fenced purge
        del_resp = rec_client.delete(
            f"/api/v1/sources/{source_id}",
            headers=rec_csrf,
            json={"idempotency_key": "purge-key-1", "reason": "candidate_withdrawal"},
            base_url="https://localhost",
        )
        assert del_resp.status_code == 202
        del_data = del_resp.get_json()
        purge_task_id = uuid.UUID(del_data["purge_task_id"])
        assert del_data["state"] == "queued"

        # Repeated DELETE with same idempotency_key returns existing task without duplicate
        del_dup = rec_client.delete(
            f"/api/v1/sources/{source_id}",
            headers=rec_csrf,
            json={"idempotency_key": "purge-key-1"},
            base_url="https://localhost",
        )
        assert del_dup.status_code == 202
        assert del_dup.get_json()["purge_task_id"] == str(purge_task_id)

        # Cached viewer gets immediate 404 after source revocation (permission_revision bumped!)
        assert view_client.get(f"/api/v1/sources/{source_id}", base_url="https://localhost").status_code == 404
        assert view_client.get(
            f"/api/v1/sources/{source_id}/versions/2/passages", base_url="https://localhost"
        ).status_code == 404

        # Lease fencing on purge task: Worker A claims short lease, expires, Worker B reclaims, Worker A rejected!
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=rec_uid, workspace_id=ws1_id)
            claim_a = claim_next_purge_task(
                conn, worker_id="purge-worker-a", lease_seconds=0.1, workspace_id=ws1_id, task_id=purge_task_id
            )
            assert claim_a is not None
            assert renew_purge_task_lease(conn, claim=claim_a, lease_seconds=0.1) is True

        time.sleep(0.2)

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=rec_uid, workspace_id=ws1_id)
            claim_b = claim_next_purge_task(
                conn, worker_id="purge-worker-b", lease_seconds=30.0, workspace_id=ws1_id, task_id=purge_task_id
            )
            assert claim_b is not None
            assert claim_b.lease_generation > claim_a.lease_generation

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=rec_uid, workspace_id=ws1_id)
            with pytest.raises(StaleLeaseError):
                execute_and_commit_purge_task(conn, claim=claim_a, storage_root=src_storage_root)

        # Winning worker executes physical + logical purge
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=rec_uid, workspace_id=ws1_id)
            purge_res = execute_and_commit_purge_task(conn, claim=claim_b, storage_root=src_storage_root)
            assert purge_res.purged_passages_count >= 2
            assert purge_res.purged_objects_count >= 2

        # Physical object removed, DB passages deleted, source_versions scrubbed & sealed
        with pytest.raises(Exception):
            read_verified_source_object(object_key=obj_key, expected_sha256=v2_sha, storage_root=src_storage_root)

        task_poll = rec_client.get(f"/api/v1/source-purge-tasks/{purge_task_id}", base_url="https://localhost")
        assert task_poll.status_code == 200
        assert task_poll.get_json()["state"] == "completed"

        with admin_engine.connect() as conn:
            p_left = conn.execute(
                sa.text("SELECT count(*) FROM public.source_passages WHERE source_id = :s"), {"s": source_id}
            ).scalar_one()
            assert p_left == 0
            sv_rows = conn.execute(
                sa.text(
                    "SELECT processing_state, redacted_text, object_key, purged_at "
                    "FROM public.source_versions WHERE source_id = :s"
                ),
                {"s": source_id},
            ).all()
            for st, rtxt, ok, pat in sv_rows:
                assert st == "purged"
                assert rtxt is None
                assert ok is None
                assert pat is not None
            # Audit logs contain zero raw text / names
            aud_rows = conn.execute(
                sa.text("SELECT action, metadata_json FROM public.audit_logs WHERE workspace_id = :w"),
                {"w": ws1_id},
            ).all()
            assert any(a == "source.purge.completed" for a, _ in aud_rows)
            assert "Jordan" not in json.dumps([m for _, m in aud_rows])

        # Re-registering on purged source_key must fail closed (no resurrection)
        r_revive = rec_client.post(
            f"/api/v1/applications/{app_id}/sources",
            headers=rec_csrf,
            data={
                "kind": "resume",
                "source_key": "resume-primary",
                "file": (io.BytesIO(pdf_v2), "revive.pdf"),
            },
            content_type="multipart/form-data",
            base_url="https://localhost",
        )
        assert r_revive.status_code == 409

        # Also clean up docx source via helper run_next_purge_task
        d2 = rec_client.delete(
            f"/api/v1/sources/{docx_src_id}",
            headers=rec_csrf,
            json={"idempotency_key": "purge-docx-1"},
            base_url="https://localhost",
        )
        assert d2.status_code == 202
        assert run_next_purge_task(app_engine, user_id=rec_uid, workspace_id=ws1_id, worker_id="w-clean", storage_root=src_storage_root) is True

        d3 = rec_client.delete(
            f"/api/v1/sources/{ext_src_id}",
            headers=rec_csrf,
            json={"idempotency_key": "purge-ext-1"},
            base_url="https://localhost",
        )
        assert d3.status_code == 202
        assert run_next_purge_task(app_engine, user_id=rec_uid, workspace_id=ws1_id, worker_id="w-clean", storage_root=src_storage_root) is True
    finally:
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            ws_list = [w for w in (ws1_id, ws2_id) if w is not None]
            if ws_list:
                conn.execute(sa.text("DELETE FROM public.source_purge_tasks WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.source_passages WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.source_versions WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.sources WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("ALTER TABLE public.job_versions DISABLE TRIGGER trg_prevent_job_version_mutation"))
                try:
                    conn.execute(sa.text("DELETE FROM public.job_versions WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                finally:
                    conn.execute(sa.text("ALTER TABLE public.job_versions ENABLE TRIGGER trg_prevent_job_version_mutation"))
                conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = ANY(:w)"), {"w": ws_list})
                conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = ANY(:w)"), {"w": ws_list})
            if created_user_ids:
                conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:u)"), {"u": created_user_ids})
        dispose_auth_engines()
