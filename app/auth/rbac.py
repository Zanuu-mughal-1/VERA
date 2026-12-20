"""Workspace/job-grant RBAC, pre-GUC session+revision gate, and strict audit sanitizer for B02-T5."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from sqlalchemy import text

from app.auth.sessions import SessionIdentity, lookup_session, verify_csrf_token
from app.config import Settings
from app.db.session import bind_rls_context

WORKSPACE_ROLE_RANKS: Dict[str, int] = {
    "owner": 4,
    "admin": 3,
    "recruiter": 2,
    "hiring_manager": 2,
    "interviewer": 1,
    "viewer": 1,
}

JOB_ROLES = frozenset({"job_recruiter", "hiring_manager", "interviewer", "job_viewer"})
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_AUDIT_DENY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "token",
    "csrf",
    "authorization",
    "cookie",
    "resume",
    "raw_text",
    "parsed_text",
    "redacted_text",
    "blinded_text",
    "quote",
    "context",
    "raw_contact",
    "phone",
    "email",
    "full_name",
    "candidate_name",
    "display_name",
    "contact_name",
    "address",
    "client_ip",
    "remote_addr",
    "x_forwarded",
    "ip_address",
)

_AUDIT_DENY_EXACT_KEYS = frozenset({"ip"})

_AUDIT_ALLOW_KEYS = frozenset(
    {
        "workspace_slug",
        "workspace_name",
        "role",
        "previous_role",
        "new_role",
        "job_role",
        "can_export",
        "is_restricted",
        "is_active",
        "permission_revision",
        "revoked_sessions_count",
        "target_user_id",
        "target_workspace_id",
        "job_id",
        "operation",
        "reason",
        "outcome",
    }
)


class RbacError(RuntimeError):
    """Structured authorization / non-disclosure exception carrying HTTP status."""

    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class UnauthenticatedError(RbacError):
    def __init__(self, message: str = "Authentication required.") -> None:
        super().__init__("UNAUTHENTICATED", message, 401)


class AuthorizationError(RbacError):
    def __init__(self, message: str = "Forbidden.") -> None:
        super().__init__("FORBIDDEN", message, 403)


class ResourceNotFoundError(RbacError):
    def __init__(self, message: str = "Resource not found.") -> None:
        super().__init__("NOT_FOUND", message, 404)


class ValidationRbacError(RbacError):
    def __init__(self, message: str = "Invalid RBAC parameter.") -> None:
        super().__init__("VALIDATION_ERROR", message, 422)


class AuditSanitizationError(ValueError):
    """Raised when audit metadata contains PII, credentials, raw text, or unallowlisted keys."""


@dataclass(frozen=True)
class WorkspaceContext:
    workspace_id: uuid.UUID
    role: str
    is_active: bool
    permission_revision: int


@dataclass(frozen=True)
class JobGrantContext:
    job_id: uuid.UUID
    job_role: str
    can_export: bool


@dataclass(frozen=True)
class PreGucGateResult:
    session: SessionIdentity
    workspace: WorkspaceContext
    job_grant: Optional[JobGrantContext] = None


def get_workspace_role_rank(role: str) -> int:
    if not isinstance(role, str) or role not in WORKSPACE_ROLE_RANKS:
        raise ValidationRbacError(f"Unsupported workspace role: {role!r}")
    return WORKSPACE_ROLE_RANKS[role]


def assert_can_manage_membership(
    *,
    actor_role: str,
    target_current_role: Optional[str],
    target_new_role: Optional[str],
    actor_user_id: uuid.UUID,
    target_user_id: uuid.UUID,
    is_operator: bool = False,
) -> bool:
    """Enforce `owner > admin > recruiter = hiring_manager > interviewer = viewer`."""
    if is_operator:
        if target_new_role is not None:
            get_workspace_role_rank(target_new_role)
        return True

    if actor_user_id == target_user_id:
        raise AuthorizationError("Users cannot modify their own workspace membership.")

    actor_rank = get_workspace_role_rank(actor_role)
    if target_current_role == "owner" or target_new_role == "owner":
        raise AuthorizationError("Runtime role cannot create, modify, or remove workspace owners.")

    if target_current_role is not None:
        current_rank = get_workspace_role_rank(target_current_role)
        if actor_rank <= current_rank:
            raise AuthorizationError("Cannot modify equal or higher privileged workspace member.")

    if target_new_role is not None:
        new_rank = get_workspace_role_rank(target_new_role)
        if actor_rank <= new_rank:
            raise AuthorizationError("Cannot assign equal or higher workspace role.")

    return True


def coerce_job_grant_export(job_role: str, can_export: bool) -> bool:
    """Validate `job_role` and force `can_export = False` for `interviewer`."""
    if not isinstance(job_role, str) or job_role not in JOB_ROLES:
        raise ValidationRbacError(f"Unsupported job grant role: {job_role!r}")
    if job_role == "interviewer":
        return False
    return bool(can_export)


def normalize_job_grant(job_role: str, can_export: bool = False) -> tuple[str, bool]:
    return job_role, coerce_job_grant_export(job_role, can_export)


def can_access_restricted_job(
    is_restricted: bool,
    membership: WorkspaceContext,
    job_grant: Optional[JobGrantContext],
) -> bool:
    """Restricted jobs require an explicit `job_grants` row even for owners and admins."""
    if not membership.is_active:
        return False
    if is_restricted:
        return job_grant is not None
    return True


def assert_can_approve_job_version(
    job_grant: Optional[JobGrantContext],
    *,
    is_restricted: bool = True,
) -> None:
    """Only `hiring_manager` on the job may approve a rubric version."""
    if job_grant is None:
        if is_restricted:
            raise ResourceNotFoundError("Job not found.")
        raise AuthorizationError("Only hiring_manager grant holders may approve a job version.")
    if job_grant.job_role != "hiring_manager":
        raise AuthorizationError("Only hiring_manager grant holders may approve a job version.")


def assert_can_export_job(
    *,
    is_restricted: bool,
    job_grant: Optional[JobGrantContext],
) -> None:
    """Export requires `can_export = True` and is unconditionally denied for `interviewer`."""
    if job_grant is None:
        if is_restricted:
            raise ResourceNotFoundError("Job not found.")
        raise AuthorizationError("Export permission denied.")
    if job_grant.job_role == "interviewer" or not job_grant.can_export:
        raise AuthorizationError("Export permission denied.")


def _check_audit_key(key: Any) -> str:
    if not isinstance(key, str) or not key:
        raise AuditSanitizationError("Audit metadata keys must be non-empty strings.")
    normalized = key.strip().lower().replace("-", "_")
    if normalized in _AUDIT_DENY_EXACT_KEYS:
        raise AuditSanitizationError(f"Forbidden sensitive audit metadata key: {key!r}")
    for sub in _AUDIT_DENY_SUBSTRINGS:
        if sub in normalized:
            raise AuditSanitizationError(f"Forbidden sensitive audit metadata key: {key!r}")
    if normalized not in _AUDIT_ALLOW_KEYS:
        raise AuditSanitizationError(f"Unallowlisted audit metadata key: {key!r}")
    return normalized


def _sanitize_audit_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, str):
        if len(val) > 256 or "\x00" in val:
            raise AuditSanitizationError("Audit metadata string value violates length or character bounds.")
        return val
    raise AuditSanitizationError(f"Unsupported audit metadata value type: {type(val).__name__}")


def sanitize_audit_metadata(metadata: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Fail-closed allowlist/denylist sanitizer rejecting PII, tokens, CSRF, and resumes."""
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise AuditSanitizationError("Audit metadata must be a mapping.")

    cleaned: Dict[str, Any] = {}
    for raw_key, raw_val in metadata.items():
        if isinstance(raw_val, Mapping):
            # Explicitly check nested keys first to surface sensitive nested field errors
            for nested_k in raw_val:
                _check_audit_key(nested_k)
            raise AuditSanitizationError("Nested audit metadata objects are not allowed.")
        safe_key = _check_audit_key(raw_key)
        cleaned[safe_key] = _sanitize_audit_value(raw_val)
    return cleaned


