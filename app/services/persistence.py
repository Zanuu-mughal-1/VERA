"""B02-T6 persistence repository, job-version lifecycle, idempotent runs, and lease-fenced worker recovery.

Architecture & Recovery Contract:
- Runs pipeline execution inside `app.config.scoped_settings(...)` (`ContextVar`), keeping global
  `_settings` and concurrent worker tasks strictly isolated without modifying `app/pipeline.py`.
- Enforces PostgreSQL `FORCE ROW LEVEL SECURITY` via `bind_rls_context` (`app.current_user_id` and
  `app.current_workspace_id`) and SQLAlchemy bound parameters across every query.
- Uses `pg_catalog.clock_timestamp()` (wall-clock time, never transaction-start `now()`),
  `FOR UPDATE SKIP LOCKED`, monotonic `lease_generation`, and UUID `claim_token` for worker lease
  claiming, heartbeats, and single-transaction fenced commits (`StaleLeaseError` on stale workers).
- Executes plain `INSERT` statements (no `ON CONFLICT DO NOTHING`) for `run_candidates` and
  `run_candidate_matches` so inconsistent duplicates fail loudly with `IntegrityError`.
- Preserves B02 scoring-record minimization: scored run records contain no raw resumes, `RawContact`,
  redacted resume text, verbatim evidence quotes, or embedding vectors. B04 derived embeddings are
  stored separately in `public.passage_embeddings` under its own RLS policies.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.rbac import (
    AuthorizationError,
    JobGrantContext,
    RbacError,
    ResourceNotFoundError,
    ValidationRbacError,
    _reset_rls_gucs,
    assert_can_approve_job_version,
    assert_can_export_job,
    normalize_job_grant,
    record_audit_event,
    verify_and_bind_workspace_context,
)
from app.config import Settings, get_settings, scoped_settings
from app.db.session import bind_rls_context

_ALLOWED_VERDICTS = frozenset({"Strong Match", "Moderate Match", "Weak Match", "Disqualified"})
_VERDICT_LABEL_MAP = {
    "Strong match": "Strong Match",
    "Worth interviewing": "Moderate Match",
    "Partial match": "Moderate Match",
    "Weak match on this JD": "Weak Match",
}


class ConflictError(RbacError):
    """Raised on optimistic-version conflicts or idempotency payload mismatches (HTTP 409)."""

    def __init__(self, message: str = "Resource conflict.") -> None:
        super().__init__("CONFLICT", message, 409)


class StaleLeaseError(RbacError):
    """Raised when a worker heartbeat or commit uses an expired or superseded lease."""

    def __init__(self, message: str = "Worker task lease is stale or expired.") -> None:
        super().__init__("STALE_LEASE", message, 409)


@dataclass(frozen=True)
class JobCreatedResult:
    job_id: uuid.UUID
    job_version_id: uuid.UUID
    version: int
    status: str
    is_restricted: bool


@dataclass(frozen=True)
class JobVersionRecord:
    job_version_id: uuid.UUID
    job_id: uuid.UUID
    workspace_id: uuid.UUID
    version: int
    status: str
    jd_sha256: str
    approved_by: Optional[uuid.UUID] = None
    approved_at: Optional[datetime] = None


@dataclass(frozen=True)
class IdempotentRunResult:
    run_id: uuid.UUID
    task_id: uuid.UUID
    created: bool
    status: str
    request_fingerprint: str


@dataclass(frozen=True)
class ClaimedTask:
    task_id: uuid.UUID
    workspace_id: uuid.UUID
    run_id: uuid.UUID
    attempts: int
    max_attempts: int
    lease_generation: int
    claim_token: uuid.UUID
    lease_expires_at: datetime
    trace_id: str


@dataclass(frozen=True)
class PersistedMatchItem:
    requirement_id: str
    skill: str
    strength: str
    source: Optional[str]
    verified: bool
    years_claimed: Optional[float]


@dataclass(frozen=True)
class PersistedCandidateItem:
    application_id: uuid.UUID
    candidate_label: str
    status: str
    rank: Optional[int]
    score: Optional[float]
    verdict: Optional[str]
    breakdown_json: Dict[str, Any]
    flag_kinds_json: List[str]
    error_code: Optional[str]
    matches: Tuple[PersistedMatchItem, ...]


@dataclass(frozen=True)
class RunPersistencePayload:
    run_status: str
    total_reviewed: int
    failed_count: int
    config_snapshot_json: Dict[str, Any]
    candidates: Tuple[PersistedCandidateItem, ...]
    last_error_code: Optional[str] = None


@dataclass(frozen=True)
class TaskExecutionResult:
    task_id: uuid.UUID
    run_id: uuid.UUID
    task_state: str
    run_status: str
    total_reviewed: int
    failed_count: int


class PersistenceReadCache:
    """Bounded LRU read cache strictly keyed on live workspace/job/version/run/revision/user/can_export."""

    def __init__(self, maxsize: int = 256) -> None:
        self._maxsize = max(1, int(maxsize))
        self._store: OrderedDict[Tuple[Any, ...], Dict[str, Any]] = OrderedDict()

    @staticmethod
    def make_key(
        *,
        workspace_id: uuid.UUID,
        job_id: uuid.UUID,
        job_version_id: uuid.UUID,
        run_id: uuid.UUID,
        permission_revision: int,
        user_id: uuid.UUID,
        can_export: bool,
    ) -> Tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, int, uuid.UUID, bool]:
        return (
            workspace_id,
            job_id,
            job_version_id,
            run_id,
            int(permission_revision),
            user_id,
            bool(can_export),
        )

    def get(self, key: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
        val = self._store.get(key)
        if val is not None:
            self._store.move_to_end(key)
        return val

    def set(self, key: Tuple[Any, ...], value: Dict[str, Any]) -> None:
        self._store[key] = value
        self._store.move_to_end(key)
        while len(self._store) > self._maxsize:
            self._store.popitem(last=False)

    def clear(self) -> None:
        self._store.clear()


def compute_jd_sha256(
    *,
    role_title: str,
    seniority: Optional[str] = None,
    minimum_experience_years: Optional[float] = None,
    location: Optional[str] = None,
    responsibilities: Sequence[str] = (),
    requirements: Sequence[Mapping[str, Any]] = (),
) -> str:
    canonical = json.dumps(
        {
            "role_title": role_title.strip(),
            "seniority": seniority.strip() if seniority else None,
            "minimum_experience_years": minimum_experience_years,
            "location": location.strip() if location else None,
            "responsibilities": list(responsibilities),
            "requirements": [dict(r) for r in requirements],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def derive_external_ref_hmac(external_ref: str, settings: Settings) -> str:
    """Derive keyed HMAC-SHA256 for an explicit non-PII client reference key."""
    ref = (external_ref or "").strip()
    if not ref:
        raise ValidationRbacError("external_ref must be a non-empty non-PII identifier.")
    key = (settings.rate_limit_hmac_key or "").strip()
    if not key:
        raise ValidationRbacError("RATE_LIMIT_HMAC_KEY is required for keyed external reference hashing.")
    return hmac.new(key.encode("utf-8"), f"cand_ref:{ref}".encode("utf-8"), hashlib.sha256).hexdigest()


def compute_request_fingerprint(
    *,
    job_version_id: uuid.UUID,
    provider: str,
    model: str,
    enrich: bool,
    top_n: Optional[int],
    file_hashes: Iterable[str],
) -> str:
    """Compute canonical SHA-256 fingerprint over job_version_id, model options, and sorted file hashes."""
    canonical = json.dumps(
        {
            "job_version_id": str(job_version_id),
            "provider": str(provider).strip().lower(),
            "model": str(model).strip(),
            "enrich": bool(enrich),
            "top_n": int(top_n) if top_n is not None else None,
            "file_hashes": sorted(str(h).strip().lower() for h in file_hashes),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _map_verdict_label(label: Optional[str], score: Optional[float]) -> Optional[str]:
    if label:
        if label in _ALLOWED_VERDICTS:
            return label
        mapped = _VERDICT_LABEL_MAP.get(label)
        if mapped:
            return mapped
    if score is not None:
        if score >= 75.0:
            return "Strong Match"
        if score >= 35.0:
            return "Moderate Match"
        return "Weak Match"
    return None


def _classify_failure(error_msg: Optional[str]) -> Tuple[str, str]:
    msg = (error_msg or "").lower()
    if "almost no text extracted" in msg or "scanned" in msg or "ocr" in msg:
        return "needs_attention", "ocr_required_or_short_text"
    return "failed", "resume_processing_failed"


def _pick_primary_source_and_verified(evidence_items: Sequence[Any]) -> Tuple[Optional[str], bool]:
    if not evidence_items:
        return None, False
    any_verified = any(bool(getattr(e, "verified", False)) for e in evidence_items)
    verified_items = [e for e in evidence_items if getattr(e, "verified", False)]
    chosen = verified_items[0] if verified_items else evidence_items[0]
    src = getattr(chosen, "source", None)
    src_val = getattr(src, "value", src)
    return (str(src_val) if src_val is not None else None), any_verified


def build_persistence_payload_from_run_result(
    run_result: Any,
    *,
    application_ids: Sequence[uuid.UUID],
    config_snapshot: Mapping[str, Any],
) -> RunPersistencePayload:
    """Convert an in-memory B01 `RunResult` into a zero-PII, zero-quote persistence payload."""
    from app.scoring.score import rank as score_rank

    results = list(getattr(run_result, "results", []) or [])
    if not results and getattr(run_result, "errors", None):
        return RunPersistencePayload(
            run_status="failed",
            total_reviewed=0,
            failed_count=len(application_ids),
            config_snapshot_json=dict(config_snapshot),
            candidates=(),
            last_error_code="jd_analysis_failed",
        )

    if len(results) != len(application_ids):
        raise ValidationRbacError(
            f"application_ids count ({len(application_ids)}) does not match pipeline results ({len(results)})."
        )

    good = [r for r in results if r.ok]
    ordered_reports = score_rank([r.report for r in good])
    rank_by_label = {rep.candidate_id: idx for idx, rep in enumerate(ordered_reports, start=1)}

    persisted_candidates: List[PersistedCandidateItem] = []
    failed_count = 0
    for app_id, res in zip(application_ids, results):
        report = res.report
        if res.ok:
            cand_rank = rank_by_label[report.candidate_id]
            verdict_label = getattr(res.verdict, "label", None) if res.verdict else None
            mapped_verdict = _map_verdict_label(verdict_label, float(report.score))
            bd = report.breakdown
            breakdown_dict = {
                "must_have_coverage": float(bd.must_have_coverage),
                "nice_to_have_coverage": float(bd.nice_to_have_coverage),
                "experience_fit": float(bd.experience_fit),
                "external_evidence": float(bd.external_evidence),
                "total": float(bd.total),
            }
            flag_kinds = [str(f.kind) for f in (report.flags or [])]
            match_items: List[PersistedMatchItem] = []
            for m in report.matches or []:
                strength_val = getattr(m.strength, "value", m.strength)
                source_val, is_verified = _pick_primary_source_and_verified(getattr(m, "evidence", []) or [])
                match_items.append(
                    PersistedMatchItem(
                        requirement_id=str(m.requirement_id)[:128],
                        skill=str(m.skill)[:200],
                        strength=str(strength_val),
                        source=source_val,
                        verified=bool(is_verified),
                        years_claimed=float(m.years_claimed) if m.years_claimed is not None else None,
                    )
                )
            persisted_candidates.append(
                PersistedCandidateItem(
                    application_id=app_id,
                    candidate_label=str(report.candidate_id),
                    status="ranked",
                    rank=cand_rank,
                    score=float(report.score),
                    verdict=mapped_verdict,
                    breakdown_json=breakdown_dict,
                    flag_kinds_json=flag_kinds,
                    error_code=None,
                    matches=tuple(match_items),
                )
            )
        else:
            failed_count += 1
            status_str, err_code = _classify_failure(res.error)
            persisted_candidates.append(
                PersistedCandidateItem(
                    application_id=app_id,
                    candidate_label=str(report.candidate_id),
                    status=status_str,
                    rank=None,
                    score=None,
                    verdict=None,
                    breakdown_json={},
                    flag_kinds_json=[],
                    error_code=err_code,
                    matches=(),
                )
            )

    total_reviewed = len(good)
    if total_reviewed == 0:
        run_status = "failed"
    elif failed_count > 0:
        run_status = "partial"
    else:
        run_status = "completed"

    return RunPersistencePayload(
        run_status=run_status,
        total_reviewed=total_reviewed,
        failed_count=failed_count,
        config_snapshot_json=dict(config_snapshot),
        candidates=tuple(persisted_candidates),
        last_error_code="all_resumes_failed" if run_status == "failed" else None,
    )


def create_job(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    creator_user_id: uuid.UUID,
    title: str,
    role_title: str,
    responsibilities: Sequence[str] = (),
    requirements: Sequence[Mapping[str, Any]] = (),
    seniority: Optional[str] = None,
    minimum_experience_years: Optional[float] = None,
    location: Optional[str] = None,
    jd_sha256: Optional[str] = None,
    is_restricted: bool = True,
    creator_job_role: str = "hiring_manager",
    creator_can_export: bool = True,
    trace_id: Optional[str] = None,
) -> JobCreatedResult:
    """Create a job, creator's `job_grants` row, and `v1` `'draft'` `job_versions` row under RLS."""
    clean_title = (title or "").strip()
    clean_role_title = (role_title or "").strip()
    if not clean_title or not clean_role_title:
        raise ValidationRbacError("Job title and role_title are required.")

    grant_role, grant_export = normalize_job_grant(creator_job_role, creator_can_export)
    digest = jd_sha256 or compute_jd_sha256(
        role_title=clean_role_title,
        seniority=seniority,
        minimum_experience_years=minimum_experience_years,
        location=location,
        responsibilities=responsibilities,
        requirements=requirements,
    )

    job_id = uuid.uuid4()
    jv_id = uuid.uuid4()

    # Omit RETURNING on public.jobs because restricted-job SELECT RLS requires job_grants first.
    conn.execute(
        text(
            """
            INSERT INTO public.jobs (id, workspace_id, title, status, is_restricted, current_version, created_by)
            VALUES (:id, :ws_id, :title, 'open', :is_restricted, 1, :created_by)
            """
        ),
        {
            "id": job_id,
            "ws_id": workspace_id,
            "title": clean_title[:255],
            "is_restricted": bool(is_restricted),
            "created_by": creator_user_id,
        },
    )

    conn.execute(
        text(
            """
            INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role, can_export, granted_by)
            VALUES (:ws_id, :job_id, :uid, :job_role, :can_export, :granted_by)
            """
        ),
        {
            "ws_id": workspace_id,
            "job_id": job_id,
            "uid": creator_user_id,
            "job_role": grant_role,
            "can_export": grant_export,
            "granted_by": creator_user_id,
        },
    )

    conn.execute(
        text(
            """
            INSERT INTO public.job_versions (
                id, workspace_id, job_id, version, status, role_title, seniority,
                minimum_experience_years, location, responsibilities_json, requirements_json, jd_sha256
            )
            VALUES (
                :id, :ws_id, :job_id, 1, 'draft', :role_title, :seniority,
                :min_exp, :location, CAST(:resp AS jsonb), CAST(:reqs AS jsonb), :sha
            )
            """
        ),
        {
            "id": jv_id,
            "ws_id": workspace_id,
            "job_id": job_id,
            "role_title": clean_role_title[:255],
            "seniority": seniority.strip()[:100] if seniority else None,
            "min_exp": minimum_experience_years,
            "location": location.strip()[:255] if location else None,
            "resp": json.dumps(list(responsibilities)),
            "reqs": json.dumps([dict(r) for r in requirements]),
            "sha": digest,
        },
    )

    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=creator_user_id,
        action="job.created",
        resource_type="job",
        resource_id=str(job_id),
        trace_id=trace_id,
        metadata={
            "is_restricted": bool(is_restricted),
            "job_role": grant_role,
            "can_export": grant_export,
        },
    )
    return JobCreatedResult(
        job_id=job_id,
        job_version_id=jv_id,
        version=1,
        status="draft",
        is_restricted=bool(is_restricted),
    )


