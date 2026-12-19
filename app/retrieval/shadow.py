"""Disabled-by-default shadow retrieval runner for VERA B04 (`app/retrieval/shadow.py`).

Runs strictly alongside existing scoring/evaluation without modifying `score_candidate`,
official candidate ranks, verdicts, or exported report shapes.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from app.config import Settings
from app.retrieval.contracts import (
    EmbeddingClient,
    RetrievalQuery,
    RetrievalScope,
    ShadowRetrievalTrace,
)
from app.retrieval.embeddings import get_embedding_client
from app.retrieval.fusion import hybrid_retrieve_postgres_scoped, hybrid_retrieve_scoped


def is_shadow_retrieval_active(settings: Settings) -> bool:
    """Shadow retrieval runs ONLY when both `retrieval_enabled` and `retrieval_shadow_mode` are True."""

    return bool(settings.retrieval_enabled and settings.retrieval_shadow_mode)


def serialize_shadow_trace(trace: ShadowRetrievalTrace) -> dict[str, object]:
    """Return a compact, zero-passage-text evaluation record for run metadata."""

    return {
        "status": "completed",
        "trace_id": trace.trace_id,
        "workspace_id": str(trace.workspace_id),
        "job_id": str(trace.job_id),
        "application_budgets": dict(trace.application_budgets),
        "selected_passage_ids_by_application": {
            app_id: [
                {
                    "passage_id": str(item.fused.candidate.passage_id),
                    "source_id": str(item.fused.candidate.source_id),
                    "source_version_id": str(item.fused.candidate.source_version_id),
                    "rrf_score": item.fused.rrf_score,
                    "lexical_rank": item.fused.lexical_rank,
                    "vector_rank": item.fused.vector_rank,
                    "neighbor_passage_ids": [str(neighbor.passage_id) for neighbor in item.neighbors],
                }
                for item in selected
            ]
            for app_id, selected in trace.selected_by_application.items()
        },
        "lexical_count": trace.lexical_count,
        "vector_count": trace.vector_count,
        "duration_ms": trace.duration_ms,
        "estimated_cost_usd": trace.estimated_cost_usd,
        "embedding_model": trace.embedding_model,
        "index_version": trace.index_version,
    }


def run_shadow_retrieval(
    settings: Settings,
    *,
    scope: Optional[RetrievalScope],
    query: RetrievalQuery,
    passages: Sequence[Mapping[str, Any]],
    embedding_records: Sequence[Mapping[str, Any]],
    embedding_client: Optional[EmbeddingClient] = None,
    index_version: str = "b04.idx.v1",
    trace_id: Optional[str] = None,
) -> Optional[ShadowRetrievalTrace]:
    """Execute B04 hybrid retrieval in isolated shadow mode, returning None when disabled."""

    if not is_shadow_retrieval_active(settings):
        return None
    if scope is None:
        return None

    client = embedding_client or get_embedding_client(settings)
    return hybrid_retrieve_scoped(
        scope=scope,
        query=query,
        passages=passages,
        embedding_records=embedding_records,
        embedding_client=client,
        rrf_k=settings.retrieval_rrf_k,
        lexical_top_k=settings.retrieval_lexical_k,
        vector_top_k=settings.retrieval_vector_k,
        budget_per_app=settings.retrieval_budget_per_app,
        index_version=index_version,
        trace_id=trace_id,
    )


def run_shadow_retrieval_postgres(
    settings: Settings,
    *,
    conn: Any,
    scope: Optional[RetrievalScope],
    query: RetrievalQuery,
    embedding_client: Optional[EmbeddingClient] = None,
    index_version: str = "b04.idx.v1",
    trace_id: Optional[str] = None,
) -> Optional[ShadowRetrievalTrace]:
    """Execute PostgreSQL shadow retrieval inside caller-bound auth/RLS context."""

    if not is_shadow_retrieval_active(settings) or scope is None:
        return None
    client = embedding_client or get_embedding_client(settings)
    return hybrid_retrieve_postgres_scoped(
        conn,
        scope=scope,
        query=query,
        embedding_client=client,
        rrf_k=settings.retrieval_rrf_k,
        lexical_top_k=settings.retrieval_lexical_k,
        vector_top_k=settings.retrieval_vector_k,
        budget_per_app=settings.retrieval_budget_per_app,
        index_version=index_version,
        trace_id=trace_id,
    )


__all__ = [
    "is_shadow_retrieval_active",
    "run_shadow_retrieval",
    "run_shadow_retrieval_postgres",
    "serialize_shadow_trace",
]
