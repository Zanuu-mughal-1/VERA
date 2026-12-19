"""Scoped lexical full-text retrieval for VERA B04 (`app/retrieval/lexical.py`).

Supports:
- Query expansion over `RetrievalQuery.expanded_terms()` (ontology `aliases_for`, aliases)
  plus domain technical synonyms while capping Postgres FTS `ts_rank_cd` and offline lexical
  search strictly to `top_k <= 12` per authorized application within `(workspace_id, job_id)`.
- Mandatory pre-ranking scope filtering (`status='active'`, `is_withdrawn=False`,
  `processing_state <> 'purged'`) and unredacted-PII safety guard before scoring.
"""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections import Counter
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.retrieval.contracts import RetrievalQuery, RetrievalScope, ScoredCandidate
from app.retrieval.safety import assert_safe_redacted_passage_text

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_+-]*", flags=re.IGNORECASE)

_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "candidate",
        "did",
        "do",
        "does",
        "experience",
        "for",
        "from",
        "had",
        "has",
        "have",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "was",
        "with",
        "worked",
    }
)

_TECH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "postgresql": ("postgresql", "postgres", "psql", "pg"),
    "postgres": ("postgresql", "postgres", "psql", "pg"),
    "pgvector": ("pgvector", "vector", "hnsw", "embeddings"),
    "python": ("python", "python3", "py"),
    "kubernetes": ("kubernetes", "k8s", "eks", "helm"),
    "k8s": ("kubernetes", "k8s", "eks", "helm"),
    "cicd": ("cicd", "github", "actions", "jenkins", "gitlab"),
    "kafka": ("kafka", "deadletter", "dlq", "consumer", "streaming"),
    "fastapi": ("fastapi", "rest", "api"),
    "rag": ("rag", "retrieval", "hybrid", "chunking", "rerank"),
}


def _normalize_tokens(text_value: Optional[str]) -> list[str]:
    if not text_value:
        return []
    out: list[str] = []
    for raw in _TOKEN_RE.findall(text_value.lower()):
        cleaned = re.sub(r"[^a-z0-9_]", "", raw)
        if not cleaned or cleaned in _STOP_WORDS:
            continue
        if len(cleaned) == 1 and cleaned not in {"c", "r"}:
            continue
        out.append(cleaned)
    return out


def expand_lexical_terms(query: RetrievalQuery) -> tuple[str, ...]:
    """Expand `RetrievalQuery` phrases, ontology aliases, and domain synonyms into unique terms."""

    seen: set[str] = set()
    ordered: list[str] = []

    def _add(term: str) -> None:
        if term and term not in seen:
            seen.add(term)
            ordered.append(term)

    for phrase in query.expanded_terms():
        for tok in _normalize_tokens(phrase):
            _add(tok)
            for syn in _TECH_SYNONYMS.get(tok, ()):
                _add(syn)
    return tuple(ordered)


def build_postgres_tsquery_text(query: RetrievalQuery) -> str:
    """Build an injection-safe `to_tsquery('english', ...)` OR expression."""

    terms = [re.sub(r"[^a-z0-9_]", "", t) for t in expand_lexical_terms(query)]
    terms = [t for t in terms if t]
    if not terms:
        return "vera"
    return " | ".join(terms[:32])


