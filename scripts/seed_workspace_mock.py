"""Idempotent mock data seeder for the existing Zanoo Square workspace in vera_dev.

Populates realistic, zero-PII recruiting data across jobs, job_versions, job_grants,
candidates, applications, evaluation_runs, evaluation_tasks, run_candidates,
run_candidate_matches, sources, source_versions, source_passages, recruiting_records,
and audit_logs while preserving the existing Data Engineer job and CAND-102 row.

Safety rules:
- Strictly targets exact database `vera_dev` on 127.0.0.1:55483 (configurable via PGPORT/PGHOST).
- Strictly targets existing workspace `a6c37ece-af1a-4144-a386-231fbe7a8fcf` (`Zanoo Square`)
  and owner `c4a1004b-9cb6-453f-874a-adef1ec4d645` (`2025ds57@student.uet.edu.pk`).
- Reads DB credentials from `$HOME/.local/share/vera-dev/{admin,app}` without ever printing them.
- Uses deterministic UUID5 IDs and `ON CONFLICT DO NOTHING` for idempotency.
- Verifies all scheduled interviews/calls are non-overlapping and visible under `vera_app` RLS.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine

SEED_NS = uuid.UUID("7f3b4a1e-8c2d-4f6a-9b5e-1d2c3a4b5e6f")
TARGET_DB = "vera_dev"
WORKSPACE_ID = uuid.UUID("a6c37ece-af1a-4144-a386-231fbe7a8fcf")
OWNER_USER_ID = uuid.UUID("c4a1004b-9cb6-453f-874a-adef1ec4d645")
EXISTING_JOB_ID = uuid.UUID("dd69a52f-bc10-4c58-9c96-1ed37324b2ba")
EXISTING_JOB_V1_ID = uuid.UUID("c49ff102-f67a-4130-a415-d5e8d1d37080")
EXISTING_APP_ID = uuid.UUID("67c8c6e8-e06d-431d-9262-6496fa3b4959")
EXISTING_CAND_ID = uuid.UUID("b949f67a-2519-4dc5-9261-f3abebf0e5cc")


def det_id(tag: str) -> uuid.UUID:
    return uuid.uuid5(SEED_NS, f"zanoo:{tag}")


def sha256_hex(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


def load_local_password(role_file: str) -> str:
    state_dir = Path.home() / ".local" / "share" / "vera-dev"
    pw_path = state_dir / role_file
    if not pw_path.is_file():
        raise RuntimeError(f"Credential file missing at {pw_path}")
    return pw_path.read_text(encoding="utf-8").strip()


def make_engine(username: str, pw_file: str) -> Engine:
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = int(os.environ.get("PGPORT", os.environ.get("VERA_LOCAL_PGPORT", "55483")))
    url = URL.create(
        drivername="postgresql+psycopg",
        username=username,
        password=load_local_password(pw_file),
        host=host,
        port=port,
        database=TARGET_DB,
    )
    return create_engine(url, future=True)


def compute_jd_sha256(role_title: str, reqs: List[Dict[str, Any]], resps: List[str]) -> str:
    payload = json.dumps(
        {"role_title": role_title, "requirements": reqs, "responsibilities": resps},
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_hex(payload)


def score_to_verdict(score: float) -> str:
    if score >= 80.0:
        return "Strong Match"
    if score >= 65.0:
        return "Moderate Match"
    if score >= 50.0:
        return "Weak Match"
    return "Disqualified"


def make_breakdown(score: float) -> Dict[str, float]:
    # Weights: must_have=70, nice_to_have=10, experience=15, external=5
    ratio = max(0.2, min(1.0, score / 100.0))
    must_have = round(min(70.0, score * 0.72), 1)
    nice_to_have = round(min(10.0, 10.0 * ratio * 0.95), 1)
    experience = round(min(15.0, 15.0 * ratio), 1)
    external = round(max(0.0, min(5.0, score - must_have - nice_to_have - experience)), 1)
    total = round(must_have + nice_to_have + experience + external, 1)
    drift = round(score - total, 1)
    must_have = round(max(0.0, min(70.0, must_have + drift)), 1)
    return {
        "must_have_coverage": must_have,
        "nice_to_have_coverage": nice_to_have,
        "experience_fit": experience,
        "external_evidence": external,
        "total": round(must_have + nice_to_have + experience + external, 1),
    }


def seed_all(admin_engine: Engine) -> Dict[str, int]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today_utc = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Pick today's 3 scheduled interview slots safely in the future on today's UTC date.
    # If late in the UTC day, offset safely within the day while keeping non-overlapping.
    base_hour = max(11, min(18, now.hour + 1))
    today_slots = [
        (today_utc + timedelta(hours=base_hour, minutes=0), today_utc + timedelta(hours=base_hour, minutes=45)),
        (today_utc + timedelta(hours=base_hour + 1, minutes=30), today_utc + timedelta(hours=base_hour + 2, minutes=15)),
        (today_utc + timedelta(hours=base_hour + 3, minutes=0), today_utc + timedelta(hours=base_hour + 3, minutes=45)),
    ]

    with admin_engine.begin() as conn:
        db_name = conn.execute(text("SELECT pg_catalog.current_database()")).scalar_one()
        if db_name != TARGET_DB:
            raise RuntimeError(f"Refusing to seed unexpected database: {db_name!r}")

        ws_row = conn.execute(
            text("SELECT id, name FROM public.workspaces WHERE id = :ws"),
            {"ws": WORKSPACE_ID},
        ).one_or_none()
        if not ws_row:
            raise RuntimeError(f"Workspace {WORKSPACE_ID} not found in {TARGET_DB}")

        user_row = conn.execute(
            text("SELECT id, email FROM public.users WHERE id = :uid"),
            {"uid": OWNER_USER_ID},
        ).one_or_none()
        if not user_row:
            raise RuntimeError(f"User {OWNER_USER_ID} not found in {TARGET_DB}")

        existing_app = conn.execute(
            text("SELECT id FROM public.applications WHERE id = :aid AND workspace_id = :ws"),
            {"aid": EXISTING_APP_ID, "ws": WORKSPACE_ID},
        ).one_or_none()
        if not existing_app:
            raise RuntimeError(f"Existing application CAND-102 ({EXISTING_APP_ID}) not found")

        # ------------------------------------------------------------------
        # 1. JOBS, JOB_VERSIONS, JOB_GRANTS (6 jobs total incl. Data Engineer)
        # ------------------------------------------------------------------
        # Ensure owner can test exports cleanly on existing Data Engineer job.
        conn.execute(
            text(
                """
                UPDATE public.job_grants
                SET can_export = true, updated_at = now()
                WHERE workspace_id = :ws AND job_id = :job AND user_id = :uid AND can_export = false
                """
            ),
            {"ws": WORKSPACE_ID, "job": EXISTING_JOB_ID, "uid": OWNER_USER_ID},
        )

        jobs_meta: Dict[str, Dict[str, Any]] = {
            "data_engineer": {
                "id": EXISTING_JOB_ID,
                "v1_id": EXISTING_JOB_V1_ID,
                "title": "Data Engineer",
                "status": "open",
                "is_restricted": True,
                "location": "Lahore,Punjab,Pakistan",
                "seniority": "senior",
                "requirements": [
                    {"id": "req_1", "kind": "must_have", "skill": "Data Lake , ETL , Data bricks", "weight": 10, "aliases": []},
                ],
                "existing": True,
            },
            "backend": {
                "id": det_id("job:backend"),
                "v1_id": det_id("jv:backend:1"),
                "v2_id": det_id("jv:backend:2"),
                "title": "Senior Backend Engineer",
                "role_title": "Senior Backend Engineer",
                "status": "open",
                "is_restricted": False,
                "location": "Lahore / Hybrid",
                "seniority": "senior",
                "min_years": 4.0,
                "days_ago": 62,
                "responsibilities": [
                    "Design and scale multi-tenant PostgreSQL and Python API services.",
                    "Lead reliability reviews, query tuning, and security hardening across services.",
                    "Mentor mid-level engineers and ship clean, observable backend modules.",
                ],
                "requirements": [
                    {"id": "req_py", "kind": "must_have", "skill": "Python", "weight": 15, "aliases": ["FastAPI", "Flask"]},
                    {"id": "req_pg", "kind": "must_have", "skill": "PostgreSQL", "weight": 15, "aliases": ["postgres", "SQL"]},
                    {"id": "req_api", "kind": "must_have", "skill": "Distributed APIs", "weight": 12, "aliases": ["REST", "microservices"]},
                    {"id": "req_k8s", "kind": "nice_to_have", "skill": "Docker & Kubernetes", "weight": 6, "aliases": ["containers"]},
                ],
                "draft_v2": {
                    "role_title": "Senior Backend Engineer (Platform)",
                    "responsibilities": [
                        "Design and scale multi-tenant PostgreSQL and Python API services.",
                        "Own platform observability, tracing, and latency SLOs.",
                        "Mentor engineers on RLS-safe database patterns and async workers.",
                    ],
                    "min_years": 5.0,
                    "days_ago": 4,
                },
            },
            "aiml": {
                "id": det_id("job:aiml"),
                "v1_id": det_id("jv:aiml:1"),
                "title": "AI / ML Engineer",
                "role_title": "AI / ML Engineer",
                "status": "open",
                "is_restricted": False,
                "location": "Remote (PKT)",
                "seniority": "mid-senior",
                "min_years": 3.0,
                "days_ago": 45,
                "responsibilities": [
                    "Build evaluation pipelines, retrieval workflows, and structured extraction models.",
                    "Benchmark latency, accuracy, and grounding quality across LLM providers.",
                    "Partner with backend engineers to deploy reproducible ML services.",
                ],
                "requirements": [
                    {"id": "req_ml_py", "kind": "must_have", "skill": "Python & PyTorch", "weight": 15, "aliases": ["pytorch", "scikit-learn"]},
                    {"id": "req_llm", "kind": "must_have", "skill": "LLM Evaluation & Retrieval", "weight": 15, "aliases": ["embeddings", "semantic search"]},
                    {"id": "req_mlops", "kind": "nice_to_have", "skill": "MLOps & Tracking", "weight": 6, "aliases": ["MLflow", "Docker"]},
                ],
            },
            "designer": {
                "id": det_id("job:designer"),
                "v1_id": det_id("jv:designer:1"),
                "title": "Product Designer",
                "role_title": "Product Designer",
                "status": "open",
                "is_restricted": True,
                "location": "Lahore, Pakistan",
                "seniority": "mid",
                "min_years": 3.0,
                "days_ago": 33,
                "responsibilities": [
                    "Own end-to-end UX flows for recruiting dashboards, pipelines, and review tooling.",
                    "Maintain an accessible design system with clear typography and responsive layouts.",
                    "Run usability sessions with hiring managers and iterate from feedback.",
                ],
                "requirements": [
                    {"id": "req_figma", "kind": "must_have", "skill": "Figma & Design Systems", "weight": 15, "aliases": ["prototyping"]},
                    {"id": "req_ux", "kind": "must_have", "skill": "UX Research & Flows", "weight": 14, "aliases": ["usability testing"]},
                    {"id": "req_a11y", "kind": "nice_to_have", "skill": "Accessibility & CSS", "weight": 6, "aliases": ["WCAG", "HTML"]},
                ],
            },
            "analyst": {
                "id": det_id("job:analyst"),
                "v1_id": det_id("jv:analyst:1"),
                "title": "Data Analyst",
                "role_title": "Data Analyst",
                "status": "paused",  # Valid jobs.status CHECK; v1 stays 'draft' awaiting approval
                "is_restricted": True,
                "location": "Islamabad / Hybrid",
                "seniority": "mid",
                "min_years": 2.0,
                "days_ago": 14,
                "v1_status": "draft",
                "responsibilities": [
                    "Analyze recruiting funnel conversion, time-to-hire, and cohort metrics.",
                    "Build executive dashboards and weekly KPI briefs for hiring teams.",
                ],
                "requirements": [
                    {"id": "req_sql", "kind": "must_have", "skill": "SQL Analytics", "weight": 15, "aliases": ["PostgreSQL", "BigQuery"]},
                    {"id": "req_bi", "kind": "must_have", "skill": "BI & Dashboards", "weight": 12, "aliases": ["Looker", "Power BI", "Tableau"]},
                    {"id": "req_stats", "kind": "nice_to_have", "skill": "Python / Statistics", "weight": 6, "aliases": ["pandas"]},
                ],
            },
            "devops": {
                "id": det_id("job:devops"),
                "v1_id": det_id("jv:devops:1"),
                "title": "DevOps Engineer",
                "role_title": "DevOps Engineer",
                "status": "closed",
                "is_restricted": False,
                "location": "Remote",
                "seniority": "senior",
                "min_years": 4.0,
                "days_ago": 145,
                "responsibilities": [
                    "Automate CI/CD pipelines, infrastructure-as-code, and container orchestration.",
                    "Manage backups, secrets rotation, and production incident response.",
                ],
                "requirements": [
                    {"id": "req_tf", "kind": "must_have", "skill": "Terraform & AWS", "weight": 15, "aliases": ["IaC", "cloud"]},
                    {"id": "req_ci", "kind": "must_have", "skill": "CI/CD & Docker", "weight": 14, "aliases": ["GitHub Actions", "Kubernetes"]},
                    {"id": "req_obs", "kind": "nice_to_have", "skill": "Prometheus & Grafana", "weight": 6, "aliases": ["observability"]},
                ],
            },
        }

        for key, jm in jobs_meta.items():
            if jm.get("existing"):
                continue
            created_at = now - timedelta(days=jm["days_ago"])
            updated_at = created_at + timedelta(days=min(jm["days_ago"], 3))
            conn.execute(
                text(
                    """
                    INSERT INTO public.jobs
                        (id, workspace_id, title, status, is_restricted, current_version, created_by, created_at, updated_at)
                    VALUES
                        (:id, :ws, :title, :status, :is_restricted, 1, :uid, :created_at, :updated_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "id": jm["id"],
                    "ws": WORKSPACE_ID,
                    "title": jm["title"],
                    "status": jm["status"],
                    "is_restricted": jm["is_restricted"],
                    "uid": OWNER_USER_ID,
                    "created_at": created_at,
                    "updated_at": updated_at,
                },
            )
            v1_status = jm.get("v1_status", "approved")
            jd_hash = compute_jd_sha256(jm["role_title"], jm["requirements"], jm["responsibilities"])
            conn.execute(
                text(
                    """
                    INSERT INTO public.job_versions
                        (id, workspace_id, job_id, version, status, role_title, seniority,
                         minimum_experience_years, location, responsibilities_json, requirements_json,
                         jd_sha256, approved_by, approved_at, created_at)
                    VALUES
                        (:vid, :ws, :jid, 1, :status, :role_title, :seniority,
                         :min_years, :location, CAST(:resps AS jsonb), CAST(:reqs AS jsonb),
                         :jd_sha, :approved_by, :approved_at, :created_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "vid": jm["v1_id"],
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "status": v1_status,
                    "role_title": jm["role_title"],
                    "seniority": jm["seniority"],
                    "min_years": jm["min_years"],
                    "location": jm["location"],
                    "resps": json.dumps(jm["responsibilities"]),
                    "reqs": json.dumps(jm["requirements"]),
                    "jd_sha": jd_hash,
                    "approved_by": OWNER_USER_ID if v1_status == "approved" else None,
                    "approved_at": (created_at + timedelta(hours=3)) if v1_status == "approved" else None,
                    "created_at": created_at,
                },
            )
            if "draft_v2" in jm:
                dv2 = jm["draft_v2"]
                dv2_at = now - timedelta(days=dv2["days_ago"])
                dv2_hash = compute_jd_sha256(dv2["role_title"], jm["requirements"], dv2["responsibilities"])
                conn.execute(
                    text(
                        """
                        INSERT INTO public.job_versions
                            (id, workspace_id, job_id, version, status, role_title, seniority,
                             minimum_experience_years, location, responsibilities_json, requirements_json,
                             jd_sha256, approved_by, approved_at, created_at)
                        VALUES
                            (:vid, :ws, :jid, 2, 'draft', :role_title, :seniority,
                             :min_years, :location, CAST(:resps AS jsonb), CAST(:reqs AS jsonb),
                             :jd_sha, NULL, NULL, :created_at)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "vid": jm["v2_id"],
                        "ws": WORKSPACE_ID,
                        "jid": jm["id"],
                        "role_title": dv2["role_title"],
                        "seniority": jm["seniority"],
                        "min_years": dv2["min_years"],
                        "location": jm["location"],
                        "resps": json.dumps(dv2["responsibilities"]),
                        "reqs": json.dumps(jm["requirements"]),
                        "jd_sha": dv2_hash,
                        "created_at": dv2_at,
                    },
                )
            conn.execute(
                text(
                    """
                    INSERT INTO public.job_grants
                        (id, workspace_id, job_id, user_id, job_role, can_export, granted_by, created_at, updated_at)
                    VALUES
                        (:gid, :ws, :jid, :uid, 'hiring_manager', true, :uid, :created_at, :created_at)
                    ON CONFLICT (workspace_id, job_id, user_id) DO NOTHING
                    """
                ),
                {
                    "gid": det_id(f"grant:{key}:owner"),
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "uid": OWNER_USER_ID,
                    "created_at": created_at,
                },
            )

        # ------------------------------------------------------------------
        # 2. CANDIDATES & APPLICATIONS (30 total incl. existing CAND-102)
        # ------------------------------------------------------------------
        # (label, job_key, stage, days_ago, score_or_None)
        app_specs: List[Tuple[str, str, str, int, Optional[float]]] = [
            # Data Engineer (6 new + existing CAND-102 = 7)
            ("CAND-101", "data_engineer", "hired", 128, 92.5),
            ("CAND-103", "data_engineer", "offer", 26, 89.0),
            ("CAND-104", "data_engineer", "interviewing", 15, 84.5),
            ("CAND-105", "data_engineer", "shortlisted", 9, 76.0),
            ("CAND-106", "data_engineer", "screened", 4, 68.5),
            ("CAND-107", "data_engineer", "rejected", 21, 47.0),
            # Senior Backend Engineer (7)
            ("CAND-108", "backend", "offer", 34, 94.0),
            ("CAND-109", "backend", "interviewing", 18, 86.5),
            ("CAND-110", "backend", "interviewing", 11, 82.0),
            ("CAND-111", "backend", "shortlisted", 7, 79.5),
            ("CAND-112", "backend", "screened", 3, 71.0),
            ("CAND-113", "backend", "submitted", 1, 66.5),
            ("CAND-114", "backend", "withdrawn", 52, 74.0),
            # AI / ML Engineer (6)
            ("CAND-115", "aiml", "interviewing", 13, 91.0),
            ("CAND-116", "aiml", "shortlisted", 8, 85.0),
            ("CAND-117", "aiml", "shortlisted", 5, 78.5),
            ("CAND-118", "aiml", "screened", 2, 69.0),
            ("CAND-119", "aiml", "submitted", 0, None),
            ("CAND-120", "aiml", "rejected", 41, 44.5),
            # Product Designer (5)
            ("CAND-121", "designer", "offer", 24, 88.0),
            ("CAND-122", "designer", "interviewing", 10, 81.5),
            ("CAND-123", "designer", "shortlisted", 6, 75.5),
            ("CAND-124", "designer", "submitted", 2, None),
            ("CAND-125", "designer", "rejected", 29, 53.0),
            # Data Analyst (2 - paused/draft job)
            ("CAND-126", "analyst", "submitted", 12, None),
            ("CAND-127", "analyst", "screened", 6, None),
            # DevOps Engineer (3 - closed job)
            ("CAND-128", "devops", "hired", 112, 90.5),
            ("CAND-129", "devops", "rejected", 98, 49.0),
            ("CAND-130", "devops", "withdrawn", 86, 72.5),
        ]

        app_map: Dict[str, Dict[str, Any]] = {
            "CAND-102": {
                "app_id": EXISTING_APP_ID,
                "cand_id": EXISTING_CAND_ID,
                "job_key": "data_engineer",
                "job_id": EXISTING_JOB_ID,
                "stage": "submitted",
                "score": 81.5,
                "created_at": now - timedelta(hours=1),
            }
        }

        for idx, (label, job_key, stage, days_ago, score) in enumerate(app_specs, start=1):
            cand_id = det_id(f"cand:{label}")
            app_id = det_id(f"app:{label}")
            created_at = now - timedelta(days=days_ago, hours=(idx % 7) + 1)
            updated_at = created_at + timedelta(hours=min(days_ago * 12, 36)) if stage != "submitted" else created_at
            ext_hmac = sha256_hex(f"zanoo-seed-ref:{label}")
            conn.execute(
                text(
                    """
                    INSERT INTO public.candidates
                        (id, workspace_id, synthetic_label, external_ref_hmac, created_at, updated_at)
                    VALUES
                        (:cid, :ws, :slabel, :ext, :created_at, :updated_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "cid": cand_id,
                    "ws": WORKSPACE_ID,
                    "slabel": f"SEED-{label}",
                    "ext": ext_hmac,
                    "created_at": created_at,
                    "updated_at": updated_at,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.applications
                        (id, workspace_id, job_id, candidate_id, stage, owner_user_id, display_label, created_at, updated_at)
                    VALUES
                        (:aid, :ws, :jid, :cid, :stage, :owner, :dlabel, :created_at, :updated_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "aid": app_id,
                    "ws": WORKSPACE_ID,
                    "jid": jobs_meta[job_key]["id"],
                    "cid": cand_id,
                    "stage": stage,
                    "owner": OWNER_USER_ID,
                    "dlabel": label,
                    "created_at": created_at,
                    "updated_at": updated_at,
                },
            )
            app_map[label] = {
                "app_id": app_id,
                "cand_id": cand_id,
                "job_key": job_key,
                "job_id": jobs_meta[job_key]["id"],
                "stage": stage,
                "score": score,
                "created_at": created_at,
            }

        # ------------------------------------------------------------------
        # 3. EVALUATION RUNS, TASKS, RUN_CANDIDATES, RUN_CANDIDATE_MATCHES
        # ------------------------------------------------------------------
        run_specs: List[Dict[str, Any]] = [
            {
                "key": "de_historical",
                "job_key": "data_engineer",
                "days_ago": 110,
                "labels": ["CAND-101"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "de_latest",
                "job_key": "data_engineer",
                "days_ago": 2,
                "labels": ["CAND-102", "CAND-103", "CAND-104", "CAND-105", "CAND-106", "CAND-107"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "be_batch1",
                "job_key": "backend",
                "days_ago": 48,
                "labels": ["CAND-108", "CAND-114"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "be_latest",
                "job_key": "backend",
                "days_ago": 1,
                "labels": ["CAND-109", "CAND-110", "CAND-111", "CAND-112", "CAND-113"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "aiml_latest",
                "job_key": "aiml",
                "days_ago": 2,
                "labels": ["CAND-115", "CAND-116", "CAND-117", "CAND-118", "CAND-120"],
                "needs_attention": ["CAND-119"],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "designer_latest",
                "job_key": "designer",
                "days_ago": 5,
                "labels": ["CAND-121", "CAND-122", "CAND-123", "CAND-125"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
            {
                "key": "devops_closed",
                "job_key": "devops",
                "days_ago": 95,
                "labels": ["CAND-128", "CAND-129", "CAND-130"],
                "needs_attention": [],
                "provider": "mock",
                "model": "vera-eval-v1",
            },
        ]

        strengths_strong = ["STRONG_PRODUCTION_EVIDENCE", "PROFESSIONAL_EVIDENCE"]
        strengths_mid = ["PROFESSIONAL_EVIDENCE", "PROJECT_EVIDENCE"]
        strengths_weak = ["MENTIONED", "NOT_FOUND"]
        sources_cycle = ["resume", "github", "portfolio", "linkedin"]

        for rspec in run_specs:
            r_id = det_id(f"run:{rspec['key']}")
            t_id = det_id(f"task:{rspec['key']}")
            jm = jobs_meta[rspec["job_key"]]
            created_at = now - timedelta(days=rspec["days_ago"], hours=2)
            completed_at = created_at + timedelta(minutes=4)
            failed_count = len(rspec["needs_attention"])
            total_reviewed = len(rspec["labels"])
            total_submitted = total_reviewed + failed_count
            run_status = "partial" if failed_count > 0 else "completed"
            config_snap = {
                "provider": rspec["provider"],
                "model": rspec["model"],
                "weight_must_have": 70.0,
                "weight_nice_to_have": 10.0,
                "weight_experience": 15.0,
                "weight_external": 5.0,
                "enrich": False,
                "top_n": 10,
            }
            conn.execute(
                text(
                    """
                    INSERT INTO public.evaluation_runs
                        (id, workspace_id, job_id, job_version_id, triggered_by, idempotency_key,
                         request_fingerprint, provider, model, config_snapshot_json, status,
                         total_submitted, total_reviewed, failed_count, created_at, completed_at)
                    VALUES
                        (:rid, :ws, :jid, :jvid, :uid, :ikey,
                         :fp, :provider, :model, CAST(:cfg AS jsonb), :status,
                         :sub, :rev, :fail, :created_at, :completed_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "rid": r_id,
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "jvid": jm["v1_id"],
                    "uid": OWNER_USER_ID,
                    "ikey": f"zanoo-seed-run-{rspec['key']}",
                    "fp": sha256_hex(f"zanoo-seed-fp:{rspec['key']}"),
                    "provider": rspec["provider"],
                    "model": rspec["model"],
                    "cfg": json.dumps(config_snap),
                    "status": run_status,
                    "sub": total_submitted,
                    "rev": total_reviewed,
                    "fail": failed_count,
                    "created_at": created_at,
                    "completed_at": completed_at,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.evaluation_tasks
                        (id, workspace_id, run_id, state, attempts, max_attempts, lease_generation,
                         worker_id, trace_id, created_at, updated_at)
                    VALUES
                        (:tid, :ws, :rid, 'completed', 1, 3, 1,
                         'vera-seed-worker', :trace, :created_at, :completed_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "tid": t_id,
                    "ws": WORKSPACE_ID,
                    "rid": r_id,
                    "trace": f"tr_seed_{rspec['key']}"[:64],
                    "created_at": created_at,
                    "completed_at": completed_at,
                },
            )

            # Rank candidates in descending score order
            sorted_labels = sorted(
                rspec["labels"],
                key=lambda lbl: float(app_map[lbl]["score"] or 0.0),
                reverse=True,
            )
            for rank_num, lbl in enumerate(sorted_labels, start=1):
                rc_id = det_id(f"rc:{rspec['key']}:{lbl}")
                score = float(app_map[lbl]["score"] or 60.0)
                verdict = score_to_verdict(score)
                breakdown = make_breakdown(score)
                flags: List[str] = []
                if score < 55.0:
                    flags.append("missing_must_have")
                elif score >= 88.0:
                    flags.append("strong_signal")
                conn.execute(
                    text(
                        """
                        INSERT INTO public.run_candidates
                            (id, workspace_id, run_id, application_id, candidate_label, status,
                             rank, score, verdict, breakdown_json, flag_kinds_json, error_code, created_at)
                        VALUES
                            (:rcid, :ws, :rid, :aid, :clbl, 'ranked',
                             :rank, :score, :verdict, CAST(:bd AS jsonb), CAST(:flags AS jsonb), NULL, :created_at)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "rcid": rc_id,
                        "ws": WORKSPACE_ID,
                        "rid": r_id,
                        "aid": app_map[lbl]["app_id"],
                        "clbl": lbl,
                        "rank": rank_num,
                        "score": score,
                        "verdict": verdict,
                        "bd": json.dumps(breakdown),
                        "flags": json.dumps(flags),
                        "created_at": completed_at,
                    },
                )

                for r_idx, req in enumerate(jm["requirements"]):
                    m_id = det_id(f"rcm:{rspec['key']}:{lbl}:{req['id']}")
                    if score >= 80.0:
                        strength = strengths_strong[r_idx % len(strengths_strong)]
                        verified = True
                        years = round(4.0 + (r_idx % 3), 1)
                    elif score >= 65.0:
                        strength = strengths_mid[r_idx % len(strengths_mid)]
                        verified = (r_idx == 0)
                        years = round(2.5 + (r_idx % 2), 1)
                    else:
                        strength = strengths_weak[r_idx % len(strengths_weak)]
                        verified = False
                        years = 1.0 if strength == "MENTIONED" else None
                    src = None if strength == "NOT_FOUND" else sources_cycle[r_idx % len(sources_cycle)]
                    conn.execute(
                        text(
                            """
                            INSERT INTO public.run_candidate_matches
                                (id, workspace_id, run_candidate_id, requirement_id, skill,
                                 strength, source, verified, years_claimed, created_at)
                            VALUES
                                (:mid, :ws, :rcid, :req_id, :skill,
                                 :strength, :src, :verified, :years, :created_at)
                            ON CONFLICT (id) DO NOTHING
                            """
                        ),
                        {
                            "mid": m_id,
                            "ws": WORKSPACE_ID,
                            "rcid": rc_id,
                            "req_id": req["id"],
                            "skill": req["skill"],
                            "strength": strength,
                            "src": src,
                            "verified": verified,
                            "years": years,
                            "created_at": completed_at,
                        },
                    )

            for lbl in rspec["needs_attention"]:
                rc_id = det_id(f"rc:{rspec['key']}:{lbl}")
                conn.execute(
                    text(
                        """
                        INSERT INTO public.run_candidates
                            (id, workspace_id, run_id, application_id, candidate_label, status,
                             rank, score, verdict, breakdown_json, flag_kinds_json, error_code, created_at)
                        VALUES
                            (:rcid, :ws, :rid, :aid, :clbl, 'needs_attention',
                             NULL, NULL, NULL, '{}'::jsonb, '[]'::jsonb, 'ocr_required_or_short_text', :created_at)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "rcid": rc_id,
                        "ws": WORKSPACE_ID,
                        "rid": r_id,
                        "aid": app_map[lbl]["app_id"],
                        "clbl": lbl,
                        "created_at": completed_at,
                    },
                )

        # ------------------------------------------------------------------
        # 4. SOURCES, SOURCE_VERSIONS, SOURCE_PASSAGES (10 candidates, zero PII)
        # ------------------------------------------------------------------
        source_candidates: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
            (
                "CAND-102",
                "resume-primary",
                [
                    ("summary", "Executive Summary", "[REDACTED_NAME] is a senior data engineer with 5 years building lakehouse pipelines, incremental ETL jobs, and Databricks workflows on cloud storage."),
                    ("experience", "Recent Experience", "Architected medallion Delta Lake tables processing 1.8 TB/day with automated schema evolution, PySpark transformations, and SLA alerting. Contact: [REDACTED_EMAIL]."),
                    ("skills", "Core Skills", "Databricks, Delta Lake, Apache Spark, Python, SQL, Airflow, dbt, CI/CD, data quality testing."),
                ],
            ),
            (
                "CAND-101",
                "resume-primary",
                [
                    ("summary", "Profile", "[REDACTED_NAME] led analytics engineering teams migrating legacy warehouses to Databricks and orchestrated cloud ETL pipelines across finance and operations."),
                    ("experience", "Leadership", "Delivered 40% faster batch processing windows by partitioning Parquet datasets and implementing CDC ingestion. Phone: [REDACTED_PHONE]."),
                    ("skills", "Technologies", "Python, Spark, Databricks, SQL, Terraform, Kafka, Snowflake, dbt."),
                ],
            ),
            (
                "CAND-103",
                "resume-primary",
                [
                    ("summary", "Profile", "[REDACTED_NAME] focuses on reliable ETL orchestration, lakehouse governance, and streaming ingestion at scale."),
                    ("experience", "Experience", "Built Unity Catalog permission policies and automated DQ checks across 90+ Databricks notebooks and production tables."),
                    ("skills", "Skills", "Databricks, ETL, Data Lake, PySpark, PostgreSQL, Airflow, GitHub Actions."),
                ],
            ),
            (
                "CAND-104",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] has 4 years implementing cloud data lakes and Python batch pipelines for e-commerce telemetry."),
                    ("experience", "Experience", "Replaced manual SQL scripts with versioned Airflow DAGs and automated reconciliation reports."),
                    ("skills", "Skills", "Python, SQL, Apache Spark, Databricks, AWS S3, Docker."),
                ],
            ),
            (
                "CAND-108",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] is a staff-track backend engineer specializing in multi-tenant PostgreSQL architectures, row-level security, and high-throughput Python APIs."),
                    ("experience", "Experience", "Cut p99 query latency from 420ms to 38ms by optimizing composite indexes and connection pooling across 120M rows."),
                    ("skills", "Skills", "Python, FastAPI, Flask, PostgreSQL, Redis, Docker, Kubernetes, OpenTelemetry."),
                ],
            ),
            (
                "CAND-109",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] designs resilient distributed APIs, webhook delivery engines, and idempotent background workers."),
                    ("experience", "Experience", "Built HMAC-signed integration pipelines with retry queues and strict audit logging serving 8,000 req/s."),
                    ("skills", "Skills", "Python, PostgreSQL, REST, gRPC, Docker, Linux, Prometheus."),
                ],
            ),
            (
                "CAND-110",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] brings 5 years delivering SaaS backend platforms in Python with automated schema migrations and zero-downtime deploys."),
                    ("experience", "Experience", "Led API versioning and RBAC redesign eliminating cross-tenant permission regressions."),
                    ("skills", "Skills", "Python, SQLAlchemy, PostgreSQL, Alembic, Docker, GitHub Actions."),
                ],
            ),
            (
                "CAND-115",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] is an applied ML engineer building grounded RAG pipelines, semantic search indexes, and automated LLM evaluation harnesses."),
                    ("experience", "Experience", "Improved retrieval precision@5 by 24% using hybrid BM25 and semantic reranking with systematic offline benchmarks."),
                    ("skills", "Skills", "Python, PyTorch, semantic retrieval, Transformers, MLflow, FastAPI, Docker."),
                ],
            ),
            (
                "CAND-116",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] develops document extraction models, embedding stores, and evaluation dashboards for enterprise workflows."),
                    ("experience", "Experience", "Shipped structured JSON extraction reducing manual review time by 60% with strict citation checks."),
                    ("skills", "Skills", "Python, PyTorch, scikit-learn, RAG, PostgreSQL, Docker."),
                ],
            ),
            (
                "CAND-121",
                "resume-primary",
                [
                    ("summary", "Summary", "[REDACTED_NAME] is a product designer crafting data-dense B2B SaaS workspaces, accessible design systems, and crisp hiring workflows."),
                    ("experience", "Experience", "Redesigned pipeline Kanban boards and candidate review screens, lifting reviewer task completion by 34%."),
                    ("skills", "Skills", "Figma, Design Systems, Prototyping, Usability Testing, WCAG, HTML/CSS."),
                ],
            ),
        ]

        for lbl, skey, passages in source_candidates:
            info = app_map[lbl]
            src_id = det_id(f"src:{lbl}:{skey}")
            sv_id = det_id(f"sv:{lbl}:{skey}:1")
            full_text = "\n\n".join(p[2] for p in passages)
            full_sha = sha256_hex(full_text)
            created_at = info["created_at"] + timedelta(minutes=15)
            conn.execute(
                text(
                    """
                    INSERT INTO public.sources
                        (id, workspace_id, job_id, application_id, kind, source_key,
                         current_version, status, is_withdrawn, created_by, created_at, updated_at)
                    VALUES
                        (:sid, :ws, :jid, :aid, 'resume', :skey,
                         1, 'active', false, :uid, :created_at, :created_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "sid": src_id,
                    "ws": WORKSPACE_ID,
                    "jid": info["job_id"],
                    "aid": info["app_id"],
                    "skey": skey,
                    "uid": OWNER_USER_ID,
                    "created_at": created_at,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.source_versions
                        (id, workspace_id, job_id, source_id, application_id, version, kind,
                         content_sha256, object_key, byte_size, mime_type, captured_at,
                         extraction_version, redaction_version, chunking_version, processing_state,
                         page_count, redacted_text, redacted_text_sha256, location_map_json,
                         source_metadata_json, created_at)
                    VALUES
                        (:svid, :ws, :jid, :sid, :aid, 1, 'resume',
                         :csha, NULL, :bsize, 'application/pdf', :created_at,
                         'ext-v1', 'redact-v1', 'chunk-v1', 'chunked',
                         2, :rtext, :rsha, '{}'::jsonb,
                         CAST(:meta AS jsonb), :created_at)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "svid": sv_id,
                    "ws": WORKSPACE_ID,
                    "jid": info["job_id"],
                    "sid": src_id,
                    "aid": info["app_id"],
                    "csha": sha256_hex(f"raw:{lbl}:{skey}:v1"),
                    "bsize": 84500 + len(full_text) * 20,
                    "created_at": created_at,
                    "rtext": full_text,
                    "rsha": full_sha,
                    "meta": json.dumps({"seeded": True, "label": lbl}),
                },
            )
            cursor = 0
            for p_idx, (sec_kind, sec_title, p_text) in enumerate(passages):
                start = full_text.index(p_text, cursor)
                end = start + len(p_text)
                cursor = end
                p_id = det_id(f"sp:{lbl}:{p_idx}")
                tok_count = max(1, len(p_text.split()))
                conn.execute(
                    text(
                        """
                        INSERT INTO public.source_passages
                            (id, workspace_id, job_id, source_id, source_version_id, application_id,
                             redaction_version, chunking_version, passage_index, section_kind, section_title,
                             redacted_text, text_sha256, char_start, char_end, page_number, page_start,
                             page_end, paragraph_start, paragraph_end, heading_path, token_count,
                             locator_json, created_at)
                        VALUES
                            (:pid, :ws, :jid, :sid, :svid, :aid,
                             'redact-v1', 'chunk-v1', :pidx, :skind, :stitle,
                             :rtext, :tsha, :cstart, :cend, 1, 1,
                             1, :pidx, :pidx, :hpath, :tcnt,
                             '{}'::jsonb, :created_at)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "pid": p_id,
                        "ws": WORKSPACE_ID,
                        "jid": info["job_id"],
                        "sid": src_id,
                        "svid": sv_id,
                        "aid": info["app_id"],
                        "pidx": p_idx,
                        "skind": sec_kind,
                        "stitle": sec_title,
                        "rtext": p_text,
                        "tsha": sha256_hex(p_text),
                        "cstart": start,
                        "cend": end,
                        "hpath": sec_title,
                        "tcnt": tok_count,
                        "created_at": created_at,
                    },
                )

        # ------------------------------------------------------------------
        # 5. RECRUITING RECORDS (ALL KINDS)
        # ------------------------------------------------------------------
        # Programmatically verify ZERO overlap across all scheduled interviews & calls.
        scheduled_ranges: List[Tuple[str, datetime, datetime]] = []

        def insert_record(
            tag: str,
            kind: str,
            state: str,
            details: Dict[str, Any],
            *,
            job_key: Optional[str] = None,
            app_label: Optional[str] = None,
            delivery: Optional[str] = None,
            receipt: Optional[str] = None,
            starts_at: Optional[datetime] = None,
            ends_at: Optional[datetime] = None,
            created_at: Optional[datetime] = None,
            updated_at: Optional[datetime] = None,
        ) -> uuid.UUID:
            rid = det_id(f"rec:{tag}")
            jid = jobs_meta[job_key]["id"] if job_key else None
            aid = app_map[app_label]["app_id"] if app_label else None
            c_at = created_at or now
            u_at = updated_at or c_at
            if kind in ("interview", "call") and state == "scheduled":
                assert starts_at and ends_at and ends_at > starts_at, f"Bad slot for {tag}"
                for prev_tag, ps, pe in scheduled_ranges:
                    if starts_at < pe and ends_at > ps:
                        raise RuntimeError(f"Schedule overlap between {tag} ({starts_at}..{ends_at}) and {prev_tag} ({ps}..{pe})")
                scheduled_ranges.append((tag, starts_at, ends_at))
            if kind == "preferences":
                conn.execute(
                    text(
                        """
                        INSERT INTO public.recruiting_records
                            (id, workspace_id, job_id, application_id, author, kind, state,
                             delivery, receipt, details, starts_at, ends_at, revision, created_at, updated_at)
                        VALUES
                            (:id, :ws, NULL, NULL, :uid, 'preferences', 'saved',
                             NULL, NULL, CAST(:details AS jsonb), NULL, NULL, 1, :cat, :uat)
                        ON CONFLICT (workspace_id, author) WHERE kind = 'preferences' DO NOTHING
                        """
                    ),
                    {"id": rid, "ws": WORKSPACE_ID, "uid": OWNER_USER_ID, "details": json.dumps(details), "cat": c_at, "uat": u_at},
                )
            elif kind == "career":
                conn.execute(
                    text(
                        """
                        INSERT INTO public.recruiting_records
                            (id, workspace_id, job_id, application_id, author, kind, state,
                             delivery, receipt, details, starts_at, ends_at, revision, created_at, updated_at)
                        VALUES
                            (:id, :ws, :jid, NULL, :uid, 'career', :state,
                             NULL, NULL, CAST(:details AS jsonb), NULL, NULL, 1, :cat, :uat)
                        ON CONFLICT (workspace_id, job_id) WHERE kind = 'career' AND state = 'published' DO NOTHING
                        """
                    ),
                    {"id": rid, "ws": WORKSPACE_ID, "jid": jid, "uid": OWNER_USER_ID, "state": state, "details": json.dumps(details), "cat": c_at, "uat": u_at},
                )
            else:
                conn.execute(
                    text(
                        """
                        INSERT INTO public.recruiting_records
                            (id, workspace_id, job_id, application_id, author, kind, state,
                             delivery, receipt, dispatched_by, details, starts_at, ends_at, revision, created_at, updated_at)
                        VALUES
                            (:id, :ws, :jid, :aid, :uid, :kind, :state,
                             :delivery, :receipt, :dispatched_by, CAST(:details AS jsonb), :sat, :eat, 1, :cat, :uat)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "id": rid,
                        "ws": WORKSPACE_ID,
                        "jid": jid,
                        "aid": aid,
                        "uid": OWNER_USER_ID,
                        "kind": kind,
                        "state": state,
                        "delivery": delivery,
                        "receipt": receipt,
                        "dispatched_by": OWNER_USER_ID if delivery else None,
                        "details": json.dumps(details),
                        "sat": starts_at,
                        "eat": ends_at,
                        "cat": c_at,
                        "uat": u_at,
                    },
                )
            return rid

        # --- Interviews: 3 TODAY (scheduled), 4 upcoming (scheduled), 4 past (completed) ---
        interviews = [
            # Today (non-overlapping future UTC slots)
            ("int:today1", "data_engineer", "CAND-104", "scheduled",
             {"recipient": "cand-104@example.invalid", "topic": "Technical System Design — Lakehouse & ETL"},
             today_slots[0][0], today_slots[0][1], now - timedelta(days=2)),
            ("int:today2", "backend", "CAND-109", "scheduled",
             {"recipient": "cand-109@example.invalid", "topic": "PostgreSQL & API Architecture Deep Dive"},
             today_slots[1][0], today_slots[1][1], now - timedelta(days=2)),
            ("int:today3", "aiml", "CAND-115", "scheduled",
             {"recipient": "cand-115@example.invalid", "topic": "RAG Evaluation & ML Systems Round"},
             today_slots[2][0], today_slots[2][1], now - timedelta(days=1)),
            # Upcoming this week / next week
            ("int:up1", "backend", "CAND-110", "scheduled",
             {"recipient": "cand-110@example.invalid", "topic": "Backend Coding & Concurrency Interview"},
             today_utc + timedelta(days=1, hours=10), today_utc + timedelta(days=1, hours=11), now - timedelta(days=1)),
            ("int:up2", "designer", "CAND-122", "scheduled",
             {"recipient": "cand-122@example.invalid", "topic": "Portfolio Walkthrough & Workspace UX Critique"},
             today_utc + timedelta(days=2, hours=11), today_utc + timedelta(days=2, hours=12), now - timedelta(days=1)),
            ("int:up3", "data_engineer", "CAND-105", "scheduled",
             {"recipient": "cand-105@example.invalid", "topic": "Hiring Manager Screen — Data Platform"},
             today_utc + timedelta(days=4, hours=13), today_utc + timedelta(days=4, hours=13, minutes=45), now - timedelta(hours=18)),
            ("int:up4", "aiml", "CAND-116", "scheduled",
             {"recipient": "cand-116@example.invalid", "topic": "Applied ML Case Study Discussion"},
             today_utc + timedelta(days=6, hours=10, minutes=30), today_utc + timedelta(days=6, hours=11, minutes=30), now - timedelta(hours=12)),
            # Completed past interviews
            ("int:past1", "data_engineer", "CAND-103", "completed",
             {"recipient": "cand-103@example.invalid", "topic": "Final Loop — Data Lakehouse & Databricks"},
             now - timedelta(days=6, hours=4), now - timedelta(days=6, hours=3), now - timedelta(days=9)),
            ("int:past2", "backend", "CAND-108", "completed",
             {"recipient": "cand-108@example.invalid", "topic": "Final Panel — Multi-Tenant Scalability"},
             now - timedelta(days=18, hours=2), now - timedelta(days=18, hours=1), now - timedelta(days=22)),
            ("int:past3", "designer", "CAND-121", "completed",
             {"recipient": "cand-121@example.invalid", "topic": "Design Systems Pairing Session"},
             now - timedelta(days=42, hours=3), now - timedelta(days=42, hours=2), now - timedelta(days=45)),
            ("int:past4", "devops", "CAND-128", "completed",
             {"recipient": "cand-128@example.invalid", "topic": "Infrastructure & Incident Response Loop"},
             now - timedelta(days=78, hours=2), now - timedelta(days=78, hours=1), now - timedelta(days=82)),
        ]
        for tag, jkey, lbl, st, det, sat, eat, cat in interviews:
            insert_record(tag, "interview", st, det, job_key=jkey, app_label=lbl, starts_at=sat, ends_at=eat, created_at=cat,
                          delivery="booked" if st == "scheduled" else "completed",
                          receipt=f"rcpt-{tag.replace(':', '-')}" if st == "completed" else None)

        # --- Calls: 2 upcoming scheduled, 4 completed past with summary & notes ---
        calls = [
            ("call:up1", "backend", "CAND-111", "scheduled",
             {"phone": "+923001110111", "topic": "Recruiter Intro & Role Alignment", "consent": "confirmed", "recording": "consented",
              "summary": "Scheduled 30-min intro covering hybrid schedule, compensation expectations, and team scope."},
             today_utc + timedelta(days=1, hours=14), today_utc + timedelta(days=1, hours=14, minutes=30), now - timedelta(hours=20), None),
            ("call:up2", "aiml", "CAND-117", "scheduled",
             {"phone": "+923001110117", "topic": "ML Background & RAG Experience Check", "consent": "confirmed", "recording": "off",
              "summary": "Quick screening call ahead of technical round; candidate opted out of recording."},
             today_utc + timedelta(days=3, hours=12), today_utc + timedelta(days=3, hours=12, minutes=30), now - timedelta(hours=10), None),
            ("call:past1", "data_engineer", "CAND-102", "completed",
             {"phone": "+923001110102", "topic": "Initial Screening Call — Data Engineer", "consent": "confirmed", "recording": "consented",
              "summary": "Strong Databricks & Delta Lake background; excited about Lahore-based data platform work.",
              "notes": "Confirmed 5 yrs ETL experience, PySpark optimization, and 30-day notice period. Recommend moving to technical interview."},
             now - timedelta(days=3, hours=5), now - timedelta(days=3, hours=4, minutes=30), now - timedelta(days=4), "completed"),
            ("call:past2", "backend", "CAND-109", "completed",
             {"phone": "+923001110109", "topic": "Hiring Screen — Backend Systems", "consent": "confirmed", "recording": "consented",
              "summary": "Deep PostgreSQL indexing and idempotent queue experience; clear communicator.",
              "notes": "Led payment webhook engine at previous role. Strong fit for Senior Backend role."},
             now - timedelta(days=12, hours=3), now - timedelta(days=12, hours=2, minutes=30), now - timedelta(days=14), "completed"),
            ("call:past3", "designer", "CAND-121", "completed",
             {"phone": "+923001110121", "topic": "Portfolio Intro & Design Systems Check", "consent": "confirmed", "recording": "consented",
              "summary": "Thoughtful B2B SaaS UX portfolio focused on accessibility and structured data views.",
              "notes": "Walked through Kanban redesign metrics and component token governance."},
             now - timedelta(days=29, hours=4), now - timedelta(days=29, hours=3, minutes=30), now - timedelta(days=31), "completed"),
            ("call:past4", "data_engineer", "CAND-101", "completed",
             {"phone": "+923001110101", "topic": "Offer Close & Onboarding Logistics", "consent": "confirmed", "recording": "off",
              "summary": "Discussed start date, equipment delivery, and onboarding buddy schedule.",
              "notes": "Candidate accepted terms verbally; HR packet followed."},
             now - timedelta(days=55, hours=2), now - timedelta(days=55, hours=1, minutes=30), now - timedelta(days=56), "completed"),
        ]
        for tag, jkey, lbl, st, det, sat, eat, cat, dlv in calls:
            insert_record(tag, "call", st, det, job_key=jkey, app_label=lbl, starts_at=sat, ends_at=eat, created_at=cat,
                          delivery=dlv, receipt=f"rcpt-{tag.replace(':', '-')}" if dlv == "completed" else None)

        # --- Reviews: 8 candidate review scorecards ---
        reviews = [
            ("rev:1", "data_engineer", "CAND-102", 2, "Strong fundamentals in Databricks and Delta Lake ETL. Advance straight to technical deep dive."),
            ("rev:2", "data_engineer", "CAND-103", 14, "Clear hire signal across lakehouse governance, Spark tuning, and incident ownership. Ready for offer."),
            ("rev:3", "data_engineer", "CAND-104", 10, "Solid ETL orchestration experience; probe deeper on partitioning strategies during today's interview."),
            ("rev:4", "backend", "CAND-108", 20, "Exceptional PostgreSQL RLS and multi-tenant scaling track record. Strong hire recommendation."),
            ("rev:5", "backend", "CAND-109", 9, "Clean distributed API instincts and strong observability mindset. Move forward to architecture loop."),
            ("rev:6", "aiml", "CAND-115", 6, "Top-tier RAG evaluation rigor with concrete precision/latency benchmarks. Priority candidate."),
            ("rev:7", "designer", "CAND-121", 16, "Crushed the dashboard UX critique. Strong system thinking and crisp responsive polish."),
            ("rev:8", "backend", "CAND-112", 2, "Good Python/Flask foundation; moderate PostgreSQL depth. Keep in screened pool for HM check."),
        ]
        for tag, jkey, lbl, days_ago, txt in reviews:
            insert_record(tag, "review", "saved", {"assessment": txt}, job_key=jkey, app_label=lbl,
                          created_at=now - timedelta(days=days_ago))

        # --- Outreach: 2 draft, 2 approved, 2 sent ---
        outreach_items = [
            ("out:1", "data_engineer", "CAND-102", "draft", None,
             {"recipient": "cand-102@example.invalid", "subject": "Next steps for Data Engineer at Zanoo Square",
              "message": "Thanks for applying to our Data Engineer role. We would love to schedule a 45-minute technical conversation this week."}),
            ("out:2", "backend", "CAND-113", "draft", None,
             {"recipient": "cand-113@example.invalid", "subject": "Quick question on your Senior Backend application",
              "message": "Hi! We reviewed your application and would love to confirm your availability for a 20-minute intro call."}),
            ("out:3", "aiml", "CAND-116", "approved", None,
             {"recipient": "cand-116@example.invalid", "subject": "Interview invite — AI / ML Engineer",
              "message": "We enjoyed reviewing your RAG project experience. Please pick a slot for our applied ML case study session."}),
            ("out:4", "designer", "CAND-123", "approved", None,
             {"recipient": "cand-123@example.invalid", "subject": "Portfolio walkthrough invitation — Product Designer",
              "message": "We'd love to see two end-to-end B2B product case studies during a 45-minute portfolio review."}),
            ("out:5", "backend", "CAND-109", "approved", "sent",
             {"recipient": "cand-109@example.invalid", "subject": "Confirmed: PostgreSQL & API Deep Dive",
              "message": "Looking forward to our architecture interview today. Calendar invite and prep notes are attached."}),
            ("out:6", "data_engineer", "CAND-104", "approved", "sent",
             {"recipient": "cand-104@example.invalid", "subject": "Confirmed: Technical System Design Interview",
              "message": "Excited to speak with you today about lakehouse pipelines and ETL design at Zanoo Square."}),
        ]
        for idx, (tag, jkey, lbl, st, dlv, det) in enumerate(outreach_items, start=1):
            insert_record(tag, "outreach", st, det, job_key=jkey, app_label=lbl, delivery=dlv,
                          receipt=f"mail-{tag.replace(':', '-')}" if dlv == "sent" else None,
                          created_at=now - timedelta(days=idx * 2))

        # --- Offers: 1 draft, 1 approved, 1 sent ---
        offers = [
            ("off:1", "data_engineer", "CAND-103", "draft", None,
             {"recipient": "cand-103@example.invalid", "terms": "Senior Data Engineer · Full-time Lahore/Hybrid · Competitive base + annual bonus · 22 PTO days · Start Q1 2027."}),
            ("off:2", "designer", "CAND-121", "approved", None,
             {"recipient": "cand-121@example.invalid", "terms": "Product Designer · Full-time Lahore · Competitive base + design tooling stipend · Flexible hybrid schedule."}),
            ("off:3", "backend", "CAND-108", "approved", "sent",
             {"recipient": "cand-108@example.invalid", "terms": "Senior Backend Engineer · Full-time Hybrid · Senior band + equity grant · Health coverage · Target start Jan 15."}),
        ]
        for idx, (tag, jkey, lbl, st, dlv, det) in enumerate(offers, start=1):
            insert_record(tag, "offer", st, det, job_key=jkey, app_label=lbl, delivery=dlv,
                          receipt=f"offer-{tag.replace(':', '-')}" if dlv == "sent" else None,
                          created_at=now - timedelta(days=idx * 5))

        # --- Referrals (3) & Rewards (2) ---
        ref1 = insert_record("ref:1", "referral", "saved", {"referrer": "Staff Platform Engineer (Internal #14)"},
                             job_key="backend", app_label="CAND-108", created_at=now - timedelta(days=36))
        ref2 = insert_record("ref:2", "referral", "saved", {"referrer": "Data Lead (Internal #07)"},
                             job_key="data_engineer", app_label="CAND-101", created_at=now - timedelta(days=130))
        insert_record("ref:3", "referral", "saved", {"referrer": "Product Lead (Internal #11)"},
                      job_key="designer", app_label="CAND-121", created_at=now - timedelta(days=26))

        insert_record("rew:1", "reward", "approved", {"referral": str(ref2), "amount": "750.00", "currency": "USD"},
                      job_key="data_engineer", app_label="CAND-101", created_at=now - timedelta(days=65))
        insert_record("rew:2", "reward", "draft", {"referral": str(ref1), "amount": "500.00", "currency": "USD"},
                      job_key="backend", app_label="CAND-108", created_at=now - timedelta(days=5))

        # --- Saved Searches (3) & Shortlists (2) ---
        searches = [
            ("srch:1", "data_engineer", "Databricks"),
            ("srch:2", "backend", "PostgreSQL"),
            ("srch:3", "aiml", "/pipeline"),
        ]
        for idx, (tag, jkey, q) in enumerate(searches, start=1):
            insert_record(tag, "search", "saved", {"query": q}, job_key=jkey,
                          created_at=now - timedelta(days=idx * 4))

        insert_record("list:1", "list", "saved", {"list_name": "Q4 Finalist Shortlist — Data"},
                      job_key="data_engineer", app_label="CAND-103", created_at=now - timedelta(days=8))
        insert_record("list:2", "list", "saved", {"list_name": "Top Backend Architects"},
                      job_key="backend", app_label="CAND-108", created_at=now - timedelta(days=11))

        # --- Notes (8 recruiter / knowledge notes) ---
        notes = [
            ("note:1", "data_engineer", "CAND-102", 1, "Candidate has hands-on Databricks Delta Lake experience; prioritize scheduling technical loop this week."),
            ("note:2", "data_engineer", "CAND-104", 6, "Confirmed comfort with PySpark incremental loads and Airflow backfills."),
            ("note:3", "backend", "CAND-108", 12, "Compensation expectations align with our senior band; equity details matter most to candidate."),
            ("note:4", "backend", "CAND-110", 5, "Strong open-source contributions in SQLAlchemy migrations and API reliability."),
            ("note:5", "aiml", "CAND-115", 4, "Published benchmark comparing search index recall and query latency at scale."),
            ("note:6", "aiml", "CAND-116", 3, "Available to start with 2 weeks notice; prefers remote PKT overlap hours."),
            ("note:7", "designer", "CAND-121", 15, "Team praised clarity of portfolio storytelling and accessibility discipline."),
            ("note:8", "designer", "CAND-122", 7, "Prep note: ask about design-to-engineering handoff process for dense table views."),
        ]
        for tag, jkey, lbl, days_ago, txt in notes:
            insert_record(tag, "note", "saved", {"note": txt}, job_key=jkey, app_label=lbl,
                          created_at=now - timedelta(days=days_ago))

        # --- Reports (2 saved pipeline snapshot reports) ---
        for idx, (tag, jkey, rname) in enumerate([
            ("rep:1", "data_engineer", "Data Engineer Weekly Pipeline Snapshot"),
            ("rep:2", "backend", "Senior Backend Hiring Funnel Brief"),
        ], start=1):
            jid = jobs_meta[jkey]["id"]
            st_rows = conn.execute(
                text("SELECT stage, count(*) AS cnt FROM public.applications WHERE workspace_id=:ws AND job_id=:jid GROUP BY stage"),
                {"ws": WORKSPACE_ID, "jid": jid},
            ).all()
            stages_dict = {r.stage: int(r.cnt) for r in st_rows}
            insert_record(tag, "report", "saved",
                          {"name": rname, "stages": stages_dict, "transitions": idx * 6 + 4},
                          job_key=jkey, created_at=now - timedelta(days=idx * 3))

        # --- Published Career Pages (2, on open & unrestricted jobs) ---
        insert_record(
            "car:backend", "career", "published",
            {
                "title": "Senior Backend Engineer",
                "version": 1,
                "description": "Join Zanoo Square to build reliable multi-tenant PostgreSQL and Python APIs powering modern recruiting workflows. Hybrid in Lahore with flexible engineering culture.",
                "apply_url": "https://careers.zanoo-square.example/apply/senior-backend-engineer",
            },
            job_key="backend", created_at=now - timedelta(days=20),
        )
        insert_record(
            "car:aiml", "career", "published",
            {
                "title": "AI / ML Engineer",
                "version": 1,
                "description": "Build grounded RAG pipelines, structured extraction workflows, and evaluation harnesses at Zanoo Square. Remote-friendly across PKT time zone.",
                "apply_url": "https://careers.zanoo-square.example/apply/ai-ml-engineer",
            },
            job_key="aiml", created_at=now - timedelta(days=17),
        )

        # --- Workspace-level records: preferences, retention, subscription ---
        insert_record("ws:prefs", "preferences", "saved", {"notifications": "on"}, created_at=now - timedelta(days=1))
        insert_record("ws:retention", "retention", "saved", {"days": "90"}, created_at=now - timedelta(days=10))
        insert_record("ws:sub", "subscription", "draft", {"plan": "Growth Plan — Up to 15 open roles & team scheduling"}, created_at=now - timedelta(days=3))

        # ------------------------------------------------------------------
        # 6. AUDIT LOGS (chronological activity feed)
        # ------------------------------------------------------------------
        audit_entries: List[Tuple[str, str, str, str, Dict[str, Any], int]] = [
            ("aud:1", "job.created", "job", str(jobs_meta["devops"]["id"]), {"job_id": str(jobs_meta["devops"]["id"]), "title": "DevOps Engineer"}, 145),
            ("aud:2", "job_version.approved", "job_version", str(jobs_meta["devops"]["v1_id"]), {"job_id": str(jobs_meta["devops"]["id"]), "version": 1}, 144),
            ("aud:3", "application.stage_changed", "application", str(app_map["CAND-128"]["app_id"]), {"job_id": str(jobs_meta["devops"]["id"]), "operation": "offer", "outcome": "hired"}, 100),
            ("aud:4", "job.created", "job", str(jobs_meta["backend"]["id"]), {"job_id": str(jobs_meta["backend"]["id"]), "title": "Senior Backend Engineer"}, 62),
            ("aud:5", "job_version.approved", "job_version", str(jobs_meta["backend"]["v1_id"]), {"job_id": str(jobs_meta["backend"]["id"]), "version": 1}, 61),
            ("aud:6", "job.created", "job", str(jobs_meta["aiml"]["id"]), {"job_id": str(jobs_meta["aiml"]["id"]), "title": "AI / ML Engineer"}, 45),
            ("aud:7", "job_version.approved", "job_version", str(jobs_meta["aiml"]["v1_id"]), {"job_id": str(jobs_meta["aiml"]["id"]), "version": 1}, 44),
            ("aud:8", "job.created", "job", str(jobs_meta["designer"]["id"]), {"job_id": str(jobs_meta["designer"]["id"]), "title": "Product Designer"}, 33),
            ("aud:9", "job_version.approved", "job_version", str(jobs_meta["designer"]["v1_id"]), {"job_id": str(jobs_meta["designer"]["id"]), "version": 1}, 32),
            ("aud:10", "recruiting.create", "recruiting_record", str(det_id("rec:car:backend")), {"kind": "career", "job_id": str(jobs_meta["backend"]["id"])}, 20),
            ("aud:11", "recruiting.create", "recruiting_record", str(det_id("rec:car:aiml")), {"kind": "career", "job_id": str(jobs_meta["aiml"]["id"])}, 17),
            ("aud:12", "job.created", "job", str(jobs_meta["analyst"]["id"]), {"job_id": str(jobs_meta["analyst"]["id"]), "title": "Data Analyst"}, 14),
            ("aud:13", "application.stage_changed", "application", str(app_map["CAND-108"]["app_id"]), {"job_id": str(jobs_meta["backend"]["id"]), "operation": "interviewing", "outcome": "offer"}, 11),
            ("aud:14", "recruiting.approve", "recruiting_record", str(det_id("rec:off:3")), {"kind": "offer", "job_id": str(jobs_meta["backend"]["id"])}, 10),
            ("aud:15", "application.stage_changed", "application", str(app_map["CAND-121"]["app_id"]), {"job_id": str(jobs_meta["designer"]["id"]), "operation": "interviewing", "outcome": "offer"}, 8),
            ("aud:16", "application.stage_changed", "application", str(app_map["CAND-103"]["app_id"]), {"job_id": str(EXISTING_JOB_ID), "operation": "interviewing", "outcome": "offer"}, 5),
            ("aud:17", "evaluation.completed", "evaluation_run", str(det_id("run:designer_latest")), {"job_id": str(jobs_meta["designer"]["id"]), "reviewed": 4}, 5),
            ("aud:18", "recruiting.create", "recruiting_record", str(det_id("rec:int:today1")), {"kind": "interview", "job_id": str(EXISTING_JOB_ID)}, 2),
            ("aud:19", "evaluation.completed", "evaluation_run", str(det_id("run:de_latest")), {"job_id": str(EXISTING_JOB_ID), "reviewed": 6}, 2),
            ("aud:20", "evaluation.completed", "evaluation_run", str(det_id("run:aiml_latest")), {"job_id": str(jobs_meta["aiml"]["id"]), "reviewed": 5}, 2),
            ("aud:21", "evaluation.completed", "evaluation_run", str(det_id("run:be_latest")), {"job_id": str(jobs_meta["backend"]["id"]), "reviewed": 5}, 1),
            ("aud:22", "recruiting.create", "recruiting_record", str(det_id("rec:int:today3")), {"kind": "interview", "job_id": str(jobs_meta["aiml"]["id"])}, 1),
            ("aud:23", "application.stage_changed", "application", str(app_map["CAND-112"]["app_id"]), {"job_id": str(jobs_meta["backend"]["id"]), "operation": "submitted", "outcome": "screened"}, 1),
            ("aud:24", "recruiting.create", "recruiting_record", str(det_id("rec:note:1")), {"kind": "note", "job_id": str(EXISTING_JOB_ID)}, 0),
        ]
        for idx, (tag, action, rtype, rid_str, meta, days_ago) in enumerate(audit_entries, start=1):
            c_at = now - timedelta(days=days_ago, hours=(idx % 5))
            if days_ago == 0:
                c_at = now - timedelta(minutes=25)
            conn.execute(
                text(
                    """
                    INSERT INTO public.audit_logs
                        (id, workspace_id, actor_user_id, action, resource_type, resource_id, trace_id, metadata_json, created_at)
                    VALUES
                        (:id, :ws, :uid, :action, :rtype, :rid, :trace, CAST(:meta AS jsonb), :cat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "id": det_id(tag),
                    "ws": WORKSPACE_ID,
                    "uid": OWNER_USER_ID,
                    "action": action,
                    "rtype": rtype,
                    "rid": rid_str,
                    "trace": f"tr_seed_{tag.replace(':', '_')}",
                    "meta": json.dumps(meta),
                    "cat": c_at,
                },
            )

    # Collect counts under admin
    tables = [
        "jobs", "job_versions", "job_grants", "candidates", "applications",
        "evaluation_runs", "evaluation_tasks", "run_candidates", "run_candidate_matches",
        "sources", "source_versions", "source_passages", "recruiting_records", "audit_logs",
    ]
    counts: Dict[str, int] = {}
    with admin_engine.connect() as conn:
        for t in tables:
            counts[t] = int(
                conn.execute(
                    text(f"SELECT count(*) FROM public.{t} WHERE workspace_id = :ws"),
                    {"ws": WORKSPACE_ID},
                ).scalar_one()
            )
        counts["interview_slots"] = int(
            conn.execute(
                text("SELECT count(*) FROM vera_security.interview_slots WHERE workspace_id = :ws"),
                {"ws": WORKSPACE_ID},
            ).scalar_one()
        )
    return counts


def verify_rls_visibility(app_engine: Engine) -> Dict[str, Any]:
    tables = [
        "jobs", "job_versions", "job_grants", "candidates", "applications",
        "evaluation_runs", "run_candidates", "run_candidate_matches",
        "sources", "source_versions", "source_passages", "recruiting_records", "audit_logs",
    ]
    result: Dict[str, Any] = {}
    with app_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": str(OWNER_USER_ID)})
        conn.execute(text("SELECT set_config('app.current_workspace_id', :ws, true)"), {"ws": str(WORKSPACE_ID)})
        for t in tables:
            result[t] = int(conn.execute(text(f"SELECT count(*) FROM public.{t}")).scalar_one())
        career_ok = 0
        for tag in ("rec:car:backend", "rec:car:aiml"):
            row = conn.execute(text("SELECT title FROM vera_security.career_page(:pid)"), {"pid": det_id(tag)}).first()
            if row:
                career_ok += 1
        result["career_pages_public_ok"] = career_ok
        result["stages"] = {
            r.stage: int(r.cnt)
            for r in conn.execute(text("SELECT stage, count(*) AS cnt FROM public.applications GROUP BY stage ORDER BY stage"))
        }
        result["record_kinds"] = {
            r.kind: int(r.cnt)
            for r in conn.execute(text("SELECT kind, count(*) AS cnt FROM public.recruiting_records GROUP BY kind ORDER BY kind"))
        }
    return result


def main() -> int:
    admin_engine = make_engine("postgres", "admin")
    app_engine = make_engine("vera_app", "app")
    try:
        counts = seed_all(admin_engine)
        rls = verify_rls_visibility(app_engine)
    finally:
        admin_engine.dispose()
        app_engine.dispose()

    print("ADMIN_COUNTS=" + json.dumps(counts, sort_keys=True))
    print("RLS_APP_COUNTS=" + json.dumps(rls, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
