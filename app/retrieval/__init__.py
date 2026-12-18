"""B03 Data Foundation: format-aware preparation, pre-indexing redaction, chunking, and exact locators.

Excludes B04 search/vector/fusion/eval and B05 AI claim verification / Ask VERA.
"""

from __future__ import annotations

from app.retrieval.chunker import (
    CHUNKING_VERSION,
    ChunkCandidate,
    chunk_prepared_source,
    highlight_passage_in_source,
)
from app.retrieval.prep import (
    EXTRACTION_VERSION,
    REDACTION_VERSION,
    PreparedSegment,
    PreparedSource,
    prepare_source_document,
)

__all__ = [
    "EXTRACTION_VERSION",
    "REDACTION_VERSION",
    "CHUNKING_VERSION",
    "PreparedSegment",
    "PreparedSource",
    "ChunkCandidate",
    "prepare_source_document",
    "chunk_prepared_source",
    "highlight_passage_in_source",
]