def _row_to_scored(row: Any, *, rank: int, scope: RetrievalScope) -> ScoredCandidate:
    if isinstance(row, Mapping):
        txt = str(row["redacted_text"])
        return ScoredCandidate(
            passage_id=row["id"],
            workspace_id=row.get("workspace_id", scope.workspace_id),
            job_id=row.get("job_id", scope.job_id),
            application_id=row["application_id"],
            source_id=row["source_id"],
            source_version_id=row["source_version_id"],
            source_kind=str(row.get("source_kind", "resume")),
            source_version=int(row.get("source_version", 1)),
            chunking_version=str(row.get("chunking_version", "b03.chunk.v1")),
            passage_index=int(row["passage_index"]),
            char_start=int(row.get("char_start", 0)),
            char_end=int(row.get("char_end", len(txt))),
            redacted_text=txt,
            text_sha256=str(row.get("text_sha256") or row.get("redacted_text_sha256") or hashlib.sha256(txt.encode("utf-8")).hexdigest()),
            score=float(row["score"]),
            rank=rank,
            retriever="lexical",
            page_number=row.get("page_number"),
            page_start=row.get("page_start"),
            page_end=row.get("page_end"),
            paragraph_start=row.get("paragraph_start"),
            paragraph_end=row.get("paragraph_end"),
            heading_path=row.get("heading_path"),
            section_kind=str(row.get("section_kind") or "general"),
            section_title=row.get("section_title") or row.get("section_name"),
        )
    txt = str(row[5])
    return ScoredCandidate(
        passage_id=row[0],
        workspace_id=scope.workspace_id,
        job_id=scope.job_id,
        application_id=row[3],
        source_id=row[1],
        source_version_id=row[2],
        source_kind=str(row[13]) if len(row) > 13 else "resume",
        source_version=int(row[14]) if len(row) > 14 else 1,
        chunking_version=str(row[15]) if len(row) > 15 else "b03.chunk.v1",
        passage_index=int(row[4]),
        char_start=int(row[11] or 0),
        char_end=int(row[12] or len(txt)),
        redacted_text=txt,
        text_sha256=str(row[16]) if len(row) > 16 else hashlib.sha256(txt.encode("utf-8")).hexdigest(),
        score=float(row[-1]),
        rank=rank,
        retriever="lexical",
        page_number=row[8],
        page_start=row[8],
        page_end=row[8],
        paragraph_start=row[9],
        paragraph_end=row[10],
        heading_path=None,
        section_kind=str(row[7] or "general"),
        section_title=row[6],
    )


def search_lexical_postgres(
    conn: Connection,
    *,
    scope: RetrievalScope,
    query: RetrievalQuery,
    top_k: int = 12,
) -> list[ScoredCandidate]:
    """Run PostgreSQL FTS lexical retrieval inside `scope` and cap at `<= 12` per app."""

    if not scope.application_ids or not scope.source_ids:
        return []
    limit = min(int(top_k), 12)
    if limit <= 0:
        return []

    tsq_expr = build_postgres_tsquery_text(query)
    results: list[ScoredCandidate] = []
    for app_id in scope.application_ids:
        rows = conn.execute(
            text(
                """
                SELECT sp.id,
                       sp.source_id,
                       sp.source_version_id,
                       sp.application_id,
                       sp.passage_index,
                       sp.redacted_text,
                       sp.section_title,
                       sp.section_kind,
                       sp.page_number,
                       sp.paragraph_start,
                       sp.paragraph_end,
                       sp.char_start,
                       sp.char_end,
                       s.kind AS source_kind,
                       sv.version AS source_version,
                       sp.chunking_version,
                       sp.text_sha256,
                       pg_catalog.ts_rank_cd(
                           sp.tsv,
                           pg_catalog.to_tsquery('english', :tsq)
                       ) AS score
                FROM public.source_passages sp
                JOIN public.sources s
                  ON s.workspace_id = sp.workspace_id
                 AND s.job_id = sp.job_id
                 AND s.id = sp.source_id
                JOIN public.source_versions sv
                  ON sv.workspace_id = sp.workspace_id
                 AND sv.job_id = sp.job_id
                 AND sv.id = sp.source_version_id
                WHERE sp.workspace_id = :ws_id
                  AND sp.job_id = :job_id
                  AND sp.application_id = :app_id
                  AND sp.source_id = ANY(:src_ids)
                  AND s.status = 'active'
                  AND s.is_withdrawn IS FALSE
                  AND sv.version = s.current_version
                  AND sv.processing_state = 'chunked'
                  AND sp.tsv @@ pg_catalog.to_tsquery('english', :tsq)
                ORDER BY score DESC, sp.passage_index ASC, sp.id ASC
                LIMIT :top_k
                """
            ),
            {
                "ws_id": scope.workspace_id,
                "job_id": scope.job_id,
                "app_id": app_id,
                "src_ids": list(scope.source_ids),
                "tsq": tsq_expr,
                "top_k": limit,
            },
        ).all()
        for rank_idx, row in enumerate(rows[:limit], start=1):
            results.append(_row_to_scored(row, rank=rank_idx, scope=scope))
    return results


def _passage_in_scope(record: Mapping[str, Any], scope: RetrievalScope) -> bool:
    if record.get("workspace_id") != scope.workspace_id:
        return False
    if record.get("job_id") != scope.job_id:
        return False
    if record.get("application_id") not in scope.application_ids:
        return False
    if record.get("source_id") not in scope.source_ids:
        return False
    if record.get("status", "active") != "active":
        return False
    if bool(record.get("is_withdrawn", False)):
        return False
    state = str(record.get("processing_state", "chunked"))
    if state in {"purged", "failed", "needs_attention"}:
        return False
    if record.get("is_current", True) is False:
        return False
    return True


