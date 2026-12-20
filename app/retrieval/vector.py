"""Scoped pgvector cosine retrieval for VERA B04 (`app/retrieval/vector.py`).

Applies workspace, job, authorized application list, active non-withdrawn source, and
active index_version filtering BEFORE cosine `<=>` similarity ranking and caps at
`top_k <= 12` per application.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.retrieval.contracts import RetrievalScope, ScoredCandidate
from app.retrieval.embeddings import DEFAULT_EMBEDDING_DIMENSIONS, cosine_similarity
from app.retrieval.safety import assert_safe_redacted_passage_text, format_pgvector_literal


def _row_to_scored(row: Any, *, rank: int, scope: RetrievalScope) -> ScoredCandidate:
    if isinstance(row, Mapping):
        txt = str(row["redacted_text"])
        return ScoredCandidate(
            passage_id=row["passage_id"],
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
            retriever="vector",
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
        retriever="vector",
        page_number=row[8],
        page_start=row[8],
        page_end=row[8],
        paragraph_start=row[9],
        paragraph_end=row[10],
        heading_path=None,
        section_kind=str(row[7] or "general"),
        section_title=row[6],
    )


def search_vector_postgres(
    conn: Connection,
    *,
    scope: RetrievalScope,
    query_vector: Sequence[float],
    embedding_model: str,
    index_version: str = "b04.idx.v1",
    top_k: int = 12,
    expected_dim: int = DEFAULT_EMBEDDING_DIMENSIONS,
) -> list[ScoredCandidate]:
    """Run pgvector cosine `<=>` search pre-filtered to `scope` and active index rows."""

    if not scope.application_ids or not scope.source_ids:
        return []
    limit = min(int(top_k), 12)
    if limit <= 0:
        return []

    qvec_literal = format_pgvector_literal(query_vector, expected_dim=expected_dim)
    out: list[ScoredCandidate] = []
    for app_id in scope.application_ids:
        rows = conn.execute(
            text(
                """
                SELECT pe.passage_id,
                       pe.source_id,
                       pe.source_version_id,
                       pe.application_id,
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
                       1.0 - (pe.embedding <=> CAST(:qvec AS public.vector(384))) AS score
                FROM public.passage_embeddings pe
                JOIN public.source_passages sp
                  ON sp.workspace_id = pe.workspace_id
                 AND sp.job_id = pe.job_id
                 AND sp.id = pe.passage_id
                 AND sp.source_id = pe.source_id
                 AND sp.source_version_id = pe.source_version_id
                 AND sp.application_id = pe.application_id
                JOIN public.sources s
                  ON s.workspace_id = pe.workspace_id
                 AND s.job_id = pe.job_id
                 AND s.id = pe.source_id
                 AND s.application_id = pe.application_id
                JOIN public.source_versions sv
                  ON sv.workspace_id = pe.workspace_id
                 AND sv.job_id = pe.job_id
                 AND sv.id = pe.source_version_id
                 AND sv.source_id = pe.source_id
                 AND sv.application_id = pe.application_id
                WHERE pe.workspace_id = :ws_id
                  AND pe.job_id = :job_id
                  AND pe.application_id = :app_id
                  AND pe.source_id = ANY(:src_ids)
                  AND pe.is_active IS TRUE
                  AND pe.embedding_model = :model
                  AND pe.index_version = :idx_ver
                  AND s.status = 'active'
                  AND s.is_withdrawn IS FALSE
                  AND sv.version = s.current_version
                  AND sv.processing_state = 'chunked'
                ORDER BY pe.embedding <=> CAST(:qvec AS public.vector(384)) ASC,
                         sp.passage_index ASC,
                         pe.passage_id ASC
                LIMIT :top_k
                """
            ),
            {
                "ws_id": scope.workspace_id,
                "job_id": scope.job_id,
                "app_id": app_id,
                "src_ids": list(scope.source_ids),
                "model": embedding_model,
                "idx_ver": index_version,
                "qvec": qvec_literal,
                "top_k": limit,
            },
        ).all()
        for rank_idx, row in enumerate(rows[:limit], start=1):
            out.append(_row_to_scored(row, rank=rank_idx, scope=scope))
    return out


def _record_in_scope(
    rec: Mapping[str, Any],
    scope: RetrievalScope,
    *,
    embedding_model: Optional[str],
    index_version: Optional[str],
) -> bool:
    if rec.get("workspace_id") != scope.workspace_id:
        return False
    if rec.get("job_id") != scope.job_id:
        return False
    if rec.get("application_id") not in scope.application_ids:
        return False
    if rec.get("source_id") not in scope.source_ids:
        return False
    if rec.get("is_active", True) is not True:
        return False
    if embedding_model is not None and rec.get("embedding_model") != embedding_model:
        return False
    if index_version is not None and rec.get("index_version") != index_version:
        return False
    if rec.get("status", "active") != "active":
        return False
    if bool(rec.get("is_withdrawn", False)):
        return False
    if str(rec.get("processing_state", "chunked")) in {"purged", "failed", "needs_attention"}:
        return False
    if rec.get("is_current", True) is False:
        return False
    return True


def search_vector_memory(
    records: Sequence[Mapping[str, Any]],
    *,
    scope: RetrievalScope,
    query_vector: Sequence[float],
    embedding_model: Optional[str] = None,
    index_version: Optional[str] = None,
    top_k: int = 12,
) -> list[ScoredCandidate]:
    """Deterministic scoped in-memory cosine vector search matching PG pre-filter semantics."""

    if not scope.application_ids or (scope.source_ids == ()):
        return []
    limit = min(int(top_k), 12)
    if limit <= 0:
        return []

    by_app: dict[uuid.UUID, list[tuple[float, int, uuid.UUID, Mapping[str, Any]]]] = {
        app_id: [] for app_id in scope.application_ids
    }
    for rec in records:
        if not _record_in_scope(rec, scope, embedding_model=embedding_model, index_version=index_version):
            continue
        assert_safe_redacted_passage_text(str(rec["redacted_text"]))
        sim = cosine_similarity(query_vector, rec["embedding"])
        pas_id = rec.get("passage_id") or rec.get("id")
        app_id = rec["application_id"]
        by_app[app_id].append((sim, int(rec["passage_index"]), pas_id, rec))

    out: list[ScoredCandidate] = []
    for app_id in scope.application_ids:
        ranked = sorted(by_app.get(app_id, []), key=lambda item: (-item[0], item[1], str(item[2])))
        for rank_idx, (score, _, pas_id, rec) in enumerate(ranked[:limit], start=1):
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
                    retriever="vector",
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


__all__ = ["search_vector_memory", "search_vector_postgres"]
