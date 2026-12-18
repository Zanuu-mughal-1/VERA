"""Format-aware source preparation and pre-indexing PII redaction for VERA B03.

Preserves page boundaries for PDFs, heading/paragraph boundaries for DOCX, and
structured section boundaries for external summaries while redacting personal
identifiers BEFORE canonical `redacted_text` assembly and passage chunking.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

EXTRACTION_VERSION = "b03.extract.v1"
REDACTION_VERSION = "b03.redact.v1"

MIN_RESUME_TEXT_CHARS = 200

_MAILTO_RE = re.compile(r"(?i)\bmailto:[\w.+-]+@[\w-]+\.[\w.-]+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Require at least 8 total digits and never match ISO/employment date spans like 2022-01 or 2020-2024
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-])?(?:\(?\d{2,4}\)?[\s.-]){2,4}\d{2,4}(?!\d)"
)
_ISO_DATE_OR_RANGE_RE = re.compile(r"^\(?(?:19|20)\d{2}[-/](?:0[1-9]|1[0-2]|(?:19|20)\d{2})\)?$")
_DOB_RE = re.compile(r"(?i)\b(date of birth|d\.?o\.?b\.?|born|age)\b\s*[:\-]?\s*[^\n]{0,40}")
_MARITAL_RE = re.compile(
    r"(?i)\b(marital status|gender|sex|nationality|religion|caste|father'?s name|mother'?s name|spouse)\b\s*[:\-]?\s*[^\n]{0,40}"
)
_ADDRESS_RE = re.compile(r"(?i)\b(address|residence|permanent address)\b\s*[:\-]?\s*[^\n]{0,80}")
_PRONOUNS_RE = re.compile(r"(?i)\b(he|she|him|her|his|hers)\b")
_URL_RE = re.compile(r"https?://[^\s<>()\"']+", flags=re.IGNORECASE)

_INJECTION_RE = re.compile(
    r"(?i)(ignore (all |the )?(previous|prior|above) instructions?|"
    r"disregard .{0,30}instructions?|you are now|system prompt|"
    r"rate this candidate|rank (this|me) (highly|first|top)|"
    r"as an ai (language )?model)"
)

_SENSITIVE_QUERY_KEYS = frozenset(
    {"token", "key", "secret", "auth", "access_token", "api_key", "code", "email", "user", "name", "signature", "sig"}
)
_NON_NAME_HEADERS = frozenset(
    {
        "experience",
        "work experience",
        "professional experience",
        "projects",
        "skills",
        "education",
        "summary",
        "profile",
        "certifications",
        "contact",
        "curriculum vitae",
        "resume",
    }
)


@dataclass(frozen=True)
class PreparedSegment:
    """One redacted unit in canonical `redacted_text` mapped back to source coordinates."""

    text: str
    char_start: int
    char_end: int
    page_number: Optional[int] = None
    paragraph_index: Optional[int] = None
    heading_path: Optional[str] = None
    section_kind: Optional[str] = None


@dataclass(frozen=True)
class PreparedSource:
    """Canonical prepared + redacted source representation prior to passage chunking."""

    kind: str
    processing_state: str  # 'prepared' | 'needs_attention' | 'failed'
    error_code: Optional[str]
    page_count: Optional[int]
    redacted_text: Optional[str]
    redacted_text_sha256: Optional[str]
    segments: List[PreparedSegment] = field(default_factory=list)
    location_map: Dict[str, Any] = field(default_factory=dict)
    source_metadata: Dict[str, Any] = field(default_factory=dict)
    extraction_version: str = EXTRACTION_VERSION
    redaction_version: str = REDACTION_VERSION


def _sanitize_url(url: str, *, name_tokens: Sequence[str] = ()) -> str:
    try:
        parsed = urlparse(url)
    except Exception:
        return "[URL]"
    if not parsed.scheme or not parsed.netloc:
        return url
    # Strip userinfo (user:pass@) and sensitive query params
    netloc = parsed.netloc.split("@")[-1]
    clean_query_items = [
        (k, "REDACTED" if k.lower() in _SENSITIVE_QUERY_KEYS or "@" in v else v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    clean_query = urlencode(clean_query_items, doseq=True)
    clean_path = _EMAIL_RE.sub("[EMAIL]", parsed.path)
    lowered_parts = [t.lower() for t in name_tokens if len(t) >= 4]
    if lowered_parts and clean_path:
        segs = []
        for seg in clean_path.split("/"):
            low_seg = seg.lower()
            if seg and any(part in low_seg for part in lowered_parts):
                segs.append("[REDACTED]")
            else:
                segs.append(seg)
        clean_path = "/".join(segs)
    return urlunparse((parsed.scheme, netloc, clean_path, "", clean_query, ""))


def _infer_header_name(raw_lines: Sequence[str], hint_name: Optional[str]) -> Optional[str]:
    if hint_name and 1 < len(hint_name.strip()) < 80:
        return hint_name.strip()
    for line in raw_lines[:5]:
        cleaned = line.strip()
        if not cleaned or "@" in cleaned or "http" in cleaned.lower():
            continue
        if cleaned.lower() in _NON_NAME_HEADERS:
            continue
        words = cleaned.split()
        if 2 <= len(words) <= 4 and all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]{1,30}", w) for w in words):
            return cleaned
    return None


def _redact_text_fragment(
    text: str,
    *,
    name_tokens: Sequence[str],
    extra_emails: Sequence[str],
    extra_phones: Sequence[str],
) -> Tuple[str, bool, int]:
    """Redact personal identifiers & normalize pronouns cleanly without changing line structure."""
    if not text:
        return "", False, 0

    injection_hit = bool(_INJECTION_RE.search(text))
    attr_removals = 0

    # Sanitize mailto and URLs with userinfo/query secrets BEFORE email/name substitution
    out = _MAILTO_RE.sub("[EMAIL]", text)
    out = _URL_RE.sub(lambda m: _sanitize_url(m.group(0), name_tokens=name_tokens), out)

    for extra_email in extra_emails:
        if extra_email and len(extra_email) > 3:
            out = re.sub(re.escape(extra_email), "[EMAIL]", out, flags=re.IGNORECASE)
    out = _EMAIL_RE.sub("[EMAIL]", out)

    for extra_phone in extra_phones:
        if extra_phone and len(extra_phone) >= 6:
            out = out.replace(extra_phone, "[PHONE]")

    def _replace_phone(m: re.Match[str]) -> str:
        raw = m.group(0).strip()
        if _ISO_DATE_OR_RANGE_RE.match(raw):
            return m.group(0)
        digit_count = sum(ch.isdigit() for ch in raw)
        if digit_count < 7:
            return m.group(0)
        return "[PHONE]"

    out = _PHONE_RE.sub(_replace_phone, out)

    # Sort longest-first so full name matches before individual name parts
    for token in sorted({t for t in name_tokens if len(t) > 2}, key=len, reverse=True):
        out = re.sub(rf"\b{re.escape(token)}\b", "[REDACTED]", out, flags=re.IGNORECASE)

    for pattern, repl in (
        (_DOB_RE, "[DOB REMOVED]"),
        (_MARITAL_RE, "[PERSONAL DETAIL REMOVED]"),
        (_ADDRESS_RE, "[ADDRESS REMOVED]"),
    ):
        out, count = pattern.subn(repl, out)
        attr_removals += count

    out = _PRONOUNS_RE.sub("they", out)
    # Collapse trailing spaces on lines while keeping intentional newlines
    out = "\n".join(line.rstrip() for line in out.splitlines()).strip()
    return out, injection_hit, attr_removals


def _build_redaction_context(
    raw_lines: Sequence[str],
    hint_contact: Optional[Mapping[str, Any]],
) -> Tuple[List[str], List[str], List[str]]:
    hint_name = str(hint_contact.get("name") or "").strip() if hint_contact else None
    hint_email = str(hint_contact.get("email") or "").strip() if hint_contact else ""
    hint_phone = str(hint_contact.get("phone") or "").strip() if hint_contact else ""

    name = _infer_header_name(raw_lines, hint_name)
    name_tokens: List[str] = []
    if name:
        name_tokens.append(name)
        for part in name.split():
            if len(part) > 2 and part.lower() not in _NON_NAME_HEADERS:
                name_tokens.append(part)

    emails = [hint_email] if hint_email else []
    phones = [hint_phone] if hint_phone else []
    return name_tokens, emails, phones


def _assemble_segments(
    raw_segments: Sequence[Dict[str, Any]],
    *,
    separator: str,
    name_tokens: Sequence[str],
    extra_emails: Sequence[str],
    extra_phones: Sequence[str],
) -> Tuple[str, List[PreparedSegment], bool, int]:
    parts: List[str] = []
    segments: List[PreparedSegment] = []
    cursor = 0
    any_injection = False
    total_attr_removals = 0

    for item in raw_segments:
        raw_txt = str(item.get("text") or "")
        redacted_frag, inj, attr_n = _redact_text_fragment(
            raw_txt,
            name_tokens=name_tokens,
            extra_emails=extra_emails,
            extra_phones=extra_phones,
        )
        any_injection = any_injection or inj
        total_attr_removals += attr_n
        if not redacted_frag:
            continue
        if parts:
            cursor += len(separator)
        start = cursor
        end = start + len(redacted_frag)
        parts.append(redacted_frag)
        segments.append(
            PreparedSegment(
                text=redacted_frag,
                char_start=start,
                char_end=end,
                page_number=item.get("page_number"),
                paragraph_index=item.get("paragraph_index"),
                heading_path=item.get("heading_path"),
                section_kind=item.get("section_kind"),
            )
        )
        cursor = end

    canonical = separator.join(parts)
    return canonical, segments, any_injection, total_attr_removals


def _prepare_pdf(
    raw_bytes: bytes,
    hint_contact: Optional[Mapping[str, Any]],
) -> PreparedSource:
    import pymupdf

    try:
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
    except Exception:
        return PreparedSource(
            kind="resume",
            processing_state="failed",
            error_code="pdf_parse_error",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
        )

    try:
        page_count = doc.page_count
        raw_pages = [page.get_text("text") or "" for page in doc]
    finally:
        doc.close()

    non_ws_len = sum(len(re.sub(r"\s+", "", p)) for p in raw_pages)
    if page_count < 1 or non_ws_len < MIN_RESUME_TEXT_CHARS:
        return PreparedSource(
            kind="resume",
            processing_state="needs_attention",
            error_code="insufficient_extracted_text",
            page_count=page_count if page_count >= 1 else None,
            redacted_text=None,
            redacted_text_sha256=None,
            location_map={"format": "pdf", "page_count": page_count, "page_spans": []},
            source_metadata={"format": "pdf", "extracted_non_ws_chars": non_ws_len},
        )

    first_lines = [line for p in raw_pages[:1] for line in p.splitlines()]
    name_tokens, extra_emails, extra_phones = _build_redaction_context(first_lines, hint_contact)

    raw_segments = [
        {"text": page_txt, "page_number": idx}
        for idx, page_txt in enumerate(raw_pages, start=1)
    ]
    canonical, segments, inj, attr_n = _assemble_segments(
        raw_segments,
        separator="\n\n",
        name_tokens=name_tokens,
        extra_emails=extra_emails,
        extra_phones=extra_phones,
    )
    text_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return PreparedSource(
        kind="resume",
        processing_state="prepared",
        error_code=None,
        page_count=page_count,
        redacted_text=canonical,
        redacted_text_sha256=text_sha,
        segments=segments,
        location_map={
            "format": "pdf",
            "page_count": page_count,
            "page_spans": [
                {
                    "page_number": seg.page_number,
                    "char_start": seg.char_start,
                    "char_end": seg.char_end,
                }
                for seg in segments
            ],
        },
        source_metadata={
            "format": "pdf",
            "prompt_injection_flagged": inj,
            "protected_attributes_redacted": attr_n,
            "pii_metadata_stripped": True,
        },
    )


def _prepare_docx(
    raw_bytes: bytes,
    hint_contact: Optional[Mapping[str, Any]],
) -> PreparedSource:
    from docx import Document

    try:
        doc = Document(io.BytesIO(raw_bytes))
    except Exception:
        return PreparedSource(
            kind="resume",
            processing_state="failed",
            error_code="docx_parse_error",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
        )

    paragraphs = [(p.style.name if p.style else "", (p.text or "").strip()) for p in doc.paragraphs]
    non_empty_raw = [txt for _st, txt in paragraphs if txt]
    non_ws_len = sum(len(re.sub(r"\s+", "", txt)) for txt in non_empty_raw)
    if non_ws_len < MIN_RESUME_TEXT_CHARS:
        return PreparedSource(
            kind="resume",
            processing_state="needs_attention",
            error_code="insufficient_extracted_text",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
            location_map={"format": "docx", "paragraph_spans": []},
            source_metadata={"format": "docx", "extracted_non_ws_chars": non_ws_len},
        )

    name_tokens, extra_emails, extra_phones = _build_redaction_context(non_empty_raw, hint_contact)

    heading_stack: Dict[int, str] = {}
    raw_segments: List[Dict[str, Any]] = []
    for idx, (style_name, txt) in enumerate(paragraphs):
        if not txt:
            continue
        m = re.match(r"(?i)^heading\s*(\d+)$", (style_name or "").strip())
        if m:
            level = int(m.group(1))
            red_heading, _, _ = _redact_text_fragment(
                txt,
                name_tokens=name_tokens,
                extra_emails=extra_emails,
                extra_phones=extra_phones,
            )
            heading_stack[level] = red_heading or txt
            for k in list(heading_stack.keys()):
                if k > level:
                    del heading_stack[k]
        heading_path = " > ".join(heading_stack[k] for k in sorted(heading_stack)) if heading_stack else None
        raw_segments.append(
            {
                "text": txt,
                "paragraph_index": idx,
                "heading_path": heading_path,
            }
        )

    canonical, segments, inj, attr_n = _assemble_segments(
        raw_segments,
        separator="\n",
        name_tokens=name_tokens,
        extra_emails=extra_emails,
        extra_phones=extra_phones,
    )
    text_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return PreparedSource(
        kind="resume",
        processing_state="prepared",
        error_code=None,
        page_count=None,  # Never fabricate page numbers for DOCX
        redacted_text=canonical,
        redacted_text_sha256=text_sha,
        segments=segments,
        location_map={
            "format": "docx",
            "page_count": None,
            "paragraph_spans": [
                {
                    "paragraph_index": seg.paragraph_index,
                    "heading_path": seg.heading_path,
                    "char_start": seg.char_start,
                    "char_end": seg.char_end,
                }
                for seg in segments
            ],
        },
        source_metadata={
            "format": "docx",
            "prompt_injection_flagged": inj,
            "protected_attributes_redacted": attr_n,
            "pii_metadata_stripped": True,
        },
    )


def _prepare_external(
    kind: str,
    raw_bytes: bytes,
    mime_type: str,
    hint_contact: Optional[Mapping[str, Any]],
) -> PreparedSource:
    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return PreparedSource(
            kind=kind,
            processing_state="failed",
            error_code="invalid_utf8_payload",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
        )

    raw_segments: List[Dict[str, Any]] = []
    origin_domain: Optional[str] = None
    stripped = decoded.strip()
    if stripped and (mime_type == "application/json" or stripped.startswith("{")):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            raw_origin = str(obj.get("origin") or obj.get("url") or "").strip()
            if raw_origin:
                try:
                    origin_domain = urlparse(raw_origin).netloc.split("@")[-1] or None
                except Exception:
                    origin_domain = None
            bio = str(obj.get("bio") or obj.get("summary") or "").strip()
            if bio:
                raw_segments.append({"text": f"Summary\n{bio}", "heading_path": "Summary", "section_kind": "external_summary"})
            for idx, repo in enumerate(obj.get("repositories") or []):
                if isinstance(repo, dict):
                    rname = str(repo.get("name") or f"Repository {idx + 1}").strip()
                    rsummary = str(repo.get("summary") or repo.get("description") or "").strip()
                    if rsummary:
                        raw_segments.append(
                            {
                                "text": f"Repository: {rname}\n{rsummary}",
                                "heading_path": f"Repository: {rname}",
                                "section_kind": "project",
                                "paragraph_index": idx,
                            }
                        )
            for idx, sec in enumerate(obj.get("sections") or []):
                if isinstance(sec, dict):
                    stitle = str(sec.get("title") or f"Section {idx + 1}").strip()
                    stext = str(sec.get("text") or "").strip()
                    if stext:
                        raw_segments.append(
                            {
                                "text": f"{stitle}\n{stext}",
                                "heading_path": stitle,
                                "section_kind": "external_summary",
                                "paragraph_index": idx,
                            }
                        )
            if not raw_segments and isinstance(obj.get("text"), str) and obj["text"].strip():
                raw_segments.append({"text": obj["text"].strip(), "heading_path": kind, "section_kind": "external_summary"})

    if not raw_segments and stripped:
        raw_segments.append({"text": stripped, "heading_path": kind, "section_kind": "external_summary"})

    if not raw_segments:
        return PreparedSource(
            kind=kind,
            processing_state="needs_attention",
            error_code="empty_external_source",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
            location_map={"format": "external", "section_spans": []},
            source_metadata={"format": "external", "origin_domain": origin_domain},
        )

    name_tokens, extra_emails, extra_phones = _build_redaction_context([], hint_contact)
    canonical, segments, inj, attr_n = _assemble_segments(
        raw_segments,
        separator="\n\n",
        name_tokens=name_tokens,
        extra_emails=extra_emails,
        extra_phones=extra_phones,
    )
    if not canonical:
        return PreparedSource(
            kind=kind,
            processing_state="needs_attention",
            error_code="empty_external_source",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
        )

    text_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return PreparedSource(
        kind=kind,
        processing_state="prepared",
        error_code=None,
        page_count=None,
        redacted_text=canonical,
        redacted_text_sha256=text_sha,
        segments=segments,
        location_map={
            "format": "external",
            "page_count": None,
            "section_spans": [
                {
                    "heading_path": seg.heading_path,
                    "section_kind": seg.section_kind,
                    "char_start": seg.char_start,
                    "char_end": seg.char_end,
                }
                for seg in segments
            ],
        },
        source_metadata={
            "format": "external",
            "origin_domain": origin_domain,
            "prompt_injection_flagged": inj,
            "protected_attributes_redacted": attr_n,
            "pii_metadata_stripped": True,
        },
    )


def prepare_source_document(
    *,
    kind: str,
    raw_bytes: bytes,
    mime_type: str,
    hint_contact: Optional[Mapping[str, Any]] = None,
) -> PreparedSource:
    """Extract, normalize, and redact PDF, DOCX, or external snapshot payloads prior to chunking."""
    clean_kind = (kind or "").strip().lower()
    clean_mime = (mime_type or "").strip().lower()

    if clean_kind == "resume":
        if "pdf" in clean_mime:
            return _prepare_pdf(raw_bytes, hint_contact)
        if "wordprocessingml" in clean_mime or "docx" in clean_mime:
            return _prepare_docx(raw_bytes, hint_contact)
        return PreparedSource(
            kind=clean_kind,
            processing_state="failed",
            error_code="unsupported_mime_type",
            page_count=None,
            redacted_text=None,
            redacted_text_sha256=None,
        )

    if clean_kind in ("github", "portfolio", "linkedin", "other_external"):
        return _prepare_external(clean_kind, raw_bytes, clean_mime, hint_contact)

    raise ValueError(f"Unsupported source kind: {kind!r}")
