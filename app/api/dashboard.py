"""RLS-scoped read-only Dashboard API blueprint (`/api/v1/dashboard/*`).

Reuses session, `X-Workspace-Id`, pre-GUC membership verification, transaction-local
PostgreSQL `set_config` RLS binding, and `Cache-Control: no-store` invariants from
`app.api.v1`, `app.api.recruiting`, and `app.auth.rbac`.

Security invariants:
- Every route requires an authenticated active workspace member.
- Never queries `public.candidates` without inner-joining RLS-filtered `public.applications`.
- Never leaks restricted jobs or their applications, runs, sources, records, or audit events.
- Filters `recruiting_records` to exclude `worker` and `superseded`, strips internal `_` detail
  keys, enforces author-only for `preferences`/`search`, admin-only for `retention`/
  `subscription`/`reward`, and job-writer-only for `PRIVATE` kinds.
- Resolves actor/author emails strictly from `vera_security.list_workspace_members(:ws_id)`.
- Never returns raw PII from external tables or `users.password_hash`.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from flask import Blueprint, Response, request
from sqlalchemy import text

from app.api import recruiting as rec
from app.api import v1 as api
from app.auth.rbac import (
    RbacError,
    ValidationRbacError,
    get_workspace_role_rank,
    verify_and_bind_workspace_context,
)
from app.auth.sessions import get_auth_engine
from app.config import get_settings

dashboard_bp = Blueprint("api_v1_dashboard", __name__, url_prefix="/api/v1/dashboard")

_STAGE_ORDER = (
    "submitted",
    "screened",
    "shortlisted",
    "interviewing",
    "offer",
    "hired",
    "rejected",
    "withdrawn",
)
_FUNNEL_STAGES = (
    "submitted",
    "screened",
    "shortlisted",
    "interviewing",
    "offer",
    "hired",
)
_VERDICT_ORDER = (
    "Strong Match",
    "Moderate Match",
    "Weak Match",
    "Disqualified",
)
_AUTHOR_ONLY_KINDS = frozenset({"preferences", "search"})
_ADMIN_ONLY_KINDS = frozenset(rec.ADMIN)  # {"retention", "subscription", "reward"}
_PRIVATE_JOB_KINDS = frozenset(rec.PRIVATE)
_APPROVAL_KINDS = frozenset(rec.APPROVAL)
_ALLOWED_DAYS = frozenset({7, 14, 30})
_ALLOWED_MONTHS = frozenset({3, 6, 12})

_RECORD_HREFS = {
    "call": "#calls",
    "interview": "#interviews",
    "offer": "#offers",
    "outreach": "#outreach",
    "referral": "#referrals",
    "reward": "#referrals",
    "report": "#reports",
    "career": "#jobs",
    "review": "#review",
    "note": "#candidates",
    "list": "#candidates",
    "search": "#sourcing",
    "preferences": "#settings",
    "retention": "#settings",
    "subscription": "#settings",
}


@dashboard_bp.after_request
def _no_store_dashboard_headers(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------
# Auth & Scope Helpers
# ---------------------------------------------------------------------------


def _bind_workspace(conn: Any) -> Tuple[Any, Dict[str, Any]]:
    """Authenticate, verify active workspace membership, and bind RLS GUCs."""
    session, raw_token = api._get_session_and_token()
    ws_id = api._resolve_target_workspace_id(session)
    gate = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=request.method,
        provided_csrf=request.headers.get("X-CSRF-Token"),
        target_workspace_id=ws_id,
        settings=get_settings(),
        expected_permission_revision=api._resolve_expected_permission_revision(),
    )
    ws_row = conn.execute(
        text("SELECT name, slug FROM public.workspaces WHERE id = :ws_id"),
        {"ws_id": ws_id},
    ).one_or_none()
    ws_name = str(ws_row[0]) if ws_row else ""
    ws_slug = str(ws_row[1]) if ws_row else ""

    is_admin = gate.workspace.role in {"owner", "admin"}
    ws_writer = get_workspace_role_rank(gate.workspace.role) >= 2

    grant_rows = conn.execute(
        text(
            """
            SELECT job_id, job_role, can_export
            FROM public.job_grants
            WHERE workspace_id = :ws_id AND user_id = :uid
            """
        ),
        {"ws_id": ws_id, "uid": gate.session.user_id},
    ).all()
    job_grants: Dict[str, Tuple[str, bool]] = {
        str(r[0]): (str(r[1]), bool(r[2])) for r in grant_rows
    }

    member_rows = conn.execute(
        text(
            "SELECT user_id, email FROM vera_security.list_workspace_members(:ws_id)"
        ),
        {"ws_id": ws_id},
    ).all()
    member_emails: Dict[str, str] = {str(r[0]): str(r[1]) for r in member_rows}

    ctx: Dict[str, Any] = {
        "ws_id": ws_id,
        "ws_name": ws_name,
        "ws_slug": ws_slug,
        "ws_role": gate.workspace.role,
        "user_id": gate.session.user_id,
        "user_email": member_emails.get(str(gate.session.user_id), ""),
        "is_admin": is_admin,
        "ws_writer": ws_writer,
        "job_grants": job_grants,
        "member_emails": member_emails,
    }
    return gate, ctx


def _is_job_writer(ctx: Dict[str, Any], job_id: Optional[str]) -> bool:
    if not job_id:
        return bool(ctx["ws_writer"])
    grant = ctx["job_grants"].get(job_id)
    if grant is not None:
        return grant[0] in api.WRITER_JOB_ROLES
    return bool(ctx["ws_writer"])


def _permissions_payload(ctx: Dict[str, Any], jobs: List[Dict[str, Any]]) -> Dict[str, bool]:
    is_admin = bool(ctx["is_admin"])
    has_writer_grant = any(role in api.WRITER_JOB_ROLES for role, _ in ctx["job_grants"].values())
    has_manager_grant = any(role == "hiring_manager" for role, _ in ctx["job_grants"].values())
    has_export_grant = any(
        can_exp and role != "interviewer" for role, can_exp in ctx["job_grants"].values()
    )
    has_open_unrestricted = any(not j["is_restricted"] for j in jobs)
    writer = bool(ctx["ws_writer"]) and (has_open_unrestricted or not jobs) or has_writer_grant
    return {
        "admin": is_admin,
        "writer": writer,
        "manager": is_admin or has_manager_grant,
        "can_export": has_export_grant,
    }


def _clean_details(raw_details: Any) -> Dict[str, Any]:
    if not isinstance(raw_details, dict):
        return {}
    return {k: v for k, v in raw_details.items() if isinstance(k, str) and not k.startswith("_")}


def _parse_int_choice(raw: Optional[str], default: int, allowed: frozenset[int], name: str) -> int:
    if raw is None or raw == "":
        return default
    val = api._parse_optional_int(raw, name)
    if val not in allowed:
        choices = ", ".join(str(x) for x in sorted(allowed))
        raise ValidationRbacError(f"{name} must be one of: {choices}.")
    return int(val)


def _parse_limit(raw: Optional[str], default: int, max_val: int) -> int:
    if raw is None or raw == "":
        return default
    val = api._parse_optional_int(raw, "limit", min_val=1, max_val=max_val)
    return int(val) if val is not None else default


# ---------------------------------------------------------------------------
# Shared Data Loaders (All RLS-scoped)
# ---------------------------------------------------------------------------


def _load_accessible_jobs(conn: Any, ws_id: uuid.UUID) -> List[Dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            SELECT j.id, j.title, j.status, j.is_restricted, j.current_version,
                   j.created_at, j.updated_at,
                   jv.location, jv.seniority
            FROM public.jobs j
            LEFT JOIN public.job_versions jv
              ON jv.workspace_id = j.workspace_id
             AND jv.job_id = j.id
             AND jv.version = j.current_version
            WHERE j.workspace_id = :ws_id
            ORDER BY j.updated_at DESC, j.id DESC
            """
        ),
        {"ws_id": ws_id},
    ).all()
    return [
        {
            "job_id": str(r[0]),
            "title": str(r[1]),
            "status": str(r[2]),
            "is_restricted": bool(r[3]),
            "current_version": int(r[4]),
            "created_at": r[5],
            "updated_at": r[6],
            "location": str(r[7]) if r[7] is not None else None,
            "seniority": str(r[8]) if r[8] is not None else None,
        }
        for r in rows
    ]


