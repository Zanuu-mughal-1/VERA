"""Password normalization, bounds checks, and pgcrypto bcrypt helpers for B02-T4."""

from __future__ import annotations

import unicodedata
from typing import Any

from sqlalchemy import text

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_UTF8_BYTES = 72
DEFAULT_BCRYPT_COST = 12


class PasswordValidationError(ValueError):
    """Raised when a password violates normalization or byte-length constraints."""


def normalize_password_for_login(raw_password: Any) -> str:
    """Apply Unicode NFC normalization and reject null bytes or >72-byte passwords."""
    if not isinstance(raw_password, str):
        raise PasswordValidationError("Password must be a string.")
    if "\x00" in raw_password:
        raise PasswordValidationError("Password must not contain null bytes.")

    normalized = unicodedata.normalize("NFC", raw_password)
    if not normalized:
        raise PasswordValidationError("Password must not be empty.")
    if len(normalized.encode("utf-8")) > MAX_PASSWORD_UTF8_BYTES:
        raise PasswordValidationError("Password exceeds bcrypt 72-byte UTF-8 limit.")
    return normalized


def validate_new_password(raw_password: Any) -> str:
    """Validate and NFC-normalize a password prior to pgcrypto bcrypt hashing."""
    normalized = normalize_password_for_login(raw_password)
    if len(normalized) < MIN_PASSWORD_LENGTH:
        raise PasswordValidationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    return normalized


def hash_password_pgcrypto(conn: Any, raw_password: Any, *, cost: int = DEFAULT_BCRYPT_COST) -> str:
    """Hash a validated password in PostgreSQL using pgcrypto bcrypt (`bf`).

    Intended for Operator/bootstrap provisioning paths so Python never weakens
    bcrypt cost constraints or bypasses pgcrypto normalization rules.
    """
    if not 4 <= cost <= 31:
        raise ValueError("bcrypt cost must be between 4 and 31.")
    normalized = validate_new_password(raw_password)
    row = conn.execute(
        text("SELECT extensions.crypt(:pw, extensions.gen_salt('bf', :cost))"),
        {"pw": normalized, "cost": cost},
    ).one()
    return str(row[0])
