"""SQLAlchemy 2.0 ORM models for VERA B02 (15 tables across vera_security and public).

Data-minimization invariant:
Zero raw resumes, RawContact PII (name, email, phone, location), redacted resume text,
verbatim evidence quotes, or RAG/pgvector columns exist anywhere in this schema.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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


NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# ---------------------------------------------------------------------------
# vera_security schema (2 tables — isolated from public and vera_app runtime)
# ---------------------------------------------------------------------------


class AuthLoginAttempt(Base):
    __tablename__ = "auth_login_attempts"
    __table_args__ = (
        CheckConstraint("scope IN ('ip', 'account')", name="scope_valid"),
        CheckConstraint("failed_count >= 0", name="failed_count_non_negative"),
        UniqueConstraint("bucket_key_hmac", "scope", name="uq_auth_login_attempts_bucket_scope"),
        Index("ix_auth_login_attempts_updated_at", "updated_at"),
        {"schema": "vera_security"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    bucket_key_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    first_failed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (
        CheckConstraint("session_token_hash ~ '^[0-9a-f]{64}$'", name="token_hash_hex64"),
        ForeignKeyConstraint(
            ["active_workspace_id", "user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_user_sessions_active_membership",
            ondelete="RESTRICT",
            match="SIMPLE",
        ),
        Index("ix_user_sessions_user_id", "user_id"),
        Index("ix_user_sessions_expires_at", "expires_at"),
        {"schema": "vera_security"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    active_workspace_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.workspaces.id", ondelete="SET NULL"),
        nullable=True,
    )
    session_token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("pg_catalog.now() + interval '8 hours'"),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# public schema (13 domain tables — 12 workspace-scoped FORCE RLS + users)
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    __table_args__ = ({"schema": "public"},)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("permission_revision >= 1", name="permission_revision_positive"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    permission_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class WorkspaceMembership(Base):
    __tablename__ = "workspace_memberships"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'admin', 'recruiter', 'hiring_manager', 'interviewer', 'viewer')",
            name="role_valid",
        ),
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_memberships_ws_user"),
        Index("ix_workspace_memberships_user_id", "user_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'paused', 'closed', 'archived')", name="status_valid"),
        CheckConstraint("current_version >= 1", name="current_version_positive"),
        UniqueConstraint("workspace_id", "id", name="uq_jobs_ws_id"),
        Index("ix_jobs_workspace_id", "workspace_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'open'"))
    is_restricted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    current_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class JobVersion(Base):
    __tablename__ = "job_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("status IN ('draft', 'approved')", name="status_valid"),
        CheckConstraint(
            "(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) "
            "OR (status = 'approved' AND approved_by IS NOT NULL AND approved_at IS NOT NULL)",
            name="approval_fields_consistent",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_job_versions_ws_job",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "job_id", "version", name="uq_job_versions_ws_job_version"),
        UniqueConstraint("workspace_id", "id", name="uq_job_versions_ws_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'draft'"))
    role_title: Mapped[str] = mapped_column(String(255), nullable=False)
    seniority: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    minimum_experience_years: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    responsibilities_json: Mapped[List[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    requirements_json: Mapped[List[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    jd_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class JobGrant(Base):
    __tablename__ = "job_grants"
    __table_args__ = (
        CheckConstraint(
            "job_role IN ('job_recruiter', 'hiring_manager', 'interviewer', 'job_viewer')",
            name="job_role_valid",
        ),
        CheckConstraint(
            "NOT (job_role = 'interviewer' AND can_export = true)",
            name="interviewer_cannot_export",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_job_grants_ws_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_job_grants_ws_member",
            ondelete="CASCADE",
        ),
        UniqueConstraint("workspace_id", "job_id", "user_id", name="uq_job_grants_ws_job_user"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_role: Mapped[str] = mapped_column(String(32), nullable=False)
    can_export: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    granted_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class Candidate(Base):
    __tablename__ = "candidates"
    __table_args__ = (
        CheckConstraint(
            "external_ref_hmac IS NULL OR external_ref_hmac ~ '^[0-9a-f]{64}$'",
            name="external_ref_hmac_hex64",
        ),
        UniqueConstraint("workspace_id", "id", name="uq_candidates_ws_id"),
        UniqueConstraint("workspace_id", "synthetic_label", name="uq_candidates_ws_label"),
        Index(
            "uq_candidates_ws_ext_ref_hmac",
            "workspace_id",
            "external_ref_hmac",
            unique=True,
            postgresql_where=text("external_ref_hmac IS NOT NULL"),
        ),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    synthetic_label: Mapped[str] = mapped_column(String(64), nullable=False)
    external_ref_hmac: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('submitted', 'screened', 'shortlisted', 'interviewing', 'offer', 'hired', 'rejected', 'withdrawn')",
            name="stage_valid",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_applications_ws_job",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "candidate_id"],
            ["public.candidates.workspace_id", "public.candidates.id"],
            name="fk_applications_ws_candidate",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "owner_user_id"],
            ["public.workspace_memberships.workspace_id", "public.workspace_memberships.user_id"],
            name="fk_applications_ws_owner_member",
            ondelete="SET NULL",
            match="SIMPLE",
        ),
        UniqueConstraint("workspace_id", "job_id", "candidate_id", name="uq_applications_ws_job_cand"),
        UniqueConstraint("workspace_id", "id", name="uq_applications_ws_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'submitted'"))
    owner_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    display_label: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint("request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fp_hex64"),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'partial', 'failed')",
            name="status_valid",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_id"],
            ["public.jobs.workspace_id", "public.jobs.id"],
            name="fk_evaluation_runs_ws_job",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "job_version_id"],
            ["public.job_versions.workspace_id", "public.job_versions.id"],
            name="fk_evaluation_runs_ws_job_version",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "workspace_id", "job_version_id", "idempotency_key", name="uq_eval_runs_ws_jv_idempotency"
        ),
        UniqueConstraint("workspace_id", "id", name="uq_eval_runs_ws_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    triggered_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    config_snapshot_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'queued'"))
    total_submitted: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    total_reviewed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class EvaluationTask(Base):
    __tablename__ = "evaluation_tasks"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'claimed', 'completed', 'failed')",
            name="state_valid",
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        CheckConstraint("lease_generation >= 0", name="lease_generation_non_negative"),
        ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["public.evaluation_runs.workspace_id", "public.evaluation_runs.id"],
            name="fk_evaluation_tasks_ws_run",
            ondelete="CASCADE",
        ),
        Index("ix_evaluation_tasks_claim_scan", "state", "lease_expires_at"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    lease_generation: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    claim_token: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class RunCandidate(Base):
    __tablename__ = "run_candidates"
    __table_args__ = (
        CheckConstraint("candidate_label ~ '^CAND-[0-9]{3,}$'", name="candidate_label_format"),
        CheckConstraint(
            "status IN ('ranked', 'needs_attention', 'failed')",
            name="status_valid",
        ),
        CheckConstraint("rank IS NULL OR rank >= 1", name="rank_positive"),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('Strong Match', 'Moderate Match', 'Weak Match', 'Disqualified')",
            name="verdict_valid",
        ),
        CheckConstraint(
            "(status = 'ranked' AND rank IS NOT NULL AND score IS NOT NULL) "
            "OR (status IN ('needs_attention', 'failed') AND rank IS NULL)",
            name="rank_matches_status",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "run_id"],
            ["public.evaluation_runs.workspace_id", "public.evaluation_runs.id"],
            name="fk_run_candidates_ws_run",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "application_id"],
            ["public.applications.workspace_id", "public.applications.id"],
            name="fk_run_candidates_ws_app",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "run_id", "application_id", name="uq_run_candidates_ws_run_app"),
        UniqueConstraint("workspace_id", "run_id", "candidate_label", name="uq_run_candidates_ws_run_lbl"),
        UniqueConstraint("workspace_id", "id", name="uq_run_candidates_ws_id"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_label: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'ranked'"))
    rank: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verdict: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    breakdown_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    flag_kinds_json: Mapped[List[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class RunCandidateMatch(Base):
    __tablename__ = "run_candidate_matches"
    __table_args__ = (
        CheckConstraint(
            "strength IN ('NOT_FOUND', 'MENTIONED', 'PROJECT_EVIDENCE', 'PROFESSIONAL_EVIDENCE', 'STRONG_PRODUCTION_EVIDENCE')",
            name="strength_valid",
        ),
        CheckConstraint(
            "source IS NULL OR source IN ('resume', 'github', 'portfolio', 'linkedin')",
            name="source_valid",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "run_candidate_id"],
            ["public.run_candidates.workspace_id", "public.run_candidates.id"],
            name="fk_run_candidate_matches_ws_rc",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "workspace_id",
            "run_candidate_id",
            "requirement_id",
            name="uq_run_candidate_matches_ws_rc_req",
        ),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requirement_id: Mapped[str] = mapped_column(String(128), nullable=False)
    skill: Mapped[str] = mapped_column(String(200), nullable=False)
    strength: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    years_claimed: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_workspace_created", "workspace_id", "created_at"),
        {"schema": "public"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("extensions.gen_random_uuid()")
    )
    workspace_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.workspaces.id", ondelete="RESTRICT"),
        nullable=True,
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("public.users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("pg_catalog.now()")
    )