def _load_applications_with_latest_run(
    conn: Any,
    ws_id: uuid.UUID,
    *,
    job_id: Optional[uuid.UUID] = None,
    reference: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Load accessible applications joined with candidates and latest run result.

    Inner-joins `public.applications` (RLS: `is_job_accessible`) with `public.jobs`
    and `public.candidates` so candidates who only applied to restricted jobs are
    never returned.
    """
    filters = "AND a.job_id = :job_id" if job_id is not None else ""
    params: Dict[str, Any] = {"ws_id": ws_id}
    if job_id is not None:
        params["job_id"] = job_id
    if reference is not None:
        filters += " AND a.display_label = :reference"
        params["reference"] = reference

    rows = conn.execute(
        text(
            f"""
            SELECT a.id, a.candidate_id, a.display_label, c.synthetic_label,
                   a.job_id, j.title, j.status, a.stage, a.owner_user_id,
                   a.created_at, a.updated_at,
                   lr.id AS latest_rc_id,
                   lr.run_id AS latest_run_id,
                   lr.status AS latest_status,
                   lr.rank AS latest_rank,
                   lr.score AS latest_score,
                   lr.verdict AS latest_verdict,
                   lr.eval_at AS latest_eval_at
            FROM public.applications a
            JOIN public.jobs j
              ON j.workspace_id = a.workspace_id AND j.id = a.job_id
            JOIN public.candidates c
              ON c.workspace_id = a.workspace_id AND c.id = a.candidate_id
            LEFT JOIN LATERAL (
                SELECT rc.id, rc.run_id, rc.status, rc.rank, rc.score, rc.verdict,
                       COALESCE(er.completed_at, er.created_at, rc.created_at) AS eval_at
                FROM public.run_candidates rc
                JOIN public.evaluation_runs er
                  ON er.workspace_id = rc.workspace_id AND er.id = rc.run_id
                WHERE rc.workspace_id = a.workspace_id
                  AND rc.application_id = a.id
                ORDER BY COALESCE(er.completed_at, er.created_at) DESC NULLS LAST,
                         rc.created_at DESC, rc.id DESC
                LIMIT 1
            ) lr ON true
            WHERE a.workspace_id = :ws_id {filters}
            ORDER BY a.updated_at DESC, a.id DESC
            """
        ),
        params,
    ).all()

    return [
        {
            "application_id": str(r[0]),
            "candidate_id": str(r[1]),
            "display_label": str(r[2]),
            "synthetic_label": str(r[3]),
            "job_id": str(r[4]),
            "job_title": str(r[5]),
            "job_status": str(r[6]),
            "stage": str(r[7]),
            "owner_user_id": str(r[8]) if r[8] else None,
            "created_at": r[9],
            "updated_at": r[10],
            "latest_rc_id": str(r[11]) if r[11] else None,
            "latest_run_id": str(r[12]) if r[12] else None,
            "latest_status": str(r[13]) if r[13] else None,
            "latest_rank": int(r[14]) if r[14] is not None else None,
            "latest_score": round(float(r[15]), 1) if r[15] is not None else None,
            "verdict": str(r[16]) if r[16] else None,
            "latest_eval_at": r[17],
        }
        for r in rows
    ]


def _load_visible_records(
    conn: Any,
    ctx: Dict[str, Any],
    job_titles: Mapping[str, str],
    app_labels: Mapping[str, str],
    *,
    kinds: Optional[Set[str]] = None,
    job_id: Optional[uuid.UUID] = None,
    state: Optional[str] = None,
    limit: int = 1000,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Fetch cross-job RLS-scoped `recruiting_records` and enforce all visibility guards."""
    clauses = [
        "r.workspace_id = :ws_id",
        "r.kind <> 'worker'",
        "r.state <> 'superseded'",
    ]
    params: Dict[str, Any] = {"ws_id": ctx["ws_id"], "limit": limit}
    if job_id is not None:
        clauses.append("r.job_id = :job_id")
        params["job_id"] = job_id
    if state:
        clauses.append("r.state = :state")
        params["state"] = state

    rows = conn.execute(
        text(
            f"""
            SELECT r.id, r.job_id, r.application_id, r.author, r.kind, r.state,
                   r.delivery, r.receipt, r.starts_at, r.ends_at, r.details,
                   r.revision, r.created_at, r.updated_at
            FROM public.recruiting_records r
            WHERE {' AND '.join(clauses)}
            ORDER BY r.created_at DESC, r.id DESC
            LIMIT :limit
            """
        ),
        params,
    ).all()

    uid_str = str(ctx["user_id"])
    is_admin = bool(ctx["is_admin"])
    member_emails = ctx["member_emails"]

    visible: List[Dict[str, Any]] = []
    counts_by_kind: Counter[str] = Counter()

    for r in rows:
        kind = str(r[4])
        author_id = str(r[3])
        rec_job_id = str(r[1]) if r[1] is not None else None
        rec_app_id = str(r[2]) if r[2] is not None else None

        # Belt-and-suspenders enforcement matching RLS & app.api.recruiting
        if kind in _AUTHOR_ONLY_KINDS and author_id != uid_str:
            continue
        if kind in _ADMIN_ONLY_KINDS and not is_admin:
            continue
        if rec_job_id is not None and kind in _PRIVATE_JOB_KINDS and not _is_job_writer(ctx, rec_job_id):
            continue
        if rec_job_id is not None and rec_job_id not in job_titles:
            continue

        counts_by_kind[kind] += 1
        if kinds is not None and kind not in kinds:
            continue

        visible.append(
            {
                "record_id": str(r[0]),
                "job_id": rec_job_id,
                "job_title": job_titles.get(rec_job_id) if rec_job_id else None,
                "application_id": rec_app_id,
                "application_label": app_labels.get(rec_app_id) if rec_app_id else None,
                "author_id": author_id,
                "author_email": member_emails.get(author_id),
                "kind": kind,
                "state": str(r[5]),
                "delivery": str(r[6]) if r[6] is not None else None,
                "receipt": str(r[7]) if r[7] is not None else None,
                "starts_at": r[8].isoformat() if r[8] is not None else None,
                "ends_at": r[9].isoformat() if r[9] is not None else None,
                "details": _clean_details(r[10]),
                "revision": int(r[11]),
                "created_at": r[12].isoformat(),
                "updated_at": r[13].isoformat(),
                "_starts_dt": r[8],
                "_ends_dt": r[9],
                "_created_dt": r[12],
                "_updated_dt": r[13],
            }
        )

    return visible, dict(counts_by_kind)


def _strip_internal_record(rec_item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in rec_item.items() if not k.startswith("_")}


def _notifications_enabled(conn: Any, ws_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    pref = conn.execute(
        text(
            """
            SELECT details->>'notifications'
            FROM public.recruiting_records
            WHERE workspace_id = :ws_id
              AND author = :uid
              AND job_id IS NULL
              AND kind = 'preferences'
              AND state <> 'superseded'
            ORDER BY updated_at DESC
            LIMIT 1
            """
        ),
        {"ws_id": ws_id, "uid": user_id},
    ).scalar_one_or_none()
    return pref != "off"


def _load_worker_status(conn: Any, ws_id: uuid.UUID) -> Dict[str, Any]:
    last_seen = conn.execute(
        text(
            """
            SELECT max(updated_at)
            FROM public.recruiting_records
            WHERE workspace_id = :ws_id AND kind = 'worker'
            """
        ),
        {"ws_id": ws_id},
    ).scalar_one_or_none()
    if last_seen is None:
        return {"active": False, "last_seen": None}
    active = last_seen > datetime.now(timezone.utc) - timedelta(seconds=90)
    return {"active": bool(active), "last_seen": last_seen.isoformat()}


def _format_audit_summary(
    action: str,
    target_type: str,
    meta: Mapping[str, Any],
    job_titles: Mapping[str, str],
) -> str:
    job_id = str(meta.get("job_id")) if meta.get("job_id") else None
    job_suffix = f" on {job_titles[job_id]}" if job_id and job_id in job_titles else ""
    kind = str(meta.get("kind")) if meta.get("kind") else ""
    op = str(meta.get("operation")) if meta.get("operation") else ""
    outcome = str(meta.get("outcome")) if meta.get("outcome") else ""

    if action == "application.stage_changed":
        if op and outcome:
            return f"Moved application from {op} to {outcome}{job_suffix}"
        return f"Updated application stage{job_suffix}"
    if action == "application.manual_intake":
        return f"Added candidate application{job_suffix}"
    if action == "job.created":
        return f"Created job posting{job_suffix}"
    if action == "job.updated":
        return f"Updated job details{job_suffix}"
    if action == "job_version.approved":
        return f"Approved job version{job_suffix}"
    if action == "job_grant.upserted":
        return f"Updated job access grant{job_suffix}"
    if action == "evaluation.cancelled":
        return f"Cancelled evaluation run{job_suffix}"
    if action.startswith("recruiting."):
        verb = action.split(".", 1)[1].replace("_", " ").capitalize()
        label = kind.replace("_", " ") if kind else "record"
        return f"{verb} {label}{job_suffix}"
    if action == "workspace.created":
        return "Created workspace"
    if action == "membership.created":
        return "Added workspace member"
    if action == "account.registered":
        return "Registered account"
    if action.startswith("invitation."):
        return f"Workspace invitation {action.split('.', 1)[1]}"
    return f"{action.replace('.', ' ').replace('_', ' ').capitalize()} ({target_type}){job_suffix}"


def _load_accessible_audit_logs(
    conn: Any,
    ctx: Dict[str, Any],
    job_titles: Mapping[str, str],
    app_labels: Mapping[str, str],
    visible_record_ids: Set[str],
    *,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Return recent audit events without leaking restricted jobs or hidden records."""
    rows = conn.execute(
        text(
            """
            SELECT l.id, l.action, l.resource_type, l.resource_id,
                   l.actor_user_id, l.metadata_json, l.created_at
            FROM public.audit_logs l
            WHERE l.workspace_id = :ws_id
            ORDER BY l.created_at DESC, l.id DESC
            LIMIT 150
            """
        ),
        {"ws_id": ctx["ws_id"]},
    ).all()

    accessible_run_ids: Optional[Set[str]] = None
    member_emails = ctx["member_emails"]
    is_admin = bool(ctx["is_admin"])
    results: List[Dict[str, Any]] = []

    for r in rows:
        action = str(r[1])
        target_type = str(r[2])
        target_id = str(r[3]) if r[3] is not None else None
        actor_id = str(r[4]) if r[4] is not None else None
        meta = r[5] if isinstance(r[5], dict) else {}

        meta_job_id = meta.get("job_id")
        if meta_job_id is not None and str(meta_job_id) not in job_titles:
            continue

        if target_type == "job" and target_id is not None and target_id not in job_titles:
            continue
        if target_type == "application" and target_id is not None and target_id not in app_labels:
            continue
        if target_type == "recruiting_record" and target_id is not None:
            if target_id not in visible_record_ids:
                continue
        if target_type == "evaluation_run" and target_id is not None:
            if accessible_run_ids is None:
                run_rows = conn.execute(
                    text("SELECT id FROM public.evaluation_runs WHERE workspace_id = :ws_id"),
                    {"ws_id": ctx["ws_id"]},
                ).all()
                accessible_run_ids = {str(rr[0]) for rr in run_rows}
            if target_id not in accessible_run_ids:
                continue
        if not is_admin and (action.startswith("membership.") or action.startswith("invitation.")):
            if meta.get("target_user_id") != str(ctx["user_id"]):
                continue
        if not is_admin and meta.get("kind") in _ADMIN_ONLY_KINDS:
            continue

        summary = _format_audit_summary(action, target_type, meta, job_titles)
        results.append(
            {
                "id": str(r[0]),
                "action": action,
                "target_type": target_type,
                "target_id": target_id,
                "summary": summary,
                "actor_email": member_emails.get(actor_id) if actor_id else None,
                "created_at": r[6].isoformat(),
                "_job_id": str(meta_job_id) if meta_job_id and str(meta_job_id) in job_titles else (
                    target_id if target_type == "job" and target_id in job_titles else None
                ),
            }
        )
        if len(results) >= limit:
            break

    return results


def _build_notifications(
    records: List[Dict[str, Any]],
    audit_events: List[Dict[str, Any]],
    *,
    enabled: bool,
) -> Tuple[List[Dict[str, Any]], int]:
    if not enabled:
        return [], 0

    now = datetime.now(timezone.utc)
    cutoff_7d = now - timedelta(days=7)
    items: List[Dict[str, Any]] = []

    for r in records:
        kind = r["kind"]
        if kind in _AUTHOR_ONLY_KINDS:
            continue
        state = r["delivery"] or r["state"]
        job_title = r["job_title"]
        app_label = r["application_label"]
        title_kind = kind.replace("_", " ").title()
        title = f"{title_kind} · {state.replace('_', ' ').title()}"
        parts = [p for p in (app_label, job_title) if p]
        body = " — ".join(parts) if parts else "Workspace update"
        href = _RECORD_HREFS.get(kind, "#operations")
        if kind in {"career", "review", "note"} and r["job_id"]:
            href = f"#job/{r['job_id']}"
        items.append(
            {
                "id": f"rec:{r['record_id']}",
                "kind": kind,
                "title": title,
                "body": body,
                "job_id": r["job_id"],
                "job_title": job_title,
                "state": state,
                "created_at": r["updated_at"],
                "href": href,
                "_dt": r["_updated_dt"],
            }
        )

    for ev in audit_events:
        job_id = ev.get("_job_id")
        href = f"#job/{job_id}" if job_id else "#operations"
        if ev["action"].startswith("membership.") or ev["action"].startswith("invitation."):
            href = "#team"
        elif ev["action"].startswith("application."):
            href = f"#job/{job_id}" if job_id else "#candidates"
        items.append(
            {
                "id": f"aud:{ev['id']}",
                "kind": "activity",
                "title": ev["summary"],
                "body": ev["actor_email"] or "Workspace system",
                "job_id": job_id,
                "job_title": None,
                "state": "logged",
                "created_at": ev["created_at"],
                "href": href,
                "_dt": datetime.fromisoformat(ev["created_at"]),
            }
        )

    items.sort(key=lambda x: x["_dt"], reverse=True)
    items = items[:30]
    unread_count = sum(1 for item in items if item["_dt"] >= cutoff_7d)
    cleaned = [{k: v for k, v in item.items() if not k.startswith("_")} for item in items]
    return cleaned, unread_count


def _schedule_title(rec_item: Dict[str, Any]) -> str:
    details = rec_item["details"]
    topic = details.get("topic")
    if isinstance(topic, str) and topic.strip():
        return topic.strip()
    label = rec_item.get("application_label") or rec_item.get("job_title") or "Candidate"
    return f"{rec_item['kind'].title()} — {label}"


def _build_stage_counts(apps: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    counts = {stage: 0 for stage in _STAGE_ORDER}
    for app in apps:
        stage = app["stage"]
        if stage in counts:
            counts[stage] += 1
        else:
            counts[stage] = 1
    return counts


def _build_verdict_counts(apps: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    counts = {v: 0 for v in _VERDICT_ORDER}
    for app in apps:
        v = app.get("verdict")
        if v in counts:
            counts[v] += 1
    return counts


def _month_keys(months: int, now: datetime) -> List[str]:
    year, month = now.year, now.month
    keys: List[str] = []
    for _ in range(months):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    keys.reverse()
    return keys


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@dashboard_bp.get("/summary")
def dashboard_summary() -> Response:
    try:
        days = _parse_int_choice(request.args.get("days"), 14, _ALLOWED_DAYS, "days")
        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]
            now = datetime.now(timezone.utc)

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}
            apps = _load_applications_with_latest_run(conn, ws_id)
            app_labels = {a["application_id"]: a["display_label"] for a in apps}

            records, counts_by_kind = _load_visible_records(conn, ctx, job_titles, app_labels, limit=1000)
            visible_record_ids = {r["record_id"] for r in records}

            runs_count = conn.execute(
                text("SELECT count(*) FROM public.evaluation_runs WHERE workspace_id = :ws_id"),
                {"ws_id": ws_id},
            ).scalar_one()

            stage_counts = _build_stage_counts(apps)
            verdict_counts = _build_verdict_counts(apps)

            scores = [a["latest_score"] for a in apps if a["latest_score"] is not None]
            avg_score = round(sum(scores) / len(scores), 1) if scores else 0
            cutoff_7d = now - timedelta(days=7)
            new_last_7d = sum(1 for a in apps if a["created_at"] >= cutoff_7d)

            pending_approvals = sum(
                1 for r in records if r["state"] == "draft" and r["kind"] in _APPROVAL_KINDS
            )
            draft_count = sum(1 for r in records if r["state"] == "draft")

            upcoming_all = [
                r
                for r in records
                if r["kind"] in {"interview", "call"}
                and r["state"] == "scheduled"
                and r["_ends_dt"] is not None
                and r["_ends_dt"] >= now
            ]
            upcoming_all.sort(key=lambda r: r["_starts_dt"] or r["_ends_dt"])
            upcoming_schedule = [
                {
                    "record_id": r["record_id"],
                    "kind": r["kind"],
                    "title": _schedule_title(r),
                    "job_id": r["job_id"],
                    "job_title": r["job_title"],
                    "application_id": r["application_id"],
                    "application_label": r["application_label"],
                    "state": r["state"],
                    "starts_at": r["starts_at"],
                    "ends_at": r["ends_at"],
                    "details": r["details"],
                    "revision": r["revision"],
                }
                for r in upcoming_all[:20]
            ]

            # Volume series for last `days` UTC calendar days
            today = now.date()
            vol_map: Dict[str, int] = {
                (today - timedelta(days=offset)).isoformat(): 0
                for offset in range(days - 1, -1, -1)
            }
            for a in apps:
                d_key = a["created_at"].astimezone(timezone.utc).date().isoformat()
                if d_key in vol_map:
                    vol_map[d_key] += 1
            volume_series = [{"date": d, "count": c} for d, c in vol_map.items()]

            # Per-job summary
            apps_by_job: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for a in apps:
                apps_by_job[a["job_id"]].append(a)

            jobs_summary = []
            for j in jobs:
                j_apps = apps_by_job.get(j["job_id"], [])
                j_scores = [a["latest_score"] for a in j_apps if a["latest_score"] is not None]
                j_stage_counts = _build_stage_counts(j_apps)
                jobs_summary.append(
                    {
                        "job_id": j["job_id"],
                        "title": j["title"],
                        "status": j["status"],
                        "is_restricted": j["is_restricted"],
                        "current_version": j["current_version"],
                        "location": j["location"],
                        "seniority": j["seniority"],
                        "candidate_count": len(j_apps),
                        "stage_counts": j_stage_counts,
                        "avg_score": round(sum(j_scores) / len(j_scores), 1) if j_scores else None,
                        "strong_matches": sum(1 for a in j_apps if a["verdict"] == "Strong Match"),
                        "updated_at": j["updated_at"].isoformat(),
                    }
                )

            audit_events = _load_accessible_audit_logs(
                conn, ctx, job_titles, app_labels, visible_record_ids, limit=25
            )
            notif_enabled = _notifications_enabled(conn, ws_id, ctx["user_id"])
            _, unread_notifications = _build_notifications(records, audit_events, enabled=notif_enabled)

            recent_activity = [
                {k: v for k, v in ev.items() if not k.startswith("_")}
                for ev in audit_events[:15]
            ]

            open_jobs = sum(1 for j in jobs if j["status"] == "open")
            worker = _load_worker_status(conn, ws_id)

            return api._json_ok(
                {
                    "workspace": {
                        "id": str(ws_id),
                        "name": ctx["ws_name"],
                        "slug": ctx["ws_slug"],
                        "role": ctx["ws_role"],
                    },
                    "user": {
                        "id": str(ctx["user_id"]),
                        "email": ctx["user_email"],
                    },
                    "kpis": {
                        "open_jobs": open_jobs,
                        "total_jobs": len(jobs),
                        "total_candidates": len(apps),
                        "in_interview": stage_counts["interviewing"],
                        "offers": stage_counts["offer"],
                        "hired": stage_counts["hired"],
                        "shortlisted": stage_counts["shortlisted"],
                        "screened": stage_counts["screened"],
                        "evaluated": len(scores),
                        "avg_score": avg_score,
                        "strong_matches": verdict_counts["Strong Match"],
                        "pending_approvals": pending_approvals,
                        "upcoming_meetings": len(upcoming_all),
                        "new_last_7d": new_last_7d,
                    },
                    "volume_series": volume_series,
                    "stage_counts": stage_counts,
                    "verdict_counts": verdict_counts,
                    "jobs_summary": jobs_summary,
                    "upcoming_schedule": upcoming_schedule,
                    "recent_activity": recent_activity,
                    "counts": {
                        "calls": counts_by_kind.get("call", 0),
                        "interviews": counts_by_kind.get("interview", 0),
                        "offers": counts_by_kind.get("offer", 0),
                        "outreach": counts_by_kind.get("outreach", 0),
                        "referrals": counts_by_kind.get("referral", 0),
                        "rewards": counts_by_kind.get("reward", 0),
                        "reviews": counts_by_kind.get("review", 0),
                        "notes": counts_by_kind.get("note", 0),
                        "lists": counts_by_kind.get("list", 0),
                        "searches": counts_by_kind.get("search", 0),
                        "reports": counts_by_kind.get("report", 0),
                        "drafts": draft_count,
                        "careers": counts_by_kind.get("career", 0),
                        "notifications": unread_notifications,
                        "candidates": len(apps),
                        "open_jobs": open_jobs,
                        "runs": int(runs_count),
                    },
                    "worker": worker,
                    "permissions": _permissions_payload(ctx, jobs),
                }
            )
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@dashboard_bp.get("/candidates")
def dashboard_candidates() -> Response:
    try:
        reference = api._candidate_reference(request.args["reference"]) if "reference" in request.args else None
        stage_filter = (request.args.get("stage") or "").strip().lower()
        if stage_filter and stage_filter not in api.ALLOWED_APP_STAGES:
            raise ValidationRbacError(f"Unsupported stage filter: {stage_filter!r}")
        raw_job_id = (request.args.get("job_id") or "").strip()
        job_id = api._parse_uuid(raw_job_id, "job_id") if raw_job_id else None
        q = (request.args.get("q") or "").strip().lower()
        verdict_filter = (request.args.get("verdict") or "").strip().lower()
        limit = _parse_limit(request.args.get("limit"), 100, 500)

        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}

            apps = _load_applications_with_latest_run(conn, ws_id, job_id=job_id, reference=reference)
            app_labels = {a["application_id"]: a["display_label"] for a in apps}

            # Apply attribute filters before enriching counts
            filtered: List[Dict[str, Any]] = []
            for a in apps:
                if stage_filter and a["stage"] != stage_filter:
                    continue
                if verdict_filter and (a["verdict"] or "").lower() != verdict_filter:
                    continue
                if q:
                    hay = " ".join(
                        str(x or "")
                        for x in (
                            a["display_label"],
                            a["synthetic_label"],
                            a["job_title"],
                            a["stage"],
                            a["verdict"],
                        )
                    ).lower()
                    if q not in hay:
                        continue
                filtered.append(a)

            total = len(filtered)
            page = filtered[:limit]
            page_app_ids = [uuid.UUID(a["application_id"]) for a in page]
            page_rc_ids = [uuid.UUID(a["latest_rc_id"]) for a in page if a["latest_rc_id"]]

            source_counts: Dict[str, int] = {}
            if page_app_ids:
                src_rows = conn.execute(
                    text(
                        """
                        SELECT application_id, count(*)
                        FROM public.sources
                        WHERE workspace_id = :ws_id
                          AND application_id = ANY(CAST(:app_ids AS uuid[]))
                          AND status = 'active'
                          AND NOT is_withdrawn
                        GROUP BY application_id
                        """
                    ),
                    {"ws_id": ws_id, "app_ids": page_app_ids},
                ).all()
                source_counts = {str(r[0]): int(r[1]) for r in src_rows}

            match_summaries: Dict[str, Dict[str, int]] = {}
            if page_rc_ids:
                m_rows = conn.execute(
                    text(
                        """
                        SELECT run_candidate_id, strength, verified, count(*)
                        FROM public.run_candidate_matches
                        WHERE workspace_id = :ws_id
                          AND run_candidate_id = ANY(CAST(:rc_ids AS uuid[]))
                        GROUP BY run_candidate_id, strength, verified
                        """
                    ),
                    {"ws_id": ws_id, "rc_ids": page_rc_ids},
                ).all()
                strength_map = {
                    "STRONG_PRODUCTION_EVIDENCE": "strong",
                    "PROFESSIONAL_EVIDENCE": "professional",
                    "PROJECT_EVIDENCE": "project",
                    "MENTIONED": "mentioned",
                    "NOT_FOUND": "missing",
                }
                for rc_id, strength, verified, cnt in m_rows:
                    key = str(rc_id)
                    bucket = match_summaries.setdefault(
                        key,
                        {
                            "strong": 0,
                            "professional": 0,
                            "project": 0,
                            "mentioned": 0,
                            "missing": 0,
                            "verified": 0,
                            "total": 0,
                        },
                    )
                    c_int = int(cnt)
                    mapped = strength_map.get(str(strength))
                    if mapped:
                        bucket[mapped] += c_int
                    if verified:
                        bucket["verified"] += c_int
                    bucket["total"] += c_int

            records, _ = _load_visible_records(
                conn,
                ctx,
                job_titles,
                app_labels,
                kinds={"note", "interview", "call", "offer", "outreach", "review", "list"},
                job_id=job_id,
                limit=2000,
            )
            rec_counts: Dict[str, Counter[str]] = defaultdict(Counter)
            shortlisted_apps: Set[str] = set()
            for r in records:
                aid = r["application_id"]
                if not aid:
                    continue
                if r["kind"] == "list" and r["state"] != "cancelled":
                    shortlisted_apps.add(aid)
                elif r["state"] != "cancelled":
                    rec_counts[aid][r["kind"]] += 1

            candidates = []
            for a in page:
                aid = a["application_id"]
                rc = rec_counts.get(aid, Counter())
                candidates.append(
                    {
                        "application_id": aid,
                        "candidate_id": a["candidate_id"],
                        "display_label": a["display_label"],
                        "synthetic_label": a["synthetic_label"],
                        "job_id": a["job_id"],
                        "job_title": a["job_title"],
                        "job_status": a["job_status"],
                        "stage": a["stage"],
                        "owner_user_id": a["owner_user_id"],
                        "created_at": a["created_at"].isoformat(),
                        "updated_at": a["updated_at"].isoformat(),
                        "latest_run_id": a["latest_run_id"],
                        "latest_status": a["latest_status"],
                        "latest_rank": a["latest_rank"],
                        "latest_score": a["latest_score"],
                        "verdict": a["verdict"],
                        "match_summary": (
                            match_summaries.get(a["latest_rc_id"])
                            if a["latest_rc_id"]
                            else None
                        ),
                        "source_count": source_counts.get(aid, 0),
                        "note_count": rc.get("note", 0),
                        "interview_count": rc.get("interview", 0),
                        "call_count": rc.get("call", 0),
                        "offer_count": rc.get("offer", 0),
                        "outreach_count": rc.get("outreach", 0),
                        "review_count": rc.get("review", 0),
                        "is_shortlisted": a["stage"] == "shortlisted" or aid in shortlisted_apps,
                    }
                )

            return api._json_ok({"candidates": candidates, "total": total})
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@dashboard_bp.get("/records")
def dashboard_records() -> Response:
    try:
        raw_kind = (request.args.get("kind") or "").strip()
        kind_filter: Optional[Set[str]] = None
        if raw_kind:
            parsed = {k.strip() for k in raw_kind.split(",") if k.strip() and k.strip() != "worker"}
            kind_filter = parsed

        raw_job_id = (request.args.get("job_id") or "").strip()
        job_id = api._parse_uuid(raw_job_id, "job_id") if raw_job_id else None
        state_filter = (request.args.get("state") or "").strip() or None
        if state_filter == "superseded":
            state_filter = "__none__"
        limit = _parse_limit(request.args.get("limit"), 200, 500)

        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}
            app_rows = conn.execute(
                text("SELECT id, display_label FROM public.applications WHERE workspace_id = :ws_id"),
                {"ws_id": ws_id},
            ).all()
            app_labels = {str(r[0]): str(r[1]) for r in app_rows}

            if state_filter == "__none__":
                return api._json_ok({"records": [], "counts_by_kind": {}})

            records, counts_by_kind = _load_visible_records(
                conn,
                ctx,
                job_titles,
                app_labels,
                kinds=kind_filter,
                job_id=job_id,
                state=state_filter,
                limit=max(limit, 500),
            )
            return api._json_ok(
                {
                    "records": [_strip_internal_record(r) for r in records[:limit]],
                    "counts_by_kind": counts_by_kind,
                }
            )
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@dashboard_bp.get("/analytics")
def dashboard_analytics() -> Response:
    try:
        months = _parse_int_choice(request.args.get("months"), 6, _ALLOWED_MONTHS, "months")
        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]
            now = datetime.now(timezone.utc)

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}
            apps = _load_applications_with_latest_run(conn, ws_id)
            app_labels = {a["application_id"]: a["display_label"] for a in apps}

            records, counts_by_kind = _load_visible_records(conn, ctx, job_titles, app_labels, limit=2000)

            keys = _month_keys(months, now)
            monthly_map: Dict[str, Dict[str, Any]] = {
                k: {
                    "month": k,
                    "applications": 0,
                    "evaluations": 0,
                    "interviews": 0,
                    "offers": 0,
                    "hired": 0,
                }
                for k in keys
            }

            for a in apps:
                m_app = a["created_at"].astimezone(timezone.utc).strftime("%Y-%m")
                if m_app in monthly_map:
                    monthly_map[m_app]["applications"] += 1
                if a["stage"] == "hired":
                    m_hired = a["updated_at"].astimezone(timezone.utc).strftime("%Y-%m")
                    if m_hired in monthly_map:
                        monthly_map[m_hired]["hired"] += 1

            eval_rows = conn.execute(
                text(
                    """
                    SELECT rc.created_at
                    FROM public.run_candidates rc
                    JOIN public.evaluation_runs er
                      ON er.workspace_id = rc.workspace_id AND er.id = rc.run_id
                    WHERE rc.workspace_id = :ws_id
                    """
                ),
                {"ws_id": ws_id},
            ).all()
            for (eval_ts,) in eval_rows:
                m_eval = eval_ts.astimezone(timezone.utc).strftime("%Y-%m")
                if m_eval in monthly_map:
                    monthly_map[m_eval]["evaluations"] += 1

            for r in records:
                if r["state"] == "cancelled":
                    continue
                if r["kind"] == "interview":
                    ref_dt = r["_starts_dt"] or r["_created_dt"]
                    m_key = ref_dt.astimezone(timezone.utc).strftime("%Y-%m")
                    if m_key in monthly_map:
                        monthly_map[m_key]["interviews"] += 1
                elif r["kind"] == "offer":
                    m_key = r["_created_dt"].astimezone(timezone.utc).strftime("%Y-%m")
                    if m_key in monthly_map:
                        monthly_map[m_key]["offers"] += 1

            stage_counts = _build_stage_counts(apps)
            funnel = [{"stage": st, "count": stage_counts.get(st, 0)} for st in _FUNNEL_STAGES]
            verdict_counts = _build_verdict_counts(apps)

            scores = [a["latest_score"] for a in apps if a["latest_score"] is not None]
            avg_score = round(sum(scores) / len(scores), 1) if scores else 0
            b_0_49 = sum(1 for s in scores if s < 50)
            b_50_69 = sum(1 for s in scores if 50 <= s < 70)
            b_70_84 = sum(1 for s in scores if 70 <= s < 85)
            b_85_100 = sum(1 for s in scores if s >= 85)
            score_buckets = [
                {"label": "0-49", "count": b_0_49},
                {"label": "50-69", "count": b_50_69},
                {"label": "70-84", "count": b_70_84},
                {"label": "85-100", "count": b_85_100},
            ]

            apps_by_job: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for a in apps:
                apps_by_job[a["job_id"]].append(a)

            job_performance = []
            for j in jobs:
                j_apps = apps_by_job.get(j["job_id"], [])
                j_scores = [a["latest_score"] for a in j_apps if a["latest_score"] is not None]
                j_stages = _build_stage_counts(j_apps)
                job_performance.append(
                    {
                        "job_id": j["job_id"],
                        "title": j["title"],
                        "status": j["status"],
                        "location": j["location"],
                        "applications": len(j_apps),
                        "evaluated": len(j_scores),
                        "avg_score": round(sum(j_scores) / len(j_scores), 1) if j_scores else None,
                        "shortlisted": j_stages["shortlisted"],
                        "interviewing": j_stages["interviewing"],
                        "offers": j_stages["offer"],
                        "hired": j_stages["hired"],
                    }
                )

            total_apps = len(apps)
            total_hired = stage_counts["hired"]
            conversion_rate = round((total_hired / total_apps) * 100, 1) if total_apps > 0 else 0

            saved_reports = [
                {
                    "record_id": r["record_id"],
                    "job_id": r["job_id"],
                    "job_title": r["job_title"],
                    "name": r["details"].get("name") or "Pipeline report",
                    "state": r["state"],
                    "details": r["details"],
                    "created_at": r["created_at"],
                }
                for r in records
                if r["kind"] == "report"
            ]

            return api._json_ok(
                {
                    "months": months,
                    "monthly_series": [monthly_map[k] for k in keys],
                    "funnel": funnel,
                    "verdict_counts": verdict_counts,
                    "score_buckets": score_buckets,
                    "job_performance": job_performance,
                    "summary": {
                        "total_applications": total_apps,
                        "total_evaluated": len(scores),
                        "avg_score": avg_score,
                        "total_calls": counts_by_kind.get("call", 0),
                        "total_interviews": counts_by_kind.get("interview", 0),
                        "total_offers": counts_by_kind.get("offer", 0),
                        "total_hired": total_hired,
                        "total_outreach": counts_by_kind.get("outreach", 0),
                        "total_referrals": counts_by_kind.get("referral", 0),
                        "conversion_rate": conversion_rate,
                    },
                    "saved_reports": saved_reports,
                }
            )
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@dashboard_bp.get("/notifications")
def dashboard_notifications() -> Response:
    try:
        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]

            if not _notifications_enabled(conn, ws_id, ctx["user_id"]):
                return api._json_ok({"notifications": [], "unread_count": 0})

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}
            app_rows = conn.execute(
                text("SELECT id, display_label FROM public.applications WHERE workspace_id = :ws_id"),
                {"ws_id": ws_id},
            ).all()
            app_labels = {str(r[0]): str(r[1]) for r in app_rows}

            records, _ = _load_visible_records(conn, ctx, job_titles, app_labels, limit=100)
            visible_record_ids = {r["record_id"] for r in records}
            audit_events = _load_accessible_audit_logs(
                conn, ctx, job_titles, app_labels, visible_record_ids, limit=20
            )
            notifications, unread_count = _build_notifications(records, audit_events, enabled=True)
            return api._json_ok({"notifications": notifications, "unread_count": unread_count})
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@dashboard_bp.get("/search")
def dashboard_search() -> Response:
    try:
        q = (request.args.get("q") or "").strip().lower()
        if not q:
            return api._json_ok({"jobs": [], "candidates": [], "records": []})

        with get_auth_engine(get_settings()).begin() as conn:
            _, ctx = _bind_workspace(conn)
            ws_id = ctx["ws_id"]

            jobs = _load_accessible_jobs(conn, ws_id)
            job_titles = {j["job_id"]: j["title"] for j in jobs}

            matched_jobs = []
            for j in jobs:
                hay = " ".join(
                    str(x or "") for x in (j["title"], j["status"], j["location"], j["seniority"])
                ).lower()
                if q in hay:
                    matched_jobs.append(
                        {
                            "job_id": j["job_id"],
                            "title": j["title"],
                            "status": j["status"],
                            "is_restricted": j["is_restricted"],
                            "location": j["location"],
                            "seniority": j["seniority"],
                            "updated_at": j["updated_at"].isoformat(),
                        }
                    )
                if len(matched_jobs) >= 10:
                    break

            apps = _load_applications_with_latest_run(conn, ws_id)
            app_labels = {a["application_id"]: a["display_label"] for a in apps}

            matched_candidates = []
            for a in apps:
                hay = " ".join(
                    str(x or "")
                    for x in (
                        a["display_label"],
                        a["synthetic_label"],
                        a["job_title"],
                        a["stage"],
                        a["verdict"],
                    )
                ).lower()
                if q in hay:
                    matched_candidates.append(
                        {
                            "application_id": a["application_id"],
                            "candidate_id": a["candidate_id"],
                            "display_label": a["display_label"],
                            "synthetic_label": a["synthetic_label"],
                            "job_id": a["job_id"],
                            "job_title": a["job_title"],
                            "stage": a["stage"],
                            "latest_score": a["latest_score"],
                            "verdict": a["verdict"],
                        }
                    )
                if len(matched_candidates) >= 10:
                    break

            records, _ = _load_visible_records(conn, ctx, job_titles, app_labels, limit=500)
            matched_records = []
            for r in records:
                detail_text = " ".join(str(v) for v in r["details"].values() if v is not None)
                hay = " ".join(
                    str(x or "")
                    for x in (r["kind"], r["state"], r["job_title"], r["application_label"], detail_text)
                ).lower()
                if q in hay:
                    matched_records.append(_strip_internal_record(r))
                if len(matched_records) >= 10:
                    break

            return api._json_ok(
                {
                    "jobs": matched_jobs,
                    "candidates": matched_candidates,
                    "records": matched_records,
                }
            )
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)
