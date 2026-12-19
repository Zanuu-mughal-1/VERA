"""SQLAlchemy metadata for VERA B03 Data Foundation (`B03Base`).

Kept separate from B02's 15-table `app.db.models.Base` so B02 baseline schema tests
remain intact while enforcing composite `(workspace_id, job_id)` foreign keys and
zero-PII / zero-vector schema invariants.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.db.models import NAMING_CONVENTION


class B03Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Source(B03Base):
    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('resume', 'github', 'portfolio', 'linkedin', 'other_external')",
            name="kind_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'withdrawn', 'revoked', 'purged')",
            name="status_valid",
        ),
        CheckConstraint("current_version >= 0", name="current_version_non_negative"),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "application_id"],
            ["public.applications.workspace_id", "public.applications.job_id", "public.applications.id"],
            name="fk_sources_ws_job_app",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "application_id", "kind", "source_key", name="uq_sources_ws_app_kind_key"),
        UniqueConstraint("workspace_id", "job_id", "id", name="uq_sources_ws_job_id"),
        UniqueConstraint(
            "workspace_id", "job_id", "id", "application_id", name="uq_sources_ws_job_id_app"
        ),
        UniqueConstraint("workspace_id", "id", name="uq_sources_ws_id"),
        Index("ix_sources_ws_app_status", "workspace_id", "application_id", "status"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    source_key: Mapped[str] = mapped_column(String(128), nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'active'"))
    is_withdrawn: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("public.users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class SourceVersion(B03Base):
    __tablename__ = "source_versions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('resume', 'github', 'portfolio', 'linkedin', 'other_external')",
            name="kind_valid",
        ),
        CheckConstraint(
            "processing_state IN ('registered', 'prepared', 'chunked', 'needs_attention', 'failed', 'purged')",
            name="processing_state_valid",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("byte_size >= 0", name="byte_size_non_negative"),
        CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256_hex64"),
        CheckConstraint(
            "redacted_text_sha256 IS NULL OR redacted_text_sha256 ~ '^[0-9a-f]{64}$'",
            name="redacted_sha256_hex64",
        ),
        CheckConstraint(
            "origin_ref_hmac IS NULL OR origin_ref_hmac ~ '^[0-9a-f]{64}$'",
            name="origin_ref_hmac_hex64",
        ),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id"],
            ["public.sources.workspace_id", "public.sources.job_id", "public.sources.id"],
            name="fk_source_versions_ws_job_src",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id", "application_id"],
            [
                "public.sources.workspace_id",
                "public.sources.job_id",
                "public.sources.id",
                "public.sources.application_id",
            ],
            name="fk_source_versions_ws_job_src_app",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "source_id", "version", name="uq_source_versions_ws_src_ver"),
        UniqueConstraint(
            "workspace_id", "source_id", "content_sha256", name="uq_source_versions_ws_src_sha"
        ),
        UniqueConstraint("workspace_id", "job_id", "id", name="uq_source_versions_ws_job_id"),
        UniqueConstraint(
            "workspace_id",
            "job_id",
            "id",
            "source_id",
            "application_id",
            name="uq_source_versions_ws_job_id_src_app",
        ),
        UniqueConstraint("workspace_id", "id", name="uq_source_versions_ws_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    object_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    origin_ref_hmac: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    retention_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    extraction_version: Mapped[str] = mapped_column(String(64), nullable=False)
    redaction_version: Mapped[str] = mapped_column(String(64), nullable=False)
    chunking_version: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_state: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'registered'")
    )
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    redacted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    redacted_text_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    location_map_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    source_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class SourcePassage(B03Base):
    __tablename__ = "source_passages"
    __table_args__ = (
        CheckConstraint("passage_index >= 0", name="passage_index_non_negative"),
        CheckConstraint("char_start >= 0", name="char_start_non_negative"),
        CheckConstraint("char_end > char_start", name="char_range_non_empty"),
        CheckConstraint("token_count >= 1", name="token_count_positive"),
        CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name="text_sha256_hex64"),
        CheckConstraint("page_number IS NULL OR page_number >= 1", name="page_number_positive"),
        CheckConstraint("page_start IS NULL OR page_start >= 1", name="page_start_positive"),
        CheckConstraint(
            "page_end IS NULL OR (page_start IS NOT NULL AND page_end >= page_start)",
            name="page_range_valid",
        ),
        CheckConstraint("paragraph_start IS NULL OR paragraph_start >= 0", name="paragraph_start_non_negative"),
        CheckConstraint(
            "paragraph_end IS NULL OR (paragraph_start IS NOT NULL AND paragraph_end >= paragraph_start)",
            name="paragraph_range_valid",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_version_id"],
            [
                "public.source_versions.workspace_id",
                "public.source_versions.job_id",
                "public.source_versions.id",
            ],
            name="fk_source_passages_ws_job_sv",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_version_id", "source_id", "application_id"],
            [
                "public.source_versions.workspace_id",
                "public.source_versions.job_id",
                "public.source_versions.id",
                "public.source_versions.source_id",
                "public.source_versions.application_id",
            ],
            name="fk_source_passages_ws_job_sv_src_app",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "workspace_id",
            "job_id",
            "id",
            "source_id",
            "source_version_id",
            "application_id",
            name="uq_source_passages_ws_job_id_src_sv_app",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "chunking_version",
            "passage_index",
            name="uq_source_passages_ws_sv_chunk_idx",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_version_id",
            "chunking_version",
            "char_start",
            "char_end",
            name="uq_source_passages_ws_sv_chunk_span",
        ),
        Index("ix_source_passages_ws_app", "workspace_id", "application_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    redaction_version: Mapped[str] = mapped_column(String(64), nullable=False)
    chunking_version: Mapped[str] = mapped_column(String(64), nullable=False)
    passage_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    section_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    redacted_text: Mapped[str] = mapped_column(Text, nullable=False)
    text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    page_start: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    page_end: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    paragraph_start: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    paragraph_end: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    heading_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    locator_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class SourcePurgeTask(B03Base):
    __tablename__ = "source_purge_tasks"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'claimed', 'completed', 'failed')",
            name="state_valid",
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        CheckConstraint("lease_generation >= 0", name="lease_generation_non_negative"),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id"],
            ["public.sources.workspace_id", "public.sources.job_id", "public.sources.id"],
            name="fk_source_purge_tasks_ws_job_src",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_id",
            "idempotency_key",
            name="uq_source_purge_tasks_ws_src_idem",
        ),
        Index("ix_source_purge_tasks_claim_scan", "state", "lease_expires_at"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requested_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("public.users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str] = mapped_column(String(128), nullable=False, server_default=text("'source_deleted'"))
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    lease_generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    claim_token: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_objects_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    purged_passages_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    purged_versions_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class PgVectorType(UserDefinedType):
    """Minimal SQLAlchemy column type mapping to PostgreSQL `public.vector(dims)`."""

    cache_ok = True

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = int(dimensions)

    def get_col_spec(self, **kw: Any) -> str:
        return f"public.vector({self.dimensions})"


class B04Base(DeclarativeBase):
    """Separate SQLAlchemy metadata for VERA B04 retrieval tables (`public.passage_embeddings`)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class PassageEmbedding(B04Base):
    __tablename__ = "passage_embeddings"
    __table_args__ = (
        CheckConstraint("embedding_dimensions = 384", name="embedding_dimensions_fixed"),
        CheckConstraint("length(trim(embedding_model)) > 0", name="embedding_model_nonempty"),
        CheckConstraint("length(trim(preprocessing_version)) > 0", name="preprocessing_version_nonempty"),
        CheckConstraint("length(trim(index_version)) > 0", name="index_version_nonempty"),
        CheckConstraint("redacted_text_sha256 ~ '^[0-9a-f]{64}$'", name="redacted_sha_hex"),
        ForeignKeyConstraint(
            ["workspace_id", "job_id", "source_id"],
            ["public.sources.workspace_id", "public.sources.job_id", "public.sources.id"],
            name="fk_passage_embeddings_ws_job_src",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "workspace_id",
                "job_id",
                "passage_id",
                "source_id",
                "source_version_id",
                "application_id",
            ],
            [
                "public.source_passages.workspace_id",
                "public.source_passages.job_id",
                "public.source_passages.id",
                "public.source_passages.source_id",
                "public.source_passages.source_version_id",
                "public.source_passages.application_id",
            ],
            name="fk_passage_embeddings_ws_job_passage",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "workspace_id",
            "passage_id",
            "embedding_model",
            "preprocessing_version",
            "index_version",
            name="uq_passage_embeddings_ws_pas_model_prep_idx",
        ),
        Index(
            "ix_passage_embeddings_ws_app_active",
            "workspace_id",
            "application_id",
            "is_active",
            "embedding_model",
            "index_version",
        ),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    passage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    embedding_dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    preprocessing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    index_version: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    redacted_text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[Any] = mapped_column(PgVectorType(384), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
