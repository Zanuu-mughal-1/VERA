"""Typed B04 retrieval contracts, scope descriptors, and embedding interfaces."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional, Protocol, Sequence, Tuple, runtime_checkable

from app.tools.ontology import aliases_for

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_+./-]*")


@dataclass(frozen=True)
class RetrievalScope:
    """Server-resolved, pre-ranking authorization scope for retrieval."""

    workspace_id: uuid.UUID
    job_id: uuid.UUID
    job_version_id: Optional[uuid.UUID]
    application_ids: Tuple[uuid.UUID, ...]
    source_ids: Tuple[uuid.UUID, ...]
    source_version_ids: Tuple[uuid.UUID, ...]
    actor_user_id: uuid.UUID
    permission_revision: int
    is_restricted: bool = True


@dataclass(frozen=True)
class RetrievalQuery:
    """Retrieval query derived from approved requirements, aliases, and question text."""

    query_text: str
    requirement_id: Optional[str] = None
    skill: Optional[str] = None
    aliases: Tuple[str, ...] = ()

    def expanded_terms(self) -> Tuple[str, ...]:
        """Return deduplicated normalized phrases and tokens without raw candidate PII."""
        phrases: list[str] = []
        seen: set[str] = set()

        def _add(val: str) -> None:
            clean = " ".join((val or "").strip().lower().split())
            if clean and clean not in seen:
                seen.add(clean)
                phrases.append(clean)

        _add(self.query_text)
        if self.skill:
            _add(self.skill)
            for onto_alias in aliases_for(self.skill):
                _add(onto_alias)
        for alias in self.aliases:
            _add(alias)
        for tok in _TOKEN_RE.findall((self.query_text or "").lower()):
            if len(tok) >= 2:
                _add(tok)
        return tuple(phrases)


@dataclass(frozen=True)
class ScoredCandidate:
    """Single passage hit returned by lexical or dense retrieval within authorized scope."""

    passage_id: uuid.UUID
    workspace_id: uuid.UUID
    job_id: uuid.UUID
    application_id: uuid.UUID
    source_id: uuid.UUID
    source_version_id: uuid.UUID
    source_kind: str
    source_version: int
    chunking_version: str
    passage_index: int
    char_start: int
    char_end: int
    redacted_text: str
    text_sha256: str
    score: float
    rank: int
    retriever: str  # "lexical" | "vector"
    page_number: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    paragraph_start: Optional[int] = None
    paragraph_end: Optional[int] = None
    heading_path: Optional[str] = None
    section_kind: str = "general"
    section_title: Optional[str] = None


@dataclass(frozen=True)
class FusedCandidate:
    """Passage candidate merged across rankers via Reciprocal Rank Fusion."""

    candidate: ScoredCandidate
    rrf_score: float
    lexical_rank: Optional[int] = None
    vector_rank: Optional[int] = None
    lexical_score: Optional[float] = None
    vector_score: Optional[float] = None


@dataclass(frozen=True)
class SelectedPassage:
    """Final budgeted passage selection with optional neighboring boundary context."""

    fused: FusedCandidate
    neighbors: Tuple[ScoredCandidate, ...] = ()
    contains_negation: bool = False
    context_expanded: bool = False


@dataclass(frozen=True)
class ShadowRetrievalTrace:
    """Isolated shadow evaluation output — never alters official matcher scores or verdicts."""

    trace_id: str
    workspace_id: uuid.UUID
    job_id: uuid.UUID
    application_budgets: Mapping[str, int]
    selected_by_application: Mapping[str, Tuple[SelectedPassage, ...]]
    lexical_count: int
    vector_count: int
    duration_ms: float
    estimated_cost_usd: float
    embedding_model: Optional[str] = None
    index_version: Optional[str] = None
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class EmbeddingBatchResult:
    """Normalized embedding vectors plus model, token, and cost telemetry."""

    vectors: Tuple[Tuple[float, ...], ...]
    model_name: str
    dimensions: int
    total_tokens: int
    estimated_cost_usd: float


@runtime_checkable
class EmbeddingClient(Protocol):
    """Pluggable embedding client interface keeping model calls decoupled and testable."""

    model_name: str
    dimensions: int

    def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatchResult: ...

    def embed_query(self, query_text: str) -> Tuple[float, ...]: ...
