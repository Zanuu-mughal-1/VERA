"""B03 Data Foundation persistence repository and lease-fenced purge worker (`app/storage/sources.py`).

Implements:
- Durable source registration and immutable source version creation (`public.sources`, `public.source_versions`)
- Restricted original object storage (`app.storage.object_store`) with DB-rollback cleanup
- Format-aware preparation, pre-indexing redaction, section chunking, and half-open locator persistence
- Idempotent reindexing without duplicate versions or passages
- Permission-checked reads & T04 round-trip span highlighting (with permission_revision cache invalidation)
- Immediate source revocation (`DELETE /sources/{id}`) + `clock_timestamp()` lease-fenced purge worker (`T07`)
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.rbac import (
    AuthorizationError,
    RbacError,
    ResourceNotFoundError,
    ValidationRbacError,
    record_audit_event,
    verify_and_bind_workspace_context,
)
from app.config import Settings
from app.db.session import bind_rls_context
from app.retrieval.chunker import (
    CHUNKING_VERSION,
    ChunkCandidate,
    chunk_prepared_source,
    highlight_passage_in_source,
)
from app.retrieval.prep import (
    EXTRACTION_VERSION,
    REDACTION_VERSION,
    prepare_source_document,
)
from app.services.persistence import ConflictError, PersistenceReadCache, StaleLeaseError
from app.storage.object_store import (
    SourceStorageError,
    build_source_object_key,
    purge_source_object,
    read_verified_source_object,
    write_immutable_source_object,
)

ALLOWED_SOURCE_KINDS = frozenset({"resume", "github", "portfolio", "linkedin", "other_external"})
_MIME_TO_SUFFIX = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/json": ".json",
    "text/plain": ".txt",
    "text/markdown": ".txt",
}


@dataclass(frozen=True)
class SourceIngestionResult:
    source_id: uuid.UUID
    source_version_id: uuid.UUID
    workspace_id: uuid.UUID
    job_id: uuid.UUID
    application_id: uuid.UUID
    kind: str
    source_key: str
    version: int
    content_sha256: str
    processing_state: str
    error_code: Optional[str]
    page_count: Optional[int]
    passage_count: int
    created: bool
    retrieval_index_status: str = "disabled"
    retrieval_index_error: Optional[str] = None


@dataclass(frozen=True)
class ReindexResult:
    source_id: uuid.UUID
    source_version_id: uuid.UUID
    version: int
    chunking_version: str
    processing_state: str
    passage_count: int
    reindexed: bool


@dataclass(frozen=True)
class PurgeRequestResult:
    purge_task_id: uuid.UUID
    source_id: uuid.UUID
    workspace_id: uuid.UUID
    job_id: uuid.UUID
    state: str
    created: bool


@dataclass(frozen=True)
class ClaimedPurgeTask:
    task_id: uuid.UUID
    workspace_id: uuid.UUID
    job_id: uuid.UUID
    source_id: uuid.UUID
    claim_token: uuid.UUID
    lease_generation: int
    attempts: int
    max_attempts: int
    worker_id: str
    trace_id: str


@dataclass(frozen=True)
class PurgeExecutionResult:
    purge_task_id: uuid.UUID
    source_id: uuid.UUID
    state: str
    purged_objects_count: int
    purged_passages_count: int
    purged_versions_count: int


def _derive_origin_ref_hmac(origin_ref: str, settings: Settings) -> Optional[str]:
    clean = (origin_ref or "").strip()
    if not clean:
        return None
    key = (settings.rate_limit_hmac_key or settings.session_secret_key or "").strip()
    if not key:
        return hashlib.sha256(clean.encode("utf-8")).hexdigest()
    return hmac.new(key.encode("utf-8"), f"source_origin:{clean}".encode("utf-8"), hashlib.sha256).hexdigest()


def validate_external_origin_url(raw_url: str, *, kind: Optional[str] = None) -> str:
    """Validate an external source origin URL (public HTTP/HTTPS only; no credentials, SSRF, or kind bypass)."""
    if not isinstance(raw_url, str):
        raise ValidationRbacError("External origin URL must be a string.")
    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > 2048:
        raise ValidationRbacError("External origin URL must be 1..2048 characters.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValidationRbacError("External origin URL contains invalid whitespace or control characters.")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise ValidationRbacError("External origin URL is malformed.") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValidationRbacError("External origin URL must use http or https.")
    if parsed.username is not None or parsed.password is not None:
        raise ValidationRbacError("External origin URL must not embed credentials.")

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or ".." in host:
        raise ValidationRbacError("External origin URL must include a valid hostname.")
    if host in ("localhost", "localhost.localdomain") or host.endswith(
        (".localhost", ".local", ".internal", ".localdomain")
    ):
        raise ValidationRbacError("Internal or local hostnames are not permitted in external origin URLs.")

    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if (
            not ip_obj.is_global
            or ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValidationRbacError("Private, loopback, or reserved IP addresses are not permitted in external origin URLs.")
    elif "." not in host:
        raise ValidationRbacError("External origin URL must use a fully qualified public domain.")

    if kind == "github":
        if not (host == "github.com" or host.endswith(".github.com") or host.endswith(".github.io")):
            raise ValidationRbacError("GitHub sources require a github.com or github.io origin URL.")
    elif kind == "linkedin":
        if not (host == "linkedin.com" or host.endswith(".linkedin.com")):
            raise ValidationRbacError("LinkedIn sources require a linkedin.com origin URL.")

    return cleaned


def _resolve_suffix_for_mime(kind: str, mime_type: str) -> str:
    clean_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    suffix = _MIME_TO_SUFFIX.get(clean_mime)
    if not suffix:
        raise ValidationRbacError(f"Unsupported mime_type {mime_type!r} for source kind {kind!r}.")
    if kind == "resume" and suffix not in (".pdf", ".docx"):
        raise ValidationRbacError("Resume sources must use PDF or DOCX MIME types.")
    if kind != "resume" and suffix not in (".json", ".txt"):
        raise ValidationRbacError("External sources must use application/json or text/plain payloads.")
    return suffix


def register_and_ingest_source(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    application_id: uuid.UUID,
    kind: str,
    source_key: str,
    raw_bytes: bytes,
    mime_type: str,
    actor_user_id: uuid.UUID,
    settings: Settings,
    external_origin: Optional[str] = None,
    retention_until: Optional[datetime] = None,
    hint_contact: Optional[Mapping[str, Any]] = None,
    trace_id: Optional[str] = None,
    storage_root: Optional[Union[str, Path]] = None,
) -> SourceIngestionResult:
    """Durably register an immutable source version, store encrypted/restricted bytes, redact, and chunk."""
    clean_kind = (kind or "").strip().lower()
    if clean_kind not in ALLOWED_SOURCE_KINDS:
        raise ValidationRbacError(f"Unsupported source kind: {kind!r}")
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        raise ValidationRbacError("Source payload must not be empty.")
    payload = bytes(raw_bytes)
    suffix = _resolve_suffix_for_mime(clean_kind, mime_type)
    clean_origin: Optional[str] = None
    if external_origin is not None:
        if clean_kind == "resume":
            raise ValidationRbacError("Resume sources must not specify external_origin.")
        clean_origin = validate_external_origin_url(external_origin, kind=clean_kind)

    content_sha = hashlib.sha256(payload).hexdigest()
    clean_key = (source_key or "").strip() or f"{clean_kind}:{content_sha[:16]}"
    if len(clean_key) > 128 or "/" in clean_key or "\\" in clean_key or ".." in clean_key or "\x00" in clean_key:
        raise ValidationRbacError("Invalid source_key.")

    # Resolve application -> (job_id, is_restricted) under FORCE RLS
    app_row = conn.execute(
        text(
            "SELECT a.job_id "
            "FROM public.applications a "
            "WHERE a.workspace_id = :ws_id AND a.id = :app_id"
        ),
        {"ws_id": workspace_id, "app_id": application_id},
    ).one_or_none()
    if app_row is None:
        raise ResourceNotFoundError("Application not found.")
    job_id: uuid.UUID = app_row[0]

    # Insert or fetch logical source header atomically
    conn.execute(
        text(
            "INSERT INTO public.sources (workspace_id, job_id, application_id, kind, source_key, created_by) "
            "VALUES (:ws_id, :job_id, :app_id, :kind, :sk, :uid) "
            "ON CONFLICT (workspace_id, application_id, kind, source_key) DO NOTHING"
        ),
        {
            "ws_id": workspace_id,
            "job_id": job_id,
            "app_id": application_id,
            "kind": clean_kind,
            "sk": clean_key,
            "uid": actor_user_id,
        },
    )
    src_row = conn.execute(
        text(
            "SELECT id, current_version, status, is_withdrawn "
            "FROM public.sources "
            "WHERE workspace_id = :ws_id AND application_id = :app_id AND kind = :kind AND source_key = :sk "
            "FOR UPDATE"
        ),
        {"ws_id": workspace_id, "app_id": application_id, "kind": clean_kind, "sk": clean_key},
    ).one()
    source_id: uuid.UUID = src_row[0]
    src_status = str(src_row[2])
    src_withdrawn = bool(src_row[3])
    if src_status in ("revoked", "purged") or src_withdrawn:
        raise ConflictError("Source has been revoked or purged and cannot be reused or revived.")

    # Idempotency check: identical content_sha256 on same logical source returns existing version
    existing_sv = conn.execute(
        text(
            "SELECT id, version, processing_state, error_code, page_count "
            "FROM public.source_versions "
            "WHERE workspace_id = :ws_id AND source_id = :src_id AND content_sha256 = :sha"
        ),
        {"ws_id": workspace_id, "src_id": source_id, "sha": content_sha},
    ).one_or_none()
    if existing_sv is not None:
        sv_id: uuid.UUID = existing_sv[0]
        p_count = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM public.source_passages "
                    "WHERE workspace_id = :ws_id AND source_version_id = :sv_id"
                ),
                {"ws_id": workspace_id, "sv_id": sv_id},
            ).scalar_one()
        )
        retrieval_index_status, retrieval_index_error = _index_application_after_ingest(
            conn,
            settings=settings,
            workspace_id=workspace_id,
            application_id=application_id,
            processing_state=str(existing_sv[2]),
            passage_count=p_count,
        )
        return SourceIngestionResult(
            source_id=source_id,
            source_version_id=sv_id,
            workspace_id=workspace_id,
            job_id=job_id,
            application_id=application_id,
            kind=clean_kind,
            source_key=clean_key,
            version=int(existing_sv[1]),
            content_sha256=content_sha,
            processing_state=str(existing_sv[2]),
            error_code=existing_sv[3],
            page_count=existing_sv[4],
            passage_count=p_count,
            created=False,
            retrieval_index_status=retrieval_index_status,
            retrieval_index_error=retrieval_index_error,
        )

    max_ver = conn.execute(
        text(
            "SELECT COALESCE(MAX(version), 0) FROM public.source_versions "
            "WHERE workspace_id = :ws_id AND source_id = :src_id"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).scalar_one()
    next_version = int(max_ver) + 1

    object_key = build_source_object_key(
        workspace_id=workspace_id,
        source_id=source_id,
        version=next_version,
        content_sha256=content_sha,
        suffix=suffix,
    )
    _, obj_created = write_immutable_source_object(
        object_key=object_key,
        data=payload,
        expected_sha256=content_sha,
        storage_root=storage_root,
    )

    try:
        prep = prepare_source_document(
            kind=clean_kind,
            raw_bytes=payload,
            mime_type=mime_type,
            hint_contact=hint_contact,
        )
        chunks: List[ChunkCandidate] = []
        final_state = prep.processing_state
        if prep.processing_state == "prepared" and prep.redacted_text:
            chunks = chunk_prepared_source(prep)
            for ch in chunks:
                verified_slice = highlight_passage_in_source(
                    prep.redacted_text,
                    char_start=ch.char_start,
                    char_end=ch.char_end,
                    expected_text_sha256=ch.text_sha256,
                )
                if verified_slice != ch.redacted_text:
                    raise RuntimeError("Passage offset invariant verification failed.")
            final_state = "chunked" if chunks else "prepared"

        origin_hmac = _derive_origin_ref_hmac(clean_origin, settings) if clean_origin else None
        sv_id = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO public.source_versions ("
                "  id, workspace_id, job_id, source_id, application_id, version, kind, content_sha256,"
                "  object_key, byte_size, mime_type, origin_ref_hmac, retention_until,"
                "  extraction_version, redaction_version, chunking_version, processing_state, error_code,"
                "  page_count, redacted_text, redacted_text_sha256, location_map_json, source_metadata_json"
                ") VALUES ("
                "  :id, :ws_id, :job_id, :src_id, :app_id, :ver, :kind, :sha,"
                "  :obj_key, :byte_size, :mime, :origin_hmac, :ret_until,"
                "  :ext_ver, :red_ver, :chk_ver, :proc_state, :err_code,"
                "  :page_count, :red_text, :red_sha, CAST(:loc_json AS jsonb), CAST(:meta_json AS jsonb)"
                ")"
            ),
            {
                "id": sv_id,
                "ws_id": workspace_id,
                "job_id": job_id,
                "src_id": source_id,
                "app_id": application_id,
                "ver": next_version,
                "kind": clean_kind,
                "sha": content_sha,
                "obj_key": object_key,
                "byte_size": len(payload),
                "mime": mime_type.split(";", 1)[0].strip().lower(),
                "origin_hmac": origin_hmac,
                "ret_until": retention_until,
                "ext_ver": EXTRACTION_VERSION,
                "red_ver": REDACTION_VERSION,
                "chk_ver": CHUNKING_VERSION,
                "proc_state": final_state,
                "err_code": prep.error_code,
                "page_count": prep.page_count,
                "red_text": prep.redacted_text,
                "red_sha": prep.redacted_text_sha256,
                "loc_json": json.dumps(prep.location_map or {}),
                "meta_json": json.dumps(prep.source_metadata or {}),
            },
        )

        for ch in chunks:
            conn.execute(
                text(
                    "INSERT INTO public.source_passages ("
                    "  workspace_id, job_id, source_id, source_version_id, application_id,"
                    "  redaction_version, chunking_version, passage_index, section_kind, section_title,"
                    "  redacted_text, text_sha256, char_start, char_end, page_number, page_start, page_end,"
                    "  paragraph_start, paragraph_end, heading_path, token_count, locator_json"
                    ") VALUES ("
                    "  :ws_id, :job_id, :src_id, :sv_id, :app_id,"
                    "  :red_ver, :chk_ver, :p_idx, :sec_kind, :sec_title,"
                    "  :r_txt, :t_sha, :c_start, :c_end, :p_num, :p_start, :p_end,"
                    "  :para_start, :para_end, :h_path, :tok_cnt, CAST(:loc_json AS jsonb)"
                    ")"
                ),
                {
                    "ws_id": workspace_id,
                    "job_id": job_id,
                    "src_id": source_id,
                    "sv_id": sv_id,
                    "app_id": application_id,
                    "red_ver": REDACTION_VERSION,
                    "chk_ver": CHUNKING_VERSION,
                    "p_idx": ch.passage_index,
                    "sec_kind": ch.section_kind,
                    "sec_title": ch.section_title,
                    "r_txt": ch.redacted_text,
                    "t_sha": ch.text_sha256,
                    "c_start": ch.char_start,
                    "c_end": ch.char_end,
                    "p_num": ch.page_number,
                    "p_start": ch.page_start,
                    "p_end": ch.page_end,
                    "para_start": ch.paragraph_start,
                    "para_end": ch.paragraph_end,
                    "h_path": ch.heading_path,
                    "tok_cnt": ch.token_count,
                    "loc_json": json.dumps(ch.locator_json),
                },
            )

        conn.execute(
            text(
                "UPDATE public.sources "
                "SET current_version = :ver, updated_at = pg_catalog.clock_timestamp() "
                "WHERE workspace_id = :ws_id AND id = :src_id"
            ),
            {"ver": next_version, "ws_id": workspace_id, "src_id": source_id},
        )

        record_audit_event(
            conn,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action="source.registered",
            resource_type="source",
            resource_id=str(source_id),
            trace_id=trace_id,
            metadata={
                "source_version_id": str(sv_id),
                "version": next_version,
                "kind": clean_kind,
                "processing_state": final_state,
                "passage_count": len(chunks),
            },
        )

        retrieval_index_status, retrieval_index_error = _index_application_after_ingest(
            conn,
            settings=settings,
            workspace_id=workspace_id,
            application_id=application_id,
            processing_state=final_state,
            passage_count=len(chunks),
        )

        return SourceIngestionResult(
            source_id=source_id,
            source_version_id=sv_id,
            workspace_id=workspace_id,
            job_id=job_id,
            application_id=application_id,
            kind=clean_kind,
            source_key=clean_key,
            version=next_version,
            content_sha256=content_sha,
            processing_state=final_state,
            error_code=prep.error_code,
            page_count=prep.page_count,
            passage_count=len(chunks),
            created=True,
            retrieval_index_status=retrieval_index_status,
            retrieval_index_error=retrieval_index_error,
        )
    except Exception:
        if obj_created:
            try:
                purge_source_object(object_key=object_key, storage_root=storage_root)
            except Exception:
                pass
        raise


def _index_application_after_ingest(
    conn: Any,
    *,
    settings: Settings,
    workspace_id: uuid.UUID,
    application_id: uuid.UUID,
    processing_state: str,
    passage_count: int,
) -> tuple[str, Optional[str]]:
    """Best-effort index the current redacted application snapshot after B03 ingestion.

    B03 owns the outer transaction. The embedding repository uses a savepoint,
    so indexing/provider errors leave source ingestion usable and a repeated
    idempotent ingestion request can retry the index operation.
    """
    if not settings.retrieval_enabled:
        return "disabled", None
    if processing_state != "chunked" or passage_count <= 0:
        return "not_eligible", None

    try:
        from app.retrieval.embeddings import get_embedding_client
        from app.storage.embeddings import index_application_passages

        # The repository has its own publication savepoint. This outer
        # savepoint also contains failures during its lock/read phase, so a
        # database error cannot leave the caller's B03 transaction aborted.
        with conn.begin_nested():
            result = index_application_passages(
                conn,
                workspace_id=workspace_id,
                application_id=application_id,
                embedding_client=get_embedding_client(settings),
            )
    except Exception as exc:
        # Do not expose provider messages or passage data in API responses.
        return "retry_required", type(exc).__name__
    return ("indexed" if result.activated else "pending"), None


def reindex_source_version(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    version: int,
    actor_user_id: uuid.UUID,
    force: bool = False,
    trace_id: Optional[str] = None,
    storage_root: Optional[Union[str, Path]] = None,
) -> ReindexResult:
    """Idempotently re-run passage chunking without creating duplicate versions or passages."""
    row = conn.execute(
        text(
            "SELECT s.job_id, s.application_id, s.kind, s.status, s.is_withdrawn, "
            "       sv.id, sv.content_sha256, sv.object_key, sv.mime_type, sv.processing_state, sv.redacted_text "
            "FROM public.sources s "
            "JOIN public.source_versions sv ON sv.workspace_id = s.workspace_id AND sv.source_id = s.id "
            "WHERE s.workspace_id = :ws_id AND s.id = :src_id AND sv.version = :ver "
            "FOR UPDATE OF sv"
        ),
        {"ws_id": workspace_id, "src_id": source_id, "ver": version},
    ).one_or_none()
    if row is None:
        raise ResourceNotFoundError("Source version not found.")

    job_id, app_id, kind, status, is_withdrawn, sv_id, sha, obj_key, mime, proc_state, stored_red_text = row
    if status != "active" or is_withdrawn or proc_state == "purged":
        raise ResourceNotFoundError("Source version is no longer active.")

    if proc_state in ("needs_attention", "failed"):
        return ReindexResult(
            source_id=source_id,
            source_version_id=sv_id,
            version=version,
            chunking_version=CHUNKING_VERSION,
            processing_state=str(proc_state),
            passage_count=0,
            reindexed=False,
        )

    existing_count = int(
        conn.execute(
            text(
                "SELECT count(*) FROM public.source_passages "
                "WHERE workspace_id = :ws_id AND source_version_id = :sv_id AND chunking_version = :chk_ver"
            ),
            {"ws_id": workspace_id, "sv_id": sv_id, "chk_ver": CHUNKING_VERSION},
        ).scalar_one()
    )
    if existing_count > 0 and not force:
        return ReindexResult(
            source_id=source_id,
            source_version_id=sv_id,
            version=version,
            chunking_version=CHUNKING_VERSION,
            processing_state=str(proc_state),
            passage_count=existing_count,
            reindexed=False,
        )

    raw_bytes = read_verified_source_object(
        object_key=str(obj_key),
        expected_sha256=str(sha),
        storage_root=storage_root,
    )
    prep = prepare_source_document(kind=str(kind), raw_bytes=raw_bytes, mime_type=str(mime))
    if prep.redacted_text != stored_red_text:
        raise ConflictError("Prepared redacted_text drifted from immutable stored version.")

    chunks = chunk_prepared_source(prep) if prep.redacted_text else []
    for ch in chunks:
        highlight_passage_in_source(
            str(stored_red_text),
            char_start=ch.char_start,
            char_end=ch.char_end,
            expected_text_sha256=ch.text_sha256,
        )

    conn.execute(
        text(
            "DELETE FROM public.source_passages "
            "WHERE workspace_id = :ws_id AND source_version_id = :sv_id AND chunking_version = :chk_ver"
        ),
        {"ws_id": workspace_id, "sv_id": sv_id, "chk_ver": CHUNKING_VERSION},
    )
    for ch in chunks:
        conn.execute(
            text(
                "INSERT INTO public.source_passages ("
                "  workspace_id, job_id, source_id, source_version_id, application_id,"
                "  redaction_version, chunking_version, passage_index, section_kind, section_title,"
                "  redacted_text, text_sha256, char_start, char_end, page_number, page_start, page_end,"
                "  paragraph_start, paragraph_end, heading_path, token_count, locator_json"
                ") VALUES ("
                "  :ws_id, :job_id, :src_id, :sv_id, :app_id,"
                "  :red_ver, :chk_ver, :p_idx, :sec_kind, :sec_title,"
                "  :r_txt, :t_sha, :c_start, :c_end, :p_num, :p_start, :p_end,"
                "  :para_start, :para_end, :h_path, :tok_cnt, CAST(:loc_json AS jsonb)"
                ")"
            ),
            {
                "ws_id": workspace_id,
                "job_id": job_id,
                "src_id": source_id,
                "sv_id": sv_id,
                "app_id": app_id,
                "red_ver": REDACTION_VERSION,
                "chk_ver": CHUNKING_VERSION,
                "p_idx": ch.passage_index,
                "sec_kind": ch.section_kind,
                "sec_title": ch.section_title,
                "r_txt": ch.redacted_text,
                "t_sha": ch.text_sha256,
                "c_start": ch.char_start,
                "c_end": ch.char_end,
                "p_num": ch.page_number,
                "p_start": ch.page_start,
                "p_end": ch.page_end,
                "para_start": ch.paragraph_start,
                "para_end": ch.paragraph_end,
                "h_path": ch.heading_path,
                "tok_cnt": ch.token_count,
                "loc_json": json.dumps(ch.locator_json),
            },
        )

    final_state = "chunked" if (chunks or str(proc_state) == "chunked") else str(proc_state)
    conn.execute(
        text(
            "UPDATE public.source_versions "
            "SET chunking_version = :chk_ver, processing_state = :proc_state "
            "WHERE workspace_id = :ws_id AND id = :sv_id"
        ),
        {"chk_ver": CHUNKING_VERSION, "proc_state": final_state, "ws_id": workspace_id, "sv_id": sv_id},
    )
    conn.execute(
        text(
            "UPDATE public.sources "
            "SET updated_at = pg_catalog.clock_timestamp() "
            "WHERE workspace_id = :ws_id AND id = :src_id"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    )

    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action="source.reindexed",
        resource_type="source_version",
        resource_id=str(sv_id),
        trace_id=trace_id,
        metadata={"source_id": str(source_id), "version": version, "passage_count": len(chunks)},
    )
    return ReindexResult(
        source_id=source_id,
        source_version_id=sv_id,
        version=version,
        chunking_version=CHUNKING_VERSION,
        processing_state=final_state,
        passage_count=len(chunks),
        reindexed=True,
    )


def _load_active_source_state(
    conn: Any, workspace_id: uuid.UUID, source_id: uuid.UUID
) -> Tuple[uuid.UUID, int, str]:
    row = conn.execute(
        text(
            "SELECT job_id, status, is_withdrawn, current_version, updated_at "
            "FROM public.sources "
            "WHERE workspace_id = :ws_id AND id = :src_id"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).one_or_none()
    if row is None or str(row[1]) != "active" or bool(row[2]):
        raise ResourceNotFoundError("Source not found.")
    updated_stamp = row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4] or "")
    return row[0], int(row[3]), updated_stamp


def _load_active_source_job_id(conn: Any, workspace_id: uuid.UUID, source_id: uuid.UUID) -> uuid.UUID:
    job_id, _cur_ver, _updated = _load_active_source_state(conn, workspace_id, source_id)
    return job_id


def list_application_sources_checked(
    conn: Any,
    *,
    raw_token: str,
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    application_id: uuid.UUID,
    settings: Settings,
    expected_permission_revision: Optional[int] = None,
) -> Dict[str, Any]:
    """List active sources and immutable versions for an accessible application."""
    verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
    )
    app_row = conn.execute(
        text("""
            SELECT a.job_id, a.display_label, a.stage, j.title
            FROM public.applications a
            JOIN public.jobs j ON j.workspace_id = a.workspace_id AND j.id = a.job_id
            WHERE a.workspace_id = :ws_id AND a.id = :app_id
        """),
        {"ws_id": workspace_id, "app_id": application_id},
    ).one_or_none()
    if app_row is None:
        raise ResourceNotFoundError("Application not found.")

    verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
        job_id=app_row[0],
    )

    rows = conn.execute(
        text(
            "SELECT s.id, s.kind, s.source_key, s.current_version, s.status, s.created_at, s.updated_at "
            "FROM public.sources s "
            "WHERE s.workspace_id = :ws_id AND s.application_id = :app_id "
            "  AND s.status = 'active' AND s.is_withdrawn IS FALSE "
            "ORDER BY s.created_at ASC, s.id ASC"
        ),
        {"ws_id": workspace_id, "app_id": application_id},
    ).all()

    return {
        "application_id": str(application_id),
        "job_id": str(app_row[0]),
        "display_label": app_row[1],
        "stage": app_row[2],
        "job_title": app_row[3],
        "sources": [
            {
                "source_id": str(r[0]),
                "kind": str(r[1]),
                "source_key": str(r[2]),
                "current_version": int(r[3]),
                "status": str(r[4]),
                "created_at": r[5].isoformat(),
                "updated_at": r[6].isoformat(),
            }
            for r in rows
        ],
    }


def get_source_checked(
    conn: Any,
    *,
    raw_token: str,
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    settings: Settings,
    expected_permission_revision: Optional[int] = None,
    cache: Optional[PersistenceReadCache] = None,
) -> Dict[str, Any]:
    """Return active source metadata & versions after live RBAC/RLS/permission_revision verification."""
    prelim = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
    )
    job_id, current_version, updated_stamp = _load_active_source_state(conn, workspace_id, source_id)
    gate = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
        job_id=job_id,
    )

    ver_stamp_rows = conn.execute(
        text(
            "SELECT version, chunking_version, processing_state "
            "FROM public.source_versions "
            "WHERE workspace_id = :ws_id AND source_id = :src_id AND processing_state <> 'purged' "
            "ORDER BY version ASC"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).all()
    version_stamp = ",".join(f"{int(r[0])}:{r[1]}:{r[2]}" for r in ver_stamp_rows)

    cache_key = (
        "b03_source",
        str(workspace_id),
        str(job_id),
        str(source_id),
        int(current_version),
        updated_stamp,
        version_stamp,
        int(gate.workspace.permission_revision),
        str(prelim.session.user_id),
    )
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit

    src_row = conn.execute(
        text(
            "SELECT id, application_id, kind, source_key, current_version, status, created_at, updated_at "
            "FROM public.sources "
            "WHERE workspace_id = :ws_id AND id = :src_id AND status = 'active' AND is_withdrawn IS FALSE"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).one_or_none()
    if src_row is None:
        raise ResourceNotFoundError("Source not found.")

    ver_rows = conn.execute(
        text(
            "SELECT id, version, kind, content_sha256, byte_size, mime_type, captured_at, retention_until, "
            "       extraction_version, redaction_version, chunking_version, processing_state, error_code, "
            "       page_count, redacted_text_sha256, location_map_json, source_metadata_json, created_at "
            "FROM public.source_versions "
            "WHERE workspace_id = :ws_id AND source_id = :src_id AND processing_state <> 'purged' "
            "ORDER BY version ASC"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).all()

    payload = {
        "source_id": str(src_row[0]),
        "workspace_id": str(workspace_id),
        "job_id": str(job_id),
        "application_id": str(src_row[1]),
        "kind": str(src_row[2]),
        "source_key": str(src_row[3]),
        "current_version": int(src_row[4]),
        "status": str(src_row[5]),
        "created_at": src_row[6].isoformat(),
        "updated_at": src_row[7].isoformat(),
        "versions": [
            {
                "source_version_id": str(v[0]),
                "version": int(v[1]),
                "kind": str(v[2]),
                "content_sha256": str(v[3]),
                "byte_size": int(v[4]),
                "mime_type": str(v[5]),
                "captured_at": v[6].isoformat(),
                "retention_until": v[7].isoformat() if v[7] else None,
                "extraction_version": str(v[8]),
                "redaction_version": str(v[9]),
                "chunking_version": str(v[10]),
                "processing_state": str(v[11]),
                "error_code": v[12],
                "page_count": v[13],
                "redacted_text_sha256": v[14],
                "location_map": v[15],
                "source_metadata": v[16],
                "created_at": v[17].isoformat(),
            }
            for v in ver_rows
        ],
    }
    if cache is not None:
        cache.set(cache_key, payload)
    return payload


def get_source_passages_checked(
    conn: Any,
    *,
    raw_token: str,
    method: str,
    provided_csrf: Optional[str],
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    version: int,
    settings: Settings,
    expected_permission_revision: Optional[int] = None,
    highlight_start: Optional[int] = None,
    highlight_end: Optional[int] = None,
    cache: Optional[PersistenceReadCache] = None,
) -> Dict[str, Any]:
    """Return active redacted passages and exact locators, plus optional T04 round-trip highlight verification."""
    prelim = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
    )
    job_id, current_version, updated_stamp = _load_active_source_state(conn, workspace_id, source_id)
    gate = verify_and_bind_workspace_context(
        conn,
        raw_token=raw_token,
        method=method,
        provided_csrf=provided_csrf,
        target_workspace_id=workspace_id,
        settings=settings,
        expected_permission_revision=expected_permission_revision,
        job_id=job_id,
    )

    sv_stamp_row = conn.execute(
        text(
            "SELECT sv.chunking_version, sv.processing_state, COUNT(sp.id), MAX(sp.created_at) "
            "FROM public.source_versions sv "
            "LEFT JOIN public.source_passages sp "
            "  ON sp.workspace_id = sv.workspace_id AND sp.source_version_id = sv.id "
            "WHERE sv.workspace_id = :ws_id AND sv.source_id = :src_id AND sv.version = :ver "
            "  AND sv.processing_state <> 'purged' "
            "GROUP BY sv.id, sv.chunking_version, sv.processing_state"
        ),
        {"ws_id": workspace_id, "src_id": source_id, "ver": version},
    ).one_or_none()
    if sv_stamp_row is None:
        raise ResourceNotFoundError("Source version not found.")
    sv_chunk_ver = str(sv_stamp_row[0])
    sv_proc_state = str(sv_stamp_row[1])
    sp_count = int(sv_stamp_row[2])
    sp_max_created = (
        sv_stamp_row[3].isoformat()
        if hasattr(sv_stamp_row[3], "isoformat")
        else str(sv_stamp_row[3] or "")
    )

    use_cache = cache is not None and highlight_start is None and highlight_end is None
    cache_key = (
        "b03_passages",
        str(workspace_id),
        str(job_id),
        str(source_id),
        int(version),
        int(current_version),
        updated_stamp,
        sv_chunk_ver,
        sv_proc_state,
        sp_count,
        sp_max_created,
        int(gate.workspace.permission_revision),
        str(prelim.session.user_id),
    )
    if use_cache and cache is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit

    sv_row = conn.execute(
        text(
            "SELECT sv.id, sv.processing_state, sv.error_code, sv.page_count, sv.redacted_text, "
            "       sv.redacted_text_sha256, sv.location_map_json "
            "FROM public.source_versions sv "
            "JOIN public.sources s ON s.workspace_id = sv.workspace_id AND s.id = sv.source_id "
            "WHERE sv.workspace_id = :ws_id AND sv.source_id = :src_id AND sv.version = :ver "
            "  AND s.status = 'active' AND s.is_withdrawn IS FALSE AND sv.processing_state <> 'purged'"
        ),
        {"ws_id": workspace_id, "src_id": source_id, "ver": version},
    ).one_or_none()
    if sv_row is None:
        raise ResourceNotFoundError("Source version not found.")

    sv_id, proc_state, err_code, page_count, canonical_red_text, red_sha, loc_map = sv_row
    p_rows = conn.execute(
        text(
            "SELECT id, passage_index, section_kind, section_title, heading_path, redacted_text, text_sha256, "
            "       char_start, char_end, page_number, page_start, page_end, paragraph_start, paragraph_end, "
            "       token_count, chunking_version, redaction_version, locator_json "
            "FROM public.source_passages "
            "WHERE workspace_id = :ws_id AND source_version_id = :sv_id "
            "ORDER BY passage_index ASC"
        ),
        {"ws_id": workspace_id, "sv_id": sv_id},
    ).all()

    highlighted_text: Optional[str] = None
    if highlight_start is not None or highlight_end is not None:
        if highlight_start is None or highlight_end is None or canonical_red_text is None:
            raise ValidationRbacError("Both highlight_start and highlight_end are required on prepared sources.")
        try:
            highlighted_text = highlight_passage_in_source(
                str(canonical_red_text),
                char_start=int(highlight_start),
                char_end=int(highlight_end),
            )
        except ValueError as exc:
            raise ValidationRbacError(str(exc)) from exc

    payload: Dict[str, Any] = {
        "source_id": str(source_id),
        "source_version_id": str(sv_id),
        "version": int(version),
        "processing_state": str(proc_state),
        "error_code": err_code,
        "page_count": page_count,
        "redacted_text_sha256": red_sha,
        "location_map": loc_map,
        "passages": [
            {
                "passage_id": str(r[0]),
                "passage_index": int(r[1]),
                "section_kind": str(r[2]),
                "section_title": r[3],
                "heading_path": r[4],
                "redacted_text": str(r[5]),
                "text_sha256": str(r[6]),
                "char_start": int(r[7]),
                "char_end": int(r[8]),
                "page_number": r[9],
                "page_start": r[10],
                "page_end": r[11],
                "paragraph_start": r[12],
                "paragraph_end": r[13],
                "token_count": int(r[14]),
                "chunking_version": str(r[15]),
                "redaction_version": str(r[16]),
                "locator": r[17],
            }
            for r in p_rows
        ],
    }
    if highlighted_text is not None:
        payload["highlighted_text"] = highlighted_text

    if use_cache and cache is not None:
        cache.set(cache_key, payload)
    return payload


def request_source_purge(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    idempotency_key: str,
    reason: str = "source_deleted",
    trace_id: Optional[str] = None,
) -> PurgeRequestResult:
    """Immediately block source access (`status='revoked'`, bump `permission_revision`) and queue idempotent purge."""
    clean_idem = (idempotency_key or "").strip()
    if not clean_idem or len(clean_idem) > 128:
        raise ValidationRbacError("idempotency_key is required (1..128 chars).")
    clean_reason = (reason or "source_deleted").strip()[:128] or "source_deleted"
    eff_trace = trace_id or f"tr_{uuid.uuid4().hex[:16]}"

    src_row = conn.execute(
        text(
            "SELECT job_id, status, is_withdrawn "
            "FROM public.sources "
            "WHERE workspace_id = :ws_id AND id = :src_id "
            "FOR UPDATE"
        ),
        {"ws_id": workspace_id, "src_id": source_id},
    ).one_or_none()
    if src_row is None:
        raise ResourceNotFoundError("Source not found.")
    job_id, status, is_withdrawn = src_row

    if str(status) != "purged" and (str(status) != "revoked" or not bool(is_withdrawn)):
        conn.execute(
            text(
                "UPDATE public.sources "
                "SET status = 'revoked', "
                "    is_withdrawn = true, "
                "    revoked_at = COALESCE(revoked_at, pg_catalog.clock_timestamp()), "
                "    updated_at = pg_catalog.now() "
                "WHERE workspace_id = :ws_id AND id = :src_id"
            ),
            {"ws_id": workspace_id, "src_id": source_id},
        )

    ins = conn.execute(
        text(
            "INSERT INTO public.source_purge_tasks ("
            "  workspace_id, job_id, source_id, requested_by, reason, idempotency_key, trace_id"
            ") VALUES ("
            "  :ws_id, :job_id, :src_id, :uid, :reason, :idem, :trace_id"
            ") ON CONFLICT (workspace_id, source_id, idempotency_key) DO NOTHING "
            "RETURNING id"
        ),
        {
            "ws_id": workspace_id,
            "job_id": job_id,
            "src_id": source_id,
            "uid": actor_user_id,
            "reason": clean_reason,
            "idem": clean_idem,
            "trace_id": eff_trace,
        },
    ).scalar_one_or_none()

    created = ins is not None
    row = conn.execute(
        text(
            "SELECT id, state FROM public.source_purge_tasks "
            "WHERE workspace_id = :ws_id AND source_id = :src_id AND idempotency_key = :idem"
        ),
        {"ws_id": workspace_id, "src_id": source_id, "idem": clean_idem},
    ).one()

    if created:
        record_audit_event(
            conn,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action="source.delete.requested",
            resource_type="source",
            resource_id=str(source_id),
            trace_id=eff_trace,
            metadata={"purge_task_id": str(row[0]), "reason": clean_reason},
        )

    return PurgeRequestResult(
        purge_task_id=row[0],
        source_id=source_id,
        workspace_id=workspace_id,
        job_id=job_id,
        state=str(row[1]),
        created=created,
    )


def claim_next_purge_task(
    conn: Any,
    *,
    worker_id: str,
    lease_seconds: float = 30.0,
    workspace_id: Optional[uuid.UUID] = None,
    task_id: Optional[uuid.UUID] = None,
) -> Optional[ClaimedPurgeTask]:
    """Claim next eligible `source_purge_tasks` item using `clock_timestamp()` & `SKIP LOCKED`."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    clean_worker = (worker_id or "").strip()
    if not clean_worker:
        raise ValueError("worker_id is required")

    # Fail exhausted expired claims visibly first
    conn.execute(
        text(
            "UPDATE public.source_purge_tasks "
            "SET state = 'failed', claim_token = NULL, lease_expires_at = NULL, "
            "    last_error_code = 'max_attempts_exceeded', updated_at = pg_catalog.clock_timestamp() "
            "WHERE state = 'claimed' AND lease_expires_at < pg_catalog.clock_timestamp() AND attempts >= max_attempts"
        )
    )

    filters = [
        "(state = 'queued' OR (state = 'claimed' AND lease_expires_at < pg_catalog.clock_timestamp()))",
        "attempts < max_attempts",
    ]
    params: Dict[str, Any] = {"worker_id": clean_worker[:128], "lease_secs": float(lease_seconds)}
    if workspace_id is not None:
        filters.append("workspace_id = :ws_id")
        params["ws_id"] = workspace_id
    if task_id is not None:
        filters.append("id = :task_id")
        params["task_id"] = task_id

    candidate = conn.execute(
        text(
            f"SELECT id, workspace_id, job_id, source_id, trace_id "
            f"FROM public.source_purge_tasks "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY created_at ASC, id ASC "
            f"FOR UPDATE SKIP LOCKED LIMIT 1"
        ),
        params,
    ).one_or_none()
    if candidate is None:
        return None

    t_id, ws_id, job_id, src_id, trace_id = candidate
    claimed = conn.execute(
        text(
            "UPDATE public.source_purge_tasks "
            "SET state = 'claimed', "
            "    attempts = attempts + 1, "
            "    lease_generation = lease_generation + 1, "
            "    claim_token = extensions.gen_random_uuid(), "
            "    worker_id = :worker_id, "
            "    lease_expires_at = pg_catalog.clock_timestamp() + pg_catalog.make_interval(secs => :lease_secs), "
            "    heartbeat_at = pg_catalog.clock_timestamp(), "
            "    updated_at = pg_catalog.clock_timestamp() "
            "WHERE id = :t_id AND workspace_id = :ws_id "
            "RETURNING claim_token, lease_generation, attempts, max_attempts"
        ),
        {"t_id": t_id, "ws_id": ws_id, "worker_id": params["worker_id"], "lease_secs": float(lease_seconds)},
    ).one()

    return ClaimedPurgeTask(
        task_id=t_id,
        workspace_id=ws_id,
        job_id=job_id,
        source_id=src_id,
        claim_token=claimed[0],
        lease_generation=int(claimed[1]),
        attempts=int(claimed[2]),
        max_attempts=int(claimed[3]),
        worker_id=params["worker_id"],
        trace_id=str(trace_id),
    )