def create_draft_version(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    role_title: str,
    expected_version: Optional[int] = None,
    responsibilities: Sequence[str] = (),
    requirements: Sequence[Mapping[str, Any]] = (),
    seniority: Optional[str] = None,
    minimum_experience_years: Optional[float] = None,
    location: Optional[str] = None,
    jd_sha256: Optional[str] = None,
    actor_user_id: Optional[uuid.UUID] = None,
    trace_id: Optional[str] = None,
) -> JobVersionRecord:
    """Create the next `'draft'` `job_versions` row with optimistic `expected_version` enforcement."""
    clean_role_title = (role_title or "").strip()
    if not clean_role_title:
        raise ValidationRbacError("role_title is required.")

    cur_ver = conn.execute(
        text(
            "SELECT current_version FROM public.jobs "
            "WHERE workspace_id = :ws_id AND id = :job_id FOR UPDATE"
        ),
        {"ws_id": workspace_id, "job_id": job_id},
    ).scalar_one_or_none()
    if cur_ver is None:
        raise ResourceNotFoundError("Job not found.")

    cur_ver_int = int(cur_ver)
    if expected_version is not None and cur_ver_int != int(expected_version):
        raise ConflictError("Job version conflict: stale expected_version.")

    new_ver = cur_ver_int + 1
    upd = conn.execute(
        text(
            """
            UPDATE public.jobs
            SET current_version = :new_ver,
                updated_at = pg_catalog.now()
            WHERE workspace_id = :ws_id
              AND id = :job_id
              AND current_version = :cur_ver
            RETURNING current_version
            """
        ),
        {"new_ver": new_ver, "ws_id": workspace_id, "job_id": job_id, "cur_ver": cur_ver_int},
    ).scalar_one_or_none()
    if upd is None:
        raise ConflictError("Job version conflict during draft creation.")

    digest = jd_sha256 or compute_jd_sha256(
        role_title=clean_role_title,
        seniority=seniority,
        minimum_experience_years=minimum_experience_years,
        location=location,
        responsibilities=responsibilities,
        requirements=requirements,
    )
    jv_id = uuid.uuid4()
    conn.execute(
        text(
            """
            INSERT INTO public.job_versions (
                id, workspace_id, job_id, version, status, role_title, seniority,
                minimum_experience_years, location, responsibilities_json, requirements_json, jd_sha256
            )
            VALUES (
                :id, :ws_id, :job_id, :version, 'draft', :role_title, :seniority,
                :min_exp, :location, CAST(:resp AS jsonb), CAST(:reqs AS jsonb), :sha
            )
            """
        ),
        {
            "id": jv_id,
            "ws_id": workspace_id,
            "job_id": job_id,
            "version": new_ver,
            "role_title": clean_role_title[:255],
            "seniority": seniority.strip()[:100] if seniority else None,
            "min_exp": minimum_experience_years,
            "location": location.strip()[:255] if location else None,
            "resp": json.dumps(list(responsibilities)),
            "reqs": json.dumps([dict(r) for r in requirements]),
            "sha": digest,
        },
    )

    if actor_user_id is not None:
        record_audit_event(
            conn,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action="job_version.draft_created",
            resource_type="job_version",
            resource_id=str(jv_id),
            trace_id=trace_id,
            metadata={"job_id": str(job_id)},
        )

    return JobVersionRecord(
        job_version_id=jv_id,
        job_id=job_id,
        workspace_id=workspace_id,
        version=new_ver,
        status="draft",
        jd_sha256=digest,
    )


