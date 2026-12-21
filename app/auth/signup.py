"""Backend service for basic email/password registration.

Registration counters are committed before bcrypt hashing. Account, session, and
registration audit writes use the narrowly scoped database routine.
"""

from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.passwords import PasswordValidationError, hash_password_pgcrypto, validate_new_password
from app.auth.rate_limit import derive_account_bucket_hmac, derive_ip_bucket_hmac, derive_rate_limit_hmac
from app.auth.sessions import generate_csrf_token, generate_opaque_token, get_auth_engine, hash_session_token
from app.config import Settings


@dataclass(frozen=True)
class SignupResult:
    outcome: str
    user_id: Optional[uuid.UUID] = None
    workspace_id: Optional[uuid.UUID] = None
    raw_session_token: Optional[str] = None
    csrf_token: Optional[str] = None
    retry_after_seconds: int = 0


def _consume_basic_registration_rate_limit(db: Engine, *, ip_hmac: str, email_hmac: str) -> tuple[bool, int]:
    """Use the isolated registration counter routine, independent of invitation schema."""
    with db.begin() as conn:
        allowed, retry = conn.execute(text(
            "SELECT allowed, retry_after_seconds FROM vera_security.basic_registration_consume_rate_limit(:ip_hmac, :email_hmac)"
        ), {"ip_hmac": ip_hmac, "email_hmac": email_hmac}).one()
    return bool(allowed), max(0, int(retry or 0))


def count_invalid_request(*, client_ip: str, subject: str, settings: Settings) -> tuple[bool, int]:
    """Count malformed registration requests without persisting raw request fields."""
    ip_digest = derive_ip_bucket_hmac(client_ip, settings)
    subject_digest = derive_rate_limit_hmac(f"invalid:register:{subject[:512]}", settings)
    return _consume_basic_registration_rate_limit(
        get_auth_engine(settings), ip_hmac=ip_digest, email_hmac=subject_digest
    )


def normalize_email(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    email = unicodedata.normalize("NFC", value.strip()).lower()
    if not email or len(email) > 320 or "\x00" in email or any(ch.isspace() for ch in email):
        raise ValueError("Enter a valid email address.")
    if email.count("@") != 1:
        raise ValueError("Enter a valid email address.")
    local, domain = email.split("@", 1)
    if (not local or local.startswith(".") or local.endswith(".") or ".." in local
            or "." not in domain):
        raise ValueError("Enter a valid email address.")
    try:
        ascii_domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("Enter a valid email address.") from exc
    labels = ascii_domain.split(".")
    if len(email.rsplit("@", 1)[0]) + len(ascii_domain) + 1 > 320 or any(
        not label or len(label) > 63
        or not label[0].isalnum() or not label[-1].isalnum()
        or any(not (char.isascii() and (char.isalnum() or char == "-")) for char in label)
        for label in labels
    ):
        raise ValueError("Enter a valid email address.")
    return email.rsplit("@", 1)[0] + "@" + ascii_domain


def register_user(
    *, email_value: Any, password_value: Any, client_ip: str,
    settings: Settings, engine: Optional[Engine] = None,
) -> SignupResult:
    """Persist one basic user account and issue a session without a workspace."""
    email = ""
    validation_error = False
    try:
        email = normalize_email(email_value)
        password = validate_new_password(password_value)
    except (ValueError, PasswordValidationError):
        password = None
        validation_error = True

    ip_digest = derive_ip_bucket_hmac(client_ip, settings)
    email_digest = derive_account_bucket_hmac(email if email else str(email_value or "")[:512], settings)
    db = engine or get_auth_engine(settings)
    allowed, retry = _consume_basic_registration_rate_limit(db, ip_hmac=ip_digest, email_hmac=email_digest)
    if not allowed:
        return SignupResult("rate_limited", retry_after_seconds=max(1, retry))
    with db.begin() as conn:
        password_hash = hash_password_pgcrypto(conn, password, cost=12) if not validation_error else None
        raw_token = generate_opaque_token()
        csrf = generate_csrf_token()
        outcome, user_id = conn.execute(text("""
            SELECT outcome, user_id
            FROM vera_security.register_user(:email, :password_hash, :session_hash, :csrf_token)
        """), {
            "email": email,
            "password_hash": password_hash,
            "session_hash": hash_session_token(raw_token, settings),
            "csrf_token": csrf,
        }).one()
    return SignupResult(
        str(outcome), user_id=user_id,
        raw_session_token=raw_token if outcome == "ok" else None,
        csrf_token=csrf if outcome == "ok" else None,
    )
