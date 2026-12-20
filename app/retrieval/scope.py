"""Pre-ranking authorization scope resolver for VERA B04 hybrid retrieval (`app/retrieval/scope.py`).

Enforces server-side workspace membership, `permission_revision` currency, restricted-job
`job_grants`, application ownership under `(workspace_id, job_id)`, and active non-withdrawn
source filtering BEFORE any lexical or vector ranking executes. Mixed-ID comparisons containing
any unauthorized application fail closed as a whole.
"""

from __future__ import annotations

import uuid
from typing import Iterable, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.rbac import AuthorizationError, RbacError, verify_and_bind_workspace_context
from app.config import Settings
from app.retrieval.contracts import RetrievalScope


class RetrievalScopeError(AuthorizationError):
    """Raised when retrieval scope resolution fails closed before ranking."""


def _dedupe_uuids(values: Iterable[uuid.UUID]) -> tuple[uuid.UUID, ...]:
    seen: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []
    for raw in values:
        uid = raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
        if uid not in seen:
            seen.add(uid)
            ordered.append(uid)
    return tuple(ordered)


def resolve_authorized_retrieval_scope(
    conn: Connection,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    application_ids: Sequence[uuid.UUID],
    job_version_id: Optional[uuid.UUID] = None,
    user_id: Optional[uuid.UUID] = None,
    expected_permission_revision: Optional[int] = None,
    raw_token: Optional[str] = None,
    settings: Optional[Settings] = None,
) -> RetrievalScope:
    """Resolve and validate the exact authorized retrieval scope before any ranking executes."""

    requested_apps = _dedupe_uuids(application_ids)
    if not requested_apps:
        raise RetrievalScopeError("Retrieval scope requires at least one application_id.")

    resolved_user_id: Optional[uuid.UUID] = user_id
    resolved_perm_rev: int = int(expected_permission_revision or 0)
    is_restricted = True

    if raw_token is not None:
        if settings is None:
            raise RetrievalScopeError("Settings required when authenticating retrieval scope via session token.")
        try:
            gate = verify_and_bind_workspace_context(
                conn,
                raw_token=raw_token,
                method="GET",
                provided_csrf=None,
                target_workspace_id=workspace_id,
                settings=settings,
                expected_permission_revision=expected_permission_revision,
                job_id=job_id,
            )
        except RbacError as exc:
            raise RetrievalScopeError(str(exc)) from exc
        resolved_user_id = gate.session.user_id
        resolved_perm_rev = gate.workspace.permission_revision
        row = conn.execute(
            text("SELECT is_restricted FROM public.jobs WHERE workspace_id = :ws_id AND id = :job_id"),
            {"ws_id": workspace_id, "job_id": job_id},
        ).one_or_none()
        if row is not None:
            is_restricted = bool(row[0])
    else:
        if resolved_user_id is None:
            raise RetrievalScopeError("Authenticated user_id is required to resolve retrieval scope.")

        conn.execute(
            text("SELECT pg_catalog.set_config('app.current_user_id', :uid, true)"),
            {"uid": str(resolved_user_id)},
        )
        conn.execute(
            text("SELECT pg_catalog.set_config('app.current_workspace_id', :ws_id, true)"),
            {"ws_id": str(workspace_id)},
        )

        wm_row = conn.execute(
            text(
                """
                SELECT wm.role, w.permission_revision, wm.is_active
                FROM public.workspace_memberships wm
                JOIN public.workspaces w ON w.id = wm.workspace_id
                JOIN public.users u ON u.id = wm.user_id
                WHERE wm.workspace_id = :ws_id
                  AND wm.user_id = :uid
                  AND wm.is_active IS TRUE
                  AND u.is_active IS TRUE
                """
            ),
            {"ws_id": workspace_id, "uid": resolved_user_id},
        ).one_or_none()
        if wm_row is None or not bool(wm_row[2]):
            conn.execute(text("RESET app.current_user_id"))
            conn.execute(text("RESET app.current_workspace_id"))
            raise RetrievalScopeError("Unauthorized workspace membership for retrieval scope.")

        live_rev = int(wm_row[1])
        if expected_permission_revision is not None and live_rev != expected_permission_revision:
            conn.execute(text("RESET app.current_user_id"))
            conn.execute(text("RESET app.current_workspace_id"))
            raise RetrievalScopeError("Workspace permission revision changed; refresh authorization.")
        resolved_perm_rev = live_rev

        job_row = conn.execute(
            text(
                """
                SELECT id, is_restricted
                FROM public.jobs
                WHERE workspace_id = :ws_id
                  AND id = :job_id
                """
            ),
            {"ws_id": workspace_id, "job_id": job_id},
        ).one_or_none()
        if job_row is None:
            conn.execute(text("RESET app.current_user_id"))
            conn.execute(text("RESET app.current_workspace_id"))
            raise RetrievalScopeError("Job not found in authorized workspace scope.")

        is_restricted = bool(job_row[1])
        if is_restricted:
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
                {"ws_id": workspace_id, "job_id": job_id, "uid": resolved_user_id},
            ).one_or_none()
            if grant_row is None:
                conn.execute(text("RESET app.current_user_id"))
                conn.execute(text("RESET app.current_workspace_id"))
                raise RetrievalScopeError("Unauthorized access to restricted job retrieval scope.")

    app_rows = conn.execute(
        text(
            """
            SELECT id
            FROM public.applications
            WHERE workspace_id = :ws_id
              AND job_id = :job_id
              AND id = ANY(:app_ids)
            """
        ),
        {"ws_id": workspace_id, "job_id": job_id, "app_ids": list(requested_apps)},
    ).all()
    found_apps = {r[0] if isinstance(r[0], uuid.UUID) else uuid.UUID(str(r[0])) for r in app_rows}
    if found_apps != set(requested_apps):
        raise RetrievalScopeError(
            "One or more application IDs are outside the authorized (workspace_id, job_id) retrieval scope."
        )

    src_rows = conn.execute(
        text(
            """
            SELECT s.id,
                   s.application_id,
                   sv.id AS current_source_version_id
            FROM public.sources s
            LEFT JOIN public.source_versions sv
              ON sv.workspace_id = s.workspace_id
             AND sv.job_id = s.job_id
             AND sv.source_id = s.id
             AND sv.version = s.current_version
             AND sv.processing_state = 'chunked'
            WHERE s.workspace_id = :ws_id
              AND s.job_id = :job_id
              AND s.application_id = ANY(:app_ids)
              AND s.status = 'active'
              AND s.is_withdrawn IS FALSE
            ORDER BY s.id
            """
        ),
        {"ws_id": workspace_id, "job_id": job_id, "app_ids": list(requested_apps)},
    ).all()

    active_sources: list[uuid.UUID] = []
    active_source_versions: list[uuid.UUID] = []
    for row in src_rows:
        if row[1] in found_apps:
            active_sources.append(row[0])
            if len(row) >= 3 and row[2] is not None:
                active_source_versions.append(row[2])

    return RetrievalScope(
        workspace_id=workspace_id,
        job_id=job_id,
        job_version_id=job_version_id,
        application_ids=requested_apps,
        source_ids=_dedupe_uuids(active_sources),
        source_version_ids=_dedupe_uuids(active_source_versions),
        actor_user_id=resolved_user_id,
        permission_revision=resolved_perm_rev,
        is_restricted=is_restricted,
    )


__all__ = ["RetrievalScopeError", "resolve_authorized_retrieval_scope"]
