"""B03 Data Foundation: restricted source object storage, relational models, and persistence repositories."""

from __future__ import annotations

from app.storage.embeddings import (
    EmbeddingIndexResult,
    UnredactedEmbeddingError,
    assert_safe_redacted_passage_text,
    format_pgvector_literal,
    index_application_passages,
)
from app.storage.models import B04Base, PassageEmbedding, PgVectorType
from app.storage.models import B03Base, Source, SourcePassage, SourcePurgeTask, SourceVersion
from app.storage.object_store import (
    SourceImmutabilityError,
    SourceIntegrityError,
    SourceStorageError,
    build_source_object_key,
    get_source_storage_root,
    purge_source_object,
    read_verified_source_object,
    write_immutable_source_object,
)

__all__ = [
    "B03Base",
    "Source",
    "SourceVersion",
    "SourcePassage",
    "SourcePurgeTask",
    "SourceStorageError",
    "SourceImmutabilityError",
    "SourceIntegrityError",
    "build_source_object_key",
    "get_source_storage_root",
    "write_immutable_source_object",
    "read_verified_source_object",
    "purge_source_object",
    "B04Base",
    "EmbeddingIndexResult",
    "PassageEmbedding",
    "PgVectorType",
    "UnredactedEmbeddingError",
    "assert_safe_redacted_passage_text",
    "format_pgvector_literal",
    "index_application_passages",
]