def record_audit_event(
    conn: Any,
    *,
    workspace_id: Optional[uuid.UUID],
    actor_user_id: Optional[uuid.UUID],
    action: str,
    resource_type: str,
    resource_id: Optional[str],
    trace_id: Optional[str] = None,
    metadata: Optional[Mapping[str, Any]] = None,
) -> None:
    """Persist an allowlisted, non-PII `public.audit_logs` record without `RETURNING`."""
    safe_meta = sanitize_audit_metadata(metadata)
    conn.execute(
        text(
            """
            INSERT INTO public.audit_logs (
                workspace_id, actor_user_id, action, resource_type, resource_id, trace_id, metadata_json
            )
            VALUES (
                :ws_id, :actor_uid, :action, :res_type, :res_id, :trace_id, CAST(:meta AS jsonb)
            )
            """
        ),
        {
            "ws_id": workspace_id,
            "actor_uid": actor_user_id,
            "action": action,
            "res_type": resource_type,
            "res_id": resource_id,
            "trace_id": trace_id,
            "meta": json.dumps(safe_meta, sort_keys=True),
        },
    )


def _reset_rls_gucs(conn: Any) -> None:
    conn.execute(text("RESET app.current_user_id"))
    conn.execute(text("RESET app.current_workspace_id"))


