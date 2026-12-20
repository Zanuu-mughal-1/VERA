"""Restricted write-once source object storage for VERA B03.

Stores original uploaded/captured source payloads strictly outside `frontend/` using
non-PII deterministic relative keys `<workspace_id>/<source_id>/v<N>_<sha16>.<ext>`.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Optional, Tuple, Union

from flask import current_app, has_app_context

from app.auth.rbac import RbacError
from app.config import get_settings

DEFAULT_SOURCE_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "out" / "b03_sources"
_PUBLIC_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

_SAFE_OBJECT_KEY_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"v[0-9]+_[0-9a-f]{16}\.(pdf|docx|txt|json)$"
)
ALLOWED_OBJECT_SUFFIXES = frozenset({".pdf", ".docx", ".txt", ".json"})


class SourceStorageError(RbacError):
    """Raised when restricted source storage configuration, containment, or I/O fails closed."""

    def __init__(
        self,
        message: str = "Source storage operation failed.",
        *,
        code: str = "BACKEND_ERROR",
        status: int = 503,
        retryable: bool = True,
    ) -> None:
        super().__init__(code, message, status)
        self.retryable = retryable


class SourceImmutabilityError(SourceStorageError):
    """Raised when attempting to overwrite an immutable source object with differing bytes."""

    def __init__(self, message: str = "Immutable source object already exists with differing content.") -> None:
        super().__init__(message, code="CONFLICT", status=409, retryable=False)


class SourceIntegrityError(SourceStorageError):
    """Raised when stored source bytes fail SHA-256 verification or containment rules."""

    def __init__(self, message: str = "Stored source object failed integrity verification.") -> None:
        super().__init__(message, code="BACKEND_ERROR", status=500, retryable=False)


def get_source_storage_root(explicit_root: Optional[Union[str, Path]] = None) -> Path:
    """Resolve restricted source storage root strictly outside the public frontend directory."""
    if explicit_root is not None:
        raw = str(explicit_root).strip()
        if not raw:
            raise SourceStorageError("Source storage root cannot be empty.", retryable=False)
        root = Path(raw).resolve()
    elif has_app_context() and current_app.config.get("VERA_SOURCE_STORAGE_ROOT"):
        root = Path(str(current_app.config["VERA_SOURCE_STORAGE_ROOT"])).resolve()
    else:
        cfg_root = (get_settings().source_storage_root or "").strip()
        root = Path(cfg_root).resolve() if cfg_root else DEFAULT_SOURCE_STORAGE_ROOT.resolve()

    frontend_resolved = _PUBLIC_FRONTEND_DIR.resolve()
    if root == frontend_resolved or root.is_relative_to(frontend_resolved):
        raise SourceStorageError(
            "Source storage root must reside outside the public frontend directory.",
            code="VALIDATION_ERROR",
            status=422,
            retryable=False,
        )
    return root


def build_source_object_key(
    *,
    workspace_id: uuid.UUID,
    source_id: uuid.UUID,
    version: int,
    content_sha256: str,
    suffix: str,
) -> str:
    """Construct a safe, non-PII, content-fingerprinted relative object key."""
    if version < 1:
        raise ValueError("version must be >= 1")
    clean_sha = (content_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", clean_sha):
        raise ValueError("content_sha256 must be 64 lowercase hex characters")
    clean_suffix = (suffix or "").strip().lower()
    if clean_suffix not in ALLOWED_OBJECT_SUFFIXES:
        raise ValueError(f"Unsupported object suffix: {suffix!r}")

    ws = uuid.UUID(str(workspace_id))
    src = uuid.UUID(str(source_id))
    return f"{ws}/{src}/v{int(version)}_{clean_sha[:16]}{clean_suffix}"


def _resolve_object_path(root: Path, object_key: str) -> Path:
    if not isinstance(object_key, str) or "\x00" in object_key or "\\" in object_key or ".." in object_key:
        raise SourceStorageError("Invalid source object key.", code="VALIDATION_ERROR", status=422, retryable=False)
    if not _SAFE_OBJECT_KEY_RE.match(object_key):
        raise SourceStorageError(
            "Source object key violates non-PII structural pattern.",
            code="VALIDATION_ERROR",
            status=422,
            retryable=False,
        )

    resolved_root = root.resolve()
    parts = object_key.split("/")
    candidate = (resolved_root / parts[0] / parts[1] / parts[2]).resolve()
    if not candidate.is_relative_to(resolved_root) or candidate.parent.parent.parent != resolved_root:
        raise SourceStorageError("Source object path escapes storage root.", code="BACKEND_ERROR", status=500, retryable=False)
    if candidate.is_symlink():
        raise SourceIntegrityError("Source object path must not be a symlink.")
    return candidate


def _ensure_dir_secure(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def write_immutable_source_object(
    *,
    object_key: str,
    data: bytes,
    expected_sha256: str,
    storage_root: Optional[Union[str, Path]] = None,
) -> Tuple[Path, bool]:
    """Write source payload write-once. Returns `(path, created)`.

    If the object already exists with identical SHA-256 bytes, returns `(path, False)`
    idempotently. If existing bytes differ, raises `SourceImmutabilityError`.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise SourceStorageError("Source payload must be raw bytes.", code="VALIDATION_ERROR", status=422, retryable=False)
    raw_bytes = bytes(data)
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    clean_expected = (expected_sha256 or "").strip().lower()
    if actual_sha != clean_expected:
        raise SourceIntegrityError("Payload SHA-256 mismatch prior to storage write.")

    root = get_source_storage_root(storage_root)
    target = _resolve_object_path(root, object_key)

    if target.exists():
        if not target.is_file() or target.is_symlink():
            raise SourceIntegrityError("Existing source object path is not a regular file.")
        existing_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if existing_sha == clean_expected:
            return target, False
        raise SourceImmutabilityError()

    _ensure_dir_secure(root)
    _ensure_dir_secure(target.parent.parent)
    _ensure_dir_secure(target.parent)

    tmp_path = target.with_name(f".tmp_{target.name}_{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp_path, "wb") as handle:
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        # Use atomic exclusive creation link/replace: double-check non-existence if raced
        if target.exists():
            existing_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            tmp_path.unlink(missing_ok=True)
            if existing_sha == clean_expected:
                return target, False
            raise SourceImmutabilityError()
        os.replace(tmp_path, target)
        return target, True
    except SourceStorageError:
        raise
    except Exception as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise SourceStorageError("Failed to persist immutable source object.") from exc


def read_verified_source_object(
    *,
    object_key: str,
    expected_sha256: str,
    storage_root: Optional[Union[str, Path]] = None,
) -> bytes:
    """Read source payload from restricted storage and verify its SHA-256 digest."""
    root = get_source_storage_root(storage_root)
    target = _resolve_object_path(root, object_key)
    if not target.is_file():
        raise SourceStorageError("Stored source object is unavailable.", code="NOT_FOUND", status=404, retryable=False)
    payload = target.read_bytes()
    actual_sha = hashlib.sha256(payload).hexdigest()
    if actual_sha != (expected_sha256 or "").strip().lower():
        raise SourceIntegrityError("Stored source object failed SHA-256 verification.")
    return payload


def purge_source_object(
    *,
    object_key: str,
    storage_root: Optional[Union[str, Path]] = None,
) -> bool:
    """Delete a stored source object and prune empty directories idempotently. Returns True if unlinked."""
    if not object_key:
        return False
    root = get_source_storage_root(storage_root)
    target = _resolve_object_path(root, object_key)
    removed = False
    if target.exists() or target.is_symlink():
        try:
            target.unlink(missing_ok=True)
            removed = True
        except OSError as exc:
            raise SourceStorageError(f"Failed to unlink source object: {exc}") from exc

    # Prune empty source and workspace directories cleanly without ever escaping root
    src_dir = target.parent
    ws_dir = src_dir.parent
    for directory in (src_dir, ws_dir):
        try:
            if directory.exists() and directory != root.resolve() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass
    return removed
