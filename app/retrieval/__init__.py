"""B03 preparation/chunking & B04 scoped hybrid retrieval package.

Excludes B05 AI claim verification / Ask VERA (`/questions`, `/citations/`).
"""

from __future__ import annotations

from app.retrieval.benchmark import RetrievalBenchmarkReport, run_retrieval_benchmark
from app.retrieval.chunker import (
    CHUNKING_VERSION,
    ChunkCandidate,
    chunk_prepared_source,
    highlight_passage_in_source,
)
from app.retrieval.contracts import (
    EmbeddingBatchResult,
    EmbeddingClient,
    FusedCandidate,
    RetrievalQuery,
    RetrievalScope,
    ScoredCandidate,
    SelectedPassage,
    ShadowRetrievalTrace,
)
from app.retrieval.embeddings import (
    DEFAULT_EMBEDDING_DIMENSIONS,
    DeterministicFakeEmbeddingClient,
    EmbeddingProviderError,
    OpenAIEmbeddingClient,
    cosine_similarity,
    get_embedding_client,
)
from app.retrieval.eval import EvalRecallReport, evaluate_recall_at_6
from app.retrieval.fusion import (
    deduplicate_overlapping_spans,
    has_date_boundary_cue,
    has_negation_cue,
    hybrid_retrieve_scoped,
    hybrid_retrieve_postgres_scoped,
    reciprocal_rank_fusion,
    select_diverse_top_k,
)
from app.retrieval.lexical import (
    build_postgres_tsquery_text,
    expand_lexical_terms,
    search_lexical_memory,
    search_lexical_postgres,
)
from app.retrieval.prep import (
    EXTRACTION_VERSION,
    REDACTION_VERSION,
    PreparedSegment,
    PreparedSource,
    prepare_source_document,
)
from app.retrieval.scope import RetrievalScopeError, resolve_authorized_retrieval_scope
from app.retrieval.shadow import (
    is_shadow_retrieval_active,
    run_shadow_retrieval,
    run_shadow_retrieval_postgres,
)
from app.retrieval.vector import search_vector_memory, search_vector_postgres

__all__ = [
    "EXTRACTION_VERSION",
    "REDACTION_VERSION",
    "CHUNKING_VERSION",
    "DEFAULT_EMBEDDING_DIMENSIONS",
    "PreparedSegment",
    "PreparedSource",
    "ChunkCandidate",
    "prepare_source_document",
    "chunk_prepared_source",
    "highlight_passage_in_source",
    "RetrievalScope",
    "RetrievalScopeError",
    "resolve_authorized_retrieval_scope",
    "RetrievalQuery",
    "ScoredCandidate",
    "FusedCandidate",
    "SelectedPassage",
    "ShadowRetrievalTrace",
    "EmbeddingBatchResult",
    "EmbeddingClient",
    "EmbeddingProviderError",
    "DeterministicFakeEmbeddingClient",
    "OpenAIEmbeddingClient",
    "cosine_similarity",
    "get_embedding_client",
    "expand_lexical_terms",
    "build_postgres_tsquery_text",
    "search_lexical_memory",
    "search_lexical_postgres",
    "search_vector_memory",
    "search_vector_postgres",
    "reciprocal_rank_fusion",
    "deduplicate_overlapping_spans",
    "select_diverse_top_k",
    "hybrid_retrieve_scoped",
    "hybrid_retrieve_postgres_scoped",
    "has_negation_cue",
    "has_date_boundary_cue",
    "is_shadow_retrieval_active",
    "run_shadow_retrieval",
    "run_shadow_retrieval_postgres",
    "EvalRecallReport",
    "evaluate_recall_at_6",
    "RetrievalBenchmarkReport",
    "run_retrieval_benchmark",
]