def approve_job_version(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    approver_user_id: uuid.UUID,
    expected_version: int,
    job_version_id: Optional[uuid.UUID] = None,
    trace_id: Optional[str] = None,
) -> JobVersionRecord:
    """Approve a `'draft'` `job_versions` row (`hiring_manager` only; `409` on stale `expected_version`)."""
    job_row = conn.execute(
        text(
            "SELECT is_restricted, current_version FROM public.jobs "
            "WHERE workspace_id = :ws_id AND id = :job_id FOR UPDATE"
        ),
        {"ws_id": workspace_id, "job_id": job_id},
    ).one_or_none()
    if job_row is None:
        raise ResourceNotFoundError("Job not found.")

    is_restricted = bool(job_row[0])
    cur_ver = int(job_row[1])

    grant_row = conn.execute(
        text(
            "SELECT job_role, can_export FROM public.job_grants "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND user_id = :uid"
        ),
        {"ws_id": workspace_id, "job_id": job_id, "uid": approver_user_id},
    ).one_or_none()
    grant_ctx = (
        JobGrantContext(job_id=job_id, job_role=str(grant_row[0]), can_export=bool(grant_row[1]))
        if grant_row is not None
        else None
    )
    assert_can_approve_job_version(grant_ctx, is_restricted=is_restricted)

    if cur_ver != int(expected_version):
        raise ConflictError("Job version conflict: stale expected_version.")

    if job_version_id is not None:
        jv_row = conn.execute(
            text(
                "SELECT id, version, status, jd_sha256 FROM public.job_versions "
                "WHERE workspace_id = :ws_id AND job_id = :job_id AND id = :jv_id FOR UPDATE"
            ),
            {"ws_id": workspace_id, "job_id": job_id, "jv_id": job_version_id},
        ).one_or_none()
    else:
        jv_row = conn.execute(
            text(
                "SELECT id, version, status, jd_sha256 FROM public.job_versions "
                "WHERE workspace_id = :ws_id AND job_id = :job_id AND version = :ver FOR UPDATE"
            ),
            {"ws_id": workspace_id, "job_id": job_id, "ver": int(expected_version)},
        ).one_or_none()

    if jv_row is None:
        raise ResourceNotFoundError("Job version not found.")

    jv_id, jv_ver, jv_status, jv_sha = jv_row
    if int(jv_ver) != int(expected_version) or str(jv_status) != "draft":
        raise ConflictError("Job version is stale or already approved.")

    approved_at = conn.execute(
        text(
            """
            UPDATE public.job_versions
            SET status = 'approved',
                approved_by = :uid,
                approved_at = pg_catalog.now()
            WHERE workspace_id = :ws_id
              AND id = :jv_id
              AND status = 'draft'
            RETURNING approved_at
            """
        ),
        {"uid": approver_user_id, "ws_id": workspace_id, "jv_id": jv_id},
    ).scalar_one_or_none()
    if approved_at is None:
        raise ConflictError("Job version approval conflict.")

    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=approver_user_id,
        action="job_version.approved",
        resource_type="job_version",
        resource_id=str(jv_id),
        trace_id=trace_id,
        metadata={"job_id": str(job_id)},
    )
    return JobVersionRecord(
        job_version_id=jv_id,
        job_id=job_id,
        workspace_id=workspace_id,
        version=int(jv_ver),
        status="approved",
        jd_sha256=str(jv_sha),
        approved_by=approver_user_id,
        approved_at=approved_at,
    )