def renew_purge_task_lease(
    conn: Any,
    *,
    claim: ClaimedPurgeTask,
    lease_seconds: float = 30.0,
) -> bool:
    """Renew an active purge task lease with strict `clock_timestamp()` fencing."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    row = conn.execute(
        text(
            "UPDATE public.source_purge_tasks "
            "SET lease_expires_at = pg_catalog.clock_timestamp() + pg_catalog.make_interval(secs => :lease_secs), "
            "    heartbeat_at = pg_catalog.clock_timestamp(), "
            "    updated_at = pg_catalog.clock_timestamp() "
            "WHERE id = :t_id AND workspace_id = :ws_id AND state = 'claimed' "
            "  AND claim_token = :tok AND lease_generation = :gen "
            "  AND lease_expires_at > pg_catalog.clock_timestamp() "
            "RETURNING id"
        ),
        {
            "t_id": claim.task_id,
            "ws_id": claim.workspace_id,
            "tok": claim.claim_token,
            "gen": claim.lease_generation,
            "lease_secs": float(lease_seconds),
        },
    ).one_or_none()
    if row is None:
        raise StaleLeaseError("Purge task lease renewal rejected: lease expired or superseded.")
    return True


def execute_and_commit_purge_task(
    conn: Any,
    *,
    claim: ClaimedPurgeTask,
    storage_root: Optional[Union[str, Path]] = None,
) -> PurgeExecutionResult:
    """Execute lease-fenced purge of source passages, immutable versions, and restricted object files."""
    locked = conn.execute(
        text(
            "SELECT state, claim_token, lease_generation, (lease_expires_at > pg_catalog.clock_timestamp()) AS valid "
            "FROM public.source_purge_tasks "
            "WHERE id = :t_id AND workspace_id = :ws_id "
            "FOR UPDATE"
        ),
        {"t_id": claim.task_id, "ws_id": claim.workspace_id},
    ).one_or_none()
    if locked is None:
        raise StaleLeaseError("Purge task not found or inaccessible.")
    state, db_tok, db_gen, lease_valid = locked
    if (
        str(state) != "claimed"
        or db_tok != claim.claim_token
        or int(db_gen) != claim.lease_generation
        or not bool(lease_valid)
    ):
        raise StaleLeaseError("Stale purge worker lease rejected prior to mutation.")

    # 1. Delete all derived passages for this revoked source via SECURITY DEFINER purge helper
    purged_passages_count = int(
        conn.execute(
            text("SELECT public.purge_revoked_source_passages(:ws_id, :src_id)"),
            {"ws_id": claim.workspace_id, "src_id": claim.source_id},
        ).scalar_one()
    )

    # 2. Fetch active/non-purged versions and unlink physical restricted object files
    sv_rows = conn.execute(
        text(
            "SELECT id, object_key, processing_state "
            "FROM public.source_versions "
            "WHERE workspace_id = :ws_id AND source_id = :src_id "
            "FOR UPDATE"
        ),
        {"ws_id": claim.workspace_id, "src_id": claim.source_id},
    ).all()

    purged_objects_count = 0
    purged_versions_count = 0
    for sv_id, obj_key, proc_state in sv_rows:
        if obj_key:
            if purge_source_object(object_key=str(obj_key), storage_root=storage_root):
                purged_objects_count += 1
        if str(proc_state) != "purged":
            conn.execute(
                text(
                    "UPDATE public.source_versions "
                    "SET processing_state = 'purged', "
                    "    redacted_text = NULL, "
                    "    redacted_text_sha256 = NULL, "
                    "    object_key = NULL, "
                    "    location_map_json = '{}'::jsonb, "
                    "    source_metadata_json = '{}'::jsonb, "
                    "    purged_at = pg_catalog.clock_timestamp() "
                    "WHERE workspace_id = :ws_id AND id = :sv_id"
                ),
                {"ws_id": claim.workspace_id, "sv_id": sv_id},
            )
            purged_versions_count += 1

    # 3. Seal logical source header as purged tombstone (triggers permission_revision bump if needed)
    conn.execute(
        text(
            "UPDATE public.sources "
            "SET status = 'purged', "
            "    is_withdrawn = true, "
            "    revoked_at = COALESCE(revoked_at, pg_catalog.clock_timestamp()), "
            "    purged_at = COALESCE(purged_at, pg_catalog.clock_timestamp()), "
            "    updated_at = pg_catalog.now() "
            "WHERE workspace_id = :ws_id AND id = :src_id"
        ),
        {"ws_id": claim.workspace_id, "src_id": claim.source_id},
    )

    # 4. Complete purge task & record sanitized non-PII audit log
    conn.execute(
        text(
            "UPDATE public.source_purge_tasks "
            "SET state = 'completed', "
            "    claim_token = NULL, "
            "    lease_expires_at = NULL, "
            "    purged_objects_count = :obj_cnt, "
            "    purged_passages_count = :pas_cnt, "
            "    purged_versions_count = :ver_cnt, "
            "    last_error_code = NULL, "
            "    completed_at = pg_catalog.clock_timestamp(), "
            "    updated_at = pg_catalog.clock_timestamp() "
            "WHERE id = :t_id AND workspace_id = :ws_id"
        ),
        {
            "obj_cnt": purged_objects_count,
            "pas_cnt": purged_passages_count,
            "ver_cnt": purged_versions_count,
            "t_id": claim.task_id,
            "ws_id": claim.workspace_id,
        },
    )

    record_audit_event(
        conn,
        workspace_id=claim.workspace_id,
        actor_user_id=None,
        action="source.purge.completed",
        resource_type="source",
        resource_id=str(claim.source_id),
        trace_id=claim.trace_id,
        metadata={
            "purge_task_id": str(claim.task_id),
            "purged_objects_count": purged_objects_count,
            "purged_passages_count": purged_passages_count,
            "purged_versions_count": purged_versions_count,
        },
    )

    return PurgeExecutionResult(
        purge_task_id=claim.task_id,
        source_id=claim.source_id,
        state="completed",
        purged_objects_count=purged_objects_count,
        purged_passages_count=purged_passages_count,
        purged_versions_count=purged_versions_count,
    )


def run_next_purge_task(
    engine: Engine,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    worker_id: str = "b03-purge-worker",
    lease_seconds: float = 30.0,
    storage_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Claim and execute one queued/expired `source_purge_tasks` job safely under RLS."""
    with engine.begin() as conn:
        bind_rls_context(conn, user_id=user_id, workspace_id=workspace_id)
        claim = claim_next_purge_task(
            conn,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            workspace_id=workspace_id,
        )
    if claim is None:
        return False

    try:
        with engine.begin() as conn:
            bind_rls_context(conn, user_id=user_id, workspace_id=workspace_id)
            execute_and_commit_purge_task(conn, claim=claim, storage_root=storage_root)
        return True
    except StaleLeaseError:
        return False
    except Exception:
        with engine.begin() as conn:
            bind_rls_context(conn, user_id=user_id, workspace_id=workspace_id)
            next_state = "failed" if claim.attempts >= claim.max_attempts else "queued"
            conn.execute(
                text(
                    "UPDATE public.source_purge_tasks "
                    "SET state = :st, claim_token = NULL, lease_expires_at = NULL, "
                    "    last_error_code = 'purge_execution_error', updated_at = pg_catalog.clock_timestamp() "
                    "WHERE id = :t_id AND workspace_id = :ws_id AND claim_token = :tok"
                ),
                {"st": next_state, "t_id": claim.task_id, "ws_id": workspace_id, "tok": claim.claim_token},
            )
            record_audit_event(
                conn,
                workspace_id=workspace_id,
                actor_user_id=None,
                action="source.purge.failed",
                resource_type="source",
                resource_id=str(claim.source_id),
                trace_id=claim.trace_id,
                metadata={"purge_task_id": str(claim.task_id), "attempt": claim.attempts},
            )
        raise
