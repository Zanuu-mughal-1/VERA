"""Leaf safety helpers for VERA B04 redacted-only passage verification and vector literals."""

from __future__ import annotations

import math
import re
from typing import Optional, Sequence

_MAILTO_RE = re.compile(r"(?i)\bmailto:[\w.+-]+@[\w-]+\.[\w.-]+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-])?(?:\(?\d{2,4}\)?[\s.-]){2,4}\d{2,4}(?!\d)"
)
_ISO_DATE_OR_RANGE_RE = re.compile(r"^\(?(?:19|20)\d{2}[-/](?:0[1-9]|1[0-2]|(?:19|20)\d{2})\)?$")
_DOB_RE = re.compile(r"(?i)\b(date of birth|d\.?o\.?b\.?)\b\s*[:\-]\s*[^\n]{1,40}")
_MARITAL_RE = re.compile(
    r"(?i)\b(marital status|father'?s name|mother'?s name|spouse)\b\s*[:\-]\s*[^\n]{1,40}"
)


class UnredactedEmbeddingError(ValueError):
    """Raised when unredacted PII or hash mismatch is detected before embedding."""


def assert_safe_redacted_passage_text(redacted_text: str) -> None:
    """Verify passage text contains no raw personal identifiers before embedding."""

    if not isinstance(redacted_text, str) or not redacted_text.strip():
        raise UnredactedEmbeddingError("Passage text must be non-empty redacted text")
    if _MAILTO_RE.search(redacted_text) or _EMAIL_RE.search(redacted_text):
        raise UnredactedEmbeddingError("Unredacted email address detected in passage text")
    for match in _PHONE_RE.finditer(redacted_text):
        token = match.group(0).strip()
        if _ISO_DATE_OR_RANGE_RE.match(token):
            continue
        digits = re.sub(r"\D", "", token)
        if len(digits) >= 8:
            raise UnredactedEmbeddingError("Unredacted phone number detected in passage text")
    if _DOB_RE.search(redacted_text) or _MARITAL_RE.search(redacted_text):
        raise UnredactedEmbeddingError("Unredacted personal demographic field detected in passage text")


def format_pgvector_literal(vector: Sequence[float], *, expected_dim: Optional[int] = None) -> str:
    """Format a numeric sequence into a deterministic PostgreSQL pgvector literal."""

    if expected_dim is not None and len(vector) != expected_dim:
        raise ValueError(f"Expected {expected_dim} dimensions, got {len(vector)}")
    parts: list[str] = []
    for val in vector:
        num = float(val)
        if not math.isfinite(num):
            raise ValueError("Embedding vector contains non-finite value")
        parts.append(f"{num:.8g}")
    return "[" + ",".join(parts) + "]"


__all__ = [
    "UnredactedEmbeddingError",
    "assert_safe_redacted_passage_text",
    "format_pgvector_literal",
]