def upsert_candidate_and_application(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    synthetic_label: str,
    display_label: str,
    external_ref_hmac: Optional[str] = None,
    owner_user_id: Optional[uuid.UUID] = None,
) -> Tuple[uuid.UUID, uuid.UUID]:
    """Resolve/create a durable `candidates.id` and job-scoped `applications.id` without RawContact."""
    clean_synth = (synthetic_label or "").strip()[:64]
    clean_disp = (display_label or "").strip()[:64]
    if not clean_synth or not clean_disp:
        raise ValidationRbacError("synthetic_label and display_label are required.")

    cand_id: Optional[uuid.UUID] = None
    if external_ref_hmac is not None:
        cand_id = conn.execute(
            text(
                "SELECT id FROM public.candidates "
                "WHERE workspace_id = :ws_id AND external_ref_hmac = :ext"
            ),
            {"ws_id": workspace_id, "ext": external_ref_hmac},
        ).scalar_one_or_none()
        if cand_id is None:
            new_cid = uuid.uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO public.candidates (id, workspace_id, synthetic_label, external_ref_hmac)
                    VALUES (:id, :ws_id, :synth, :ext)
                    ON CONFLICT (workspace_id, external_ref_hmac) WHERE external_ref_hmac IS NOT NULL DO NOTHING
                    """
                ),
                {"id": new_cid, "ws_id": workspace_id, "synth": clean_synth, "ext": external_ref_hmac},
            )
            cand_id = conn.execute(
                text(
                    "SELECT id FROM public.candidates "
                    "WHERE workspace_id = :ws_id AND external_ref_hmac = :ext"
                ),
                {"ws_id": workspace_id, "ext": external_ref_hmac},
            ).scalar_one()
    else:
        cand_id = conn.execute(
            text(
                "SELECT id FROM public.candidates "
                "WHERE workspace_id = :ws_id AND synthetic_label = :synth"
            ),
            {"ws_id": workspace_id, "synth": clean_synth},
        ).scalar_one_or_none()
        if cand_id is None:
            new_cid = uuid.uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO public.candidates (id, workspace_id, synthetic_label, external_ref_hmac)
                    VALUES (:id, :ws_id, :synth, NULL)
                    ON CONFLICT (workspace_id, synthetic_label) DO NOTHING
                    """
                ),
                {"id": new_cid, "ws_id": workspace_id, "synth": clean_synth},
            )
            cand_id = conn.execute(
                text(
                    "SELECT id FROM public.candidates "
                    "WHERE workspace_id = :ws_id AND synthetic_label = :synth"
                ),
                {"ws_id": workspace_id, "synth": clean_synth},
            ).scalar_one()

    app_id = conn.execute(
        text(
            "SELECT id FROM public.applications "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND candidate_id = :cid"
        ),
        {"ws_id": workspace_id, "job_id": job_id, "cid": cand_id},
    ).scalar_one_or_none()
    if app_id is None:
        new_aid = uuid.uuid4()
        conn.execute(
            text(
                """
                INSERT INTO public.applications (
                    id, workspace_id, job_id, candidate_id, stage, owner_user_id, display_label
                )
                VALUES (:id, :ws_id, :job_id, :cid, 'submitted', :owner_uid, :disp)
                ON CONFLICT (workspace_id, job_id, candidate_id) DO NOTHING
                """
            ),
            {
                "id": new_aid,
                "ws_id": workspace_id,
                "job_id": job_id,
                "cid": cand_id,
                "owner_uid": owner_user_id,
                "disp": clean_disp,
            },
        )
        app_id = conn.execute(
            text(
                "SELECT id FROM public.applications "
                "WHERE workspace_id = :ws_id AND job_id = :job_id AND candidate_id = :cid"
            ),
            {"ws_id": workspace_id, "job_id": job_id, "cid": cand_id},
        ).scalar_one()

    return cand_id, app_id


