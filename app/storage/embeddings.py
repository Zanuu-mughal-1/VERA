"""B04 derived passage embedding repository (`app/storage/embeddings.py`).

Enforces pre-embedding PII safety verification, redacted-text SHA-256 verification
against B03 `source_passages`, pgvector literal formatting, and atomic index
publishing so a provider failure never invalidates the prior active index.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.retrieval.embeddings import DEFAULT_EMBEDDING_DIMENSIONS
from app.retrieval.safety import (
    UnredactedEmbeddingError,
    assert_safe_redacted_passage_text,
    format_pgvector_literal,
)

if TYPE_CHECKING:
    from app.retrieval.contracts import EmbeddingClient


@dataclass(frozen=True)
class EmbeddingIndexResult:
    workspace_id: uuid.UUID
    application_id: uuid.UUID
    embedding_model: str
    embedding_dimensions: int
    index_version: str
    indexed_count: int
    activated: bool


def _row_to_mapping(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    return {
        "id": row[0],
        "job_id": row[1],
        "source_id": row[2],
        "source_version_id": row[3],
        "redacted_text": row[4],
        "text_sha256": row[5],
        "extraction_version": row[6],
        "redaction_version": row[7],
        "chunking_version": row[8],
    }


def index_application_passages(
    conn: Connection,
    *,
    workspace_id: uuid.UUID,
    application_id: uuid.UUID,
    embedding_client: EmbeddingClient,
    index_version: str = "b04.idx.v1",
    activate: bool = True,
    batch_size: int = 32,
) -> EmbeddingIndexResult:
    """Embed active redacted passages for an application and atomically publish `index_version`.

    If embedding generation fails, no `passage_embeddings` rows are deactivated or inserted,
    leaving any previously published active index intact.
    """

    # Different sources for the same application may be ingested concurrently.
    # Serialize the snapshot read and publish so the last publisher cannot omit
    # passages committed by another ingestion that raced its embedding request.
    conn.execute(
        text(
            "SELECT pg_catalog.pg_advisory_xact_lock("
            "pg_catalog.hashtextextended(:lock_key, 0))"
        ),
        {"lock_key": f"b04-index:{workspace_id}:{application_id}"},
    )

    rows = conn.execute(
        text(
            """
            SELECT sp.id,
                   sp.job_id,
                   sp.source_id,
                   sp.source_version_id,
                   sp.redacted_text,
                   sp.text_sha256,
                   sv.extraction_version,
                   sv.redaction_version,
                   sp.chunking_version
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
              AND sp.application_id = :app_id
              AND s.status = 'active'
              AND s.is_withdrawn IS FALSE
              AND sv.version = s.current_version
              AND sv.processing_state = 'chunked'
            ORDER BY sp.id
            """
        ),
        {"ws_id": workspace_id, "app_id": application_id},
    ).all()

    parsed = [_row_to_mapping(r) for r in rows]
    expected_dim = int(getattr(embedding_client, "dimensions", DEFAULT_EMBEDDING_DIMENSIONS))
    model_name = str(getattr(embedding_client, "model_name", "fake-b04-384"))

    if not parsed:
        return EmbeddingIndexResult(
            workspace_id=workspace_id,
            application_id=application_id,
            embedding_model=model_name,
            embedding_dimensions=expected_dim,
            index_version=index_version,
            indexed_count=0,
            activated=False,
        )

    texts: list[str] = []
    for item in parsed:
        txt = str(item["redacted_text"])
        assert_safe_redacted_passage_text(txt)
        actual_sha = hashlib.sha256(txt.encode("utf-8")).hexdigest()
        expected_sha = str(item["text_sha256"])
        if actual_sha != expected_sha:
            raise UnredactedEmbeddingError(
                f"Passage {item['id']} text_sha256 mismatch ({actual_sha} != {expected_sha})"
            )
        texts.append(txt)

    # Generate ALL vectors BEFORE mutating database rows so provider failure cannot partial-flip active index.
    all_vectors: list[tuple[float, ...]] = []
    step = max(1, int(batch_size))
    for start in range(0, len(texts), step):
        batch = texts[start : start + step]
        batch_res = embedding_client.embed_texts(batch)
        if batch_res.dimensions != expected_dim:
            raise ValueError(
                f"Embedding dimension mismatch: expected {expected_dim}, got {batch_res.dimensions}"
            )
        if len(batch_res.vectors) != len(batch):
            raise ValueError("Embedding client returned mismatched vector count")
        all_vectors.extend(batch_res.vectors)

    # Keep the insert and active-index switch in one savepoint. The caller still
    # owns the outer transaction and decides when it becomes visible; this
    # savepoint ensures a caught database error cannot leave partial rows in
    # that outer transaction.
    with conn.begin_nested():
        for item, vec in zip(parsed, all_vectors):
            prep_ver = (
                f"{item.get('extraction_version') or 'b03.extract.v1'}+"
                f"{item.get('redaction_version') or 'b03.redact.v1'}+"
                f"{item.get('chunking_version') or 'b03.chunk.v1'}"
            )
            vec_lit = format_pgvector_literal(vec, expected_dim=expected_dim)
            conn.execute(
                text(
                    """
                INSERT INTO public.passage_embeddings (
                    workspace_id,
                    job_id,
                    source_id,
                    source_version_id,
                    application_id,
                    passage_id,
                    embedding_model,
                    embedding_dimensions,
                    preprocessing_version,
                    index_version,
                    is_active,
                    redacted_text_sha256,
                    embedding
                )
                VALUES (
                    :ws_id,
                    :job_id,
                    :src_id,
                    :sv_id,
                    :app_id,
                    :pas_id,
                    :model,
                    :dims,
                    :prep_ver,
                    :idx_ver,
                    false,
                    :sha,
                    CAST(:emb AS public.vector(384))
                )
                ON CONFLICT (workspace_id, passage_id, embedding_model, preprocessing_version, index_version)
                DO UPDATE SET
                    embedding = EXCLUDED.embedding,
                    redacted_text_sha256 = EXCLUDED.redacted_text_sha256
                    """
                ),
                {
                    "ws_id": workspace_id,
                    "job_id": item["job_id"],
                    "src_id": item["source_id"],
                    "sv_id": item["source_version_id"],
                    "app_id": application_id,
                    "pas_id": item["id"],
                    "model": model_name,
                    "dims": expected_dim,
                    "prep_ver": prep_ver,
                    "idx_ver": index_version,
                    "sha": item["text_sha256"],
                    "emb": vec_lit,
                },
            )

        if activate:
            conn.execute(
                text(
                    """
                UPDATE public.passage_embeddings
                SET is_active = false
                WHERE workspace_id = :ws_id
                  AND application_id = :app_id
                  AND embedding_model = :model
                  AND is_active IS TRUE
                    """
                ),
                {
                    "ws_id": workspace_id,
                    "app_id": application_id,
                    "model": model_name,
                    "idx_ver": index_version,
                },
            )
            conn.execute(
                text(
                    """
                UPDATE public.passage_embeddings
                SET is_active = true
                WHERE workspace_id = :ws_id
                  AND application_id = :app_id
                  AND embedding_model = :model
                  AND index_version = :idx_ver
                  AND EXISTS (
                      SELECT 1
                      FROM public.source_passages sp
                      JOIN public.sources s
                        ON s.workspace_id = sp.workspace_id
                       AND s.job_id = sp.job_id
                       AND s.id = sp.source_id
                      JOIN public.source_versions sv
                        ON sv.workspace_id = sp.workspace_id
                       AND sv.job_id = sp.job_id
                       AND sv.id = sp.source_version_id
                      WHERE sp.workspace_id = passage_embeddings.workspace_id
                        AND sp.job_id = passage_embeddings.job_id
                        AND sp.id = passage_embeddings.passage_id
                        AND sp.application_id = passage_embeddings.application_id
                        AND s.status = 'active'
                        AND s.is_withdrawn IS FALSE
                        AND sv.version = s.current_version
                        AND sv.processing_state = 'chunked'
                        AND passage_embeddings.source_id = sp.source_id
                        AND passage_embeddings.source_version_id = sp.source_version_id
                        AND passage_embeddings.preprocessing_version =
                            COALESCE(sv.extraction_version, 'b03.extract.v1') || '+' ||
                            COALESCE(sv.redaction_version, 'b03.redact.v1') || '+' ||
                            COALESCE(sp.chunking_version, 'b03.chunk.v1')
                        AND passage_embeddings.redacted_text_sha256 = sp.text_sha256
                  )
                    """
                ),
                {
                    "ws_id": workspace_id,
                    "app_id": application_id,
                    "model": model_name,
                    "idx_ver": index_version,
                },
            )

    return EmbeddingIndexResult(
        workspace_id=workspace_id,
        application_id=application_id,
        embedding_model=model_name,
        embedding_dimensions=expected_dim,
        index_version=index_version,
        indexed_count=len(parsed),
        activated=bool(activate),
    )


__all__ = [
    "EmbeddingIndexResult",
    "UnredactedEmbeddingError",
    "assert_safe_redacted_passage_text",
    "format_pgvector_literal",
    "index_application_passages",
]
