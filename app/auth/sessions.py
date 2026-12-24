"""Minimal Pilot Auth session validation, HMAC-SHA256 digests, CSRF, and runtime secret screening."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Dict, Optional

from flask import Response
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.passwords import PasswordValidationError, normalize_password_for_login
from app.config import Settings
from app.db.session import bind_rls_context, create_rls_engine

SESSION_COOKIE_NAME = "vera_session"
SESSION_TTL_SECONDS = 28800  # 8 hours; aligned with vera_security.user_sessions.expires_at
DEFAULT_MAX_LOGIN_FAILURES = 10
DEFAULT_LOCKOUT_SECONDS = 120

MIN_SECRET_LENGTH = 32
MIN_SECRET_UNIQUE_CHARS = 12
PLACEHOLDER_SUBSTRINGS = ("changeme", "secret", "example", "password", "test")

_ENGINE_CACHE: Dict[str, Engine] = {}
_ENGINE_LOCK = Lock()


class AuthConfigError(RuntimeError):
    """Raised when auth runtime configuration fails closed (HTTP 503)."""


@dataclass(frozen=True)
class AuthLoginResult:
    outcome: str  # "ok" | "invalid_credentials" | "locked"
    raw_token: Optional[str] = None
    csrf_token: Optional[str] = None
    user_id: Optional[uuid.UUID] = None
    email: Optional[str] = None
    active_workspace_id: Optional[uuid.UUID] = None
    retry_after_seconds: int = 0


@dataclass(frozen=True)
class SessionIdentity:
    user_id: uuid.UUID
    email: str
    active_workspace_id: Optional[uuid.UUID]
    csrf_token: str
    expires_at: datetime
    permission_revision: Optional[int] = None
    workspace_role: Optional[str] = None


def _screen_secret(name: str, value: str) -> None:
    if not value:
        raise AuthConfigError(f"{name} is not configured.")
    if len(value) < MIN_SECRET_LENGTH:
        raise AuthConfigError(f"{name} must be at least {MIN_SECRET_LENGTH} characters.")
    if len(set(value)) < MIN_SECRET_UNIQUE_CHARS:
        raise AuthConfigError(
            f"{name} failed weak-secret character diversity screening "
            f"(< {MIN_SECRET_UNIQUE_CHARS} unique characters)."
        )
    lowered = value.lower()
    for token in PLACEHOLDER_SUBSTRINGS:
        if token in lowered:
            raise AuthConfigError(f"{name} contains a forbidden placeholder substring.")


def validate_auth_runtime_config(settings: Settings) -> None:
    """Fail closed (503) on missing, weak, placeholder, or duplicate auth runtime secrets.

    Security note:
        Both `SESSION_SECRET_KEY` and `RATE_LIMIT_HMAC_KEY` MUST be generated via a CSPRNG
        (e.g., `python -c "import secrets; print(secrets.token_urlsafe(32))"` -> 32 random
        bytes base64url). Length (`>= 32`), `len(set(val)) >= 12`, and placeholder denylist
        checks are weak-secret screening heuristics only and do NOT prove cryptographic
        entropy for manually entered strings.
    """
    if not settings.database_url:
        raise AuthConfigError("DATABASE_URL is not configured.")
    _screen_secret("SESSION_SECRET_KEY", settings.session_secret_key)
    _screen_secret("RATE_LIMIT_HMAC_KEY", settings.rate_limit_hmac_key)
    if settings.session_secret_key == settings.rate_limit_hmac_key:
        raise AuthConfigError("SESSION_SECRET_KEY and RATE_LIMIT_HMAC_KEY must be distinct.")


def generate_opaque_token() -> str:
    """Generate a 256-bit CSPRNG URL-safe opaque session token (zero client claims)."""
    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    """Generate a fresh 256-bit CSPRNG CSRF token per login session."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str, settings: Settings) -> str:
    """Derive keyed 64-hex HMAC-SHA256 digest using `SESSION_SECRET_KEY`.

    Security boundary:
        Keyed HMAC-SHA256 protects stored session hashes against database-only disclosure.
        It does NOT protect against a compromised application server, memory disclosure,
        or a leaked `SESSION_SECRET_KEY`. Rotating `SESSION_SECRET_KEY` invalidates all
        active sessions immediately.
    """
    if not raw_token or not isinstance(raw_token, str):
        raise ValueError("Session token must be a non-empty string.")
    validate_auth_runtime_config(settings)
    return hmac.new(
        settings.session_secret_key.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_csrf_token(expected_csrf: Optional[str], provided_csrf: Optional[str]) -> bool:
    """Constant-time CSRF token validation using `hmac.compare_digest`."""
    if (
        not isinstance(expected_csrf, str)
        or not isinstance(provided_csrf, str)
        or not expected_csrf
        or not provided_csrf
    ):
        return False
    return hmac.compare_digest(expected_csrf, provided_csrf)


def get_auth_engine(settings: Settings) -> Engine:
    """Return a cached `vera_app` SQLAlchemy Engine with RLS reset listeners attached."""
    validate_auth_runtime_config(settings)
    url = settings.database_url
    with _ENGINE_LOCK:
        engine = _ENGINE_CACHE.get(url)
        if engine is None:
            engine = create_rls_engine(url)
            _ENGINE_CACHE[url] = engine
        return engine


def dispose_auth_engines() -> None:
    """Dispose cached auth engines (intended for test/process teardown)."""
    with _ENGINE_LOCK:
        for eng in _ENGINE_CACHE.values():
            eng.dispose()
        _ENGINE_CACHE.clear()


def _normalize_email(email: Any) -> str:
    """Normalize login email using Unicode NFC, trimming, lowercase, and IDNA domain parity with signup."""
    if not isinstance(email, str):
        return ""
    cleaned = unicodedata.normalize("NFC", email.strip()).lower()
    if not cleaned or "\x00" in cleaned or any(ch.isspace() for ch in cleaned):
        return ""
    if cleaned.count("@") != 1:
        return cleaned
    local, domain = cleaned.split("@", 1)
    if not local or not domain:
        return cleaned
    try:
        ascii_domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return cleaned
    return f"{local}@{ascii_domain}"


def authenticate_and_issue_session(
    *,
    email: str,
    password: str,
    ip_hmac: str,
    acct_hmac: str,
    settings: Settings,
    engine: Optional[Engine] = None,
    max_failures: int = DEFAULT_MAX_LOGIN_FAILURES,
    lockout_seconds: int = DEFAULT_LOCKOUT_SECONDS,
) -> AuthLoginResult:
    """Authenticate via `vera_security.auth_authenticate_and_issue_session` cleanly committing lockouts."""
    validate_auth_runtime_config(settings)
    norm_email = _normalize_email(email)

    # Normalize & bound-check password prior to DB call while always invoking DB path or
    # returning uniform invalid_credentials (null bytes / >72-byte overflow map cleanly).
    norm_password: Optional[str]
    try:
        norm_password = normalize_password_for_login(password)
    except PasswordValidationError:
        norm_password = None

    if not norm_email or "@" not in norm_email:
        # Execute a dummy check against a non-existent address only if caller passed bad format;
        # still keep response identical to prevent account enumeration.
        norm_email = ""

    raw_token = generate_opaque_token()
    token_hash = hash_session_token(raw_token, settings)
    csrf_token = generate_csrf_token()
    db_engine = engine or get_auth_engine(settings)

    with db_engine.begin() as conn:
        outcome, user_id, active_ws_id, retry_after = conn.execute(
            text(
                """
                SELECT outcome, user_id, active_workspace_id, retry_after_seconds
                FROM vera_security.auth_authenticate_and_issue_session(
                    :email, :password, :token_hash, :csrf_token,
                    :ip_hmac, :acct_hmac, :max_failures, :lockout_seconds
                )
                """
            ),
            {
                "email": norm_email,
                "password": norm_password,
                "token_hash": token_hash,
                "csrf_token": csrf_token,
                "ip_hmac": ip_hmac,
                "acct_hmac": acct_hmac,
                "max_failures": max_failures,
                "lockout_seconds": lockout_seconds,
            },
        ).one()

        if outcome == "locked":
            return AuthLoginResult(
                outcome="locked",
                retry_after_seconds=max(1, int(retry_after or lockout_seconds)),
            )

        if outcome != "ok" or user_id is None:
            return AuthLoginResult(outcome="invalid_credentials")

        user_email = conn.execute(
            text("SELECT email FROM public.users WHERE id = :uid"),
            {"uid": user_id},
        ).scalar_one_or_none() or norm_email

    return AuthLoginResult(
        outcome="ok",
        raw_token=raw_token,
        csrf_token=csrf_token,
        user_id=user_id,
        email=str(user_email),
        active_workspace_id=active_ws_id,
        retry_after_seconds=0,
    )


def _fetch_workspace_session_meta(
    conn,
    *,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> tuple[Optional[int], Optional[str]]:
    bind_rls_context(conn, user_id=user_id, workspace_id=workspace_id)
    row = conn.execute(
        text(
            """
            SELECT w.permission_revision, wm.role
            FROM public.workspaces w
            JOIN public.workspace_memberships wm
              ON wm.workspace_id = w.id
             AND wm.user_id = :uid
             AND wm.is_active IS TRUE
            WHERE w.id = :ws_id
            """
        ),
        {"uid": user_id, "ws_id": workspace_id},
    ).one_or_none()
    if row is None:
        return None, None
    return int(row[0]), str(row[1])


def lookup_session(
    raw_token: Optional[str],
    settings: Settings,
    *,
    engine: Optional[Engine] = None,
) -> Optional[SessionIdentity]:
    """Validate an opaque cookie token against `vera_security.auth_lookup_session`."""
    validate_auth_runtime_config(settings)
    if not raw_token or not isinstance(raw_token, str):
        return None

    token_hash = hash_session_token(raw_token, settings)
    db_engine = engine or get_auth_engine(settings)

    with db_engine.begin() as conn:
        row = conn.execute(
            text(
                """
                SELECT user_id, active_workspace_id, csrf_token, expires_at
                FROM vera_security.auth_lookup_session(:token_hash)
                """
            ),
            {"token_hash": token_hash},
        ).one_or_none()
        if row is None:
            return None

        user_id, active_ws_id, csrf_token, expires_at = row
        user_email = conn.execute(
            text("SELECT email FROM public.users WHERE id = :uid"),
            {"uid": user_id},
        ).scalar_one_or_none()
        if not user_email:
            return None

        perm_rev: Optional[int] = None
        ws_role: Optional[str] = None
        if active_ws_id is not None:
            perm_rev, ws_role = _fetch_workspace_session_meta(
                conn, user_id=user_id, workspace_id=active_ws_id
            )

    return SessionIdentity(
        user_id=user_id,
        email=str(user_email),
        active_workspace_id=active_ws_id,
        csrf_token=str(csrf_token),
        expires_at=expires_at,
        permission_revision=perm_rev,
        workspace_role=ws_role,
    )


def switch_active_workspace(
    raw_token: str,
    workspace_id: uuid.UUID,
    settings: Settings,
    *,
    engine: Optional[Engine] = None,
) -> Optional[tuple[int, str]]:
    """Switch active workspace via `vera_security.auth_set_active_workspace`.

    Returns `(permission_revision, role)` on success, or `None` if session is
    invalid or the user lacks active membership in `workspace_id`.
    """
    validate_auth_runtime_config(settings)
    token_hash = hash_session_token(raw_token, settings)
    db_engine = engine or get_auth_engine(settings)

    with db_engine.begin() as conn:
        updated = conn.execute(
            text("SELECT vera_security.auth_set_active_workspace(:token_hash, :ws_id)"),
            {"token_hash": token_hash, "ws_id": workspace_id},
        ).scalar_one()
        if not updated:
            return None

        sess_row = conn.execute(
            text("SELECT user_id FROM vera_security.auth_lookup_session(:token_hash)"),
            {"token_hash": token_hash},
        ).one_or_none()
        if sess_row is None:
            return None

        perm_rev, ws_role = _fetch_workspace_session_meta(
            conn, user_id=sess_row[0], workspace_id=workspace_id
        )
        if perm_rev is None or ws_role is None:
            return None
        return perm_rev, ws_role


def revoke_session(
    raw_token: str,
    csrf_token: Optional[str],
    settings: Settings,
    *,
    engine: Optional[Engine] = None,
) -> bool:
    """Immediately revoke an opaque session via `vera_security.auth_revoke_session`."""
    validate_auth_runtime_config(settings)
    if not raw_token:
        return False
    token_hash = hash_session_token(raw_token, settings)
    db_engine = engine or get_auth_engine(settings)

    with db_engine.begin() as conn:
        revoked = conn.execute(
            text("SELECT vera_security.auth_revoke_session(:token_hash, :csrf_token)"),
            {"token_hash": token_hash, "csrf_token": csrf_token},
        ).scalar_one()
    return bool(revoked)


def set_session_cookie(response: Response, raw_token: str, settings: Settings) -> None:
    """Attach the unsigned opaque `vera_session` cookie using strict B02 attributes."""
    response.set_cookie(
        SESSION_COOKIE_NAME,
        raw_token,
        max_age=SESSION_TTL_SECONDS,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="Lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    """Expire the `vera_session` cookie using matching cookie attributes."""
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="Lax",
    )