def create_idempotent_evaluation_run(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    job_version_id: uuid.UUID,
    triggered_by: Optional[uuid.UUID],
    idempotency_key: str,
    provider: str,
    model: str,
    enrich: bool,
    top_n: Optional[int],
    file_hashes: Iterable[str],
    trace_id: str,
    total_submitted: Optional[int] = None,
    config_snapshot: Optional[Mapping[str, Any]] = None,
    max_attempts: int = 3,
) -> IdempotentRunResult:
    """Atomically claim an idempotency slot (`ON CONFLICT DO NOTHING` + `409` on fingerprint mismatch)."""
    clean_key = (idempotency_key or "").strip()
    clean_trace = (trace_id or "").strip()
    if not clean_key or len(clean_key) > 128 or not clean_trace or len(clean_trace) > 64:
        raise ValidationRbacError("Valid idempotency_key and trace_id are required.")

    jv_status = conn.execute(
        text(
            "SELECT status FROM public.job_versions "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND id = :jv_id"
        ),
        {"ws_id": workspace_id, "job_id": job_id, "jv_id": job_version_id},
    ).scalar_one_or_none()
    if jv_status is None:
        raise ResourceNotFoundError("Job or job_version not found.")
    if str(jv_status) != "approved":
        raise ValidationRbacError("Evaluation runs require an approved job_version.")

    file_hash_list = [str(h) for h in file_hashes]
    submitted = int(total_submitted) if total_submitted is not None else len(file_hash_list)
    fingerprint = compute_request_fingerprint(
        job_version_id=job_version_id,
        provider=provider,
        model=model,
        enrich=enrich,
        top_n=top_n,
        file_hashes=file_hash_list,
    )

    new_run_id = uuid.uuid4()
    inserted_run_id = conn.execute(
        text(
            """
            INSERT INTO public.evaluation_runs (
                id, workspace_id, job_id, job_version_id, triggered_by,
                idempotency_key, request_fingerprint, provider, model,
                config_snapshot_json, status, total_submitted
            )
            VALUES (
                :id, :ws_id, :job_id, :jv_id, :triggered_by,
                :ikey, :fp, :provider, :model,
                CAST(:cfg AS jsonb), 'queued', :total_sub
            )
            ON CONFLICT (workspace_id, job_version_id, idempotency_key) DO NOTHING
            RETURNING id
            """
        ),
        {
            "id": new_run_id,
            "ws_id": workspace_id,
            "job_id": job_id,
            "jv_id": job_version_id,
            "triggered_by": triggered_by,
            "ikey": clean_key,
            "fp": fingerprint,
            "provider": str(provider).strip().lower()[:32],
            "model": str(model).strip()[:100],
            "cfg": json.dumps(dict(config_snapshot or {})),
            "total_sub": submitted,
        },
    ).scalar_one_or_none()

    if inserted_run_id is not None:
        new_task_id = uuid.uuid4()
        conn.execute(
            text(
                """
                INSERT INTO public.evaluation_tasks (
                    id, workspace_id, run_id, state, attempts, max_attempts, lease_generation, trace_id
                )
                VALUES (
                    :id, :ws_id, :run_id, 'queued', 0, :max_attempts, 0, :trace_id
                )
                """
            ),
            {
                "id": new_task_id,
                "ws_id": workspace_id,
                "run_id": inserted_run_id,
                "max_attempts": max(1, int(max_attempts)),
                "trace_id": clean_trace,
            },
        )
        return IdempotentRunResult(
            run_id=inserted_run_id,
            task_id=new_task_id,
            created=True,
            status="queued",
            request_fingerprint=fingerprint,
        )

    existing = conn.execute(
        text(
            """
            SELECT id, request_fingerprint, status
            FROM public.evaluation_runs
            WHERE workspace_id = :ws_id
              AND job_version_id = :jv_id
              AND idempotency_key = :ikey
            """
        ),
        {"ws_id": workspace_id, "jv_id": job_version_id, "ikey": clean_key},
    ).one()
    existing_run_id, existing_fp, existing_status = existing
    if str(existing_fp) != fingerprint:
        raise ConflictError("Idempotency key reused with different request parameters.")

    existing_task_id = conn.execute(
        text("SELECT id FROM public.evaluation_tasks WHERE workspace_id = :ws_id AND run_id = :run_id"),
        {"ws_id": workspace_id, "run_id": existing_run_id},
    ).scalar_one()
    return IdempotentRunResult(
        run_id=existing_run_id,
        task_id=existing_task_id,
        created=False,
        status=str(existing_status),
        request_fingerprint=fingerprint,
    )


