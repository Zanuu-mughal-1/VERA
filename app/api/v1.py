"""B02-T7 Versioned Workspace API (`/api/v1/...`).

Integrates Minimal Pilot Auth (`app.auth`), RBAC & pre-GUC verification (`app.auth.rbac`),
and B02-T6 persistence (`app.services.persistence`) without touching legacy B01 routes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, Response, g, jsonify, make_response, request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from werkzeug.exceptions import RequestEntityTooLarge

from app.auth import api_error_response, register_auth_blueprint
from app.auth.rbac import (
    JOB_ROLES,
    AuthorizationError,
    JobGrantContext,
    RbacError,
    ResourceNotFoundError,
    ValidationRbacError,
    WorkspaceContext,
    assert_can_manage_membership,
    get_workspace_role_rank,
    normalize_job_grant,
    record_audit_event,
    verify_and_bind_workspace_context,
)
from app.auth.sessions import SessionIdentity, get_auth_engine
from app.config import Settings, get_settings
from app.reporting.run_export import run_export_to_csv, run_export_to_excel
from app.services.persistence import (
    PersistenceReadCache,
    approve_job_version,
    create_draft_version,
    create_idempotent_evaluation_run,
    create_job,
    derive_external_ref_hmac,
    export_run_results_checked,
    get_run_results_checked,
    upsert_candidate_and_application,
)
from app.services.run_uploads import (
    RunStorageError,
    StagedUploadItem,
    cleanup_run_upload_bundle,
    persist_run_upload_bundle,
)
from app.storage.sources import (
    ALLOWED_SOURCE_KINDS,
    get_source_checked,
    get_source_passages_checked,
    list_application_sources_checked,
    register_and_ingest_source,
    reindex_source_version,
    request_source_purge,
    validate_external_origin_url,
)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_EXTERNAL_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_EXTERNAL_REQUEST_BYTES = MAX_EXTERNAL_UPLOAD_BYTES + 16 * 1024
MAX_BATCH_FILES = 50
ALLOWED_RESUME_EXTENSIONS = frozenset({".pdf", ".docx"})
_ALLOWED_PDF_MIMETYPES = frozenset({"", "application/pdf", "application/x-pdf", "application/octet-stream"})
_ALLOWED_DOCX_MIMETYPES = frozenset(
    {
        "",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
        "application/zip",
    }
)
ALLOWED_JOB_STATUSES = frozenset({"open", "paused", "closed", "archived"})
ALLOWED_APP_STAGES = frozenset(
    {"submitted", "screened", "shortlisted", "interviewing", "offer", "hired", "rejected", "withdrawn"}
)
ALLOWED_RUN_CANDIDATE_STATUSES = frozenset({"ranked", "needs_attention", "failed"})
_TERMINAL_RUN_STATUSES = frozenset({"completed", "partial", "failed"})
WRITER_JOB_ROLES = frozenset({"job_recruiter", "hiring_manager"})

_READ_CACHE = PersistenceReadCache(maxsize=256)


class _TerminalOnlyReadCache(PersistenceReadCache):
    """Cache adapter ensuring non-terminal (`queued`/`running`) runs never populate or hit `_READ_CACHE`."""

    def __init__(self, backing: PersistenceReadCache) -> None:
        self._backing = backing
        self._maxsize = backing._maxsize

    @property
    def _store(self):  # type: ignore[override]
        return self._backing._store

    def get(self, key: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
        val = self._backing.get(key)
        if val is not None and val.get("status") not in _TERMINAL_RUN_STATUSES:
            return None
        return val

    def set(self, key: Tuple[Any, ...], value: Dict[str, Any]) -> None:
        if isinstance(value, dict) and value.get("status") in _TERMINAL_RUN_STATUSES:
            self._backing.set(key, value)

    def clear(self) -> None:
        self._backing.clear()


_TERMINAL_READ_CACHE = _TerminalOnlyReadCache(_READ_CACHE)

v1_bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")


@v1_bp.record_once
def _ensure_auth_blueprint_registered(state: Any) -> None:
    """Guarantee Minimal Pilot Auth routes and `/api/v1/*` before_request guards are active."""
    register_auth_blueprint(state.app)


@v1_bp.after_request
def _no_store_v1_headers(response: Response) -> Response:
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@v1_bp.app_errorhandler(413)
def _handle_v1_payload_too_large(_exc: Any):
    if request.path == "/api/v1" or request.path.startswith("/api/v1/"):
        msg = (
            "External source snapshot exceeds 2 MB limit."
            if getattr(request, "max_content_length", None) == MAX_EXTERNAL_REQUEST_BYTES
            else "Total upload size exceeds the 50 MB limit."
        )
        return api_error_response(
            "PAYLOAD_TOO_LARGE",
            msg,
            413,
            retryable=False,
        )
    return jsonify({"error": "Uploaded payload exceeds maximum allowed size."}), 413


def _json_ok(payload: Dict[str, Any], status: int = 200) -> Response:
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _parse_uuid(raw: Any, field_name: str) -> uuid.UUID:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationRbacError(f"{field_name} must be a valid UUID string.")
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        raise ValidationRbacError(f"{field_name} must be a valid UUID string.") from exc


def _parse_optional_int(raw: Any, field_name: str, *, min_val: Optional[int] = None, max_val: Optional[int] = None) -> Optional[int]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValidationRbacError(f"{field_name} must be an integer.")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationRbacError(f"{field_name} must be an integer.") from exc
    if min_val is not None and val < min_val:
        raise ValidationRbacError(f"{field_name} must be >= {min_val}.")
    if max_val is not None and val > max_val:
        raise ValidationRbacError(f"{field_name} must be <= {max_val}.")
    return val


def _parse_optional_json_bool(body: Dict[str, Any], field_name: str, *, default: bool) -> bool:
    if field_name not in body:
        return default
    val = body[field_name]
    if not isinstance(val, bool):
        raise ValidationRbacError(f"{field_name} must be a JSON boolean (true or false).")
    return val


def _parse_optional_float(raw: Any, field_name: str) -> Optional[float]:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValidationRbacError(f"{field_name} must be numeric.")
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationRbacError(f"{field_name} must be numeric.") from exc


def _parse_optional_string(body: Dict[str, Any], field_name: str) -> Optional[str]:
    if field_name not in body or body[field_name] is None:
        return None
    val = body[field_name]
    if not isinstance(val, str):
        raise ValidationRbacError(f"{field_name} must be a string.")
    return val


def _read_bounded_upload(file_storage: Any, max_bytes: int) -> Optional[bytes]:
    """Read at most ``max_bytes + 1`` bytes from an uploaded file stream; return ``None`` if exceeded."""
    stream = getattr(file_storage, "stream", None) or file_storage
    data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    return data


def _validate_resume_upload(suffix: str, raw_mimetype: Optional[str], raw_bytes: bytes) -> str:
    """Validate uploaded resume MIME type and container/magic signature against extension."""
    clean_mime = (raw_mimetype or "").split(";", 1)[0].strip().lower()
    if suffix == ".pdf":
        if clean_mime not in _ALLOWED_PDF_MIMETYPES:
            raise ValidationRbacError(f"Content-Type {clean_mime!r} does not match .pdf resume upload.")
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            raise ValidationRbacError("Uploaded .pdf file does not have a valid %PDF- header.")
        return "application/pdf"

    if suffix == ".docx":
        if clean_mime not in _ALLOWED_DOCX_MIMETYPES:
            raise ValidationRbacError(f"Content-Type {clean_mime!r} does not match .docx resume upload.")
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise ValidationRbacError("Uploaded .docx file is not a valid ZIP/OOXML container.")
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                names = set(zf.namelist())
        except (zipfile.BadZipFile, ValueError) as exc:
            raise ValidationRbacError("Uploaded .docx file is malformed.") from exc
        if "[Content_Types].xml" not in names or "word/document.xml" not in names:
            raise ValidationRbacError("Uploaded .docx archive does not contain required OOXML entries.")
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    raise ValidationRbacError(f"Unsupported file extension {suffix!r}; allowed: .pdf, .docx.")


def _get_session_and_token() -> Tuple[SessionIdentity, str]:
    session_identity: Optional[SessionIdentity] = getattr(g, "auth_session", None)
    raw_token: Optional[str] = getattr(g, "raw_session_token", None)
    if session_identity is None or not raw_token:
        raise RbacError("UNAUTHENTICATED", "Authentication required.", 401)
    return session_identity, raw_token


def _resolve_target_workspace_id(session: SessionIdentity) -> uuid.UUID:
    header_ws = request.headers.get("X-Workspace-Id")
    if header_ws is not None and header_ws.strip():
        return _parse_uuid(header_ws, "X-Workspace-Id")
    if session.active_workspace_id is None:
        raise ValidationRbacError("No active workspace selected. Call POST /api/v1/auth/workspace first.")
    return session.active_workspace_id


def _resolve_expected_permission_revision(body: Optional[Dict[str, Any]] = None) -> Optional[int]:
    raw_hdr = request.headers.get("X-Expected-Permission-Revision")
    if raw_hdr is not None and raw_hdr.strip():
        return _parse_optional_int(raw_hdr, "X-Expected-Permission-Revision", min_val=1)
    raw_q = request.args.get("expected_permission_revision")
    if raw_q is not None and raw_q.strip():
        return _parse_optional_int(raw_q, "expected_permission_revision", min_val=1)
    if isinstance(body, dict) and "expected_permission_revision" in body:
        return _parse_optional_int(body.get("expected_permission_revision"), "expected_permission_revision", min_val=1)
    return None


def _get_json_object() -> Dict[str, Any]:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValidationRbacError("Request body must be a JSON object.")
    return body


def _handle_rbac_or_db_error(exc: Exception) -> Response:
    if isinstance(exc, RbacError):
        return api_error_response(
            exc.code,
            exc.message,
            exc.status,
            retryable=bool(getattr(exc, "retryable", False)),
        )
    if isinstance(exc, DBAPIError):
        return api_error_response(
            "BACKEND_ERROR",
            "Persistence service is temporarily unavailable.",
            503,
            retryable=True,
        )
    raise exc


def _assert_can_write_job(
    ws_ctx: WorkspaceContext,
    job_grant: Optional[JobGrantContext],
    *,
    is_restricted: bool,
) -> None:
    if job_grant is not None:
        if job_grant.job_role not in WRITER_JOB_ROLES:
            raise AuthorizationError("Writer job grant (job_recruiter or hiring_manager) required.")
        return
    if is_restricted:
        raise ResourceNotFoundError("Job not found.")
    if get_workspace_role_rank(ws_ctx.role) < 2:
        raise AuthorizationError("Writer workspace role required to modify jobs.")


def _assert_can_manage_job_grants(
    ws_ctx: WorkspaceContext,
    job_grant: Optional[JobGrantContext],
    *,
    is_restricted: bool,
) -> None:
    if is_restricted and job_grant is None:
        raise ResourceNotFoundError("Job not found.")
    if job_grant is not None and job_grant.job_role == "hiring_manager":
        return
    if get_workspace_role_rank(ws_ctx.role) >= 3:
        return
    raise AuthorizationError("Only hiring_manager grant holders or workspace admin/owner may manage job grants.")


def _load_job_flags(conn: Any, workspace_id: uuid.UUID, job_id: uuid.UUID) -> bool:
    is_restr = conn.execute(
        text("SELECT is_restricted FROM public.jobs WHERE workspace_id = :ws_id AND id = :job_id"),
        {"ws_id": workspace_id, "job_id": job_id},
    ).scalar_one_or_none()
    if is_restr is None:
        raise ResourceNotFoundError("Job not found.")
    return bool(is_restr)


def encode_app_cursor(
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    created_at_iso: str,
    app_id: uuid.UUID,
    filters_digest: str,
    settings: Settings,
) -> str:
    """Create an HMAC-SHA256 integrity-protected keyset pagination cursor."""
    payload = json.dumps(
        {
            "ws": str(workspace_id),
            "job": str(job_id),
            "ts": created_at_iso,
            "id": str(app_id),
            "f": filters_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(
        settings.session_secret_key.encode("utf-8"),
        f"app_cursor:{b64}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def decode_app_cursor(
    cursor: str,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    filters_digest: str,
    settings: Settings,
) -> Tuple[datetime, uuid.UUID]:
    """Validate cursor signature and scope (`workspace_id`, `job_id`, filters), raising `ValueError` on tampering."""
    if not cursor or "." not in cursor:
        raise ValueError("Malformed pagination cursor.")
    parts = cursor.split(".")
    if len(parts) != 2:
        raise ValueError("Malformed pagination cursor.")
    b64, provided_sig = parts
    expected_sig = hmac.new(
        settings.session_secret_key.encode("utf-8"),
        f"app_cursor:{b64}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise ValueError("Invalid pagination cursor signature.")

    padded = b64 + ("=" * ((4 - len(b64) % 4) % 4))
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Malformed cursor payload.")
    if (
        data.get("ws") != str(workspace_id)
        or data.get("job") != str(job_id)
        or data.get("f") != filters_digest
    ):
        raise ValueError("Cursor does not match requested job or filters.")

    ts = datetime.fromisoformat(str(data["ts"]))
    aid = uuid.UUID(str(data["id"]))
    return ts, aid


# ---------------------------------------------------------------------------
# Workspace & Membership Endpoints
# ---------------------------------------------------------------------------


@v1_bp.route("/workspaces", methods=["GET"])
def list_workspaces() -> Response:
    try:
        session, _ = _get_session_and_token()
        settings = get_settings()
        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            conn.execute(
                text("SELECT pg_catalog.set_config('app.current_user_id', :uid, true)"),
                {"uid": str(session.user_id)},
            )
            rows = conn.execute(
                text(
                    "SELECT workspace_id, slug, name, role, permission_revision "
                    "FROM vera_security.list_user_workspaces()"
                )
            ).all()
        return _json_ok(
            {
                "workspaces": [
                    {
                        "workspace_id": str(r[0]),
                        "slug": str(r[1]),
                        "name": str(r[2]),
                        "role": str(r[3]),
                        "permission_revision": int(r[4]),
                    }
                    for r in rows
                ]
            }
        )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/workspaces/<ws_id_raw>/memberships", methods=["GET", "POST", "PATCH", "DELETE"])
@v1_bp.route("/workspaces/<ws_id_raw>/memberships/<member_uid_raw>", methods=["PATCH", "DELETE"])
def workspace_memberships(ws_id_raw: str, member_uid_raw: Optional[str] = None) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _parse_uuid(ws_id_raw, "workspace_id")
        body = _get_json_object() if request.method in ("POST", "PATCH") else (request.get_json(silent=True) or {})
        expected_rev = _resolve_expected_permission_revision(body if isinstance(body, dict) else None)
        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )

            if request.method == "GET":
                rows = conn.execute(
                    text(
                        "SELECT user_id, email, role, is_active "
                        "FROM vera_security.list_workspace_members(:ws_id)"
                    ),
                    {"ws_id": ws_id},
                ).all()
                return _json_ok(
                    {
                        "workspace_id": str(ws_id),
                        "permission_revision": gate.workspace.permission_revision,
                        "memberships": [
                            {
                                "user_id": str(r[0]),
                                "email": str(r[1]),
                                "role": str(r[2]),
                                "is_active": bool(r[3]),
                            }
                            for r in rows
                        ],
                    }
                )

            target_uid_raw = member_uid_raw or (body.get("user_id") if isinstance(body, dict) else None) or request.args.get("user_id")
            target_uid = _parse_uuid(target_uid_raw, "user_id")

            existing_row = conn.execute(
                text(
                    "SELECT role, is_active FROM public.workspace_memberships "
                    "WHERE workspace_id = :ws_id AND user_id = :uid"
                ),
                {"ws_id": ws_id, "uid": target_uid},
            ).one_or_none()

            if request.method == "POST":
                role = body.get("role")
                if not isinstance(role, str) or not role.strip():
                    raise ValidationRbacError("role is required.")
                clean_role = role.strip()
                if existing_row is not None:
                    raise RbacError("CONFLICT", "User already has a membership in this workspace.", 409)
                assert_can_manage_membership(
                    actor_role=gate.workspace.role,
                    target_current_role=None,
                    target_new_role=clean_role,
                    actor_user_id=session.user_id,
                    target_user_id=target_uid,
                )
                user_exists = conn.execute(
                    text("SELECT 1 FROM public.users WHERE id = :uid"),
                    {"uid": target_uid},
                ).scalar_one_or_none()
                if user_exists is None:
                    raise ResourceNotFoundError("Target user not found.")

                conn.execute(
                    text(
                        "INSERT INTO public.workspace_memberships (workspace_id, user_id, role, is_active) "
                        "VALUES (:ws_id, :uid, :role, true)"
                    ),
                    {"ws_id": ws_id, "uid": target_uid, "role": clean_role},
                )
                record_audit_event(
                    conn,
                    workspace_id=ws_id,
                    actor_user_id=session.user_id,
                    action="membership.created",
                    resource_type="workspace_membership",
                    resource_id=str(target_uid),
                    trace_id=getattr(g, "trace_id", None),
                    metadata={"role": clean_role, "target_user_id": str(target_uid)},
                )
                return _json_ok(
                    {"workspace_id": str(ws_id), "user_id": str(target_uid), "role": clean_role, "is_active": True},
                    201,
                )

            if existing_row is None:
                raise ResourceNotFoundError("Membership not found.")
            current_role, current_active = str(existing_row[0]), bool(existing_row[1])

            if request.method == "PATCH":
                new_role_raw = body.get("role") if "role" in body else current_role
                if not isinstance(new_role_raw, str) or not new_role_raw.strip():
                    raise ValidationRbacError("role must be a valid workspace role.")
                new_role = new_role_raw.strip()
                new_active = _parse_optional_json_bool(body, "is_active", default=current_active)
                assert_can_manage_membership(
                    actor_role=gate.workspace.role,
                    target_current_role=current_role,
                    target_new_role=new_role,
                    actor_user_id=session.user_id,
                    target_user_id=target_uid,
                )
                conn.execute(
                    text(
                        "UPDATE public.workspace_memberships "
                        "SET role = :role, is_active = :active, updated_at = pg_catalog.now() "
                        "WHERE workspace_id = :ws_id AND user_id = :uid"
                    ),
                    {"ws_id": ws_id, "uid": target_uid, "role": new_role, "active": new_active},
                )
                record_audit_event(
                    conn,
                    workspace_id=ws_id,
                    actor_user_id=session.user_id,
                    action="membership.updated",
                    resource_type="workspace_membership",
                    resource_id=str(target_uid),
                    trace_id=getattr(g, "trace_id", None),
                    metadata={
                        "previous_role": current_role,
                        "new_role": new_role,
                        "is_active": new_active,
                        "target_user_id": str(target_uid),
                    },
                )
                return _json_ok(
                    {"workspace_id": str(ws_id), "user_id": str(target_uid), "role": new_role, "is_active": new_active}
                )

            # DELETE
            assert_can_manage_membership(
                actor_role=gate.workspace.role,
                target_current_role=current_role,
                target_new_role=None,
                actor_user_id=session.user_id,
                target_user_id=target_uid,
            )
            conn.execute(
                text(
                    "DELETE FROM public.workspace_memberships "
                    "WHERE workspace_id = :ws_id AND user_id = :uid"
                ),
                {"ws_id": ws_id, "uid": target_uid},
            )
            record_audit_event(
                conn,
                workspace_id=ws_id,
                actor_user_id=session.user_id,
                action="membership.removed",
                resource_type="workspace_membership",
                resource_id=str(target_uid),
                trace_id=getattr(g, "trace_id", None),
                metadata={"previous_role": current_role, "target_user_id": str(target_uid)},
            )
            return _json_ok({"deleted": True, "workspace_id": str(ws_id), "user_id": str(target_uid)})
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


# ---------------------------------------------------------------------------
# Jobs, Versions, Approval & Grants Endpoints
# ---------------------------------------------------------------------------


@v1_bp.route("/jobs", methods=["GET", "POST"])
def jobs_collection() -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        body = _get_json_object() if request.method == "POST" else None
        expected_rev = _resolve_expected_permission_revision(body)
        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )

            if request.method == "GET":
                rows = conn.execute(
                    text(
                        """
                        SELECT id, title, status, is_restricted, current_version, created_at, updated_at
                        FROM public.jobs
                        WHERE workspace_id = :ws_id
                        ORDER BY created_at DESC, id DESC
                        """
                    ),
                    {"ws_id": ws_id},
                ).all()
                return _json_ok(
                    {
                        "workspace_id": str(ws_id),
                        "permission_revision": gate.workspace.permission_revision,
                        "jobs": [
                            {
                                "job_id": str(r[0]),
                                "title": str(r[1]),
                                "status": str(r[2]),
                                "is_restricted": bool(r[3]),
                                "current_version": int(r[4]),
                                "created_at": r[5].isoformat(),
                                "updated_at": r[6].isoformat(),
                            }
                            for r in rows
                        ],
                    }
                )

            if get_workspace_role_rank(gate.workspace.role) < 2:
                raise AuthorizationError("Workspace writer role required to create jobs.")

            assert body is not None
            title = body.get("title")
            if not isinstance(title, str) or not title.strip():
                raise ValidationRbacError("title must be a non-empty string.")
            if "role_title" in body and body["role_title"] is not None:
                role_title = body["role_title"]
                if not isinstance(role_title, str) or not role_title.strip():
                    raise ValidationRbacError("role_title must be a non-empty string.")
            else:
                role_title = title

            responsibilities = [] if body.get("responsibilities") is None else body.get("responsibilities")
            requirements = [] if body.get("requirements") is None else body.get("requirements")
            if not isinstance(responsibilities, list) or not isinstance(requirements, list):
                raise ValidationRbacError("responsibilities and requirements must be lists.")
            if any(not isinstance(item, str) for item in responsibilities):
                raise ValidationRbacError("responsibilities items must be strings.")
            if any(not isinstance(item, dict) for item in requirements):
                raise ValidationRbacError("requirements items must be objects.")

            min_exp = _parse_optional_float(body.get("minimum_experience_years"), "minimum_experience_years")
            seniority = _parse_optional_string(body, "seniority")
            location = _parse_optional_string(body, "location")

            is_restricted = _parse_optional_json_bool(body, "is_restricted", default=True)
            default_creator_role = "job_recruiter" if gate.workspace.role == "recruiter" else "hiring_manager"
            if "creator_job_role" in body and body["creator_job_role"] is not None:
                raw_creator_role = body["creator_job_role"]
                if not isinstance(raw_creator_role, str) or not raw_creator_role.strip():
                    raise ValidationRbacError("creator_job_role must be a valid job role.")
                creator_job_role = raw_creator_role.strip()
                if creator_job_role not in JOB_ROLES:
                    raise ValidationRbacError(f"Unsupported job grant role: {creator_job_role!r}")
            else:
                creator_job_role = default_creator_role

            creator_can_export = _parse_optional_json_bool(body, "creator_can_export", default=False)
            if gate.workspace.role == "recruiter":
                if creator_job_role == "hiring_manager":
                    raise AuthorizationError("Workspace recruiters cannot self-assign hiring_manager role on job creation.")
                if creator_can_export:
                    raise AuthorizationError("Workspace recruiters cannot self-grant export permission.")

            created = create_job(
                conn,
                workspace_id=ws_id,
                creator_user_id=session.user_id,
                title=title,
                role_title=role_title,
                responsibilities=responsibilities,
                requirements=requirements,
                seniority=seniority,
                minimum_experience_years=min_exp,
                location=location,
                is_restricted=is_restricted,
                creator_job_role=creator_job_role,
                creator_can_export=creator_can_export,
                trace_id=getattr(g, "trace_id", None),
            )
            return _json_ok(
                {
                    "job_id": str(created.job_id),
                    "job_version_id": str(created.job_version_id),
                    "version": created.version,
                    "status": created.status,
                    "is_restricted": created.is_restricted,
                },
                201,
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>", methods=["GET", "PATCH"])
def job_detail(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        body = _get_json_object() if request.method == "PATCH" else None
        expected_rev = _resolve_expected_permission_revision(body)
        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )

            job_row = conn.execute(
                text(
                    "SELECT id, title, status, is_restricted, current_version, created_at, updated_at "
                    "FROM public.jobs WHERE workspace_id = :ws_id AND id = :job_id"
                ),
                {"ws_id": ws_id, "job_id": job_id},
            ).one_or_none()
            if job_row is None:
                raise ResourceNotFoundError("Job not found.")

            if request.method == "PATCH":
                is_restricted = bool(job_row[3])
                _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)
                assert body is not None

                if "title" in body:
                    if not isinstance(body["title"], str) or not body["title"].strip():
                        raise ValidationRbacError("Job title must be a non-empty string.")
                    new_title = body["title"].strip()[:255]
                else:
                    new_title = str(job_row[1])
                if "status" in body:
                    if not isinstance(body["status"], str) or not body["status"].strip():
                        raise ValidationRbacError("Job status must be a string.")
                    new_status = body["status"].strip()
                else:
                    new_status = str(job_row[2]).strip()
                if new_status not in ALLOWED_JOB_STATUSES:
                    raise ValidationRbacError(f"Unsupported job status: {new_status!r}")
                new_restricted = _parse_optional_json_bool(body, "is_restricted", default=is_restricted)

                conn.execute(
                    text(
                        """
                        UPDATE public.jobs
                        SET title = :title,
                            status = :status,
                            is_restricted = :restricted,
                            updated_at = pg_catalog.now()
                        WHERE workspace_id = :ws_id AND id = :job_id
                        """
                    ),
                    {
                        "title": new_title,
                        "status": new_status,
                        "restricted": new_restricted,
                        "ws_id": ws_id,
                        "job_id": job_id,
                    },
                )
                record_audit_event(
                    conn,
                    workspace_id=ws_id,
                    actor_user_id=session.user_id,
                    action="job.updated",
                    resource_type="job",
                    resource_id=str(job_id),
                    trace_id=getattr(g, "trace_id", None),
                    metadata={"is_restricted": new_restricted},
                )
                return _json_ok(
                    {
                        "job_id": str(job_id),
                        "title": new_title,
                        "status": new_status,
                        "is_restricted": new_restricted,
                        "current_version": int(job_row[4]),
                    }
                )

            versions = conn.execute(
                text(
                    """
                    SELECT id, version, status, role_title, seniority, minimum_experience_years,
                           location, jd_sha256, approved_by, approved_at, created_at
                    FROM public.job_versions
                    WHERE workspace_id = :ws_id AND job_id = :job_id
                    ORDER BY version DESC
                    """
                ),
                {"ws_id": ws_id, "job_id": job_id},
            ).all()

            return _json_ok(
                {
                    "job_id": str(job_row[0]),
                    "workspace_id": str(ws_id),
                    "title": str(job_row[1]),
                    "status": str(job_row[2]),
                    "is_restricted": bool(job_row[3]),
                    "current_version": int(job_row[4]),
                    "permission_revision": gate.workspace.permission_revision,
                    "grant": (
                        {
                            "job_role": gate.job_grant.job_role,
                            "can_export": gate.job_grant.can_export,
                        }
                        if gate.job_grant
                        else None
                    ),
                    "versions": [
                        {
                            "job_version_id": str(v[0]),
                            "version": int(v[1]),
                            "status": str(v[2]),
                            "role_title": str(v[3]),
                            "seniority": v[4],
                            "minimum_experience_years": v[5],
                            "location": v[6],
                            "jd_sha256": str(v[7]),
                            "approved_by": str(v[8]) if v[8] else None,
                            "approved_at": v[9].isoformat() if v[9] else None,
                            "created_at": v[10].isoformat(),
                        }
                        for v in versions
                    ],
                }
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>/versions", methods=["POST"])
def create_job_version_draft(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        body = _get_json_object()
        expected_rev = _resolve_expected_permission_revision(body)
        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            is_restricted = _load_job_flags(conn, ws_id, job_id)
            # Enforce explicit writer role BEFORE create_draft_version (RLS accessibility alone is insufficient)
            _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)

            role_title = body.get("role_title")
            if not isinstance(role_title, str) or not role_title.strip():
                raise ValidationRbacError("role_title is required.")
            expected_ver = _parse_optional_int(body.get("expected_version"), "expected_version", min_val=1)
            responsibilities = [] if body.get("responsibilities") is None else body.get("responsibilities")
            requirements = [] if body.get("requirements") is None else body.get("requirements")
            if not isinstance(responsibilities, list) or not isinstance(requirements, list):
                raise ValidationRbacError("responsibilities and requirements must be lists.")
            if any(not isinstance(item, str) for item in responsibilities):
                raise ValidationRbacError("responsibilities items must be strings.")
            if any(not isinstance(item, dict) for item in requirements):
                raise ValidationRbacError("requirements items must be objects.")

            min_exp = _parse_optional_float(body.get("minimum_experience_years"), "minimum_experience_years")
            seniority = _parse_optional_string(body, "seniority")
            location = _parse_optional_string(body, "location")

            draft = create_draft_version(
                conn,
                workspace_id=ws_id,
                job_id=job_id,
                role_title=role_title,
                expected_version=expected_ver,
                responsibilities=responsibilities,
                requirements=requirements,
                seniority=seniority,
                minimum_experience_years=min_exp,
                location=location,
                actor_user_id=session.user_id,
                trace_id=getattr(g, "trace_id", None),
            )
            return _json_ok(
                {
                    "job_version_id": str(draft.job_version_id),
                    "job_id": str(draft.job_id),
                    "version": draft.version,
                    "status": draft.status,
                    "jd_sha256": draft.jd_sha256,
                },
                201,
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>/approve", methods=["POST"])
def approve_job_draft_version(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        body = _get_json_object()
        expected_rev = _resolve_expected_permission_revision(body)

        expected_version = _parse_optional_int(body.get("expected_version"), "expected_version", min_val=1)
        if expected_version is None:
            raise ValidationRbacError("expected_version is required.")

        jv_id_raw = body.get("job_version_id")
        jv_id = _parse_uuid(jv_id_raw, "job_version_id") if jv_id_raw is not None else None

        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
                require_approve=True,
            )
            approved = approve_job_version(
                conn,
                workspace_id=ws_id,
                job_id=job_id,
                approver_user_id=session.user_id,
                expected_version=expected_version,
                job_version_id=jv_id,
                trace_id=getattr(g, "trace_id", None),
            )
            return _json_ok(
                {
                    "job_version_id": str(approved.job_version_id),
                    "job_id": str(approved.job_id),
                    "version": approved.version,
                    "status": approved.status,
                    "approved_by": str(approved.approved_by) if approved.approved_by else None,
                    "approved_at": approved.approved_at.isoformat() if approved.approved_at else None,
                }
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>/grants", methods=["GET", "POST", "DELETE"])
@v1_bp.route("/jobs/<job_id_raw>/grants/<target_uid_raw>", methods=["DELETE"])
def manage_job_grants(job_id_raw: str, target_uid_raw: Optional[str] = None) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        body = _get_json_object() if request.method == "POST" else (request.get_json(silent=True) or {})
        expected_rev = _resolve_expected_permission_revision(body if isinstance(body, dict) else None)
        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            is_restricted = _load_job_flags(conn, ws_id, job_id)
            _assert_can_manage_job_grants(gate.workspace, gate.job_grant, is_restricted=is_restricted)

            if request.method == "GET":
                rows = conn.execute(
                    text(
                        """
                        SELECT user_id, job_role, can_export, granted_by, created_at, updated_at
                        FROM public.job_grants
                        WHERE workspace_id = :ws_id AND job_id = :job_id
                        ORDER BY created_at ASC, user_id ASC
                        """
                    ),
                    {"ws_id": ws_id, "job_id": job_id},
                ).all()
                return _json_ok(
                    {
                        "workspace_id": str(ws_id),
                        "job_id": str(job_id),
                        "permission_revision": gate.workspace.permission_revision,
                        "grants": [
                            {
                                "user_id": str(r[0]),
                                "job_role": str(r[1]),
                                "can_export": bool(r[2]),
                                "granted_by": str(r[3]) if r[3] is not None else None,
                                "created_at": r[4].isoformat() if r[4] is not None else None,
                                "updated_at": r[5].isoformat() if r[5] is not None else None,
                            }
                            for r in rows
                        ],
                    }
                )

            uid_val = target_uid_raw or (body.get("user_id") if isinstance(body, dict) else None) or request.args.get("user_id")
            target_uid = _parse_uuid(uid_val, "user_id")

            if request.method == "POST":
                raw_role = body.get("job_role")
                if not isinstance(raw_role, str):
                    raise ValidationRbacError("job_role is required.")
                can_export_req = _parse_optional_json_bool(body, "can_export", default=False)
                norm_role, norm_export = normalize_job_grant(raw_role.strip(), can_export_req)

                active_member = conn.execute(
                    text(
                        "SELECT 1 FROM public.workspace_memberships "
                        "WHERE workspace_id = :ws_id AND user_id = :uid AND is_active IS TRUE"
                    ),
                    {"ws_id": ws_id, "uid": target_uid},
                ).scalar_one_or_none()
                if active_member is None:
                    raise ValidationRbacError("Target user must be an active member of the workspace.")

                conn.execute(
                    text(
                        """
                        INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role, can_export, granted_by)
                        VALUES (:ws_id, :job_id, :uid, :jrole, :can_exp, :gb)
                        ON CONFLICT (workspace_id, job_id, user_id)
                        DO UPDATE SET job_role = EXCLUDED.job_role,
                                      can_export = EXCLUDED.can_export,
                                      granted_by = EXCLUDED.granted_by,
                                      updated_at = pg_catalog.now()
                        """
                    ),
                    {
                        "ws_id": ws_id,
                        "job_id": job_id,
                        "uid": target_uid,
                        "jrole": norm_role,
                        "can_exp": norm_export,
                        "gb": session.user_id,
                    },
                )
                record_audit_event(
                    conn,
                    workspace_id=ws_id,
                    actor_user_id=session.user_id,
                    action="job_grant.upserted",
                    resource_type="job_grant",
                    resource_id=str(target_uid),
                    trace_id=getattr(g, "trace_id", None),
                    metadata={
                        "job_id": str(job_id),
                        "job_role": norm_role,
                        "can_export": norm_export,
                        "target_user_id": str(target_uid),
                    },
                )
                return _json_ok(
                    {
                        "workspace_id": str(ws_id),
                        "job_id": str(job_id),
                        "user_id": str(target_uid),
                        "job_role": norm_role,
                        "can_export": norm_export,
                    },
                    201,
                )

            deleted = conn.execute(
                text(
                    "DELETE FROM public.job_grants "
                    "WHERE workspace_id = :ws_id AND job_id = :job_id AND user_id = :uid "
                    "RETURNING job_role"
                ),
                {"ws_id": ws_id, "job_id": job_id, "uid": target_uid},
            ).scalar_one_or_none()
            if deleted is None:
                raise ResourceNotFoundError("Job grant not found.")
            record_audit_event(
                conn,
                workspace_id=ws_id,
                actor_user_id=session.user_id,
                action="job_grant.removed",
                resource_type="job_grant",
                resource_id=str(target_uid),
                trace_id=getattr(g, "trace_id", None),
                metadata={"job_id": str(job_id), "previous_role": str(deleted), "target_user_id": str(target_uid)},
            )
            return _json_ok({"deleted": True, "job_id": str(job_id), "user_id": str(target_uid)})
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


# ---------------------------------------------------------------------------
# Evaluation Run Submission, Status, Applications & Export Endpoints
# ---------------------------------------------------------------------------


@v1_bp.route("/jobs/<job_id_raw>/runs", methods=["GET"])
def list_job_runs(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        expected_rev = _resolve_expected_permission_revision()
        settings = get_settings()

        limit = _parse_optional_int(request.args.get("limit"), "limit", min_val=1, max_val=100)
        if limit is None:
            limit = 20

        filters_digest = hashlib.sha256(
            json.dumps({"endpoint": "job_runs"}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        cursor_raw = (request.args.get("cursor") or "").strip() or None
        cursor_ts: Optional[datetime] = None
        cursor_id: Optional[uuid.UUID] = None
        if cursor_raw is not None:
            try:
                cursor_ts, cursor_id = decode_app_cursor(
                    cursor_raw,
                    workspace_id=ws_id,
                    job_id=job_id,
                    filters_digest=filters_digest,
                    settings=settings,
                )
            except (ValueError, KeyError) as exc:
                raise ValidationRbacError(str(exc)) from exc

        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            is_restricted = _load_job_flags(conn, ws_id, job_id)
            if is_restricted and gate.job_grant is None:
                raise ResourceNotFoundError("Job not found.")

            clauses = ["workspace_id = :ws_id", "job_id = :job_id"]
            params: Dict[str, Any] = {"ws_id": ws_id, "job_id": job_id, "lim_plus_one": limit + 1}
            if cursor_ts is not None and cursor_id is not None:
                clauses.append("(created_at, id) < (:cursor_ts, :cursor_id)")
                params["cursor_ts"] = cursor_ts
                params["cursor_id"] = cursor_id

            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                text(
                    f"""
                    SELECT id, job_version_id, status, provider, model,
                           total_submitted, total_reviewed, failed_count,
                           created_at, completed_at
                    FROM public.evaluation_runs
                    WHERE {where_sql}
                    ORDER BY created_at DESC, id DESC
                    LIMIT :lim_plus_one
                    """
                ),
                params,
            ).all()

            has_more = len(rows) > limit
            page_rows = rows[:limit]
            next_cursor: Optional[str] = None
            if has_more and page_rows:
                last_row = page_rows[-1]
                next_cursor = encode_app_cursor(
                    workspace_id=ws_id,
                    job_id=job_id,
                    created_at_iso=last_row[8].isoformat(),
                    app_id=last_row[0],
                    filters_digest=filters_digest,
                    settings=settings,
                )

            return _json_ok(
                {
                    "workspace_id": str(ws_id),
                    "job_id": str(job_id),
                    "permission_revision": gate.workspace.permission_revision,
                    "runs": [
                        {
                            "run_id": str(r[0]),
                            "job_version_id": str(r[1]),
                            "status": str(r[2]),
                            "provider": str(r[3]),
                            "model": str(r[4]),
                            "total_submitted": int(r[5]),
                            "total_reviewed": int(r[6]),
                            "failed_count": int(r[7]),
                            "created_at": r[8].isoformat() if r[8] is not None else None,
                            "completed_at": r[9].isoformat() if r[9] is not None else None,
                            "status_url": f"/api/v1/runs/{r[0]}",
                        }
                        for r in page_rows
                    ],
                    "next_cursor": next_cursor,
                    "has_more": has_more,
                }
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>/runs", methods=["POST"])
def submit_evaluation_run(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        expected_rev = _resolve_expected_permission_revision()
        settings = get_settings()

        if request.content_length is not None and request.content_length > MAX_UPLOAD_BYTES:
            return api_error_response("PAYLOAD_TOO_LARGE", "Total upload size exceeds 50 MB limit.", 413)

        jv_id = _parse_uuid(request.form.get("job_version_id"), "job_version_id")
        idem_key = (request.form.get("idempotency_key") or "").strip()
        if not idem_key or len(idem_key) > 128:
            raise ValidationRbacError("idempotency_key is required (1..128 chars).")

        provider = (request.form.get("provider") or settings.provider or "mock").strip().lower()
        if provider not in ("mock", "openai", "anthropic"):
            raise ValidationRbacError(f"Unsupported provider: {provider!r}")

        req_model = (request.form.get("model") or "").strip()
        if not req_model:
            if provider == "openai":
                req_model = settings.openai_model
            elif provider == "anthropic":
                req_model = settings.anthropic_model
            else:
                req_model = "mock-heuristic"

        enrich_field = request.form.get("enrich")
        if enrich_field is None:
            enrich = True
        else:
            enrich_raw = enrich_field.strip().lower()
            if enrich_raw not in ("true", "false", "1", "0", "yes", "no", "on", "off"):
                raise ValidationRbacError("enrich must be a boolean.")
            enrich = enrich_raw in ("true", "1", "yes", "on")

        top_n = _parse_optional_int(request.form.get("top_n"), "top_n", min_val=1, max_val=50)
        if top_n is None:
            top_n = 10

        raw_parts = list(request.files.getlist("resumes"))
        files = [f for f in raw_parts if f and (f.filename or "").strip()]
        if len(files) != len([f for f in raw_parts if f is not None]):
            raise ValidationRbacError("All uploaded resume parts must include a valid filename.")
        if not files:
            raise ValidationRbacError("At least one resume (.pdf or .docx) is required.")
        if len(files) > MAX_BATCH_FILES:
            raise ValidationRbacError(f"Maximum {MAX_BATCH_FILES} resumes allowed per request.")

        ext_refs_raw = request.form.getlist("external_refs")
        ext_refs_clean: List[str] = []
        if ext_refs_raw:
            if len(ext_refs_raw) != len(files):
                raise ValidationRbacError("external_refs count must match resumes count when supplied.")
            for raw_ref in ext_refs_raw:
                cleaned_ref = (raw_ref or "").strip()
                if not cleaned_ref:
                    raise ValidationRbacError("external_refs entries must be non-empty.")
                ext_refs_clean.append(cleaned_ref)
            if len(set(ext_refs_clean)) != len(ext_refs_clean):
                raise ValidationRbacError("external_refs entries must be distinct within a batch.")

        total_bytes = 0
        file_hashes: List[str] = []
        raw_uploads: List[Tuple[str, str, bytes]] = []
        for fs in files:
            orig_name = fs.filename or ""
            if "\x00" in orig_name:
                raise ValidationRbacError("Invalid resume filename.")
            suffix = Path(orig_name).suffix.lower()
            if suffix not in ALLOWED_RESUME_EXTENSIONS:
                raise ValidationRbacError(f"Unsupported resume file extension {suffix!r}; allowed: .pdf, .docx.")
            data = _read_bounded_upload(fs, MAX_UPLOAD_BYTES - total_bytes)
            if data is None:
                return api_error_response("PAYLOAD_TOO_LARGE", "Total upload size exceeds 50 MB limit.", 413)
            if not data:
                raise ValidationRbacError("Uploaded resume files must not be empty.")
            total_bytes += len(data)
            digest = hashlib.sha256(data).hexdigest()
            file_hashes.append(digest)
            raw_uploads.append((suffix, digest, data))

        if not ext_refs_clean and len(set(file_hashes)) != len(file_hashes):
            raise ValidationRbacError("Duplicate resume files in the same batch require distinct external_refs.")

        engine = get_auth_engine(settings)
        trace_id = getattr(g, "trace_id", None) or f"tr_{uuid.uuid4().hex[:16]}"
        snapshot = {
            "provider": provider,
            "model": req_model,
            "enrich": enrich,
            "top_n": top_n,
        }

        created_run_id: Optional[uuid.UUID] = None
        try:
            with engine.begin() as conn:
                gate = verify_and_bind_workspace_context(
                    conn,
                    raw_token=raw_token,
                    method=request.method,
                    provided_csrf=request.headers.get("X-CSRF-Token"),
                    target_workspace_id=ws_id,
                    settings=settings,
                    expected_permission_revision=expected_rev,
                    job_id=job_id,
                )
                is_restricted = _load_job_flags(conn, ws_id, job_id)
                _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)

                application_ids: List[uuid.UUID] = []
                for idx, (_suffix, digest, _data) in enumerate(raw_uploads, start=1):
                    if ext_refs_clean:
                        ext_hmac = derive_external_ref_hmac(ext_refs_clean[idx - 1], settings)
                        synth_label = f"SYN-{ext_hmac[:16]}"
                    else:
                        ext_hmac = derive_external_ref_hmac(f"file:{digest}", settings)
                        synth_label = f"SYN-{digest[:16]}"
                    _, app_id = upsert_candidate_and_application(
                        conn,
                        workspace_id=ws_id,
                        job_id=job_id,
                        synthetic_label=synth_label,
                        display_label=f"CAND-{idx:03d}",
                        external_ref_hmac=ext_hmac,
                        owner_user_id=session.user_id,
                    )
                    application_ids.append(app_id)

                run_res = create_idempotent_evaluation_run(
                    conn,
                    workspace_id=ws_id,
                    job_id=job_id,
                    job_version_id=jv_id,
                    triggered_by=session.user_id,
                    idempotency_key=idem_key,
                    provider=provider,
                    model=req_model,
                    enrich=enrich,
                    top_n=top_n,
                    file_hashes=file_hashes,
                    trace_id=trace_id,
                    total_submitted=len(files),
                    config_snapshot=snapshot,
                )

                if run_res.created:
                    created_run_id = run_res.run_id
                    staged_items = [
                        StagedUploadItem(
                            index=idx,
                            suffix=suffix,
                            sha256=digest,
                            data=data,
                            application_id=app_id,
                            candidate_label=f"CAND-{idx:03d}",
                        )
                        for idx, ((suffix, digest, data), app_id) in enumerate(
                            zip(raw_uploads, application_ids), start=1
                        )
                    ]
                    persist_run_upload_bundle(
                        workspace_id=ws_id,
                        job_id=job_id,
                        job_version_id=jv_id,
                        run_id=run_res.run_id,
                        task_id=run_res.task_id,
                        actor_user_id=session.user_id,
                        provider=provider,
                        model=req_model,
                        enrich=enrich,
                        top_n=top_n,
                        request_fingerprint=run_res.request_fingerprint,
                        items=staged_items,
                    )
        except Exception as exc:
            if created_run_id is not None:
                cleanup_run_upload_bundle(workspace_id=ws_id, run_id=created_run_id)
            if isinstance(exc, RunStorageError):
                raise
            raise

        return _json_ok(
            {
                "run_id": str(run_res.run_id),
                "task_id": str(run_res.task_id),
                "status": run_res.status,
                "created": run_res.created,
                "top_n": top_n,
                "status_url": f"/api/v1/runs/{run_res.run_id}",
            },
            202,
        )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


def _apply_top_n_presentation(payload: Dict[str, Any], top_n: Optional[int]) -> Dict[str, Any]:
    out = dict(payload)
    if top_n is None:
        out["top_n"] = None
        return out
    all_cands = list(payload.get("candidates") or [])
    ranked = [c for c in all_cands if c.get("status") == "ranked"]
    non_ranked = [c for c in all_cands if c.get("status") != "ranked"]
    out["top_n"] = int(top_n)
    out["candidates"] = ranked[: int(top_n)] + non_ranked
    return out


@v1_bp.route("/runs/<run_id_raw>", methods=["GET"])
def get_run_status(run_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        run_id = _parse_uuid(run_id_raw, "run_id")
        expected_rev = _resolve_expected_permission_revision()
        req_top_n = _parse_optional_int(request.args.get("top_n"), "top_n", min_val=1, max_val=50)

        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            payload = get_run_results_checked(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                workspace_id=ws_id,
                run_id=run_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                cache=_TERMINAL_READ_CACHE,
            )
            task_row = conn.execute(
                text(
                    """
                    SELECT id, state, attempts, max_attempts, last_error_code
                    FROM public.evaluation_tasks
                    WHERE workspace_id = :ws_id AND run_id = :run_id
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                ),
                {"ws_id": ws_id, "run_id": run_id},
            ).one_or_none()

        snap_top_n = _parse_optional_int(
            (payload.get("config_snapshot") or {}).get("top_n"), "top_n", min_val=1, max_val=50
        )
        eff_top_n = req_top_n if req_top_n is not None else snap_top_n
        presented = _apply_top_n_presentation(payload, eff_top_n)
        presented["task"] = (
            {
                "task_id": str(task_row[0]),
                "state": str(task_row[1]),
                "attempts": int(task_row[2]),
                "max_attempts": int(task_row[3]),
                "last_error_code": task_row[4],
            }
            if task_row is not None
            else None
        )
        return _json_ok(presented)
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/jobs/<job_id_raw>/applications", methods=["GET"])
def list_job_applications(job_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        job_id = _parse_uuid(job_id_raw, "job_id")
        expected_rev = _resolve_expected_permission_revision()
        settings = get_settings()

        limit = _parse_optional_int(request.args.get("limit"), "limit", min_val=1, max_val=100)
        if limit is None:
            limit = 20

        stage_filter = (request.args.get("stage") or "").strip() or None
        if stage_filter is not None and stage_filter not in ALLOWED_APP_STAGES:
            raise ValidationRbacError(f"Unsupported stage filter: {stage_filter!r}")

        owner_raw = (request.args.get("owner") or "").strip() or None
        owner_filter = _parse_uuid(owner_raw, "owner") if owner_raw is not None else None

        status_filter = (request.args.get("status") or "").strip() or None
        if status_filter is not None and status_filter not in ALLOWED_RUN_CANDIDATE_STATUSES:
            raise ValidationRbacError(f"Unsupported status filter: {status_filter!r}")

        filters_digest = hashlib.sha256(
            json.dumps(
                {"stage": stage_filter, "owner": str(owner_filter) if owner_filter else None, "status": status_filter},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        cursor_raw = (request.args.get("cursor") or "").strip() or None
        cursor_ts: Optional[datetime] = None
        cursor_id: Optional[uuid.UUID] = None
        if cursor_raw is not None:
            try:
                cursor_ts, cursor_id = decode_app_cursor(
                    cursor_raw,
                    workspace_id=ws_id,
                    job_id=job_id,
                    filters_digest=filters_digest,
                    settings=settings,
                )
            except (ValueError, KeyError) as exc:
                raise ValidationRbacError(str(exc)) from exc

        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )

            clauses = ["a.workspace_id = :ws_id", "a.job_id = :job_id"]
            params: Dict[str, Any] = {"ws_id": ws_id, "job_id": job_id, "lim_plus_one": limit + 1}
            if stage_filter is not None:
                clauses.append("a.stage = :stage")
                params["stage"] = stage_filter
            if owner_filter is not None:
                clauses.append("a.owner_user_id = :owner_uid")
                params["owner_uid"] = owner_filter
            if status_filter is not None:
                clauses.append("lr.status = :rc_status")
                params["rc_status"] = status_filter
            if cursor_ts is not None and cursor_id is not None:
                clauses.append("(a.created_at < :cur_ts OR (a.created_at = :cur_ts AND a.id < :cur_id))")
                params["cur_ts"] = cursor_ts
                params["cur_id"] = cursor_id

            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                text(
                    f"""
                    SELECT a.id, a.candidate_id, a.display_label, a.stage, a.owner_user_id,
                           a.created_at, a.updated_at,
                           lr.status, lr.rank, lr.score, lr.error_code
                    FROM public.applications a
                    LEFT JOIN LATERAL (
                        SELECT rc.status, rc.rank, rc.score, rc.error_code
                        FROM public.run_candidates rc
                        WHERE rc.workspace_id = a.workspace_id
                          AND rc.application_id = a.id
                        ORDER BY rc.created_at DESC, rc.id DESC
                        LIMIT 1
                    ) lr ON true
                    WHERE {where_sql}
                    ORDER BY a.created_at DESC, a.id DESC
                    LIMIT :lim_plus_one
                    """
                ),
                params,
            ).all()

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_cursor = None
        if has_more and page_rows:
            last = page_rows[-1]
            next_cursor = encode_app_cursor(
                workspace_id=ws_id,
                job_id=job_id,
                created_at_iso=last[5].isoformat(),
                app_id=last[0],
                filters_digest=filters_digest,
                settings=settings,
            )

        return _json_ok(
            {
                "job_id": str(job_id),
                "limit": limit,
                "has_more": has_more,
                "next_cursor": next_cursor,
                "applications": [
                    {
                        "application_id": str(r[0]),
                        "candidate_id": str(r[1]),
                        "display_label": str(r[2]),
                        "stage": str(r[3]),
                        "owner_user_id": str(r[4]) if r[4] else None,
                        "created_at": r[5].isoformat(),
                        "updated_at": r[6].isoformat(),
                        "latest_status": r[7],
                        "latest_rank": r[8],
                        "latest_score": r[9],
                        "latest_error_code": r[10],
                    }
                    for r in page_rows
                ],
            }
        )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/runs/<run_id_raw>/export", methods=["GET"])
def export_run(run_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        run_id = _parse_uuid(run_id_raw, "run_id")
        expected_rev = _resolve_expected_permission_revision()
        req_top_n = _parse_optional_int(request.args.get("top_n"), "top_n", min_val=1, max_val=50)
        export_format = (request.args.get("format") or "json").strip().lower()
        if export_format not in ("json", "csv", "xlsx"):
            raise ValidationRbacError(
                f"Unsupported export format {export_format!r}; allowed: json, csv, xlsx."
            )

        settings = get_settings()
        engine = get_auth_engine(settings)

        with engine.begin() as conn:
            payload = export_run_results_checked(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                workspace_id=ws_id,
                run_id=run_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                cache=_TERMINAL_READ_CACHE,
            )

        snap_top_n = _parse_optional_int(
            (payload.get("config_snapshot") or {}).get("top_n"), "top_n", min_val=1, max_val=50
        )
        eff_top_n = req_top_n if req_top_n is not None else snap_top_n
        presented = _apply_top_n_presentation(payload, eff_top_n)
        if export_format == "csv":
            csv_bytes = run_export_to_csv(presented).encode("utf-8")
            resp = make_response(csv_bytes, 200)
            resp.headers["Content-Type"] = "text/csv; charset=utf-8"
            resp.headers["Content-Disposition"] = f'attachment; filename="vera-run-{run_id}.csv"'
            resp.headers["Cache-Control"] = "no-store"
            return resp
        if export_format == "xlsx":
            xlsx_bytes = run_export_to_excel(presented)
            resp = make_response(xlsx_bytes, 200)
            resp.headers["Content-Type"] = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            resp.headers["Content-Disposition"] = f'attachment; filename="vera-run-{run_id}.xlsx"'
            resp.headers["Cache-Control"] = "no-store"
            return resp
        return _json_ok(presented)
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


# ---------------------------------------------------------------------------
# B03 Data Foundation Endpoints (Immutable Sources, Passages, Purge Tasks)
# ---------------------------------------------------------------------------


def _load_application_job_flags(conn: Any, workspace_id: uuid.UUID, application_id: uuid.UUID) -> Tuple[uuid.UUID, bool]:
    row = conn.execute(
        text(
            "SELECT a.job_id, j.is_restricted "
            "FROM public.applications a "
            "JOIN public.jobs j ON j.workspace_id = a.workspace_id AND j.id = a.job_id "
            "WHERE a.workspace_id = :ws_id AND a.id = :app_id"
        ),
        {"ws_id": workspace_id, "app_id": application_id},
    ).one_or_none()
    if row is None:
        raise ResourceNotFoundError("Application not found.")
    return row[0], bool(row[1])


def _load_source_job_flags(conn: Any, workspace_id: uuid.UUID, source_id: uuid.UUID) -> Tuple[uuid.UUID, bool]:
    row = conn.execute(
        text(
            "SELECT s.job_id, j.is_restricted "
            "FROM public.sources s "
            "JOIN public.jobs j ON j.workspace_id = s.workspace_id AND j.id = s.job_id "
            "WHERE s.workspace_id = :ws_id AND s.id = :src_id"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).one_or_none()
    if row is None:
        raise ResourceNotFoundError("Source not found.")
    return row[0], bool(row[1])


@v1_bp.route("/applications/<app_id_raw>/sources", methods=["GET", "POST"])
def application_sources_collection(app_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        app_id = _parse_uuid(app_id_raw, "application_id")
        settings = get_settings()
        engine = get_auth_engine(settings)

        if request.method == "GET":
            expected_rev = _resolve_expected_permission_revision()
            with engine.begin() as conn:
                payload = list_application_sources_checked(
                    conn,
                    raw_token=raw_token,
                    method=request.method,
                    provided_csrf=None,
                    workspace_id=ws_id,
                    application_id=app_id,
                    settings=settings,
                    expected_permission_revision=expected_rev,
                )
                return _json_ok(payload)

        # POST: register multipart resume or JSON external summary snapshot
        trace_id = getattr(g, "trace_id", None) or f"tr_{uuid.uuid4().hex[:16]}"
        content_type_lc = (request.content_type or "").lower()
        is_multipart = content_type_lc.startswith("multipart/form-data")

        retention_until: Optional[datetime] = None
        external_origin: Optional[str] = None
        if is_multipart:
            if request.max_content_length is None or request.max_content_length > MAX_UPLOAD_BYTES:
                request.max_content_length = MAX_UPLOAD_BYTES
            if request.content_length is not None and request.content_length > MAX_UPLOAD_BYTES:
                return api_error_response("PAYLOAD_TOO_LARGE", "Uploaded source exceeds 50 MB limit.", 413)
            expected_rev = _resolve_expected_permission_revision()
            kind = (request.form.get("kind") or "resume").strip().lower()
            if kind != "resume":
                raise ValidationRbacError("Multipart source upload requires kind='resume'.")
            source_key = (request.form.get("source_key") or "").strip()
            raw_ret = (request.form.get("retention_until") or "").strip()
            if raw_ret:
                try:
                    retention_until = datetime.fromisoformat(raw_ret)
                except ValueError as exc:
                    raise ValidationRbacError("retention_until must be an ISO-8601 timestamp.") from exc

            uploaded = request.files.get("file")
            if uploaded is None or not (uploaded.filename or "").strip():
                raise ValidationRbacError("Multipart source upload requires a non-empty 'file' part.")
            orig_name = uploaded.filename or ""
            if "\x00" in orig_name:
                raise ValidationRbacError("Invalid filename.")
            suffix = Path(orig_name).suffix.lower()
            if suffix not in ALLOWED_RESUME_EXTENSIONS:
                raise ValidationRbacError(f"Unsupported file extension {suffix!r}; allowed: .pdf, .docx.")
            raw_bytes = _read_bounded_upload(uploaded, MAX_UPLOAD_BYTES)
            if raw_bytes is None:
                return api_error_response("PAYLOAD_TOO_LARGE", "Uploaded source exceeds 50 MB limit.", 413)
            if not raw_bytes:
                raise ValidationRbacError("Uploaded source file must not be empty.")
            mime_type = _validate_resume_upload(suffix, getattr(uploaded, "mimetype", None), raw_bytes)
            if not source_key:
                source_key = f"{kind}-{hashlib.sha256(raw_bytes).hexdigest()[:16]}"
        else:
            request.max_content_length = MAX_EXTERNAL_REQUEST_BYTES
            if request.content_length is not None and request.content_length > MAX_EXTERNAL_REQUEST_BYTES:
                raise RequestEntityTooLarge()
            if request.is_json:
                request.get_data(cache=True)
                if getattr(request.stream, "is_exhausted", False):
                    request.stream.read(1)
            body = _get_json_object()
            expected_rev = _resolve_expected_permission_revision(body)
            kind = (_parse_optional_string(body, "kind") or "").strip().lower()
            if kind not in ALLOWED_SOURCE_KINDS or kind == "resume":
                raise ValidationRbacError("JSON source registration requires external kind ('github', 'portfolio', 'linkedin', 'other_external').")
            source_key = (_parse_optional_string(body, "source_key") or "").strip()

            validated_urls: List[str] = []
            for field in ("origin", "url"):
                raw_url = _parse_optional_string(body, field)
                if raw_url is not None:
                    validated_urls.append(validate_external_origin_url(raw_url, kind=kind))

            raw_ret = _parse_optional_string(body, "retention_until")
            if raw_ret is not None:
                raw_ret_clean = raw_ret.strip()
                if not raw_ret_clean:
                    raise ValidationRbacError("retention_until must be an ISO-8601 timestamp.")
                try:
                    retention_until = datetime.fromisoformat(raw_ret_clean)
                except ValueError as exc:
                    raise ValidationRbacError("retention_until must be an ISO-8601 timestamp.") from exc

            if "payload" in body and body["payload"] is not None:
                payload_obj = body["payload"]
                if not isinstance(payload_obj, (dict, list)):
                    raise ValidationRbacError("External source 'payload' must be a JSON object or array.")
                if isinstance(payload_obj, dict):
                    for field in ("origin", "url"):
                        nested_val = _parse_optional_string(payload_obj, field)
                        if nested_val is not None:
                            validated_urls.append(validate_external_origin_url(nested_val, kind=kind))
                raw_bytes = json.dumps(payload_obj, sort_keys=True).encode("utf-8")
                mime_type = "application/json"
            elif "text" in body and body["text"] is not None:
                if not isinstance(body["text"], str):
                    raise ValidationRbacError("External source 'text' must be a string.")
                raw_bytes = body["text"].encode("utf-8")
                mime_type = "text/plain"
            else:
                snap = {
                    k: body[k]
                    for k in ("origin", "url", "bio", "summary", "repositories", "sections", "text")
                    if k in body
                }
                if not snap:
                    raise ValidationRbacError("External source registration requires 'payload', 'text', or snapshot content.")
                raw_bytes = json.dumps(snap, sort_keys=True).encode("utf-8")
                mime_type = "application/json"
            external_origin = validated_urls[0] if validated_urls else None
            if len(raw_bytes) > MAX_EXTERNAL_UPLOAD_BYTES:
                return api_error_response("PAYLOAD_TOO_LARGE", "External source snapshot exceeds 2 MB limit.", 413)

        with engine.begin() as conn:
            prelim = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )
            job_id, is_restricted = _load_application_job_flags(conn, ws_id, app_id)
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)

            res = register_and_ingest_source(
                conn,
                workspace_id=ws_id,
                application_id=app_id,
                kind=kind,
                source_key=source_key,
                raw_bytes=raw_bytes,
                mime_type=mime_type,
                actor_user_id=prelim.session.user_id,
                settings=settings,
                external_origin=external_origin,
                retention_until=retention_until,
                trace_id=trace_id,
            )
            return _json_ok(
                {
                    "source_id": str(res.source_id),
                    "source_version_id": str(res.source_version_id),
                    "workspace_id": str(res.workspace_id),
                    "job_id": str(res.job_id),
                    "application_id": str(res.application_id),
                    "kind": res.kind,
                    "source_key": res.source_key,
                    "version": res.version,
                    "content_sha256": res.content_sha256,
                    "processing_state": res.processing_state,
                    "error_code": res.error_code,
                    "page_count": res.page_count,
                    "passage_count": res.passage_count,
                    "created": res.created,
                    "retrieval_index_status": res.retrieval_index_status,
                    "retrieval_index_error": res.retrieval_index_error,
                },
                201 if res.created else 200,
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/sources/<source_id_raw>", methods=["GET", "DELETE"])
def source_detail_or_delete(source_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        source_id = _parse_uuid(source_id_raw, "source_id")
        settings = get_settings()
        engine = get_auth_engine(settings)

        if request.method == "GET":
            expected_rev = _resolve_expected_permission_revision()
            with engine.begin() as conn:
                payload = get_source_checked(
                    conn,
                    raw_token=raw_token,
                    method=request.method,
                    provided_csrf=None,
                    workspace_id=ws_id,
                    source_id=source_id,
                    settings=settings,
                    expected_permission_revision=expected_rev,
                    cache=_READ_CACHE,
                )
                return _json_ok(payload)

        # DELETE: immediately block retrieval, bump permission_revision, return 202 + purge task
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise ValidationRbacError("Request body must be a JSON object when provided.")
        expected_rev = _resolve_expected_permission_revision(body)
        idem_key = (
            (_parse_optional_string(body, "idempotency_key") or "").strip()
            or (request.headers.get("Idempotency-Key") or "").strip()
            or (request.headers.get("X-Idempotency-Key") or "").strip()
        )
        reason = (_parse_optional_string(body, "reason") or "source_deleted").strip() or "source_deleted"
        trace_id = getattr(g, "trace_id", None) or f"tr_{uuid.uuid4().hex[:16]}"

        with engine.begin() as conn:
            prelim = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )
            job_id, is_restricted = _load_source_job_flags(conn, ws_id, source_id)
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)

            purge_res = request_source_purge(
                conn,
                workspace_id=ws_id,
                source_id=source_id,
                actor_user_id=prelim.session.user_id,
                idempotency_key=idem_key,
                reason=reason,
                trace_id=trace_id,
            )
            return _json_ok(
                {
                    "purge_task_id": str(purge_res.purge_task_id),
                    "source_id": str(purge_res.source_id),
                    "workspace_id": str(purge_res.workspace_id),
                    "job_id": str(purge_res.job_id),
                    "state": purge_res.state,
                    "created": purge_res.created,
                    "status_url": f"/api/v1/source-purge-tasks/{purge_res.purge_task_id}",
                },
                202,
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/sources/<source_id_raw>/versions/<int:version>/passages", methods=["GET"])
def get_source_version_passages(source_id_raw: str, version: int) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        source_id = _parse_uuid(source_id_raw, "source_id")
        if version < 1:
            raise ValidationRbacError("version must be >= 1.")
        expected_rev = _resolve_expected_permission_revision()
        h_start = _parse_optional_int(request.args.get("highlight_start"), "highlight_start", min_val=0)
        h_end = _parse_optional_int(request.args.get("highlight_end"), "highlight_end", min_val=1)

        settings = get_settings()
        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            payload = get_source_passages_checked(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                workspace_id=ws_id,
                source_id=source_id,
                version=version,
                settings=settings,
                expected_permission_revision=expected_rev,
                highlight_start=h_start,
                highlight_end=h_end,
                cache=_READ_CACHE,
            )
            return _json_ok(payload)
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/sources/<source_id_raw>/versions/<int:version>/reindex", methods=["POST"])
def reindex_source_version_route(source_id_raw: str, version: int) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        source_id = _parse_uuid(source_id_raw, "source_id")
        if version < 1:
            raise ValidationRbacError("version must be >= 1.")
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise ValidationRbacError("Request body must be a JSON object.")
        expected_rev = _resolve_expected_permission_revision(body)
        force = _parse_optional_json_bool(body, "force", default=False)
        trace_id = getattr(g, "trace_id", None) or f"tr_{uuid.uuid4().hex[:16]}"

        settings = get_settings()
        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            prelim = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )
            job_id, is_restricted = _load_source_job_flags(conn, ws_id, source_id)
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=request.headers.get("X-CSRF-Token"),
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=job_id,
            )
            _assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=is_restricted)

            res = reindex_source_version(
                conn,
                workspace_id=ws_id,
                source_id=source_id,
                version=version,
                actor_user_id=prelim.session.user_id,
                force=force,
                trace_id=trace_id,
            )
            return _json_ok(
                {
                    "source_id": str(res.source_id),
                    "source_version_id": str(res.source_version_id),
                    "version": res.version,
                    "chunking_version": res.chunking_version,
                    "processing_state": res.processing_state,
                    "passage_count": res.passage_count,
                    "reindexed": res.reindexed,
                }
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)


