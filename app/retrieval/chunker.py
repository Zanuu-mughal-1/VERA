"""Section-aware passage chunker and exact half-open location mapper for VERA B03.

Guarantees:
- Cohesive sections (projects, roles, repositories, skills, education) become standalone
  passages when within token budget (~350 tokens).
- Oversized sections split cleanly at line/bullet boundaries with configurable overlap
  (~50 tokens) without breaking dates or bullets mid-line when avoidable.
- Every passage satisfies `canonical_redacted_text[char_start:char_end] == passage.redacted_text`.
- Page numbers are populated ONLY for PDFs; DOCX uses heading/paragraph locators and
  never fabricates page numbers.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.retrieval.prep import PreparedSegment, PreparedSource

CHUNKING_VERSION = "b03.chunk.v1"

_WORD_RE = re.compile(r"\S+")

_SECTION_HEADING_KINDS: Dict[str, str] = {
    "work experience": "experience",
    "professional experience": "experience",
    "experience": "experience",
    "employment": "experience",
    "projects": "project",
    "selected projects": "project",
    "key projects": "project",
    "education": "education",
    "skills": "skills",
    "technical skills": "skills",
    "summary": "external_summary",
    "profile": "general",
    "certifications": "education",
}


@dataclass(frozen=True)
class ChunkCandidate:
    passage_index: int
    section_kind: str
    section_title: Optional[str]
    heading_path: Optional[str]
    redacted_text: str
    text_sha256: str
    char_start: int
    char_end: int
    page_number: Optional[int]
    page_start: Optional[int]
    page_end: Optional[int]
    paragraph_start: Optional[int]
    paragraph_end: Optional[int]
    token_count: int
    locator_json: Dict[str, Any]


def _classify_section_heading(line: str) -> Optional[str]:
    clean = re.sub(r"[:#*-]+", " ", (line or "").strip()).strip().lower()
    if clean in _SECTION_HEADING_KINDS:
        return _SECTION_HEADING_KINDS[clean]
    if clean.startswith("repository "):
        return "project"
    return None


def _line_spans(text: str) -> List[Tuple[int, int, str]]:
    """Return `(start, end_without_newline, line_text)` relative to `text`."""
    spans: List[Tuple[int, int, str]] = []
    pos = 0
    for raw_line in text.splitlines(keepends=True):
        stripped_nl = raw_line.rstrip("\r\n")
        start = pos
        end = pos + len(stripped_nl)
        spans.append((start, end, stripped_nl))
        pos += len(raw_line)
    return spans


def _token_spans(text: str, base_offset: int) -> List[Tuple[int, int]]:
    return [(base_offset + m.start(), base_offset + m.end()) for m in _WORD_RE.finditer(text)]


def _map_locators(
    *,
    prepared: PreparedSource,
    char_start: int,
    char_end: int,
    default_heading: Optional[str],
) -> Tuple[Optional[int], Optional[int], Optional[int], Optional[int], Optional[int], Optional[str], Dict[str, Any]]:
    overlapping: List[PreparedSegment] = [
        seg for seg in prepared.segments if seg.char_end > char_start and seg.char_start < char_end
    ]
    fmt = str((prepared.location_map or {}).get("format") or prepared.kind)

    if fmt == "pdf":
        pages = sorted({seg.page_number for seg in overlapping if seg.page_number is not None})
        page_start = pages[0] if pages else None
        page_end = pages[-1] if pages else None
        page_number = page_start
        locator = {
            "format": "pdf",
            "char_start": char_start,
            "char_end": char_end,
            "page_start": page_start,
            "page_end": page_end,
        }
        return page_number, page_start, page_end, None, None, default_heading, locator

    if fmt == "docx":
        paras = sorted({seg.paragraph_index for seg in overlapping if seg.paragraph_index is not None})
        para_start = paras[0] if paras else None
        para_end = paras[-1] if paras else None
        heading_paths = [seg.heading_path for seg in overlapping if seg.heading_path]
        heading_path = heading_paths[-1] if heading_paths else default_heading
        locator = {
            "format": "docx",
            "char_start": char_start,
            "char_end": char_end,
            "paragraph_start": para_start,
            "paragraph_end": para_end,
            "heading_path": heading_path,
        }
        return None, None, None, para_start, para_end, heading_path, locator

    # External summary
    heading_paths = [seg.heading_path for seg in overlapping if seg.heading_path]
    heading_path = heading_paths[-1] if heading_paths else default_heading
    locator = {
        "format": "external",
        "kind": prepared.kind,
        "char_start": char_start,
        "char_end": char_end,
        "heading_path": heading_path,
    }
    return None, None, None, None, None, heading_path, locator


def _group_semantic_sections(prepared: PreparedSource) -> List[Tuple[str, Optional[str], Optional[str], int, int]]:
    """Identify logical section `(section_kind, section_title, heading_path, char_start, char_end)` blocks."""
    text = prepared.redacted_text or ""
    lines = _line_spans(text)
    if not lines:
        return []

    fmt = str((prepared.location_map or {}).get("format") or "")
    # For DOCX/External segments with explicit heading transitions, split at major heading transitions too
    docx_heading_starts: Dict[int, str] = {}
    for seg in prepared.segments:
        if seg.heading_path:
            docx_heading_starts[seg.char_start] = seg.heading_path

    sections: List[Tuple[str, Optional[str], Optional[str], int, int]] = []
    cur_kind = "external_summary" if prepared.kind != "resume" else "general"
    cur_title: Optional[str] = None
    cur_heading: Optional[str] = None
    cur_start: Optional[int] = None
    cur_end: Optional[int] = None

    for lstart, lend, ltext in lines:
        stripped = ltext.strip()
        if not stripped:
            continue

        detected_kind = _classify_section_heading(stripped)
        seg_heading = docx_heading_starts.get(lstart)

        starts_new_section = False
        next_kind = cur_kind
        next_title = cur_title
        next_heading = cur_heading

        if detected_kind is not None:
            starts_new_section = True
            next_kind = detected_kind
            next_title = stripped[:255]
            next_heading = seg_heading or next_title
        elif fmt == "docx" and seg_heading and seg_heading != cur_heading:
            starts_new_section = True
            next_heading = seg_heading
            top_part = seg_heading.split(" > ")[0].strip()
            next_kind = _classify_section_heading(top_part) or cur_kind
            next_title = seg_heading.split(" > ")[-1].strip()[:255]
        elif fmt == "external" and seg_heading and seg_heading != cur_heading:
            starts_new_section = True
            next_heading = seg_heading
            next_kind = _classify_section_heading(seg_heading) or "external_summary"
            next_title = seg_heading[:255]

        if starts_new_section and cur_start is not None and cur_end is not None:
            sections.append((cur_kind, cur_title, cur_heading, cur_start, cur_end))
            cur_start = lstart
            cur_end = lend
            cur_kind = next_kind
            cur_title = next_title
            cur_heading = next_heading
        else:
            if cur_start is None:
                cur_start = lstart
                cur_kind = next_kind
                cur_title = next_title
                cur_heading = next_heading
            cur_end = lend

    if cur_start is not None and cur_end is not None:
        sections.append((cur_kind, cur_title, cur_heading, cur_start, cur_end))

    return sections


def _split_block_windows(
    text: str,
    block_start: int,
    block_end: int,
    *,
    max_tokens: int,
    overlap_tokens: int,
) -> List[Tuple[int, int, int]]:
    """Split a block into `(char_start, char_end, token_count)` windows respecting line boundaries when possible."""
    block_str = text[block_start:block_end]
    tokens = _token_spans(block_str, block_start)
    if not tokens:
        return []
    if len(tokens) <= max_tokens:
        return [(tokens[0][0], tokens[-1][1], len(tokens))]

    # Map line spans inside the block so splits align cleanly on line boundaries when feasible
    lines = [
        (block_start + ls, block_start + le, _token_spans(lt, block_start + ls))
        for ls, le, lt in _line_spans(block_str)
        if lt.strip()
    ]
    lines = [(ls, le, ltoks) for ls, le, ltoks in lines if ltoks]

    if lines and all(len(ltoks) <= max_tokens for _, _, ltoks in lines):
        windows: List[Tuple[int, int, int]] = []
        i = 0
        n_lines = len(lines)
        while i < n_lines:
            win_tok_count = 0
            j = i
            while j < n_lines and (win_tok_count + len(lines[j][2]) <= max_tokens or j == i):
                win_tok_count += len(lines[j][2])
                j += 1
            win_start = lines[i][2][0][0]
            win_end = lines[j - 1][2][-1][1]
            windows.append((win_start, win_end, win_tok_count))
            if j >= n_lines:
                break
            # Step backward by ~overlap_tokens on line boundaries
            back_tokens = 0
            next_i = j
            while next_i > i + 1 and back_tokens + len(lines[next_i - 1][2]) <= overlap_tokens:
                next_i -= 1
                back_tokens += len(lines[next_i][2])
            if next_i == j and j > i + 1:
                next_i = j - 1
            elif next_i <= i:
                next_i = j
            i = next_i
        return windows

    # Fallback pure token windowing (for single giant lines without newlines)
    windows = []
    step = max(1, max_tokens - overlap_tokens)
    idx = 0
    while idx < len(tokens):
        end_idx = min(len(tokens), idx + max_tokens)
        win_slice = tokens[idx:end_idx]
        windows.append((win_slice[0][0], win_slice[-1][1], len(win_slice)))
        if end_idx >= len(tokens):
            break
        idx += step
    return windows


def chunk_prepared_source(
    prepared: PreparedSource,
    *,
    max_tokens: int = 350,
    overlap_tokens: int = 50,
) -> List[ChunkCandidate]:
    """Chunk a `PreparedSource` into cohesive redacted passages with exact half-open offsets."""
    if prepared.processing_state != "prepared" or not prepared.redacted_text:
        return []
    if max_tokens < 20:
        raise ValueError("max_tokens must be >= 20")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens must satisfy 0 <= overlap_tokens < max_tokens")

    canonical = prepared.redacted_text
    sections = _group_semantic_sections(prepared)
    chunks: List[ChunkCandidate] = []
    p_idx = 0

    for sec_kind, sec_title, sec_heading, b_start, b_end in sections:
        for c_start, c_end, tok_count in _split_block_windows(
            canonical,
            b_start,
            b_end,
            max_tokens=max_tokens,
            overlap_tokens=overlap_tokens,
        ):
            frag = canonical[c_start:c_end]
            if not frag.strip():
                continue
            p_num, p_start, p_end, para_start, para_end, h_path, locator = _map_locators(
                prepared=prepared,
                char_start=c_start,
                char_end=c_end,
                default_heading=sec_heading,
            )
            chunks.append(
                ChunkCandidate(
                    passage_index=p_idx,
                    section_kind=sec_kind,
                    section_title=sec_title,
                    heading_path=h_path,
                    redacted_text=frag,
                    text_sha256=hashlib.sha256(frag.encode("utf-8")).hexdigest(),
                    char_start=c_start,
                    char_end=c_end,
                    page_number=p_num,
                    page_start=p_start,
                    page_end=p_end,
                    paragraph_start=para_start,
                    paragraph_end=para_end,
                    token_count=tok_count,
                    locator_json=locator,
                )
            )
            p_idx += 1

    return chunks


def highlight_passage_in_source(
    canonical_redacted_text: str,
    *,
    char_start: int,
    char_end: int,
    expected_text_sha256: Optional[str] = None,
) -> str:
    """Resolve and verify an exact half-open span `[char_start, char_end)` against canonical source text (`T04`)."""
    if char_start < 0 or char_end <= char_start or char_end > len(canonical_redacted_text):
        raise ValueError(f"Invalid passage span [{char_start}, {char_end}) for text length {len(canonical_redacted_text)}")
    span = canonical_redacted_text[char_start:char_end]
    if expected_text_sha256 is not None:
        actual = hashlib.sha256(span.encode("utf-8")).hexdigest()
        if actual != expected_text_sha256.strip().lower():
            raise ValueError("Passage span SHA-256 mismatch against canonical source version text.")
    return span