def search_lexical_memory(
    passages: Sequence[Mapping[str, Any]],
    *,
    scope: RetrievalScope,
    query: RetrievalQuery,
    top_k: int = 12,
) -> list[ScoredCandidate]:
    """Deterministic scoped in-memory BM25-like lexical search matching PG scope semantics."""

    if not scope.application_ids or (scope.source_ids == ()):
        return []
    limit = min(int(top_k), 12)
    if limit <= 0:
        return []

    scoped = [dict(p) for p in passages if _passage_in_scope(p, scope)]
    if not scoped:
        return []

    expanded = expand_lexical_terms(query)
    expanded_set = set(expanded)
    core_terms = set(_normalize_tokens(query.skill or "")) | set(_normalize_tokens(query.query_text or ""))

    doc_tokens: list[Counter[str]] = []
    df: Counter[str] = Counter()
    total_len = 0
    for rec in scoped:
        text_val = str(rec["redacted_text"])
        assert_safe_redacted_passage_text(text_val)
        sec = str(rec.get("section_title") or rec.get("section_name") or "")
        toks = _normalize_tokens(f"{sec} {text_val}")
        counts = Counter(toks)
        doc_tokens.append(counts)
        total_len += max(1, len(toks))
        for term in counts:
            if term in expanded_set:
                df[term] += 1

    n_docs = len(scoped)
    avg_dl = max(1.0, total_len / max(1, n_docs))
    k1 = 1.2
    b = 0.65

    scored_by_app: dict[uuid.UUID, list[tuple[float, int, uuid.UUID, Mapping[str, Any]]]] = {
        app_id: [] for app_id in scope.application_ids
    }
    skill_lower = (query.skill or "").strip().lower()

    for rec, counts in zip(scoped, doc_tokens):
        dl = max(1, sum(counts.values()))
        score = 0.0
        for term in expanded:
            tf = counts.get(term, 0)
            if tf <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
            weight = 1.5 if term in core_terms else 1.0
            score += weight * idf * ((tf * (k1 + 1.0)) / max(1e-9, denom))

        hay = f"{rec.get('section_title') or rec.get('section_name') or ''} {rec['redacted_text']}".lower()
        if skill_lower and skill_lower in hay:
            score += 0.75

        if score <= 0.0:
            continue
        pas_id = rec.get("id") or rec.get("passage_id")
        app_id = rec["application_id"]
        scored_by_app[app_id].append((score, int(rec["passage_index"]), pas_id, rec))

    out: list[ScoredCandidate] = []
    for app_id in scope.application_ids:
        app_hits = sorted(scored_by_app.get(app_id, []), key=lambda item: (-item[0], item[1], str(item[2])))
        for rank_idx, (score, _, pas_id, rec) in enumerate(app_hits[:limit], start=1):
            txt = str(rec["redacted_text"])
            out.append(
                ScoredCandidate(
                    passage_id=pas_id,
                    workspace_id=scope.workspace_id,
                    job_id=scope.job_id,
                    application_id=app_id,
                    source_id=rec["source_id"],
                    source_version_id=rec["source_version_id"],
                    source_kind=str(rec.get("source_kind", "resume")),
                    source_version=int(rec.get("source_version", 1)),
                    chunking_version=str(rec.get("chunking_version", "b03.chunk.v1")),
                    passage_index=int(rec["passage_index"]),
                    char_start=int(rec.get("char_start", 0)),
                    char_end=int(rec.get("char_end", len(txt))),
                    redacted_text=txt,
                    text_sha256=str(
                        rec.get("redacted_text_sha256")
                        or rec.get("text_sha256")
                        or hashlib.sha256(txt.encode("utf-8")).hexdigest()
                    ),
                    score=float(score),
                    rank=rank_idx,
                    retriever="lexical",
                    page_number=rec.get("page_number"),
                    page_start=rec.get("page_start") or rec.get("page_number"),
                    page_end=rec.get("page_end") or rec.get("page_number"),
                    paragraph_start=rec.get("paragraph_start"),
                    paragraph_end=rec.get("paragraph_end"),
                    heading_path=rec.get("heading_path"),
                    section_kind=str(rec.get("section_kind") or "general"),
                    section_title=rec.get("section_title") or rec.get("section_name"),
                )
            )
    return out


__all__ = [
    "build_postgres_tsquery_text",
    "expand_lexical_terms",
    "search_lexical_memory",
    "search_lexical_postgres",
]