def claim_next_task(
    conn: Any,
    *,
    worker_id: str,
    lease_seconds: float = 60.0,
    workspace_id: Optional[uuid.UUID] = None,
    task_id: Optional[uuid.UUID] = None,
) -> Optional[ClaimedTask]:
    """Claim next queued/expired task using `FOR UPDATE SKIP LOCKED` and `clock_timestamp()`,
    while failing exhausted tasks (`attempts >= max_attempts`) visibly.
    """
    clean_worker = (worker_id or "").strip()[:128]
    if not clean_worker:
        raise ValidationRbacError("worker_id is required.")
    if lease_seconds <= 0:
        raise ValidationRbacError("lease_seconds must be positive.")

    # Mark expired or queued tasks that have reached max_attempts as terminally failed
    exhaust_clauses: List[str] = []
    exhaust_params: Dict[str, Any] = {}
    if workspace_id is not None:
        exhaust_clauses.append("AND workspace_id = :ws_id")
        exhaust_params["ws_id"] = workspace_id
    if task_id is not None:
        exhaust_clauses.append("AND id = :task_id")
        exhaust_params["task_id"] = task_id
    exhaust_extra_clause = " ".join(exhaust_clauses)

    conn.execute(
        text(
            f"""
            WITH exhausted AS (
                UPDATE public.evaluation_tasks
                SET state = 'failed',
                    claim_token = NULL,
                    lease_expires_at = NULL,
                    last_error_code = 'max_attempts_exceeded',
                    updated_at = pg_catalog.clock_timestamp()
                WHERE attempts >= max_attempts
                  AND (
                      state = 'queued'
                      OR (state = 'claimed' AND lease_expires_at < pg_catalog.clock_timestamp())
                  )
                  {exhaust_extra_clause}
                RETURNING workspace_id, run_id
            )
            UPDATE public.evaluation_runs er
            SET status = 'failed',
                completed_at = pg_catalog.clock_timestamp()
            FROM exhausted ex
            WHERE er.workspace_id = ex.workspace_id
              AND er.id = ex.run_id
              AND er.status IN ('queued', 'running')
            """
        ),
        exhaust_params,
    )

    sel_clauses: List[str] = []
    sel_params: Dict[str, Any] = {}
    if workspace_id is not None:
        sel_clauses.append("AND workspace_id = :ws_id")
        sel_params["ws_id"] = workspace_id
    if task_id is not None:
        sel_clauses.append("AND id = :task_id")
        sel_params["task_id"] = task_id
    sel_extra_clause = " ".join(sel_clauses)

    candidate_row = conn.execute(
        text(
            f"""
            SELECT id, workspace_id, run_id, attempts, max_attempts, lease_generation, trace_id
            FROM public.evaluation_tasks
            WHERE (
                state = 'queued'
                OR (state = 'claimed' AND lease_expires_at < pg_catalog.clock_timestamp())
            )
              AND attempts < max_attempts
              {sel_extra_clause}
            ORDER BY created_at ASC, id ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        ),
        sel_params,
    ).one_or_none()

    if candidate_row is None:
        return None

    claimed_task_id, task_ws_id, run_id, _attempts, max_attempts, _lease_gen, trace_id = candidate_row
    new_token = uuid.uuid4()
    updated = conn.execute(
        text(
            """
            UPDATE public.evaluation_tasks
            SET state = 'claimed',
                attempts = attempts + 1,
                lease_generation = lease_generation + 1,
                claim_token = :claim_token,
                worker_id = :worker_id,
                lease_expires_at = pg_catalog.clock_timestamp() + make_interval(secs => :lease_secs),
                heartbeat_at = pg_catalog.clock_timestamp(),
                updated_at = pg_catalog.clock_timestamp()
            WHERE id = :task_id
              AND workspace_id = :ws_id
            RETURNING attempts, lease_generation, lease_expires_at
            """
        ),
        {
            "claim_token": new_token,
            "worker_id": clean_worker,
            "lease_secs": float(lease_seconds),
            "task_id": claimed_task_id,
            "ws_id": task_ws_id,
        },
    ).one()

    conn.execute(
        text(
            """
            UPDATE public.evaluation_runs
            SET status = 'running'
            WHERE workspace_id = :ws_id
              AND id = :run_id
              AND status = 'queued'
            """
        ),
        {"ws_id": task_ws_id, "run_id": run_id},
    )

    return ClaimedTask(
        task_id=claimed_task_id,
        workspace_id=task_ws_id,
        run_id=run_id,
        attempts=int(updated[0]),
        max_attempts=int(max_attempts),
        lease_generation=int(updated[1]),
        claim_token=new_token,
        lease_expires_at=updated[2],
        trace_id=str(trace_id),
    )


def renew_task_lease(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    task_id: uuid.UUID,
    claim_token: uuid.UUID,
    lease_generation: int,
    lease_seconds: float = 60.0,
) -> datetime:
    """Extend a claimed lease using `clock_timestamp()` strictly when token/generation/expiry match."""
    if lease_seconds <= 0:
        raise ValidationRbacError("lease_seconds must be positive.")

    new_expiry = conn.execute(
        text(
            """
            UPDATE public.evaluation_tasks
            SET lease_expires_at = pg_catalog.clock_timestamp() + make_interval(secs => :lease_secs),
                heartbeat_at = pg_catalog.clock_timestamp(),
                updated_at = pg_catalog.clock_timestamp()
            WHERE workspace_id = :ws_id
              AND id = :task_id
              AND state = 'claimed'
              AND claim_token = :claim_token
              AND lease_generation = :lease_gen
              AND lease_expires_at > pg_catalog.clock_timestamp()
            RETURNING lease_expires_at
            """
        ),
        {
            "lease_secs": float(lease_seconds),
            "ws_id": workspace_id,
            "task_id": task_id,
            "claim_token": claim_token,
            "lease_gen": int(lease_generation),
        },
    ).scalar_one_or_none()
    if new_expiry is None:
        raise StaleLeaseError("Cannot renew heartbeat: task lease missing, expired, or superseded.")
    return new_expiry


def _cleanup_transient_files(transient_paths: Sequence[Union[str, Path]]) -> None:
    for raw_p in transient_paths:
        try:
            Path(raw_p).unlink(missing_ok=True)
        except OSError:
            pass


def commit_task_results(
    engine: Engine,
    *,
    actor_user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    task_id: uuid.UUID,
    claim_token: uuid.UUID,
    lease_generation: int,
    payload: RunPersistencePayload,
    transient_paths: Sequence[Union[str, Path]] = (),
) -> TaskExecutionResult:
    """Atomically verify task lease (`FOR UPDATE` + `clock_timestamp()`), insert results with plain
    `INSERT`, update applications & run, mark task terminal, and remove transient upload files.
    """
    terminal_task_state = "failed" if payload.run_status == "failed" else "completed"

    with engine.begin() as conn:
        bind_rls_context(conn, user_id=actor_user_id, workspace_id=workspace_id)

        task_row = conn.execute(
            text(
                """
                SELECT run_id, state, lease_generation, claim_token,
                       (lease_expires_at IS NOT NULL AND lease_expires_at > pg_catalog.clock_timestamp()) AS lease_valid
                FROM public.evaluation_tasks
                WHERE workspace_id = :ws_id
                  AND id = :task_id
                FOR UPDATE
                """
            ),
            {"ws_id": workspace_id, "task_id": task_id},
        ).one_or_none()

        if task_row is None:
            raise StaleLeaseError("Task not found or inaccessible for lease commit.")

        run_id, cur_state, cur_gen, cur_token, lease_valid = task_row
        if (
            str(cur_state) != "claimed"
            or cur_token != claim_token
            or int(cur_gen) != int(lease_generation)
            or not bool(lease_valid)
        ):
            raise StaleLeaseError(
                "Worker lease rejected during atomic commit: expired, unclaimed, or superseded."
            )

        ranked_app_ids: List[uuid.UUID] = []
        for cand in payload.candidates:
            rc_id = uuid.uuid4()
            # Plain INSERT (NO ON CONFLICT DO NOTHING): duplicate inconsistencies fail loudly
            conn.execute(
                text(
                    """
                    INSERT INTO public.run_candidates (
                        id, workspace_id, run_id, application_id, candidate_label,
                        status, rank, score, verdict, breakdown_json, flag_kinds_json, error_code
                    )
                    VALUES (
                        :id, :ws_id, :run_id, :app_id, :label,
                        :status, :rank, :score, :verdict,
                        CAST(:breakdown AS jsonb), CAST(:flags AS jsonb), :err_code
                    )
                    """
                ),
                {
                    "id": rc_id,
                    "ws_id": workspace_id,
                    "run_id": run_id,
                    "app_id": cand.application_id,
                    "label": cand.candidate_label,
                    "status": cand.status,
                    "rank": cand.rank,
                    "score": cand.score,
                    "verdict": cand.verdict,
                    "breakdown": json.dumps(cand.breakdown_json),
                    "flags": json.dumps(cand.flag_kinds_json),
                    "err_code": cand.error_code,
                },
            )
            if cand.status == "ranked":
                ranked_app_ids.append(cand.application_id)

            for match in cand.matches:
                conn.execute(
                    text(
                        """
                        INSERT INTO public.run_candidate_matches (
                            id, workspace_id, run_candidate_id, requirement_id,
                            skill, strength, source, verified, years_claimed
                        )
                        VALUES (
                            :id, :ws_id, :rc_id, :req_id,
                            :skill, :strength, :source, :verified, :years_claimed
                        )
                        """
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ws_id": workspace_id,
                        "rc_id": rc_id,
                        "req_id": match.requirement_id,
                        "skill": match.skill,
                        "strength": match.strength,
                        "source": match.source,
                        "verified": bool(match.verified),
                        "years_claimed": match.years_claimed,
                    },
                )

        if ranked_app_ids:
            conn.execute(
                text(
                    """
                    UPDATE public.applications
                    SET stage = 'screened',
                        updated_at = pg_catalog.now()
                    WHERE workspace_id = :ws_id
                      AND id = ANY(:app_ids)
                      AND stage = 'submitted'
                    """
                ),
                {"ws_id": workspace_id, "app_ids": ranked_app_ids},
            )

        conn.execute(
            text(
                """
                UPDATE public.evaluation_runs
                SET status = :status,
                    total_reviewed = :reviewed,
                    failed_count = :failed,
                    config_snapshot_json = CAST(:cfg AS jsonb),
                    completed_at = pg_catalog.clock_timestamp()
                WHERE workspace_id = :ws_id
                  AND id = :run_id
                """
            ),
            {
                "status": payload.run_status,
                "reviewed": int(payload.total_reviewed),
                "failed": int(payload.failed_count),
                "cfg": json.dumps(payload.config_snapshot_json),
                "ws_id": workspace_id,
                "run_id": run_id,
            },
        )

        conn.execute(
            text(
                """
                UPDATE public.evaluation_tasks
                SET state = :state,
                    claim_token = NULL,
                    lease_expires_at = NULL,
                    last_error_code = :err_code,
                    updated_at = pg_catalog.clock_timestamp()
                WHERE workspace_id = :ws_id
                  AND id = :task_id
                """
            ),
            {
                "state": terminal_task_state,
                "err_code": payload.last_error_code,
                "ws_id": workspace_id,
                "task_id": task_id,
            },
        )

    if transient_paths:
        _cleanup_transient_files(transient_paths)

    return TaskExecutionResult(
        task_id=task_id,
        run_id=run_id,
        task_state=terminal_task_state,
        run_status=payload.run_status,
        total_reviewed=payload.total_reviewed,
        failed_count=payload.failed_count,
    )


def execute_and_commit_task(
    engine: Engine,
    *,
    actor_user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    job_id: Optional[uuid.UUID] = None,
    approved_requirements: Sequence[Mapping[str, Any]] = (),
    task_id: uuid.UUID,
    claim_token: uuid.UUID,
    lease_generation: int,
    jd_source: Union[str, Path],
    resume_paths: Sequence[Union[str, Path]],
    application_ids: Sequence[uuid.UUID],
    jd_is_text: bool = False,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    enrich: bool = True,
    top_n: Optional[int] = None,
    base_settings: Optional[Settings] = None,
    transient_paths: Sequence[Union[str, Path]] = (),
) -> TaskExecutionResult:
    """Execute `app.pipeline.run` inside `scoped_settings(...)`, freeze config snapshot, and
    persist atomically inside one short lease-fenced transaction.
    """
    from app.pipeline import run as pipeline_run

    with scoped_settings(provider=provider, model=model, base=base_settings) as eff:
        snapshot: Dict[str, Any] = {
            "provider": eff.provider,
            "model": eff.model_name(),
            "weight_must_have": eff.weight_must_have,
            "weight_nice_to_have": eff.weight_nice_to_have,
            "weight_experience": eff.weight_experience,
            "weight_external": eff.weight_external,
            "enrich": bool(enrich),
            "top_n": int(top_n) if top_n is not None else None,
        }
        run_result = pipeline_run(
            jd_source=jd_source,
            resume_paths=list(resume_paths),
            jd_is_text=jd_is_text,
            enrich=enrich,
        )
        # B04 shadow retrieval is separate from the official run and best-effort:
        # retrieval failures never change the baseline report or task result.
        if eff.retrieval_enabled and eff.retrieval_shadow_mode:
            snapshot["retrieval_shadow_active"] = True
            try:
                if job_id is None:
                    raise ValueError("shadow_job_id_unavailable")

                from app.retrieval.contracts import RetrievalQuery
                from app.retrieval.scope import resolve_authorized_retrieval_scope
                from app.retrieval.shadow import run_shadow_retrieval_postgres, serialize_shadow_trace

                skills: list[str] = []
                aliases: list[str] = []
                fallback_terms: list[str] = []
                for requirement in approved_requirements:
                    skill = str(requirement.get("skill") or "").strip()
                    if skill:
                        skills.append(skill)
                    for key in ("requirement", "description", "title", "name"):
                        value = requirement.get(key)
                        if isinstance(value, str) and value.strip():
                            fallback_terms.append(value.strip())
                    req_aliases = requirement.get("aliases") or ()
                    if isinstance(req_aliases, str):
                        req_aliases = (req_aliases,)
                    if isinstance(req_aliases, Sequence):
                        aliases.extend(str(alias).strip() for alias in req_aliases if str(alias).strip())
                query_terms = skills or fallback_terms
                if not query_terms:
                    raise ValueError("approved_retrieval_requirements_unavailable")
                query = RetrievalQuery(
                    query_text=" ".join(dict.fromkeys(query_terms)),
                    skill=skills[0] if skills else None,
                    aliases=tuple(dict.fromkeys(aliases)),
                )

                trace_id = f"b04-shadow-{task_id.hex}-{lease_generation}"
                with engine.begin() as shadow_conn:
                    bind_rls_context(
                        shadow_conn,
                        user_id=actor_user_id,
                        workspace_id=workspace_id,
                    )
                    scope = resolve_authorized_retrieval_scope(
                        shadow_conn,
                        workspace_id=workspace_id,
                        job_id=job_id,
                        application_ids=application_ids,
                        user_id=actor_user_id,
                    )
                    trace = run_shadow_retrieval_postgres(
                        eff,
                        conn=shadow_conn,
                        scope=scope,
                        query=query,
                        trace_id=trace_id,
                    )

                if trace is not None:
                    snapshot["retrieval_shadow_trace"] = serialize_shadow_trace(trace)
                else:
                    snapshot["retrieval_shadow_trace"] = {"status": "skipped"}
            except Exception as exc:
                # Keep error details out of persisted traces; exception messages may
                # contain SQL or source data. The class is enough for operations triage.
                snapshot["retrieval_shadow_trace"] = {
                    "status": "failed",
                    "error_type": type(exc).__name__[:64],
                }

    payload = build_persistence_payload_from_run_result(
        run_result,
        application_ids=application_ids,
        config_snapshot=snapshot,
    )
    return commit_task_results(
        engine,
        actor_user_id=actor_user_id,
        workspace_id=workspace_id,
        task_id=task_id,
        claim_token=claim_token,
        lease_generation=lease_generation,
        payload=payload,
        transient_paths=transient_paths,
    )


def _fetch_checked_run_payload(
    conn: Any,
    *,
    raw_token: Optional[str],
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    settings: Optional[Settings] = None,
    expected_permission_revision: Optional[int] = None,
    require_export: bool = False,
    cache: Optional[PersistenceReadCache] = None,
) -> Dict[str, Any]:
    eff_settings = settings or get_settings()
    gate = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=eff_settings,
        expected_permission_revision=expected_permission_revision,
    )

    run_row = conn.execute(
        text(
            """
            SELECT id, job_id, job_version_id, status, provider, model,
                   config_snapshot_json, total_submitted, total_reviewed, failed_count,
                   created_at, completed_at
            FROM public.evaluation_runs
            WHERE workspace_id = :ws_id
              AND id = :run_id
            """
        ),
        {"ws_id": workspace_id, "run_id": run_id},
    ).one_or_none()
    if run_row is None:
        _reset_rls_gucs(conn)
        raise ResourceNotFoundError("Evaluation run not found.")

    job_id = run_row[1]
    job_version_id = run_row[2]

    job_restricted_row = conn.execute(
        text("SELECT is_restricted FROM public.jobs WHERE workspace_id = :ws_id AND id = :job_id"),
        {"ws_id": workspace_id, "job_id": job_id},
    ).scalar_one_or_none()
    if job_restricted_row is None:
        _reset_rls_gucs(conn)
        raise ResourceNotFoundError("Job not found.")
    is_restricted = bool(job_restricted_row)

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
        {"ws_id": workspace_id, "job_id": job_id, "uid": gate.session.user_id},
    ).one_or_none()
    grant_ctx = (
        JobGrantContext(job_id=job_id, job_role=str(grant_row[0]), can_export=bool(grant_row[1]))
        if grant_row is not None
        else None
    )

    if is_restricted and grant_ctx is None:
        _reset_rls_gucs(conn)
        raise ResourceNotFoundError("Job not found.")

    if require_export:
        try:
            assert_can_export_job(is_restricted=is_restricted, job_grant=grant_ctx)
        except RbacError:
            _reset_rls_gucs(conn)
            raise

    can_export = bool(grant_ctx.can_export and grant_ctx.job_role != "interviewer") if grant_ctx else False
    cache_key = PersistenceReadCache.make_key(
        workspace_id=workspace_id,
        job_id=job_id,
        job_version_id=job_version_id,
        run_id=run_id,
        permission_revision=gate.workspace.permission_revision,
        user_id=gate.session.user_id,
        can_export=can_export,
    )
    if cache is not None:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

    cand_rows = conn.execute(
        text(
            """
            SELECT id, application_id, candidate_label, status, rank, score, verdict,
                   breakdown_json, flag_kinds_json, error_code
            FROM public.run_candidates
            WHERE workspace_id = :ws_id
              AND run_id = :run_id
            ORDER BY rank ASC NULLS LAST, candidate_label ASC
            """
        ),
        {"ws_id": workspace_id, "run_id": run_id},
    ).all()

    rc_ids = [r[0] for r in cand_rows]
    matches_by_rc: Dict[uuid.UUID, List[Dict[str, Any]]] = {rc_id: [] for rc_id in rc_ids}
    if rc_ids:
        match_rows = conn.execute(
            text(
                """
                SELECT run_candidate_id, requirement_id, skill, strength, source, verified, years_claimed
                FROM public.run_candidate_matches
                WHERE workspace_id = :ws_id
                  AND run_candidate_id = ANY(:rc_ids)
                ORDER BY requirement_id ASC
                """
            ),
            {"ws_id": workspace_id, "rc_ids": rc_ids},
        ).all()
        for rc_id, req_id, skill, strength, src, verified, yrs in match_rows:
            matches_by_rc[rc_id].append(
                {
                    "requirement_id": req_id,
                    "skill": skill,
                    "strength": strength,
                    "source": src,
                    "verified": bool(verified),
                    "years_claimed": yrs,
                }
            )

    result_payload: Dict[str, Any] = {
        "run_id": str(run_row[0]),
        "workspace_id": str(workspace_id),
        "job_id": str(job_id),
        "job_version_id": str(job_version_id),
        "permission_revision": gate.workspace.permission_revision,
        "status": str(run_row[3]),
        "provider": str(run_row[4]),
        "model": str(run_row[5]),
        "config_snapshot": dict(run_row[6] or {}),
        "total_submitted": int(run_row[7]),
        "total_reviewed": int(run_row[8]),
        "failed_count": int(run_row[9]),
        "candidates": [
            {
                "application_id": str(r[1]),
                "candidate_label": str(r[2]),
                "status": str(r[3]),
                "rank": r[4],
                "score": r[5],
                "verdict": r[6],
                "breakdown": dict(r[7] or {}),
                "flag_kinds": list(r[8] or []),
                "error_code": r[9],
                "matches": matches_by_rc.get(r[0], []),
            }
            for r in cand_rows
        ],
    }

    if cache is not None:
        cache.set(cache_key, result_payload)
    return result_payload


def get_run_results_checked(
    conn: Any,
    *,
    raw_token: Optional[str],
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    settings: Optional[Settings] = None,
    expected_permission_revision: Optional[int] = None,
    cache: Optional[PersistenceReadCache] = None,
) -> Dict[str, Any]:
    """Read zero-PII run results after rechecking live membership, `permission_revision`, and job access."""
    return _fetch_checked_run_payload(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        workspace_id=workspace_id,
        run_id=run_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
        require_export=False,
        cache=cache,
    )


def export_run_results_checked(
    conn: Any,
    *,
    raw_token: Optional[str],
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    settings: Optional[Settings] = None,
    expected_permission_revision: Optional[int] = None,
    cache: Optional[PersistenceReadCache] = None,
) -> Dict[str, Any]:
    """Export zero-PII run results after rechecking live `permission_revision`, `job_grants`, and `can_export`."""
    return _fetch_checked_run_payload(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        workspace_id=workspace_id,
        run_id=run_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
        require_export=True,
        cache=cache,
    )
