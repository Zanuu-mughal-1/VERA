"""Idempotent rebrand + expansion seeder for workspace Have's Solutions in vera_dev.

Performs:
1. Renames workspace `a6c37ece-af1a-4144-a386-231fbe7a8fcf` to `Have's Solutions`.
2. Updates owner `c4a1004b-9cb6-453f-874a-adef1ec4d645` email to `workspace@havesolutions.com`
   (lowercase per VERA's `register_user` constraint; login/recovery match case-insensitively).
3. Replaces legacy `Zanoo Square` / `careers.zanoo-square.example` strings in existing
   `recruiting_records.details` for this workspace with `Have's Solutions` /
   `careers.havesolutions.example`.
4. Seeds additional zero-PII data idempotently using deterministic UUID5 IDs:
   - 4 new open jobs (+ approved job_versions + owner job_grants with can_export=true)
   - 24 new candidates & applications (`CAND-131`..`CAND-154`) across all 8 stages
   - 4 new completed evaluation runs (+ tasks + ranked run_candidates + matches)
   - 8 new redacted resume sources (+ source_versions + source_passages)
   - 35+ new recruiting records (non-overlapping scheduled interviews/calls, completed
     interviews/calls, reviews, notes, outreach, offers, referrals, reward, lists,
     searches, reports, career postings)
   - Audit logs
5. Verifies RLS visibility under `vera_app` and zero overlapping interview slots.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine

SEED_NS = uuid.UUID("9c2e6f14-4d8a-4e21-8b7c-3a5f1d9e2c40")
TARGET_DB = "vera_dev"
WORKSPACE_ID = uuid.UUID("a6c37ece-af1a-4144-a386-231fbe7a8fcf")
OWNER_USER_ID = uuid.UUID("c4a1004b-9cb6-453f-874a-adef1ec4d645")
NEW_WORKSPACE_NAME = "Have's Solutions"
NEW_OWNER_EMAIL = "workspace@havesolutions.com"


def det_id(tag: str) -> uuid.UUID:
    return uuid.uuid5(SEED_NS, f"havesolutions:{tag}")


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
    ratio = max(0.2, min(1.0, score / 100.0))
    must_have = round(min(70.0, score * 0.72), 1)
    nice_to_have = round(min(10.0, 10.0 * ratio * 0.95), 1)
    experience = round(min(15.0, 15.0 * ratio), 1)
    external = round(max(0.0, min(5.0, score - must_have - nice_to_have - experience)), 1)
    total = round(must_have + nice_to_have + experience + external, 1)
    must_have = round(max(0.0, min(70.0, must_have + round(score - total, 1))), 1)
    return {
        "must_have_coverage": must_have,
        "nice_to_have_coverage": nice_to_have,
        "experience_fit": experience,
        "external_evidence": external,
        "total": round(must_have + nice_to_have + experience + external, 1),
    }


def apply_rebrand_and_seed(admin_engine: Engine) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today_utc = now.replace(hour=0, minute=0, second=0, microsecond=0)

    with admin_engine.begin() as conn:
        db_name = conn.execute(text("SELECT pg_catalog.current_database()")).scalar_one()
        if db_name != TARGET_DB:
            raise RuntimeError(f"Refusing to modify unexpected database: {db_name!r}")

        ws_row = conn.execute(
            text("SELECT id, name FROM public.workspaces WHERE id = :ws FOR UPDATE"),
            {"ws": WORKSPACE_ID},
        ).one_or_none()
        if not ws_row:
            raise RuntimeError(f"Workspace {WORKSPACE_ID} not found in {TARGET_DB}")

        user_row = conn.execute(
            text("SELECT id, email FROM public.users WHERE id = :uid FOR UPDATE"),
            {"uid": OWNER_USER_ID},
        ).one_or_none()
        if not user_row:
            raise RuntimeError(f"Owner user {OWNER_USER_ID} not found in {TARGET_DB}")

        old_ws_name = ws_row.name
        old_email = user_row.email

        # Check email conflict if another user already owns NEW_OWNER_EMAIL
        conflict = conn.execute(
            text("SELECT id FROM public.users WHERE lower(email) = lower(:em) AND id <> :uid"),
            {"em": NEW_OWNER_EMAIL, "uid": OWNER_USER_ID},
        ).first()
        if conflict:
            raise RuntimeError(f"Another user ({conflict.id}) already uses email {NEW_OWNER_EMAIL}")

        # 1. Rename workspace
        if old_ws_name != NEW_WORKSPACE_NAME:
            conn.execute(
                text(
                    """
                    UPDATE public.workspaces
                    SET name = :name, updated_at = now()
                    WHERE id = :ws
                    """
                ),
                {"name": NEW_WORKSPACE_NAME, "ws": WORKSPACE_ID},
            )

        # 2. Update owner email (lowercase per register_user constraint)
        if old_email != NEW_OWNER_EMAIL:
            conn.execute(
                text(
                    """
                    UPDATE public.users
                    SET email = :email, updated_at = now()
                    WHERE id = :uid
                    """
                ),
                {"email": NEW_OWNER_EMAIL, "uid": OWNER_USER_ID},
            )

        # 3. Refresh legacy workspace branding in existing recruiting_records.details
        rebranded_records = conn.execute(
            text(
                """
                UPDATE public.recruiting_records
                SET details = replace(
                        replace(details::text, 'Zanoo Square', :new_name),
                        'careers.zanoo-square.example',
                        'careers.havesolutions.example'
                    )::jsonb,
                    updated_at = now()
                WHERE workspace_id = :ws
                  AND (details::text LIKE '%Zanoo Square%' OR details::text LIKE '%zanoo-square.example%')
                """
            ),
            {"ws": WORKSPACE_ID, "new_name": NEW_WORKSPACE_NAME},
        ).rowcount

        # Load existing jobs for referencing
        existing_jobs = {
            r.title: r.id
            for r in conn.execute(
                text("SELECT id, title FROM public.jobs WHERE workspace_id = :ws"),
                {"ws": WORKSPACE_ID},
            )
        }

        # 4. Seed 4 new jobs + approved v1 job_versions + owner job_grants
        new_jobs_meta: Dict[str, Dict[str, Any]] = {
            "frontend": {
                "id": det_id("job:frontend"),
                "v1_id": det_id("jv:frontend:1"),
                "title": "Frontend Engineer",
                "role_title": "Frontend Engineer",
                "status": "open",
                "is_restricted": False,
                "location": "Remote",
                "seniority": "mid-senior",
                "min_years": 3.0,
                "days_ago": 28,
                "responsibilities": [
                    "Build fast, accessible recruiting dashboards and responsive workspace views.",
                    "Maintain clean component styling, state management, and keyboard navigation.",
                    "Collaborate closely with product designers and backend API engineers.",
                ],
                "requirements": [
                    {"id": "req_fe_js", "kind": "must_have", "skill": "JavaScript & TypeScript", "weight": 15, "aliases": ["React", "ES2022"]},
                    {"id": "req_fe_css", "kind": "must_have", "skill": "HTML & Modern CSS", "weight": 14, "aliases": ["responsive", "Grid", "Flexbox"]},
                    {"id": "req_fe_a11y", "kind": "must_have", "skill": "Accessibility & Testing", "weight": 12, "aliases": ["WCAG", "Playwright"]},
                    {"id": "req_fe_next", "kind": "nice_to_have", "skill": "Next.js & Performance", "weight": 6, "aliases": ["Vite", "Core Web Vitals"]},
                ],
            },
            "security": {
                "id": det_id("job:security"),
                "v1_id": det_id("jv:security:1"),
                "title": "Security Engineer",
                "role_title": "Security Engineer",
                "status": "open",
                "is_restricted": True,
                "location": "Lahore / Hybrid",
                "seniority": "senior",
                "min_years": 4.0,
                "days_ago": 24,
                "responsibilities": [
                    "Lead threat modeling, tenant-isolation reviews, and RBAC/RLS verification.",
                    "Manage secret rotation, webhook signature checks, and security telemetry.",
                    "Guide engineers on OWASP hardening and incident response readiness.",
                ],
                "requirements": [
                    {"id": "req_sec_app", "kind": "must_have", "skill": "AppSec & OWASP", "weight": 15, "aliases": ["CSRF", "XSS", "SSRF"]},
                    {"id": "req_sec_auth", "kind": "must_have", "skill": "Auth, RBAC & RLS", "weight": 15, "aliases": ["PostgreSQL", "OAuth", "HMAC"]},
                    {"id": "req_sec_cloud", "kind": "nice_to_have", "skill": "Cloud Security & IaC", "weight": 6, "aliases": ["AWS", "Terraform"]},
                ],
            },
            "qa": {
                "id": det_id("job:qa"),
                "v1_id": det_id("jv:qa:1"),
                "title": "QA Automation Engineer",
                "role_title": "QA Automation Engineer",
                "status": "open",
                "is_restricted": False,
                "location": "Islamabad / Remote",
                "seniority": "mid",
                "min_years": 2.5,
                "days_ago": 19,
                "responsibilities": [
                    "Automate end-to-end browser and API regression suites across releases.",
                    "Own flaky-test triage, deterministic fixtures, and release quality gates.",
                    "Partner with developers to catch regressions before merge.",
                ],
                "requirements": [
                    {"id": "req_qa_pw", "kind": "must_have", "skill": "Playwright & Browser E2E", "weight": 15, "aliases": ["Selenium", "Cypress"]},
                    {"id": "req_qa_py", "kind": "must_have", "skill": "Python & pytest", "weight": 14, "aliases": ["API testing", "REST"]},
                    {"id": "req_qa_ci", "kind": "nice_to_have", "skill": "CI/CD Pipelines", "weight": 6, "aliases": ["GitHub Actions", "Docker"]},
                ],
            },
            "eng_mgr": {
                "id": det_id("job:eng_mgr"),
                "v1_id": det_id("jv:eng_mgr:1"),
                "title": "Engineering Manager",
                "role_title": "Engineering Manager",
                "status": "open",
                "is_restricted": True,
                "location": "Lahore, Pakistan",
                "seniority": "lead",
                "min_years": 6.0,
                "days_ago": 16,
                "responsibilities": [
                    "Coach and grow a multi-disciplinary backend, frontend, and ML engineering team.",
                    "Drive quarterly planning, delivery predictability, and hiring quality.",
                    "Partner with founders on architecture strategy and technical roadmaps.",
                ],
                "requirements": [
                    {"id": "req_em_lead", "kind": "must_have", "skill": "Engineering Leadership", "weight": 15, "aliases": ["mentoring", "hiring"]},
                    {"id": "req_em_arch", "kind": "must_have", "skill": "SaaS Architecture", "weight": 15, "aliases": ["PostgreSQL", "Python", "microservices"]},
                    {"id": "req_em_ops", "kind": "nice_to_have", "skill": "Agile Delivery & SLOs", "weight": 6, "aliases": ["incident management"]},
                ],
            },
        }

        for key, jm in new_jobs_meta.items():
            created_at = now - timedelta(days=jm["days_ago"])
            updated_at = created_at + timedelta(days=1)
            conn.execute(
                text(
                    """
                    INSERT INTO public.jobs
                        (id, workspace_id, title, status, is_restricted, current_version, created_by, created_at, updated_at)
                    VALUES
                        (:id, :ws, :title, :status, :is_restricted, 1, :uid, :cat, :uat)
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
                    "cat": created_at,
                    "uat": updated_at,
                },
            )
            jd_hash = compute_jd_sha256(jm["role_title"], jm["requirements"], jm["responsibilities"])
            conn.execute(
                text(
                    """
                    INSERT INTO public.job_versions
                        (id, workspace_id, job_id, version, status, role_title, seniority,
                         minimum_experience_years, location, responsibilities_json, requirements_json,
                         jd_sha256, approved_by, approved_at, created_at)
                    VALUES
                        (:vid, :ws, :jid, 1, 'approved', :role_title, :seniority,
                         :min_years, :location, CAST(:resps AS jsonb), CAST(:reqs AS jsonb),
                         :jd_hash, :uid, :cat, :cat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "vid": jm["v1_id"],
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "role_title": jm["role_title"],
                    "seniority": jm["seniority"],
                    "min_years": jm["min_years"],
                    "location": jm["location"],
                    "resps": json.dumps(jm["responsibilities"]),
                    "reqs": json.dumps(jm["requirements"]),
                    "jd_hash": jd_hash,
                    "uid": OWNER_USER_ID,
                    "cat": created_at,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.job_grants
                        (id, workspace_id, job_id, user_id, job_role, can_export, granted_by, created_at, updated_at)
                    VALUES
                        (:gid, :ws, :jid, :uid, 'hiring_manager', true, :uid, :cat, :cat)
                    ON CONFLICT (workspace_id, job_id, user_id) DO NOTHING
                    """
                ),
                {
                    "gid": det_id(f"grant:{key}:owner"),
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "uid": OWNER_USER_ID,
                    "cat": created_at,
                },
            )

        # Lookup map for both existing and new jobs
        job_id_by_key: Dict[str, uuid.UUID] = {k: v["id"] for k, v in new_jobs_meta.items()}
        for title, jid in existing_jobs.items():
            if title == "Senior Backend Engineer":
                job_id_by_key["backend"] = jid
            elif title == "AI / ML Engineer":
                job_id_by_key["aiml"] = jid
            elif title == "Product Designer":
                job_id_by_key["designer"] = jid
            elif title == "Data Engineer":
                job_id_by_key["data_engineer"] = jid

        # 5. Seed 24 new candidates & applications (CAND-131 .. CAND-154)
        # (label, job_key, stage, days_ago, score_or_None)
        app_specs: List[Tuple[str, str, str, int, Optional[float]]] = [
            # Frontend Engineer (7)
            ("CAND-131", "frontend", "hired", 27, 93.0),
            ("CAND-132", "frontend", "offer", 17, 88.5),
            ("CAND-133", "frontend", "interviewing", 10, 84.0),
            ("CAND-134", "frontend", "shortlisted", 6, 77.5),
            ("CAND-135", "frontend", "screened", 3, 72.0),
            ("CAND-136", "frontend", "submitted", 1, None),
            ("CAND-137", "frontend", "rejected", 14, 46.5),
            # Security Engineer (5)
            ("CAND-138", "security", "interviewing", 15, 90.0),
            ("CAND-139", "security", "shortlisted", 9, 83.5),
            ("CAND-140", "security", "screened", 5, 74.5),
            ("CAND-141", "security", "submitted", 1, None),
            ("CAND-142", "security", "rejected", 21, 48.0),
            # QA Automation Engineer (5)
            ("CAND-143", "qa", "offer", 18, 87.0),
            ("CAND-144", "qa", "interviewing", 8, 80.5),
            ("CAND-145", "qa", "shortlisted", 4, 76.0),
            ("CAND-146", "qa", "screened", 2, 69.5),
            ("CAND-147", "qa", "submitted", 0, None),
            # Engineering Manager (4)
            ("CAND-148", "eng_mgr", "interviewing", 12, 92.0),
            ("CAND-149", "eng_mgr", "shortlisted", 7, 85.5),
            ("CAND-150", "eng_mgr", "screened", 3, 73.0),
            ("CAND-151", "eng_mgr", "withdrawn", 13, 78.0),
            # Extra recent candidates on existing jobs (3)
            ("CAND-152", "backend", "submitted", 0, None),
            ("CAND-153", "aiml", "screened", 1, None),
            ("CAND-154", "designer", "shortlisted", 2, None),
        ]

        app_map: Dict[str, Dict[str, Any]] = {}
        for idx, (label, job_key, stage, days_ago, score) in enumerate(app_specs, start=1):
            cand_id = det_id(f"cand:{label}")
            app_id = det_id(f"app:{label}")
            jid = job_id_by_key[job_key]
            created_at = now - timedelta(days=days_ago, hours=(idx % 6) + 1)
            updated_at = created_at + timedelta(hours=min(days_ago * 10, 24)) if stage != "submitted" else created_at
            conn.execute(
                text(
                    """
                    INSERT INTO public.candidates
                        (id, workspace_id, synthetic_label, external_ref_hmac, created_at, updated_at)
                    VALUES
                        (:cid, :ws, :slabel, :ext, :cat, :uat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "cid": cand_id,
                    "ws": WORKSPACE_ID,
                    "slabel": f"HS-{label}",
                    "ext": sha256_hex(f"havesolutions-ref:{label}"),
                    "cat": created_at,
                    "uat": updated_at,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.applications
                        (id, workspace_id, job_id, candidate_id, stage, owner_user_id, display_label, created_at, updated_at)
                    VALUES
                        (:aid, :ws, :jid, :cid, :stage, :uid, :label, :cat, :uat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "aid": app_id,
                    "ws": WORKSPACE_ID,
                    "jid": jid,
                    "cid": cand_id,
                    "stage": stage,
                    "uid": OWNER_USER_ID,
                    "label": label,
                    "cat": created_at,
                    "uat": updated_at,
                },
            )
            app_map[label] = {
                "app_id": app_id,
                "cand_id": cand_id,
                "job_key": job_key,
                "job_id": jid,
                "stage": stage,
                "score": score,
                "created_at": created_at,
            }

        # 6. Seed 4 new completed evaluation runs + tasks + run_candidates + matches
        run_specs = [
            ("frontend", ["CAND-131", "CAND-132", "CAND-133", "CAND-134", "CAND-135", "CAND-137"], 12),
            ("security", ["CAND-138", "CAND-139", "CAND-140", "CAND-142"], 10),
            ("qa", ["CAND-143", "CAND-144", "CAND-145", "CAND-146"], 7),
            ("eng_mgr", ["CAND-148", "CAND-149", "CAND-150", "CAND-151"], 5),
        ]
        for job_key, labels, days_ago in run_specs:
            jm = new_jobs_meta[job_key]
            run_id = det_id(f"run:{job_key}")
            task_id = det_id(f"task:{job_key}")
            created_at = now - timedelta(days=days_ago, hours=2)
            completed_at = created_at + timedelta(minutes=6)
            conn.execute(
                text(
                    """
                    INSERT INTO public.evaluation_runs
                        (id, workspace_id, job_id, job_version_id, triggered_by, idempotency_key,
                         request_fingerprint, provider, model, config_snapshot_json, status,
                         total_submitted, total_reviewed, failed_count, created_at, completed_at)
                    VALUES
                        (:rid, :ws, :jid, :vid, :uid, :ikey,
                         :fp, 'mock', 'seed-v2', CAST(:cfg AS jsonb), 'completed',
                         :tot, :tot, 0, :cat, :done)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "rid": run_id,
                    "ws": WORKSPACE_ID,
                    "jid": jm["id"],
                    "vid": jm["v1_id"],
                    "uid": OWNER_USER_ID,
                    "ikey": f"hs-seed-run-{job_key}",
                    "fp": sha256_hex(f"hs-seed-fp:{job_key}"),
                    "cfg": json.dumps({"seeded": True, "workspace": NEW_WORKSPACE_NAME, "job": jm["title"]}),
                    "tot": len(labels),
                    "cat": created_at,
                    "done": completed_at,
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
                         'vera-seed-worker', :trace, :cat, :done)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "tid": task_id,
                    "ws": WORKSPACE_ID,
                    "rid": run_id,
                    "trace": f"tr_hs_{job_key}",
                    "cat": created_at,
                    "done": completed_at,
                },
            )
            ranked = sorted(labels, key=lambda l: float(app_map[l]["score"] or 0), reverse=True)
            for rank, lbl in enumerate(ranked, start=1):
                sc = float(app_map[lbl]["score"] or 0)
                verdict = score_to_verdict(sc)
                rc_id = det_id(f"rc:{job_key}:{lbl}")
                conn.execute(
                    text(
                        """
                        INSERT INTO public.run_candidates
                            (id, workspace_id, run_id, application_id, candidate_label, status,
                             rank, score, verdict, breakdown_json, flag_kinds_json, created_at)
                        VALUES
                            (:rcid, :ws, :rid, :aid, :lbl, 'ranked',
                             :rank, :score, :verdict, CAST(:bd AS jsonb), '[]'::jsonb, :cat)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "rcid": rc_id,
                        "ws": WORKSPACE_ID,
                        "rid": run_id,
                        "aid": app_map[lbl]["app_id"],
                        "lbl": lbl,
                        "rank": rank,
                        "score": sc,
                        "verdict": verdict,
                        "bd": json.dumps(make_breakdown(sc)),
                        "cat": completed_at,
                    },
                )
                for r_idx, req in enumerate(jm["requirements"]):
                    strength = (
                        "STRONG_PRODUCTION_EVIDENCE" if sc >= 88
                        else "PROFESSIONAL_EVIDENCE" if sc >= 75
                        else "PROJECT_EVIDENCE" if sc >= 62
                        else "MENTIONED" if r_idx % 2 == 0
                        else "NOT_FOUND"
                    )
                    conn.execute(
                        text(
                            """
                            INSERT INTO public.run_candidate_matches
                                (id, workspace_id, run_candidate_id, requirement_id, skill,
                                 strength, source, verified, years_claimed, created_at)
                            VALUES
                                (:mid, :ws, :rcid, :req_id, :skill,
                                 :strength, 'resume', :verified, :years, :cat)
                            ON CONFLICT (id) DO NOTHING
                            """
                        ),
                        {
                            "mid": det_id(f"rcm:{job_key}:{lbl}:{req['id']}"),
                            "ws": WORKSPACE_ID,
                            "rcid": rc_id,
                            "req_id": req["id"],
                            "skill": req["skill"],
                            "strength": strength,
                            "verified": strength in ("STRONG_PRODUCTION_EVIDENCE", "PROFESSIONAL_EVIDENCE"),
                            "years": round(max(1.0, sc / 16.0 - r_idx * 0.4), 1),
                            "cat": completed_at,
                        },
                    )

        # 7. Seed 8 new redacted resume sources + versions + passages
        source_specs = [
            ("CAND-131", [
                ("summary", "Summary", "[REDACTED_NAME] is a frontend engineer building accessible React and TypeScript workspaces with strong Core Web Vitals."),
                ("experience", "Experience", "Led design-system migration across 40+ Next.js and CSS Grid views, cutting bundle size by 34% and achieving WCAG AA."),
            ]),
            ("CAND-132", [
                ("summary", "Summary", "[REDACTED_NAME] specializes in responsive SaaS dashboards, semantic HTML, modern CSS, and Playwright end-to-end verification."),
                ("experience", "Experience", "Delivered multi-theme component library in TypeScript and Vite supporting keyboard-first enterprise workflows."),
            ]),
            ("CAND-138", [
                ("summary", "Summary", "[REDACTED_NAME] is a senior application security engineer focused on multi-tenant SaaS, OWASP ASVS, and PostgreSQL RLS."),
                ("experience", "Experience", "Hardened HMAC webhook verification, CSRF defenses, and session rotation across Python microservices on AWS."),
            ]),
            ("CAND-139", [
                ("summary", "Summary", "[REDACTED_NAME] designs threat models, zero-trust RBAC policies, and Terraform cloud security guardrails."),
                ("experience", "Experience", "Ran quarterly penetration tests and automated SSRF/XSS regression checks inside GitHub Actions pipelines."),
            ]),
            ("CAND-143", [
                ("summary", "Summary", "[REDACTED_NAME] is a QA automation engineer specializing in Playwright, pytest, and deterministic API contract testing."),
                ("experience", "Experience", "Built parallel browser regression suite cutting release verification time from 6 hours to 18 minutes in Docker CI."),
            ]),
            ("CAND-144", [
                ("summary", "Summary", "[REDACTED_NAME] builds Python REST test harnesses, Cypress suites, and flaky-test quarantine dashboards."),
                ("experience", "Experience", "Maintained automated smoke checks for PostgreSQL migrations and multi-role access matrices."),
            ]),
            ("CAND-148", [
                ("summary", "Summary", "[REDACTED_NAME] is an engineering manager who scaled platform teams from 6 to 24 engineers delivering B2B SaaS products."),
                ("experience", "Experience", "Instituted clear hiring rubrics, quarterly SLO planning, and incident postmortem culture across Python and React squads."),
            ]),
            ("CAND-149", [
                ("summary", "Summary", "[REDACTED_NAME] leads full-stack engineering teams focused on PostgreSQL reliability, microservices, and mentorship."),
                ("experience", "Experience", "Reduced lead time for changes by 48% while maintaining 99.95% uptime across customer-facing APIs."),
            ]),
        ]
        for lbl, sections in source_specs:
            info = app_map[lbl]
            src_id = det_id(f"src:{lbl}")
            sv_id = det_id(f"sv:{lbl}:1")
            full_text = "\n\n".join(f"{title}\n{body}" for _, title, body in sections)
            c_at = info["created_at"]
            conn.execute(
                text(
                    """
                    INSERT INTO public.sources
                        (id, workspace_id, job_id, application_id, kind, source_key,
                         current_version, status, is_withdrawn, created_by, created_at, updated_at)
                    VALUES
                        (:sid, :ws, :jid, :aid, 'resume', 'resume',
                         1, 'active', false, :uid, :cat, :cat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {"sid": src_id, "ws": WORKSPACE_ID, "jid": info["job_id"], "aid": info["app_id"], "uid": OWNER_USER_ID, "cat": c_at},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO public.source_versions
                        (id, workspace_id, job_id, source_id, application_id, version, kind,
                         content_sha256, object_key, byte_size, mime_type, origin_ref_hmac,
                         captured_at, extraction_version, redaction_version, chunking_version,
                         processing_state, page_count, redacted_text, redacted_text_sha256,
                         location_map_json, source_metadata_json, created_at)
                    VALUES
                        (:svid, :ws, :jid, :sid, :aid, 1, 'resume',
                         :csha, :okey, :bsize, 'application/pdf', :ohmac,
                         :cat, 'v1', 'v1', 'v1',
                         'chunked', 1, :rtxt, :rsha,
                         '{}'::jsonb, CAST(:meta AS jsonb), :cat)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "svid": sv_id,
                    "ws": WORKSPACE_ID,
                    "jid": info["job_id"],
                    "sid": src_id,
                    "aid": info["app_id"],
                    "csha": sha256_hex(f"hs-src-content:{lbl}"),
                    "okey": f"seed/havesolutions/{lbl.lower()}.pdf",
                    "bsize": len(full_text.encode("utf-8")) * 12,
                    "ohmac": sha256_hex(f"hs-src-origin:{lbl}"),
                    "cat": c_at,
                    "rtxt": full_text,
                    "rsha": sha256_hex(full_text),
                    "meta": json.dumps({"seeded": True, "label": lbl}),
                },
            )
            cursor = 0
            for p_idx, (skind, stitle, sbody) in enumerate(sections):
                chunk = f"{stitle}\n{sbody}"
                start = full_text.index(chunk, cursor)
                end = start + len(chunk)
                cursor = end
                conn.execute(
                    text(
                        """
                        INSERT INTO public.source_passages
                            (id, workspace_id, job_id, source_id, source_version_id, application_id,
                             redaction_version, chunking_version, passage_index, section_kind, section_title,
                             redacted_text, text_sha256, char_start, char_end, page_number, page_start, page_end,
                             paragraph_start, paragraph_end, heading_path, token_count, locator_json, created_at)
                        VALUES
                            (:pid, :ws, :jid, :sid, :svid, :aid,
                             'v1', 'v1', :pidx, :skind, :stitle,
                             :rtxt, :tsha, :cstart, :cend, 1, 1, 1,
                             :pidx, :pidx, :hpath, :tcnt, CAST(:loc AS jsonb), :cat)
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "pid": det_id(f"sp:{lbl}:{p_idx}"),
                        "ws": WORKSPACE_ID,
                        "jid": info["job_id"],
                        "sid": src_id,
                        "svid": sv_id,
                        "aid": info["app_id"],
                        "pidx": p_idx,
                        "skind": skind,
                        "stitle": stitle,
                        "rtxt": chunk,
                        "tsha": sha256_hex(chunk),
                        "cstart": start,
                        "cend": end,
                        "hpath": stitle,
                        "tcnt": max(1, len(chunk.split())),
                        "loc": json.dumps({"page": 1, "section": stitle}),
                        "cat": c_at,
                    },
                )

        # 8. Seed new recruiting records (non-overlapping against EXISTING interview_slots!)
        existing_ranges: List[Tuple[str, datetime, datetime]] = []
        for r in conn.execute(
            text("SELECT record_id, lower(slot) AS s, upper(slot) AS e FROM vera_security.interview_slots WHERE workspace_id = :ws"),
            {"ws": WORKSPACE_ID},
        ):
            existing_ranges.append((f"existing:{r.record_id}", r.s, r.e))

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
        ) -> uuid.UUID:
            rid = det_id(f"rec:{tag}")
            # Skip overlap check if this exact record already exists (idempotent re-run)
            already = conn.execute(text("SELECT 1 FROM public.recruiting_records WHERE id = :id"), {"id": rid}).first()
            if already:
                return rid
            jid = job_id_by_key[job_key] if job_key else None
            aid = app_map[app_label]["app_id"] if app_label else None
            c_at = created_at or now
            if kind in ("interview", "call") and state == "scheduled":
                assert starts_at and ends_at and ends_at > starts_at, f"Bad slot for {tag}"
                for prev_tag, ps, pe in existing_ranges:
                    if starts_at < pe and ends_at > ps:
                        raise RuntimeError(f"Schedule overlap between {tag} ({starts_at}..{ends_at}) and {prev_tag} ({ps}..{pe})")
                existing_ranges.append((tag, starts_at, ends_at))
            if kind == "career":
                conn.execute(
                    text(
                        """
                        INSERT INTO public.recruiting_records
                            (id, workspace_id, job_id, application_id, author, kind, state,
                             delivery, receipt, details, starts_at, ends_at, revision, created_at, updated_at)
                        VALUES
                            (:id, :ws, :jid, NULL, :uid, 'career', :state,
                             NULL, NULL, CAST(:details AS jsonb), NULL, NULL, 1, :cat, :cat)
                        ON CONFLICT (workspace_id, job_id) WHERE kind = 'career' AND state = 'published' DO NOTHING
                        """
                    ),
                    {"id": rid, "ws": WORKSPACE_ID, "jid": jid, "uid": OWNER_USER_ID, "state": state, "details": json.dumps(details), "cat": c_at},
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
                             :delivery, :receipt, :dby, CAST(:details AS jsonb), :sat, :eat, 1, :cat, :cat)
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
                        "dby": OWNER_USER_ID if delivery else None,
                        "details": json.dumps(details),
                        "sat": starts_at,
                        "eat": ends_at,
                        "cat": c_at,
                    },
                )
            return rid

        # Future non-overlapping interview & call slots (days +3, +5, +7, +8, +9, +10)
        interviews = [
            ("int:fe1", "frontend", "CAND-133", "scheduled",
             {"recipient": "cand-133@example.invalid", "topic": "Frontend Architecture & Accessibility Review"},
             today_utc + timedelta(days=3, hours=15), today_utc + timedelta(days=3, hours=16), now - timedelta(days=2)),
            ("int:sec1", "security", "CAND-138", "scheduled",
             {"recipient": "cand-138@example.invalid", "topic": "Threat Modeling & RLS Deep Dive"},
             today_utc + timedelta(days=5, hours=11), today_utc + timedelta(days=5, hours=12), now - timedelta(days=1)),
            ("int:qa1", "qa", "CAND-144", "scheduled",
             {"recipient": "cand-144@example.invalid", "topic": "Playwright Automation Pairing"},
             today_utc + timedelta(days=7, hours=10), today_utc + timedelta(days=7, hours=11), now - timedelta(days=1)),
            ("int:em1", "eng_mgr", "CAND-148", "scheduled",
             {"recipient": "cand-148@example.invalid", "topic": "Leadership & Delivery Panel"},
             today_utc + timedelta(days=8, hours=12), today_utc + timedelta(days=8, hours=13), now - timedelta(hours=10)),
            ("int:fe_done", "frontend", "CAND-131", "completed",
             {"recipient": "cand-131@example.invalid", "topic": "Final Loop — Frontend Systems"},
             now - timedelta(days=20, hours=3), now - timedelta(days=20, hours=2), now - timedelta(days=24)),
            ("int:qa_done", "qa", "CAND-143", "completed",
             {"recipient": "cand-143@example.invalid", "topic": "Final Loop — Quality Engineering"},
             now - timedelta(days=11, hours=4), now - timedelta(days=11, hours=3), now - timedelta(days=15)),
        ]
        for tag, jk, lbl, st, det, sat, eat, cat in interviews:
            insert_record(tag, "interview", st, det, job_key=jk, app_label=lbl, starts_at=sat, ends_at=eat, created_at=cat,
                          delivery="booked" if st == "scheduled" else "completed",
                          receipt=f"rcpt-hs-{tag.replace(':', '-')}" if st == "completed" else None)

        calls = [
            ("call:fe1", "frontend", "CAND-134", "scheduled",
             {"phone": "+923001112233", "consent": "confirmed", "recording": "off", "topic": "Recruiter Intro — Frontend Engineer"},
             today_utc + timedelta(days=9, hours=10), today_utc + timedelta(days=9, hours=10, minutes=30), now - timedelta(days=1)),
            ("call:sec1", "security", "CAND-139", "scheduled",
             {"phone": "+923004445566", "consent": "confirmed", "recording": "off", "topic": "Hiring Manager Intro — Security"},
             today_utc + timedelta(days=10, hours=11), today_utc + timedelta(days=10, hours=11, minutes=30), now - timedelta(hours=8)),
            ("call:fe_done", "frontend", "CAND-132", "completed",
             {"phone": "+923007778899", "consent": "confirmed", "recording": "off", "topic": "Design Systems Screening Call",
              "summary": "Strong CSS architecture and TypeScript rigor; clear communication around WCAG trade-offs."},
             now - timedelta(days=9, hours=3), now - timedelta(days=9, hours=2, minutes=30), now - timedelta(days=10)),
            ("call:qa_done", "qa", "CAND-143", "completed",
             {"phone": "+923002223344", "consent": "confirmed", "recording": "off", "topic": "Automation Strategy Screen",
              "summary": "Built reliable Playwright CI pipelines and reduced flake rates below 1%."},
             now - timedelta(days=13, hours=5), now - timedelta(days=13, hours=4, minutes=30), now - timedelta(days=14)),
            ("call:em_done", "eng_mgr", "CAND-148", "completed",
             {"phone": "+923009998877", "consent": "confirmed", "recording": "off", "topic": "Founder Alignment Call",
              "summary": "Strong coaching mindset with concrete examples of shipping reliable SaaS platforms."},
             now - timedelta(days=6, hours=4), now - timedelta(days=6, hours=3, minutes=30), now - timedelta(days=8)),
        ]
        for tag, jk, lbl, st, det, sat, eat, cat in calls:
            insert_record(tag, "call", st, det, job_key=jk, app_label=lbl, starts_at=sat, ends_at=eat, created_at=cat,
                          delivery="booked" if st == "scheduled" else "completed",
                          receipt=f"rcpt-hs-{tag.replace(':', '-')}" if st == "completed" else None)

        reviews = [
            ("rev:131", "frontend", "CAND-131", "Exceptional TypeScript and WCAG mastery; strong ownership across design systems.", 23),
            ("rev:132", "frontend", "CAND-132", "Solid component architecture and responsive layout instincts. Recommended for offer.", 12),
            ("rev:138", "security", "CAND-138", "Deep understanding of PostgreSQL RLS, CSRF, and tenant isolation boundaries.", 11),
            ("rev:143", "qa", "CAND-143", "Practical Playwright and pytest automation skills; zero fluff.", 9),
            ("rev:148", "eng_mgr", "CAND-148", "Proven leader with balanced engineering depth and delivery rigor.", 7),
            ("rev:149", "eng_mgr", "CAND-149", "Strong operational discipline; great candidate for platform leadership.", 4),
        ]
        for tag, jk, lbl, txt, dago in reviews:
            insert_record(tag, "review", "saved", {"assessment": txt}, job_key=jk, app_label=lbl, created_at=now - timedelta(days=dago))

        notes = [
            ("note:133", "frontend", "CAND-133", "Ask about state sync strategy for live dashboard filters.", 6),
            ("note:138", "security", "CAND-138", "Prefers hybrid schedule in Lahore; available to start in 3 weeks.", 8),
            ("note:139", "security", "CAND-139", "Impressive Terraform guardrail portfolio; double-check AWS KMS experience.", 5),
            ("note:144", "qa", "CAND-144", "Walk through deterministic test fixture setup during pairing round.", 4),
            ("note:148", "eng_mgr", "CAND-148", "Aligned on engineering hiring quality bar at Have's Solutions.", 3),
            ("note:152", "backend", "CAND-152", "Fresh application received today; schedule initial screen next week.", 0),
        ]
        for tag, jk, lbl, txt, dago in notes:
            insert_record(tag, "note", "saved", {"note": txt}, job_key=jk, app_label=lbl, created_at=now - timedelta(days=dago))

        outreaches = [
            ("out:133", "frontend", "CAND-133", "approved", "Next steps for Frontend Engineer at Have's Solutions",
             "Thank you for your interest in Have's Solutions. Looking forward to our upcoming architecture review.", 3),
            ("out:138", "security", "CAND-138", "approved", "Security Engineer Technical Round at Have's Solutions",
             "We are excited to dive into threat modeling and PostgreSQL RLS with you this week.", 2),
            ("out:144", "qa", "CAND-144", "draft", "QA Automation Pairing Details",
             "Sharing the brief outline for next week's Playwright pairing session at Have's Solutions.", 1),
            ("out:149", "eng_mgr", "CAND-149", "draft", "Intro Conversation — Engineering Manager",
             "Would love to schedule a 30-minute conversation about leading engineering at Have's Solutions.", 1),
        ]
        for tag, jk, lbl, st, subj, msg, dago in outreaches:
            insert_record(tag, "outreach", st, {"recipient": f"{lbl.lower()}@example.invalid", "subject": subj, "message": msg},
                          job_key=jk, app_label=lbl, created_at=now - timedelta(days=dago))

        offers = [
            ("off:132", "frontend", "CAND-132", "approved", "Full-time Frontend Engineer · Remote · Equity + health benefits.", 2),
            ("off:143", "qa", "CAND-143", "draft", "Full-time QA Automation Engineer · Islamabad/Remote · Competitive package.", 1),
        ]
        for tag, jk, lbl, st, terms, dago in offers:
            insert_record(tag, "offer", st, {"recipient": f"{lbl.lower()}@example.invalid", "terms": terms},
                          job_key=jk, app_label=lbl, created_at=now - timedelta(days=dago))

        r1 = insert_record("ref:131", "referral", "saved", {"referrer": "EMP-014"}, job_key="frontend", app_label="CAND-131", created_at=now - timedelta(days=27))
        insert_record("ref:138", "referral", "saved", {"referrer": "EMP-008"}, job_key="security", app_label="CAND-138", created_at=now - timedelta(days=15))
        insert_record("ref:148", "referral", "saved", {"referrer": "EMP-003"}, job_key="eng_mgr", app_label="CAND-148", created_at=now - timedelta(days=12))
        insert_record("rew:131", "reward", "draft", {"referral": str(r1), "amount": "500.00", "currency": "USD"}, job_key="frontend", app_label="CAND-131", created_at=now - timedelta(days=1))

        insert_record("list:fe_top", "list", "saved", {"list_name": "Frontend Finalists"}, job_key="frontend", app_label="CAND-132", created_at=now - timedelta(days=4))
        insert_record("list:sec_top", "list", "saved", {"list_name": "Security Shortlist"}, job_key="security", app_label="CAND-138", created_at=now - timedelta(days=3))

        insert_record("search:pw", "search", "saved", {"query": "Playwright"}, job_key="qa", created_at=now - timedelta(days=2))
        insert_record("search:rls", "search", "saved", {"query": "RLS"}, job_key="security", created_at=now - timedelta(days=1))

        insert_record("rep:fe_snap", "report", "saved", {"name": "Frontend Q4 Snapshot", "stages": {"submitted": 1, "screened": 1, "shortlisted": 1, "interviewing": 1, "offer": 1, "hired": 1, "rejected": 1}}, job_key="frontend", created_at=now - timedelta(days=2))
        insert_record("rep:sec_snap", "report", "saved", {"name": "Security Hiring Snapshot", "stages": {"submitted": 1, "screened": 1, "shortlisted": 1, "interviewing": 1, "rejected": 1}}, job_key="security", created_at=now - timedelta(days=1))

        insert_record("car:frontend", "career", "published", {
            "title": "Frontend Engineer",
            "version": 1,
            "apply_url": "https://careers.havesolutions.example/apply/frontend-engineer",
            "description": "Join Have's Solutions to build fast, accessible recruiting dashboards and responsive workspace experiences. Remote-first engineering team.",
        }, job_key="frontend", created_at=now - timedelta(days=20))
        insert_record("car:qa", "career", "published", {
            "title": "QA Automation Engineer",
            "version": 1,
            "apply_url": "https://careers.havesolutions.example/apply/qa-automation-engineer",
            "description": "Own end-to-end Playwright and Python API test automation at Have's Solutions. Islamabad or Remote.",
        }, job_key="qa", created_at=now - timedelta(days=14))

        # 9. Audit logs
        audits = [
            ("aud:rename", "workspace.updated", "workspace", str(WORKSPACE_ID),
             {"old_name": old_ws_name, "new_name": NEW_WORKSPACE_NAME, "owner_email": NEW_OWNER_EMAIL}, 0),
            ("aud:job_fe", "job.created", "job", str(new_jobs_meta["frontend"]["id"]), {"title": "Frontend Engineer"}, 28),
            ("aud:job_sec", "job.created", "job", str(new_jobs_meta["security"]["id"]), {"title": "Security Engineer"}, 24),
            ("aud:job_qa", "job.created", "job", str(new_jobs_meta["qa"]["id"]), {"title": "QA Automation Engineer"}, 19),
            ("aud:job_em", "job.created", "job", str(new_jobs_meta["eng_mgr"]["id"]), {"title": "Engineering Manager"}, 16),
            ("aud:run_fe", "evaluation_run.completed", "evaluation_run", str(det_id("run:frontend")), {"total_reviewed": 6}, 12),
            ("aud:run_sec", "evaluation_run.completed", "evaluation_run", str(det_id("run:security")), {"total_reviewed": 4}, 10),
            ("aud:run_qa", "evaluation_run.completed", "evaluation_run", str(det_id("run:qa")), {"total_reviewed": 4}, 7),
            ("aud:run_em", "evaluation_run.completed", "evaluation_run", str(det_id("run:eng_mgr")), {"total_reviewed": 4}, 5),
        ]
        for tag, action, rtype, rid_str, meta, dago in audits:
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
                    "trace": f"tr_hs_{tag.replace(':', '_')}",
                    "meta": json.dumps(meta),
                    "cat": now - timedelta(days=dago),
                },
            )

        # Read back verified counts and identity state
        final_ws = conn.execute(text("SELECT name FROM public.workspaces WHERE id = :ws"), {"ws": WORKSPACE_ID}).scalar_one()
        final_email = conn.execute(text("SELECT email FROM public.users WHERE id = :uid"), {"uid": OWNER_USER_ID}).scalar_one()
        case_lookup = conn.execute(
            text("SELECT email FROM public.users WHERE lower(email) = lower(:em)"),
            {"em": "WorkSpace@havesolutions.com"},
        ).scalar_one()
        counts = {}
        for t in ("jobs", "job_versions", "job_grants", "candidates", "applications", "evaluation_runs",
                  "evaluation_tasks", "run_candidates", "run_candidate_matches", "sources",
                  "source_versions", "source_passages", "recruiting_records", "audit_logs"):
            counts[t] = int(conn.execute(text(f"SELECT count(*) FROM public.{t} WHERE workspace_id = :ws"), {"ws": WORKSPACE_ID}).scalar_one())
        counts["interview_slots"] = int(conn.execute(text("SELECT count(*) FROM vera_security.interview_slots WHERE workspace_id = :ws"), {"ws": WORKSPACE_ID}).scalar_one())

    return {
        "old_workspace_name": old_ws_name,
        "workspace_name": final_ws,
        "old_owner_email": old_email,
        "owner_email": final_email,
        "case_insensitive_login_lookup": case_lookup,
        "rebranded_existing_records": rebranded_records,
        "counts": counts,
    }


def verify_rls(app_engine: Engine) -> Dict[str, Any]:
    with app_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": str(OWNER_USER_ID)})
        conn.execute(text("SELECT set_config('app.current_workspace_id', :ws, true)"), {"ws": str(WORKSPACE_ID)})
        out = {
            t: int(conn.execute(text(f"SELECT count(*) FROM public.{t}")).scalar_one())
            for t in ("jobs", "applications", "evaluation_runs", "run_candidates", "sources", "recruiting_records", "audit_logs")
        }
        out["stages"] = {
            r.stage: int(r.cnt)
            for r in conn.execute(text("SELECT stage, count(*) AS cnt FROM public.applications GROUP BY stage ORDER BY stage"))
        }
        return out


def main() -> int:
    admin_engine = make_engine("postgres", "admin")
    app_engine = make_engine("vera_app", "app")
    try:
        summary = apply_rebrand_and_seed(admin_engine)
        rls = verify_rls(app_engine)
    finally:
        admin_engine.dispose()
        app_engine.dispose()

    print("SUMMARY=" + json.dumps(summary, sort_keys=True))
    print("RLS_APP=" + json.dumps(rls, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
