"""B02-T7 durable run upload storage, SHA-256 verification, and worker handoff.

Architecture:
- Stores uploaded `.pdf` / `.docx` resumes outside the public web root (`frontend/`) under
  `<upload_root>/<workspace_id>/<run_id>/` using deterministic non-PII filenames (`item_001.pdf`, ...),
  plus an atomic `manifest.json` linking each file to its `application_id` and SHA-256 digest.
- Runs inside the API submission flow after `create_idempotent_evaluation_run()` assigns a new
  `run_id` (`created=True`) and before the DB transaction commits:
  - Storage failure aborts the DB transaction so no unusable queued task is committed.
  - Idempotent retries (`created=False`) do not duplicate or overwrite existing files.
  - DB commit failure rolls back only the newly created `run_id` directory without touching
    previously existing runs.
- Workers running in separate processes or after restarts claim a task (`claim_next_task`), load
  `manifest.json` + DB `evaluation_runs` / `job_versions`, verify path containment, every file's
  SHA-256 digest, and `evaluation_runs.request_fingerprint`, render the approved rubric from
  `job_versions`, and invoke `execute_and_commit_task(...)`, which deletes transient files only
  after lease-fenced commit succeeds.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from flask import has_app_context, current_app
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.rbac import RbacError
from app.config import Settings, get_settings
from app.llm.availability import resolve_evaluation
from app.db.session import bind_rls_context
from app.services.persistence import (
    ClaimedTask,
    TaskExecutionResult,
    claim_next_task,
    compute_request_fingerprint,
    execute_and_commit_task,
)

DEFAULT_UPLOAD_ROOT = Path(__file__).resolve().parents[2] / "out" / "b02_uploads"
_PUBLIC_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
_SAFE_ITEM_NAME_RE = re.compile(r"^item_[0-9]{3,}\.(pdf|docx)$")
MANIFEST_FILENAME = "manifest.json"


class RunStorageError(RbacError):
    """Raised when durable upload storage or retrieval fails fail-closed."""

    def __init__(
        self,
        message: str = "Upload storage service is temporarily unavailable.",
        *,
        code: str = "BACKEND_ERROR",
        status: int = 503,
        retryable: bool = True,
    ) -> None:
        super().__init__(code, message, status)
        self.retryable = retryable


class RunUploadIntegrityError(RunStorageError):
    """Raised when stored upload bytes or manifest fail path/hash/fingerprint verification."""

    def __init__(self, message: str = "Uploaded run bundle failed integrity verification.") -> None:
        super().__init__(message, code="BACKEND_ERROR", status=500, retryable=False)


@dataclass(frozen=True)
class StagedUploadItem:
    index: int
    suffix: str
    sha256: str
    data: bytes
    application_id: uuid.UUID
    candidate_label: str


def get_upload_root(explicit_root: Optional[Union[str, Path]] = None) -> Path:
    """Resolve durable upload root strictly outside the public web root."""
    if explicit_root is not None:
        root = Path(explicit_root).resolve()
    elif has_app_context() and current_app.config.get("VERA_UPLOAD_ROOT"):
        root = Path(str(current_app.config["VERA_UPLOAD_ROOT"])).resolve()
    elif os.getenv("VERA_UPLOAD_ROOT"):
        root = Path(os.environ["VERA_UPLOAD_ROOT"]).resolve()
    else:
        root = DEFAULT_UPLOAD_ROOT.resolve()

    public_dirs = (_PUBLIC_FRONTEND_DIR, _PUBLIC_FRONTEND_DIR.parent / "Frontend Web")
    if any(root.is_relative_to(directory.resolve()) for directory in public_dirs):
        raise RunStorageError("Upload root must reside outside the public frontend directory.")
    return root


def _ensure_dir_secure(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _resolve_run_dir(root: Path, workspace_id: uuid.UUID, run_id: uuid.UUID) -> Path:
    ws_uuid = uuid.UUID(str(workspace_id))
    run_uuid = uuid.UUID(str(run_id))
    resolved_root = root.resolve()
    candidate = (resolved_root / str(ws_uuid) / str(run_uuid)).resolve()
    if not candidate.is_relative_to(resolved_root):
        raise RunUploadIntegrityError("Resolved run upload directory escaped storage root.")
    return candidate


def _resolve_safe_member_path(run_dir: Path, filename: str, *, allow_manifest: bool = False) -> Path:
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise RunUploadIntegrityError("Invalid stored filename.")
    if filename != Path(filename).name or "/" in filename or "\\" in filename or ".." in filename:
        raise RunUploadIntegrityError("Stored filename contains disallowed path characters.")
    if filename == MANIFEST_FILENAME:
        if not allow_manifest:
            raise RunUploadIntegrityError("Manifest filename is reserved.")
    elif not _SAFE_ITEM_NAME_RE.match(filename):
        raise RunUploadIntegrityError("Stored filename violates deterministic item naming pattern.")

    resolved_run_dir = run_dir.resolve()
    target = (resolved_run_dir / filename).resolve()
    if target.parent != resolved_run_dir or target.is_symlink():
        raise RunUploadIntegrityError("Stored file path escapes run directory or is a symlink.")
    return target


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    tmp_path = target.with_name(f".tmp_{target.name}_{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def persist_run_upload_bundle(
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    job_version_id: uuid.UUID,
    run_id: uuid.UUID,
    task_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    provider: str,
    model: str,
    enrich: bool,
    top_n: Optional[int],
    request_fingerprint: str,
    items: Sequence[StagedUploadItem],
    upload_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Durably persist uploaded files + `manifest.json` using deterministic non-PII paths."""
    if not items:
        raise RunStorageError("Cannot persist empty upload bundle.", status=422, code="VALIDATION_ERROR", retryable=False)

    root = get_upload_root(upload_root)
    run_dir = _resolve_run_dir(root, workspace_id, run_id)

    try:
        _ensure_dir_secure(root)
        _ensure_dir_secure(run_dir.parent)
        _ensure_dir_secure(run_dir)

        manifest_items: List[Dict[str, Any]] = []
        for item in items:
            if item.suffix not in (".pdf", ".docx"):
                raise RunUploadIntegrityError(f"Unsupported upload suffix: {item.suffix!r}")
            filename = f"item_{item.index:03d}{item.suffix}"
            dest = _resolve_safe_member_path(run_dir, filename)
            _atomic_write_bytes(dest, item.data)
            manifest_items.append(
                {
                    "index": int(item.index),
                    "application_id": str(item.application_id),
                    "candidate_label": str(item.candidate_label),
                    "filename": filename,
                    "sha256": str(item.sha256).lower(),
                    "size_bytes": len(item.data),
                }
            )

        manifest = {
            "schema_version": 1,
            "workspace_id": str(workspace_id),
            "job_id": str(job_id),
            "job_version_id": str(job_version_id),
            "run_id": str(run_id),
            "task_id": str(task_id),
            "actor_user_id": str(actor_user_id),
            "provider": str(provider).strip().lower(),
            "model": str(model).strip(),
            "enrich": bool(enrich),
            "top_n": int(top_n) if top_n is not None else None,
            "request_fingerprint": str(request_fingerprint).lower(),
            "items": manifest_items,
        }
        manifest_path = _resolve_safe_member_path(run_dir, MANIFEST_FILENAME, allow_manifest=True)
        _atomic_write_bytes(manifest_path, json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8"))
        return run_dir
    except Exception as exc:
        cleanup_run_upload_bundle(workspace_id=workspace_id, run_id=run_id, upload_root=root)
        if isinstance(exc, RunStorageError):
            raise
        raise RunStorageError("Failed to persist uploaded resumes to durable storage.") from exc


def cleanup_run_upload_bundle(
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    upload_root: Optional[Union[str, Path]] = None,
) -> None:
    """Safely remove files only inside a specific run directory (never across runs)."""
    try:
        root = get_upload_root(upload_root)
        run_dir = _resolve_run_dir(root, workspace_id, run_id)
    except Exception:
        return
    if not run_dir.exists():
        return
    try:
        for child in list(run_dir.iterdir()):
            try:
                if child.is_file() or child.is_symlink():
                    child.unlink(missing_ok=True)
            except OSError:
                pass
        run_dir.rmdir()
    except OSError:
        pass


def render_job_version_as_jd_text(
    *,
    role_title: str,
    seniority: Optional[str] = None,
    minimum_experience_years: Optional[float] = None,
    location: Optional[str] = None,
    responsibilities: Sequence[Any] = (),
    requirements: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Serialize an approved `public.job_versions` row into structured JD markdown text."""
    title = (role_title or "Role").strip() or "Role"
    lines: List[str] = [f"# {title}"]
    if seniority:
        lines.append(f"**Seniority:** {str(seniority).strip()}")
    if location:
        lines.append(f"**Location:** {str(location).strip()}")
    if minimum_experience_years is not None:
        lines.append(f"**Minimum Experience:** {minimum_experience_years} years")

    must_bullets: List[str] = []
    pref_bullets: List[str] = []
    for req in requirements or ():
        if not isinstance(req, Mapping):
            continue
        skill = str(req.get("skill") or "").strip()
        if not skill:
            continue
        kind = str(req.get("kind") or "must_have").strip().lower()
        aliases = [str(a).strip() for a in (req.get("aliases") or []) if str(a).strip()]
        min_yrs = req.get("minimum_years")
        detail = f"Experience with {skill}"
        if min_yrs is not None:
            detail += f" ({min_yrs}+ years)"
        if aliases:
            detail += f" ({', '.join(aliases[:6])})"
        bullet = f"- {detail}"
        if kind == "nice_to_have":
            pref_bullets.append(bullet)
        else:
            must_bullets.append(bullet)

    if minimum_experience_years is not None:
        must_bullets.insert(0, f"- {minimum_experience_years}+ years of relevant {title} experience")
    if not must_bullets:
        must_bullets.append(f"- Strong hands-on experience delivering {title} responsibilities")

    lines.append("")
    lines.append("## Requirements")
    lines.extend(must_bullets)

    if pref_bullets:
        lines.append("")
        lines.append("## Preferred")
        lines.extend(pref_bullets)

    resp_bullets = [f"- {str(r).strip()}" for r in (responsibilities or ()) if str(r).strip()]
    if resp_bullets:
        lines.append("")
        lines.append("## Responsibilities")
        lines.extend(resp_bullets)

    return "\n".join(lines)


def load_verified_run_bundle(
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    job_version_id: uuid.UUID,
    run_id: uuid.UUID,
    expected_request_fingerprint: str,
    provider: str,
    model: str,
    enrich: bool,
    top_n: Optional[int],
    upload_root: Optional[Union[str, Path]] = None,
) -> Tuple[List[Path], List[uuid.UUID], List[Path], Path]:
    """Load and cryptographically verify stored resume files against manifest & DB fingerprint."""
    root = get_upload_root(upload_root)
    run_dir = _resolve_run_dir(root, workspace_id, run_id)
    if not run_dir.is_dir():
        raise RunUploadIntegrityError("Durable upload directory for queued run is missing.")

    manifest_path = _resolve_safe_member_path(run_dir, MANIFEST_FILENAME, allow_manifest=True)
    if not manifest_path.is_file():
        raise RunUploadIntegrityError("Run upload manifest is missing.")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RunUploadIntegrityError("Run upload manifest is unreadable or corrupted.") from exc

    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise RunUploadIntegrityError("Unsupported run manifest schema version.")

    if (
        manifest.get("workspace_id") != str(workspace_id)
        or manifest.get("job_id") != str(job_id)
        or manifest.get("job_version_id") != str(job_version_id)
        or manifest.get("run_id") != str(run_id)
    ):
        raise RunUploadIntegrityError("Run manifest identifiers do not match database record.")

    raw_items = manifest.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise RunUploadIntegrityError("Run manifest contains no upload items.")

    try:
        if any(not isinstance(it, dict) for it in raw_items):
            raise RunUploadIntegrityError("Malformed manifest item.")
        ordered_items = sorted(raw_items, key=lambda it: int(it["index"]))
    except (TypeError, ValueError, KeyError) as exc:
        raise RunUploadIntegrityError("Malformed manifest item index.") from exc

    resume_paths: List[Path] = []
    application_ids: List[uuid.UUID] = []
    actual_hashes: List[str] = []

    for item in ordered_items:
        file_path = _resolve_safe_member_path(run_dir, str(item.get("filename") or ""))
        if not file_path.is_file():
            raise RunUploadIntegrityError("Uploaded resume file is missing from durable storage.")
        try:
            raw_bytes = file_path.read_bytes()
        except OSError as exc:
            raise RunUploadIntegrityError("Failed to read stored resume bytes.") from exc

        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        expected_sha = str(item.get("sha256") or "").lower()
        try:
            expected_size = int(item["size_bytes"])
            app_uuid = uuid.UUID(str(item["application_id"]))
        except (TypeError, ValueError, KeyError) as exc:
            raise RunUploadIntegrityError("Malformed manifest item metadata.") from exc
        if actual_sha != expected_sha or len(raw_bytes) != expected_size:
            raise RunUploadIntegrityError("Stored resume file failed SHA-256 or byte-length verification.")

        resume_paths.append(file_path)
        application_ids.append(app_uuid)
        actual_hashes.append(actual_sha)

    computed_fp = compute_request_fingerprint(
        job_version_id=job_version_id,
        provider=provider,
        model=model,
        enrich=enrich,
        top_n=top_n,
        file_hashes=actual_hashes,
    )
    if computed_fp != str(expected_request_fingerprint).lower():
        raise RunUploadIntegrityError("Stored files do not match evaluation_runs.request_fingerprint.")

    transient_paths = list(resume_paths) + [manifest_path]
    return resume_paths, application_ids, transient_paths, run_dir


def process_claimed_run_task(
    engine: Engine,
    claimed: ClaimedTask,
    *,
    actor_user_id: uuid.UUID,
    base_settings: Optional[Settings] = None,
    upload_root: Optional[Union[str, Path]] = None,
) -> TaskExecutionResult:
    """Retrieve stored uploads & approved rubric for a claimed task, verify hashes, and execute."""
    with engine.begin() as conn:
        bind_rls_context(conn, user_id=actor_user_id, workspace_id=claimed.workspace_id)
        run_row = conn.execute(
            text(
                """
                SELECT job_id, job_version_id, request_fingerprint, provider, model, config_snapshot_json
                FROM public.evaluation_runs
                WHERE workspace_id = :ws_id AND id = :run_id
                """
            ),
            {"ws_id": claimed.workspace_id, "run_id": claimed.run_id},
        ).one_or_none()
        if run_row is None:
            raise RunUploadIntegrityError("Evaluation run not found for claimed task.")

        job_id, jv_id, request_fp, provider, model, cfg_snap = run_row
        jv_row = conn.execute(
            text(
                """
                SELECT role_title, seniority, minimum_experience_years, location,
                       responsibilities_json, requirements_json
                FROM public.job_versions v
                WHERE v.workspace_id = :ws_id AND v.job_id = :job_id AND v.id = :jv_id
                  AND v.status='approved' AND EXISTS (
                      SELECT FROM public.jobs j WHERE j.workspace_id=v.workspace_id
                      AND j.id=v.job_id AND j.status='open'
                  ) AND NOT EXISTS (
                      SELECT FROM public.job_versions newer
                      WHERE newer.workspace_id=v.workspace_id AND newer.job_id=v.job_id
                        AND newer.status='approved' AND newer.version>v.version
                  )
                """
            ),
            {"ws_id": claimed.workspace_id, "job_id": job_id, "jv_id": jv_id},
        ).one_or_none()
        if jv_row is None:
            raise RunUploadIntegrityError("Job version not found for claimed evaluation run.")

    evaluation = resolve_evaluation(base_settings or get_settings())
    if not evaluation.available or (provider, model) != (evaluation.provider, evaluation.model):
        raise RunStorageError("Evaluation configuration unavailable or changed.",
                              code="AI_UNAVAILABLE", retryable=False)
    cfg_dict = dict(cfg_snap or {})
    enrich = bool(cfg_dict.get("enrich", True))
    top_n = int(cfg_dict["top_n"]) if cfg_dict.get("top_n") is not None else None

    resume_paths, application_ids, transient_paths, run_dir = load_verified_run_bundle(
        workspace_id=claimed.workspace_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=claimed.run_id,
        expected_request_fingerprint=str(request_fp),
        provider=str(provider),
        model=str(model),
        enrich=enrich,
        top_n=top_n,
        upload_root=upload_root,
    )

    jd_text = render_job_version_as_jd_text(
        role_title=str(jv_row[0]),
        seniority=jv_row[1],
        minimum_experience_years=jv_row[2],
        location=jv_row[3],
        responsibilities=list(jv_row[4] or []),
        requirements=list(jv_row[5] or []),
    )

    result = execute_and_commit_task(
        engine,
        actor_user_id=actor_user_id,
        workspace_id=claimed.workspace_id,
        job_id=job_id,
        approved_requirements=list(jv_row[5] or []),
        task_id=claimed.task_id,
        claim_token=claimed.claim_token,
        lease_generation=claimed.lease_generation,
        jd_source=jd_text,
        resume_paths=resume_paths,
        application_ids=application_ids,
        jd_is_text=True,
        provider=str(provider),
        model=str(model),
        enrich=enrich,
        top_n=top_n,
        base_settings=base_settings,
        transient_paths=transient_paths,
    )
    try:
        run_dir.rmdir()
    except OSError:
        pass
    return result


def run_next_queued_task(
    engine: Engine,
    *,
    actor_user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    worker_id: str,
    lease_seconds: float = 60.0,
    base_settings: Optional[Settings] = None,
    upload_root: Optional[Union[str, Path]] = None,
) -> Optional[TaskExecutionResult]:
    """Claim the next queued/expired task in `workspace_id` and execute it end-to-end."""
    with engine.begin() as conn:
        bind_rls_context(conn, user_id=actor_user_id, workspace_id=workspace_id)
        if conn.execute(text("SELECT to_regclass('public.recruiting_records') IS NOT NULL")).scalar():
            conn.execute(text("""
                INSERT INTO public.recruiting_records(workspace_id,author,kind,state)
                VALUES (:ws,:uid,'worker','polling')
                ON CONFLICT (workspace_id,author) WHERE kind='worker' DO UPDATE SET updated_at=now()
            """), {"ws": workspace_id, "uid": actor_user_id})
        claimed = claim_next_task(
            conn,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            workspace_id=workspace_id,
        )
    if claimed is None:
        return None
    return process_claimed_run_task(
        engine,
        claimed,
        actor_user_id=actor_user_id,
        base_settings=base_settings,
        upload_root=upload_root,
    )