def verify_and_bind_workspace_context(
    conn: Any,
    *,
    raw_token: Optional[str],
    method: str,
    provided_csrf: Optional[str],
    target_workspace_id: uuid.UUID,
    settings: Settings,
    expected_permission_revision: Optional[int] = None,
    job_id: Optional[uuid.UUID] = None,
    require_approve: bool = False,
    require_export: bool = False,
) -> PreGucGateResult:
    """Pre-GUC security gate: authenticate via `auth_lookup_session`, check CSRF & live workspace
    membership/permission_revision BEFORE binding `app.current_workspace_id`, then enforce job/export RBAC.
    """
    if not raw_token:
        raise UnauthenticatedError()

    session = lookup_session(raw_token, settings)
    if session is None:
        raise UnauthenticatedError()

    if method.upper() in _MUTATING_METHODS:
        if not verify_csrf_token(session.csrf_token, provided_csrf):
            raise AuthorizationError("Missing or invalid CSRF token.")

    # Resolve live workspace membership & permission_revision using verified session.user_id ONLY
    # (via vera_rls_reader-owned list_user_workspaces()) without setting app.current_workspace_id first.
    conn.execute(
        text("SELECT pg_catalog.set_config('app.current_user_id', :uid, true)"),
        {"uid": str(session.user_id)},
    )
    ws_row = conn.execute(
        text(
            """
            SELECT workspace_id, role, permission_revision
            FROM vera_security.list_user_workspaces()
            WHERE workspace_id = :ws_id
            """
        ),
        {"ws_id": target_workspace_id},
    ).one_or_none()

    if ws_row is None:
        conn.execute(text("RESET app.current_user_id"))
        raise ResourceNotFoundError("Workspace not found.")

    live_ws_id, live_role, live_rev = ws_row
    live_rev_int = int(live_rev)
    if expected_permission_revision is not None and live_rev_int != expected_permission_revision:
        conn.execute(text("RESET app.current_user_id"))
        raise AuthorizationError("Workspace permission revision changed; refresh authorization.")

    # Verification passed: bind transaction-local RLS GUCs now
    bind_rls_context(conn, user_id=session.user_id, workspace_id=live_ws_id)
    ws_ctx = WorkspaceContext(
        workspace_id=live_ws_id,
        role=str(live_role),
        is_active=True,
        permission_revision=live_rev_int,
    )

    job_grant_ctx: Optional[JobGrantContext] = None
    if job_id is not None:
        # public.jobs has FORCE RLS with is_job_accessible(), returning 0 rows if restricted & ungranted
        job_row = conn.execute(
            text("SELECT id, is_restricted FROM public.jobs WHERE workspace_id = :ws_id AND id = :job_id"),
            {"ws_id": live_ws_id, "job_id": job_id},
        ).one_or_none()
        if job_row is None:
            _reset_rls_gucs(conn)
            raise ResourceNotFoundError("Job not found.")

        is_restricted = bool(job_row[1])
        grant_row = conn.execute(
            text(
                """
                SELECT job_role, can_export
                FROM public.job_grants
                WHERE workspace_id = :ws_id
                  AND job_id = :job_id
                  AND user_id = :uid
                """
            ),
            {"ws_id": live_ws_id, "job_id": job_id, "uid": session.user_id},
        ).one_or_none()
        if grant_row is not None:
            job_grant_ctx = JobGrantContext(
                job_id=job_id,
                job_role=str(grant_row[0]),
                can_export=bool(grant_row[1]),
            )

        if not can_access_restricted_job(is_restricted, ws_ctx, job_grant_ctx):
            _reset_rls_gucs(conn)
            raise ResourceNotFoundError("Job not found.")

        if require_approve:
            try:
                assert_can_approve_job_version(job_grant_ctx, is_restricted=is_restricted)
            except RbacError:
                _reset_rls_gucs(conn)
                raise

        if require_export:
            try:
                assert_can_export_job(is_restricted=is_restricted, job_grant=job_grant_ctx)
            except RbacError:
                _reset_rls_gucs(conn)
                raise

    return PreGucGateResult(session=session, workspace=ws_ctx, job_grant=job_grant_ctx)
