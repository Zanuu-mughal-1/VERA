"""B03/B04 persistence models, restricted source object storage, and embedding repository (`app/storage`)."""

from __future__ import annotations

from app.storage.embeddings import (
    EmbeddingIndexResult,
    UnredactedEmbeddingError,
    assert_safe_redacted_passage_text,
    format_pgvector_literal,
    index_application_passages,
)
from app.storage.models import (
    B03Base,
    B04Base,
    PassageEmbedding,
    PgVectorType,
    Source,
    SourcePassage,
    SourcePurgeTask,
    SourceVersion,
)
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
    "B04Base",
    "EmbeddingIndexResult",
    "PassageEmbedding",
    "PgVectorType",
    "Source",
    "SourceImmutabilityError",
    "SourceIntegrityError",
    "SourcePassage",
    "SourcePurgeTask",
    "SourceStorageError",
    "SourceVersion",
    "UnredactedEmbeddingError",
    "assert_safe_redacted_passage_text",
    "build_source_object_key",
    "format_pgvector_literal",
    "get_source_storage_root",
    "index_application_passages",
    "purge_source_object",
    "read_verified_source_object",
    "write_immutable_source_object",
]
