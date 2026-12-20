"""B02-T8 Idempotent Synthetic Multi-Workspace Seeder (scripts/seed_b02_synthetic.py).

Seeds two isolated synthetic workspaces covering all B02 roles (`owner`, `admin`, `recruiter`,
`hiring_manager`, `interviewer`, `viewer`), restricted (`is_restricted=true`) & open jobs,
draft + approved `job_versions`, explicit `job_grants` (with `can_export` true/false and no
grant for `alpha-admin` on restricted Job A1), durable `candidates` + multi-job `applications`,
and synthetic `evaluation_runs` / `evaluation_tasks` / `run_candidates` / `run_candidate_matches`.

Database Safety Rules:
- Default (`--target test`) strictly requires `TEST_DATABASE_ADMIN_URL` and `TEST_DATABASE_URL`
  pointing to a database whose name ends with `_test` (`^.*_test$`).
- Explicit `--target dev` strictly requires `DATABASE_ADMIN_URL` and `DATABASE_URL` pointing to
  the exact database `vera_dev`.
- Never silently falls back between test, dev, migration, or runtime credentials.
- Refuses production databases, `SUPERUSER`, `BYPASSRLS`, and `SET ROLE vera_admin`.
- Zero real PII, zero raw resumes, zero verbatim quotes, zero RAG/pgvector/Ask VERA scope.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import secrets
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auth.rbac import normalize_job_grant, record_audit_event  # noqa: E402
from app.config import Settings, get_settings  # noqa: E402
from app.db.session import bind_rls_context  # noqa: E402
from app.services.persistence import (  # noqa: E402
    PersistedCandidateItem,
    PersistedMatchItem,
    RunPersistencePayload,
    approve_job_version,
    claim_next_task,
    commit_task_results,
    create_draft_version,
    create_idempotent_evaluation_run,
    create_job,
    derive_external_ref_hmac,
    upsert_candidate_and_application,
)
from scripts.bootstrap_b02 import BootstrapError, assert_operator_session  # noqa: E402
from scripts.provision_user_b02 import assign_workspace_member, create_workspace, provision_user  # noqa: E402

logger = logging.getLogger(__name__)

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")
EXACT_DEV_DB_NAME = "vera_dev"
ALLOWED_TARGETS = frozenset({"test", "dev"})
DEFAULT_SEED_PREFIX = "b02-synth"
DEFAULT_SEED_BCRYPT_COST = 4


class SeederSafetyError(RuntimeError):
    """Raised when seeder DB targets, role privileges, or config invariants fail closed."""


@dataclass
class _EntityCounter:
    created: int = 0
    reused: int = 0
    skipped: int = 0
    failed: int = 0

    def as_dict(self) -> Dict[str, int]:
        return {
            "created": self.created,
            "reused": self.reused,
            "skipped": self.skipped,
            "failed": self.failed,
        }


@dataclass(frozen=True)
class SeedSummary:
    database_name: str
    target: str
    prefix: str
    counts: Dict[str, Dict[str, int]]
    totals: Dict[str, int]
    workspaces: Dict[str, uuid.UUID]
    users: Dict[str, uuid.UUID]
    jobs: Dict[str, uuid.UUID]
    job_versions: Dict[str, uuid.UUID]
    candidates: Dict[str, uuid.UUID]
    applications: Dict[str, uuid.UUID]
    runs: Dict[str, uuid.UUID]
    tasks: Dict[str, uuid.UUID]


def _extract_db_name(url: str, *, label: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        raise SeederSafetyError(f"{label} must be a valid SQLAlchemy PostgreSQL connection URL.")
    if parsed.scheme != "postgresql" and not parsed.scheme.startswith("postgresql+"):
        raise SeederSafetyError(f"{label} must use a PostgreSQL driver scheme, got {parsed.scheme!r}.")
    db_name = parsed.path.lstrip("/")
    if not db_name or "/" in db_name:
        raise SeederSafetyError(f"{label} must specify a valid single database name.")
    return db_name


def resolve_seeder_database_urls(
    *,
    target: str = "test",
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, str]:
    """Resolve `(admin_url, app_url)` strictly for `test` (`^.*_test$`) or explicit `dev` (`vera_dev`)."""
    clean_target = (target or "").strip().lower()
    if clean_target not in ALLOWED_TARGETS:
        raise SeederSafetyError(f"Unsupported seeder target {target!r}; allowed: 'test', 'dev'.")

    source = env
    if source is None:
        load_dotenv()
        source = os.environ

    if clean_target == "test":
        admin_url = (source.get("TEST_DATABASE_ADMIN_URL") or "").strip()
        app_url = (source.get("TEST_DATABASE_URL") or "").strip()
        if not admin_url or not app_url:
            raise SeederSafetyError(
                "TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL are required for default/test seeding "
                "(no fallback to DATABASE_ADMIN_URL or DATABASE_URL)."
            )
        for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
            forbidden_val = (source.get(forbidden_key) or "").strip()
            if forbidden_val and admin_url == forbidden_val:
                raise SeederSafetyError(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}.")
            if forbidden_val and app_url == forbidden_val:
                raise SeederSafetyError(f"TEST_DATABASE_URL must not alias {forbidden_key}.")

        admin_db = _extract_db_name(admin_url, label="TEST_DATABASE_ADMIN_URL")
        app_db = _extract_db_name(app_url, label="TEST_DATABASE_URL")
        if not TEST_DB_SUFFIX_RE.match(admin_db):
            raise SeederSafetyError(f"Refusing test seeding on non-_test database: {admin_db!r}")
        if not TEST_DB_SUFFIX_RE.match(app_db):
            raise SeederSafetyError(f"Refusing test seeding on non-_test database: {app_db!r}")
        if admin_db != app_db:
            raise SeederSafetyError(
                f"TEST_DATABASE_ADMIN_URL ({admin_db!r}) and TEST_DATABASE_URL ({app_db!r}) must target the same database."
            )
        return admin_url, app_url

    # Explicit target == "dev"
    admin_url = (source.get("DATABASE_ADMIN_URL") or "").strip()
    app_url = (source.get("DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        raise SeederSafetyError(
            "DATABASE_ADMIN_URL and DATABASE_URL are required for explicit '--target dev' seeding."
        )
    for forbidden_key in ("TEST_DATABASE_ADMIN_URL", "TEST_DATABASE_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (source.get(forbidden_key) or "").strip()
        if forbidden_val and admin_url == forbidden_val:
            raise SeederSafetyError(f"DATABASE_ADMIN_URL must not alias {forbidden_key}.")
        if forbidden_val and app_url == forbidden_val:
            raise SeederSafetyError(f"DATABASE_URL must not alias {forbidden_key}.")

    admin_db = _extract_db_name(admin_url, label="DATABASE_ADMIN_URL")
    app_db = _extract_db_name(app_url, label="DATABASE_URL")
    if admin_db != EXACT_DEV_DB_NAME or app_db != EXACT_DEV_DB_NAME:
        raise SeederSafetyError(
            f"Refusing '--target dev' seeding unless both URLs target exact 'vera_dev' "
            f"(got admin={admin_db!r}, app={app_db!r})."
        )
    return admin_url, app_url


def _verify_live_targets(admin_engine: Engine, app_engine: Engine, *, target: str) -> str:
    with admin_engine.connect() as conn:
        try:
            assert_operator_session(conn, allow_test_admin=(target == "test"))
        except BootstrapError as exc:
            raise SeederSafetyError(str(exc)) from exc
        admin_db, app_has_usage = conn.execute(
            text(
                "SELECT pg_catalog.current_database(), "
                "pg_catalog.has_schema_privilege('vera_app', 'public', 'USAGE')"
            )
        ).one()
        if not app_has_usage:
            raise SeederSafetyError(
                f"Database {admin_db!r} lacks migration 0002 privileges for vera_app; upgrade Alembic to head first."
            )

    with app_engine.connect() as conn:
        sess_user, is_super, is_bypass, app_db = conn.execute(
            text(
                """
                SELECT session_user,
                       (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user),
                       (SELECT rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = session_user),
                       pg_catalog.current_database()
                """
            )
        ).one()
        if sess_user != "vera_app":
            raise SeederSafetyError(f"Seeder runtime connection must execute as 'vera_app', got {sess_user!r}.")
        if is_super or is_bypass:
            raise SeederSafetyError("Seeder runtime role must not hold SUPERUSER or BYPASSRLS.")

    if admin_db != app_db:
        raise SeederSafetyError(f"Admin ({admin_db!r}) and app ({app_db!r}) connections target different databases.")
    if target == "test" and not TEST_DB_SUFFIX_RE.match(admin_db):
        raise SeederSafetyError(f"Live database {admin_db!r} does not end with '_test'.")
    if target == "dev" and admin_db != EXACT_DEV_DB_NAME:
        raise SeederSafetyError(f"Live database {admin_db!r} is not exact 'vera_dev'.")
    return admin_db


def _ensure_workspace(
    conn: Any,
    *,
    slug: str,
    name: str,
    counter: _EntityCounter,
) -> uuid.UUID:
    existing = conn.execute(
        text("SELECT id FROM public.workspaces WHERE slug = :slug"),
        {"slug": slug},
    ).scalar_one_or_none()
    if existing is not None:
        counter.reused += 1
        return existing
    ws_id = create_workspace(conn, slug=slug, name=name)
    counter.created += 1
    return ws_id


def _ensure_user(
    conn: Any,
    *,
    email: str,
    password: str,
    bcrypt_cost: int,
    counter: _EntityCounter,
) -> uuid.UUID:
    existing = conn.execute(
        text("SELECT id FROM public.users WHERE pg_catalog.lower(email) = :email"),
        {"email": email.strip().lower()},
    ).scalar_one_or_none()
    if existing is not None:
        counter.reused += 1
        return existing
    uid = provision_user(conn, email=email, password=password, bcrypt_cost=bcrypt_cost)
    counter.created += 1
    return uid


def _ensure_membership(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    counter: _EntityCounter,
) -> None:
    row = conn.execute(
        text(
            "SELECT role, is_active FROM public.workspace_memberships "
            "WHERE workspace_id = :ws_id AND user_id = :uid"
        ),
        {"ws_id": workspace_id, "uid": user_id},
    ).one_or_none()
    if row is not None and str(row[0]) == role and bool(row[1]) is True:
        counter.reused += 1
        return
    assign_workspace_member(conn, workspace_id=workspace_id, user_id=user_id, role=role, is_active=True)
    counter.created += 1


def _ensure_job(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    creator_user_id: uuid.UUID,
    title: str,
    role_title: str,
    requirements: List[Dict[str, Any]],
    responsibilities: List[str],
    is_restricted: bool,
    job_counter: _EntityCounter,
    ver_counter: _EntityCounter,
    grant_counter: _EntityCounter,
) -> Tuple[uuid.UUID, uuid.UUID]:
    existing = conn.execute(
        text(
            "SELECT j.id, v.id FROM public.jobs j "
            "JOIN public.job_versions v ON v.workspace_id = j.workspace_id AND v.job_id = j.id AND v.version = 1 "
            "WHERE j.workspace_id = :ws_id AND j.title = :title "
            "ORDER BY j.created_at ASC LIMIT 1"
        ),
        {"ws_id": workspace_id, "title": title},
    ).one_or_none()
    if existing is not None:
        job_counter.reused += 1
        return existing[0], existing[1]

    created = create_job(
        conn,
        workspace_id=workspace_id,
        creator_user_id=creator_user_id,
        title=title,
        role_title=role_title,
        responsibilities=responsibilities,
        requirements=requirements,
        seniority="senior",
        minimum_experience_years=4.0,
        location="Remote",
        is_restricted=is_restricted,
        creator_job_role="hiring_manager",
        creator_can_export=True,
    )
    job_counter.created += 1
    ver_counter.created += 1
    grant_counter.created += 1
    return created.job_id, created.job_version_id


def _ensure_approved_v1(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    v1_id: uuid.UUID,
    approver_user_id: uuid.UUID,
    ver_counter: _EntityCounter,
) -> uuid.UUID:
    status = conn.execute(
        text(
            "SELECT status FROM public.job_versions "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND id = :jv_id"
        ),
        {"ws_id": workspace_id, "job_id": job_id, "jv_id": v1_id},
    ).scalar_one()
    if str(status) == "approved":
        ver_counter.reused += 1
        return v1_id

    approve_job_version(
        conn,
        workspace_id=workspace_id,
        job_id=job_id,
        approver_user_id=approver_user_id,
        expected_version=1,
        job_version_id=v1_id,
    )
    return v1_id


def _ensure_draft_v2(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    role_title: str,
    requirements: List[Dict[str, Any]],
    responsibilities: List[str],
    actor_user_id: uuid.UUID,
    ver_counter: _EntityCounter,
) -> uuid.UUID:
    existing_v2 = conn.execute(
        text(
            "SELECT id FROM public.job_versions "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND version = 2"
        ),
        {"ws_id": workspace_id, "job_id": job_id},
    ).scalar_one_or_none()
    if existing_v2 is not None:
        ver_counter.reused += 1
        return existing_v2

    draft = create_draft_version(
        conn,
        workspace_id=workspace_id,
        job_id=job_id,
        role_title=role_title,
        expected_version=1,
        responsibilities=responsibilities,
        requirements=requirements,
        seniority="senior",
        minimum_experience_years=5.0,
        location="Remote",
        actor_user_id=actor_user_id,
    )
    ver_counter.created += 1
    return draft.job_version_id


def _ensure_job_grant(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    job_role: str,
    can_export: bool,
    granted_by: uuid.UUID,
    counter: _EntityCounter,
) -> None:
    norm_role, norm_export = normalize_job_grant(job_role, can_export)
    existing = conn.execute(
        text(
            "SELECT job_role, can_export FROM public.job_grants "
            "WHERE workspace_id = :ws_id AND job_id = :job_id AND user_id = :uid"
        ),
        {"ws_id": workspace_id, "job_id": job_id, "uid": user_id},
    ).one_or_none()
    if existing is not None and str(existing[0]) == norm_role and bool(existing[1]) == norm_export:
        counter.reused += 1
        return

    conn.execute(
        text(
            """
            INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role, can_export, granted_by)
            VALUES (:ws_id, :job_id, :uid, :jrole, :can_exp, :gb)
            ON CONFLICT (workspace_id, job_id, user_id)
            DO UPDATE SET job_role = EXCLUDED.job_role,
                          can_export = EXCLUDED.can_export,
                          granted_by = EXCLUDED.granted_by,
                          updated_at = pg_catalog.now()
            """
        ),
        {
            "ws_id": workspace_id,
            "job_id": job_id,
            "uid": user_id,
            "jrole": norm_role,
            "can_exp": norm_export,
            "gb": granted_by,
        },
    )
    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=granted_by,
        action="job_grant.upserted",
        resource_type="job_grant",
        resource_id=str(user_id),
        metadata={"job_id": str(job_id), "job_role": norm_role, "can_export": norm_export, "target_user_id": str(user_id)},
    )
    counter.created += 1


def _ensure_candidate_and_app(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    ext_ref: str,
    display_label: str,
    owner_user_id: uuid.UUID,
    settings: Settings,
    cand_counter: _EntityCounter,
    app_counter: _EntityCounter,
) -> Tuple[uuid.UUID, uuid.UUID]:
    ext_hmac = derive_external_ref_hmac(ext_ref, settings)
    existing_cand = conn.execute(
        text(
            "SELECT id FROM public.candidates "
            "WHERE workspace_id = :ws_id AND external_ref_hmac = :ext"
        ),
        {"ws_id": workspace_id, "ext": ext_hmac},
    ).scalar_one_or_none()
    existing_app = None
    if existing_cand is not None:
        existing_app = conn.execute(
            text(
                "SELECT id FROM public.applications "
                "WHERE workspace_id = :ws_id AND job_id = :job_id AND candidate_id = :cid"
            ),
            {"ws_id": workspace_id, "job_id": job_id, "cid": existing_cand},
        ).scalar_one_or_none()

    cand_id, app_id = upsert_candidate_and_application(
        conn,
        workspace_id=workspace_id,
        job_id=job_id,
        synthetic_label=f"SYN-{ext_hmac[:16]}",
        display_label=display_label,
        external_ref_hmac=ext_hmac,
        owner_user_id=owner_user_id,
    )
    if existing_cand is None:
        cand_counter.created += 1
    else:
        cand_counter.reused += 1
    if existing_app is None:
        app_counter.created += 1
    else:
        app_counter.reused += 1
    return cand_id, app_id


def _ensure_seeded_run(
    app_engine: Engine,
    *,
    actor_user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    job_version_id: uuid.UUID,
    idempotency_key: str,
    file_hashes: List[str],
    payload: RunPersistencePayload,
    run_counter: _EntityCounter,
    task_counter: _EntityCounter,
) -> Tuple[uuid.UUID, uuid.UUID]:
    with app_engine.begin() as conn:
        bind_rls_context(conn, user_id=actor_user_id, workspace_id=workspace_id)
        run_res = create_idempotent_evaluation_run(
            conn,
            workspace_id=workspace_id,
            job_id=job_id,
            job_version_id=job_version_id,
            triggered_by=actor_user_id,
            idempotency_key=idempotency_key,
            provider="mock",
            model="mock-heuristic",
            enrich=False,
            top_n=10,
            file_hashes=file_hashes,
            trace_id=f"tr_seed_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:12]}",
            total_submitted=len(file_hashes),
            config_snapshot={"provider": "mock", "model": "mock-heuristic", "enrich": False, "top_n": 10},
        )
        if run_res.created:
            run_counter.created += 1
        else:
            run_counter.reused += 1

        task_state = conn.execute(
            text("SELECT state FROM public.evaluation_tasks WHERE workspace_id = :ws_id AND id = :tid"),
            {"ws_id": workspace_id, "tid": run_res.task_id},
        ).scalar_one()

    if str(task_state) == "completed":
        task_counter.skipped += 1
        return run_res.run_id, run_res.task_id

    if str(task_state) == "failed":
        task_counter.failed += 1
        return run_res.run_id, run_res.task_id

    # Claim and commit results via fenced persistence workflow targeting the exact task_id.
    with app_engine.begin() as conn:
        bind_rls_context(conn, user_id=actor_user_id, workspace_id=workspace_id)
        claimed = claim_next_task(
            conn,
            worker_id="b02-t8-synthetic-seeder",
            lease_seconds=60.0,
            workspace_id=workspace_id,
            task_id=run_res.task_id,
        )
    if claimed is None or claimed.task_id != run_res.task_id:
        raise SeederSafetyError(
            f"Unable to claim seeded evaluation task {run_res.task_id} for run {run_res.run_id} (state={task_state!r})."
        )

    commit_task_results(
        app_engine,
        actor_user_id=actor_user_id,
        workspace_id=workspace_id,
        task_id=claimed.task_id,
        claim_token=claimed.claim_token,
        lease_generation=claimed.lease_generation,
        payload=payload,
    )
    task_counter.created += 1
    return run_res.run_id, run_res.task_id


def seed_synthetic_data(
    admin_engine: Engine,
    app_engine: Engine,
    *,
    target: str = "test",
    prefix: str = DEFAULT_SEED_PREFIX,
    seed_password: Optional[str] = None,
    settings: Optional[Settings] = None,
    bcrypt_cost: int = DEFAULT_SEED_BCRYPT_COST,
) -> SeedSummary:
    """Idempotently seed 2 isolated synthetic workspaces, roles, jobs, versions, apps, and runs."""
    clean_target = (target or "").strip().lower()
    if clean_target not in ALLOWED_TARGETS:
        raise SeederSafetyError(f"Unsupported seeder target {target!r}.")

    clean_prefix = re.sub(r"[^a-z0-9-]+", "-", (prefix or "").strip().lower()).strip("-")
    if not clean_prefix:
        raise SeederSafetyError("prefix must contain alphanumeric characters.")

    eff_settings = settings or get_settings()
    if not (eff_settings.rate_limit_hmac_key or "").strip():
        raise SeederSafetyError("RATE_LIMIT_HMAC_KEY is required for keyed synthetic external_ref_hmac derivation.")

    db_name = _verify_live_targets(admin_engine, app_engine, target=clean_target)
    eff_password = seed_password or f"Synth!{secrets.token_urlsafe(18)}"

    ws_c = _EntityCounter()
    user_c = _EntityCounter()
    mem_c = _EntityCounter()
    job_c = _EntityCounter()
    ver_c = _EntityCounter()
    grant_c = _EntityCounter()
    cand_c = _EntityCounter()
    app_c = _EntityCounter()
    run_c = _EntityCounter()
    task_c = _EntityCounter()

    ws_a_slug = f"{clean_prefix}-alpha"
    ws_b_slug = f"{clean_prefix}-beta"
    user_specs = {
        "alpha_owner": (f"{clean_prefix}-alpha-owner@synthetic.vera.invalid", "alpha", "owner"),
        "alpha_admin": (f"{clean_prefix}-alpha-admin@synthetic.vera.invalid", "alpha", "admin"),
        "alpha_recruiter": (f"{clean_prefix}-alpha-recruiter@synthetic.vera.invalid", "alpha", "recruiter"),
        "alpha_hm": (f"{clean_prefix}-alpha-hm@synthetic.vera.invalid", "alpha", "hiring_manager"),
        "alpha_interviewer": (f"{clean_prefix}-alpha-interviewer@synthetic.vera.invalid", "alpha", "interviewer"),
        "alpha_viewer": (f"{clean_prefix}-alpha-viewer@synthetic.vera.invalid", "alpha", "viewer"),
        "beta_owner": (f"{clean_prefix}-beta-owner@synthetic.vera.invalid", "beta", "owner"),
        "beta_viewer": (f"{clean_prefix}-beta-viewer@synthetic.vera.invalid", "beta", "viewer"),
    }

    users: Dict[str, uuid.UUID] = {}
    with admin_engine.begin() as conn:
        assert_operator_session(conn, allow_test_admin=(clean_target == "test"))
        ws_a_id = _ensure_workspace(conn, slug=ws_a_slug, name="VERA Synthetic Alpha Workspace", counter=ws_c)
        ws_b_id = _ensure_workspace(conn, slug=ws_b_slug, name="VERA Synthetic Beta Workspace", counter=ws_c)
        workspaces = {"alpha": ws_a_id, "beta": ws_b_id}

        for u_key, (email, ws_key, role) in user_specs.items():
            uid = _ensure_user(conn, email=email, password=eff_password, bcrypt_cost=bcrypt_cost, counter=user_c)
            users[u_key] = uid
            _ensure_membership(conn, workspace_id=workspaces[ws_key], user_id=uid, role=role, counter=mem_c)

    # Seed jobs, versions, grants, candidates, and applications as runtime `vera_app` under FORCE RLS.
    alpha_reqs = [
        {"id": "req_python", "skill": "Python", "kind": "must_have", "weight": 15, "aliases": ["py"]},
        {"id": "req_pg", "skill": "PostgreSQL", "kind": "must_have", "weight": 15, "aliases": ["postgres"]},
        {"id": "req_docker", "skill": "Docker", "kind": "nice_to_have", "weight": 5, "aliases": ["containers"]},
    ]
    beta_reqs = [
        {"id": "req_sql", "skill": "SQL", "kind": "must_have", "weight": 15, "aliases": ["postgres"]},
    ]

    with app_engine.begin() as conn:
        bind_rls_context(conn, user_id=users["alpha_owner"], workspace_id=ws_a_id)
        job_a1_id, job_a1_v1 = _ensure_job(
            conn,
            workspace_id=ws_a_id,
            creator_user_id=users["alpha_owner"],
            title=f"{clean_prefix}: Synthetic Backend Engineer",
            role_title="Synthetic Backend Engineer",
            requirements=alpha_reqs,
            responsibilities=["Build workspace-isolated APIs and persistence"],
            is_restricted=True,
            job_counter=job_c,
            ver_counter=ver_c,
            grant_counter=grant_c,
        )
        _ensure_approved_v1(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a1_id,
            v1_id=job_a1_v1,
            approver_user_id=users["alpha_owner"],
            ver_counter=ver_c,
        )
        job_a1_v2 = _ensure_draft_v2(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a1_id,
            role_title="Synthetic Backend Engineer v2",
            requirements=alpha_reqs,
            responsibilities=["Build workspace-isolated APIs and persistence", "Lead code reviews"],
            actor_user_id=users["alpha_owner"],
            ver_counter=ver_c,
        )

        # Grant roles on restricted Job A1 (deliberately OMIT alpha_admin to verify T01 non-disclosure)
        for u_key, j_role, c_exp in (
            ("alpha_owner", "hiring_manager", True),
            ("alpha_hm", "hiring_manager", True),
            ("alpha_recruiter", "job_recruiter", False),
            ("alpha_interviewer", "interviewer", False),
            ("alpha_viewer", "job_viewer", True),
        ):
            _ensure_job_grant(
                conn,
                workspace_id=ws_a_id,
                job_id=job_a1_id,
                user_id=users[u_key],
                job_role=j_role,
                can_export=c_exp,
                granted_by=users["alpha_owner"],
                counter=grant_c,
            )

        job_a2_id, job_a2_v1 = _ensure_job(
            conn,
            workspace_id=ws_a_id,
            creator_user_id=users["alpha_owner"],
            title=f"{clean_prefix}: Synthetic Platform SRE",
            role_title="Synthetic Platform SRE",
            requirements=alpha_reqs,
            responsibilities=["Operate synthetic container workloads"],
            is_restricted=False,
            job_counter=job_c,
            ver_counter=ver_c,
            grant_counter=grant_c,
        )
        _ensure_approved_v1(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a2_id,
            v1_id=job_a2_v1,
            approver_user_id=users["alpha_owner"],
            ver_counter=ver_c,
        )

        cand_shared, app_a1_1 = _ensure_candidate_and_app(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a1_id,
            ext_ref=f"{clean_prefix}-CAND-001",
            display_label="CAND-001",
            owner_user_id=users["alpha_owner"],
            settings=eff_settings,
            cand_counter=cand_c,
            app_counter=app_c,
        )
        cand_shared_b, app_a2_1 = _ensure_candidate_and_app(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a2_id,
            ext_ref=f"{clean_prefix}-CAND-001",
            display_label="CAND-001",
            owner_user_id=users["alpha_owner"],
            settings=eff_settings,
            cand_counter=cand_c,
            app_counter=app_c,
        )
        assert cand_shared == cand_shared_b and app_a1_1 != app_a2_1

        cand_a2, app_a1_2 = _ensure_candidate_and_app(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a1_id,
            ext_ref=f"{clean_prefix}-CAND-002",
            display_label="CAND-002",
            owner_user_id=users["alpha_recruiter"],
            settings=eff_settings,
            cand_counter=cand_c,
            app_counter=app_c,
        )
        cand_scanned, app_a1_3 = _ensure_candidate_and_app(
            conn,
            workspace_id=ws_a_id,
            job_id=job_a1_id,
            ext_ref=f"{clean_prefix}-CAND-003",
            display_label="CAND-003",
            owner_user_id=users["alpha_recruiter"],
            settings=eff_settings,
            cand_counter=cand_c,
            app_counter=app_c,
        )

    # Workspace B entities under Beta Owner's RLS context
    with app_engine.begin() as conn:
        bind_rls_context(conn, user_id=users["beta_owner"], workspace_id=ws_b_id)
        job_b1_id, job_b1_v1 = _ensure_job(
            conn,
            workspace_id=ws_b_id,
            creator_user_id=users["beta_owner"],
            title=f"{clean_prefix}: Synthetic Data Analyst",
            role_title="Synthetic Data Analyst",
            requirements=beta_reqs,
            responsibilities=["Analyze synthetic cohort metrics"],
            is_restricted=True,
            job_counter=job_c,
            ver_counter=ver_c,
            grant_counter=grant_c,
        )
        _ensure_approved_v1(
            conn,
            workspace_id=ws_b_id,
            job_id=job_b1_id,
            v1_id=job_b1_v1,
            approver_user_id=users["beta_owner"],
            ver_counter=ver_c,
        )
        job_b1_v2 = _ensure_draft_v2(
            conn,
            workspace_id=ws_b_id,
            job_id=job_b1_id,
            role_title="Synthetic Data Analyst v2",
            requirements=beta_reqs,
            responsibilities=["Analyze synthetic cohort metrics", "Design dashboards"],
            actor_user_id=users["beta_owner"],
            ver_counter=ver_c,
        )
        _ensure_job_grant(
            conn,
            workspace_id=ws_b_id,
            job_id=job_b1_id,
            user_id=users["beta_viewer"],
            job_role="job_viewer",
            can_export=False,
            granted_by=users["beta_owner"],
            counter=grant_c,
        )
        cand_b1, app_b1_1 = _ensure_candidate_and_app(
            conn,
            workspace_id=ws_b_id,
            job_id=job_b1_id,
            ext_ref=f"{clean_prefix}-BETA-001",
            display_label="CAND-001",
            owner_user_id=users["beta_owner"],
            settings=eff_settings,
            cand_counter=cand_c,
            app_counter=app_c,
        )

    # Seed evaluation_runs & tasks one at a time cleanly per workspace so each commits before next.
    def _h(tag: str) -> str:
        return hashlib.sha256(f"{clean_prefix}:{tag}".encode("utf-8")).hexdigest()

    snap = {
        "provider": "mock",
        "model": "mock-heuristic",
        "weight_must_have": 70.0,
        "weight_nice_to_have": 10.0,
        "weight_experience": 15.0,
        "weight_external": 5.0,
        "enrich": False,
        "top_n": 10,
    }
    payload_a1 = RunPersistencePayload(
        run_status="partial",
        total_reviewed=2,
        failed_count=1,
        config_snapshot_json=snap,
        candidates=(
            PersistedCandidateItem(
                application_id=app_a1_1,
                candidate_label="CAND-001",
                status="ranked",
                rank=1,
                score=86.5,
                verdict="Strong Match",
                breakdown_json={
                    "must_have_coverage": 64.0,
                    "nice_to_have_coverage": 8.0,
                    "experience_fit": 12.0,
                    "external_evidence": 2.5,
                    "total": 86.5,
                },
                flag_kinds_json=[],
                error_code=None,
                matches=(
                    PersistedMatchItem("req_python", "Python", "STRONG_PRODUCTION_EVIDENCE", "resume", True, 5.0),
                    PersistedMatchItem("req_pg", "PostgreSQL", "PROFESSIONAL_EVIDENCE", "resume", True, 4.0),
                ),
            ),
            PersistedCandidateItem(
                application_id=app_a1_2,
                candidate_label="CAND-002",
                status="ranked",
                rank=2,
                score=62.0,
                verdict="Moderate Match",
                breakdown_json={
                    "must_have_coverage": 44.0,
                    "nice_to_have_coverage": 5.0,
                    "experience_fit": 10.0,
                    "external_evidence": 3.0,
                    "total": 62.0,
                },
                flag_kinds_json=[],
                error_code=None,
                matches=(
                    PersistedMatchItem("req_python", "Python", "PROFESSIONAL_EVIDENCE", "resume", True, 3.0),
                    PersistedMatchItem("req_pg", "PostgreSQL", "PROJECT_EVIDENCE", "github", False, None),
                ),
            ),
            PersistedCandidateItem(
                application_id=app_a1_3,
                candidate_label="CAND-003",
                status="needs_attention",
                rank=None,
                score=None,
                verdict=None,
                breakdown_json={},
                flag_kinds_json=[],
                error_code="ocr_required_or_short_text",
                matches=(),
            ),
        ),
    )
    run_a1_id, task_a1_id = _ensure_seeded_run(
        app_engine,
        actor_user_id=users["alpha_owner"],
        workspace_id=ws_a_id,
        job_id=job_a1_id,
        job_version_id=job_a1_v1,
        idempotency_key=f"{clean_prefix}-seed-run-a1",
        file_hashes=[_h("a1-c1"), _h("a1-c2"), _h("a1-c3")],
        payload=payload_a1,
        run_counter=run_c,
        task_counter=task_c,
    )

    payload_a2 = RunPersistencePayload(
        run_status="completed",
        total_reviewed=1,
        failed_count=0,
        config_snapshot_json=snap,
        candidates=(
            PersistedCandidateItem(
                application_id=app_a2_1,
                candidate_label="CAND-001",
                status="ranked",
                rank=1,
                score=78.0,
                verdict="Strong Match",
                breakdown_json={
                    "must_have_coverage": 58.0,
                    "nice_to_have_coverage": 6.0,
                    "experience_fit": 11.0,
                    "external_evidence": 3.0,
                    "total": 78.0,
                },
                flag_kinds_json=[],
                error_code=None,
                matches=(
                    PersistedMatchItem("req_python", "Python", "PROFESSIONAL_EVIDENCE", "resume", True, 4.0),
                    PersistedMatchItem("req_docker", "Docker", "PROJECT_EVIDENCE", "resume", True, 2.0),
                ),
            ),
        ),
    )
    run_a2_id, task_a2_id = _ensure_seeded_run(
        app_engine,
        actor_user_id=users["alpha_owner"],
        workspace_id=ws_a_id,
        job_id=job_a2_id,
        job_version_id=job_a2_v1,
        idempotency_key=f"{clean_prefix}-seed-run-a2",
        file_hashes=[_h("a2-c1")],
        payload=payload_a2,
        run_counter=run_c,
        task_counter=task_c,
    )

    payload_b1 = RunPersistencePayload(
        run_status="completed",
        total_reviewed=1,
        failed_count=0,
        config_snapshot_json=snap,
        candidates=(
            PersistedCandidateItem(
                application_id=app_b1_1,
                candidate_label="CAND-001",
                status="ranked",
                rank=1,
                score=81.0,
                verdict="Strong Match",
                breakdown_json={
                    "must_have_coverage": 60.0,
                    "nice_to_have_coverage": 7.0,
                    "experience_fit": 11.0,
                    "external_evidence": 3.0,
                    "total": 81.0,
                },
                flag_kinds_json=[],
                error_code=None,
                matches=(
                    PersistedMatchItem("req_sql", "SQL", "STRONG_PRODUCTION_EVIDENCE", "resume", True, 5.0),
                ),
            ),
        ),
    )
    run_b1_id, task_b1_id = _ensure_seeded_run(
        app_engine,
        actor_user_id=users["beta_owner"],
        workspace_id=ws_b_id,
        job_id=job_b1_id,
        job_version_id=job_b1_v1,
        idempotency_key=f"{clean_prefix}-seed-run-b1",
        file_hashes=[_h("b1-c1")],
        payload=payload_b1,
        run_counter=run_c,
        task_counter=task_c,
    )

    all_counters = {
        "workspaces": ws_c.as_dict(),
        "users": user_c.as_dict(),
        "memberships": mem_c.as_dict(),
        "jobs": job_c.as_dict(),
        "job_versions": ver_c.as_dict(),
        "job_grants": grant_c.as_dict(),
        "candidates": cand_c.as_dict(),
        "applications": app_c.as_dict(),
        "evaluation_runs": run_c.as_dict(),
        "evaluation_tasks": task_c.as_dict(),
    }
    totals = {
        "created": sum(c["created"] for c in all_counters.values()),
        "reused": sum(c["reused"] for c in all_counters.values()),
        "skipped": sum(c["skipped"] for c in all_counters.values()),
        "failed": sum(c["failed"] for c in all_counters.values()),
    }

    logger.info(
        "Synthetic seeder finished on %s (prefix=%s): created=%d reused=%d skipped=%d failed=%d",
        db_name,
        clean_prefix,
        totals["created"],
        totals["reused"],
        totals["skipped"],
        totals["failed"],
    )

    return SeedSummary(
        database_name=db_name,
        target=clean_target,
        prefix=clean_prefix,
        counts=all_counters,
        totals=totals,
        workspaces=workspaces,
        users=users,
        jobs={
            "alpha_restricted": job_a1_id,
            "alpha_open": job_a2_id,
            "beta_restricted": job_b1_id,
        },
        job_versions={
            "alpha_restricted_v1_approved": job_a1_v1,
            "alpha_restricted_v2_draft": job_a1_v2,
            "alpha_open_v1_approved": job_a2_v1,
            "beta_restricted_v1_approved": job_b1_v1,
            "beta_restricted_v2_draft": job_b1_v2,
        },
        candidates={
            "shared_multi_job": cand_shared,
            "alpha_cand_2": cand_a2,
            "alpha_scanned": cand_scanned,
            "beta_cand_1": cand_b1,
        },
        applications={
            "alpha_restricted_cand_1": app_a1_1,
            "alpha_open_cand_1": app_a2_1,
            "alpha_restricted_cand_2": app_a1_2,
            "alpha_restricted_scanned": app_a1_3,
            "beta_restricted_cand_1": app_b1_1,
        },
        runs={
            "alpha_restricted": run_a1_id,
            "alpha_open": run_a2_id,
            "beta_restricted": run_b1_id,
        },
        tasks={
            "alpha_restricted": task_a1_id,
            "alpha_open": task_a2_id,
            "beta_restricted": task_b1_id,
        },
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VERA B02 Synthetic Multi-Workspace Seeder.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--target",
        choices=("test", "dev"),
        default="test",
        help="Target environment ('test' uses TEST_DATABASE_* on *_test; 'dev' requires DATABASE_* on exact vera_dev).",
    )
    parser.add_argument(
        "--prefix",
        default=DEFAULT_SEED_PREFIX,
        help="Deterministic synthetic prefix for workspace slugs, fictional emails, and idempotency keys.",
    )
    parser.add_argument(
        "--password-env",
        default=None,
        help="Optional env var name holding password for newly created synthetic users (never pass secret in argv).",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = _build_parser().parse_args(argv)
    seed_pw: Optional[str] = None
    if args.password_env:
        seed_pw = os.environ.get(args.password_env, "")
        if not seed_pw:
            print(f"ERROR: Environment variable {args.password_env!r} is unset or empty.", file=sys.stderr)
            return 2

    try:
        admin_url, app_url = resolve_seeder_database_urls(target=args.target)
        admin_engine = create_engine(admin_url, pool_pre_ping=True)
        app_engine = create_engine(app_url, pool_pre_ping=True)
        try:
            summary = seed_synthetic_data(
                admin_engine,
                app_engine,
                target=args.target,
                prefix=args.prefix,
                seed_password=seed_pw,
            )
        finally:
            admin_engine.dispose()
            app_engine.dispose()
    except SeederSafetyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"Seeded {summary.database_name} (target={summary.target}, prefix={summary.prefix}): "
        f"created={summary.totals['created']}, reused={summary.totals['reused']}, "
        f"skipped={summary.totals['skipped']}, failed={summary.totals['failed']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