@v1_bp.route("/source-purge-tasks/<task_id_raw>", methods=["GET"])
def get_source_purge_task_status(task_id_raw: str) -> Response:
    try:
        session, raw_token = _get_session_and_token()
        ws_id = _resolve_target_workspace_id(session)
        task_id = _parse_uuid(task_id_raw, "purge_task_id")
        expected_rev = _resolve_expected_permission_revision()

        settings = get_settings()
        engine = get_auth_engine(settings)
        with engine.begin() as conn:
            verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
            )
            row = conn.execute(
                text(
                    "SELECT id, job_id, source_id, state, attempts, max_attempts, "
                    "       purged_objects_count, purged_passages_count, purged_versions_count, "
                    "       last_error_code, trace_id, created_at, completed_at "
                    "FROM public.source_purge_tasks "
                    "WHERE workspace_id = :ws_id AND id = :t_id"
                ),
                {"ws_id": ws_id, "t_id": task_id},
            ).one_or_none()
            if row is None:
                raise ResourceNotFoundError("Source purge task not found.")

            verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method=request.method,
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                expected_permission_revision=expected_rev,
                job_id=row[1],
            )
            return _json_ok(
                {
                    "purge_task_id": str(row[0]),
                    "job_id": str(row[1]),
                    "source_id": str(row[2]),
                    "state": str(row[3]),
                    "attempts": int(row[4]),
                    "max_attempts": int(row[5]),
                    "purged_objects_count": int(row[6]),
                    "purged_passages_count": int(row[7]),
                    "purged_versions_count": int(row[8]),
                    "last_error_code": row[9],
                    "trace_id": str(row[10]),
                    "created_at": row[11].isoformat(),
                    "completed_at": row[12].isoformat() if row[12] else None,
                }
            )
    except Exception as exc:
        return _handle_rbac_or_db_error(exc)
