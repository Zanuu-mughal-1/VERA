"""B02-T8 tests: Synthetic multi-workspace seeder, retention cleanup CLI, DB target safety,
PostgreSQL RLS isolation, RBAC role matrix, B01/RAG integrity audits, and T06/T07 verification gate.
"""

from __future__ import annotations

import io
import os
import re
import secrets
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import pytest

from scripts.cleanup_b02 import (
    CleanupError,
    prune_expired_security_records,
    resolve_cleanup_database_url,
)
from scripts.seed_b02_synthetic import (
    SeederSafetyError,
    resolve_seeder_database_urls,
    seed_synthetic_data,
)

ROOT = Path(__file__).resolve().parents[1]
TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _csprng() -> str:
    return secrets.token_urlsafe(32)


def _require_pg_t8_urls() -> tuple[str, str]:
    from dotenv import load_dotenv

    load_dotenv()
    admin_url = (os.environ.get("TEST_DATABASE_ADMIN_URL") or "").strip()
    app_url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL / TEST_DATABASE_URL not configured; live PG verification pending")

    for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (os.environ.get(forbidden_key) or "").strip()
        if forbidden_val and admin_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}", pytrace=False)
        if forbidden_val and app_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_URL must not alias {forbidden_key}", pytrace=False)

    for label, url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg on non-_test DB for {label}: {db_name!r}", pytrace=False)
    return admin_url, app_url


def _make_pdf_bytes(text_body: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text_body)
    data = doc.tobytes()
    doc.close()
    return data


def _cleanup_seeded_prefix(admin_engine, *, prefix: str, extra_emails: list[str] | None = None, settings=None) -> None:
    import sqlalchemy as sa
    from app.auth.rate_limit import derive_account_bucket_hmac, derive_ip_bucket_hmac

    clean_prefix = prefix.strip().lower()
    with admin_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
        ws_ids = conn.execute(
            sa.text("SELECT id FROM public.workspaces WHERE slug IN (:a, :b)"),
            {"a": f"{clean_prefix}-alpha", "b": f"{clean_prefix}-beta"},
        ).scalars().all()
        user_ids = conn.execute(
            sa.text("SELECT id FROM public.users WHERE email LIKE :pat"),
            {"pat": f"{clean_prefix}-%@synthetic.vera.invalid"},
        ).scalars().all()

        if ws_ids:
            conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.run_candidate_matches WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.run_candidates WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.evaluation_tasks WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.evaluation_runs WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("ALTER TABLE public.job_versions DISABLE TRIGGER trg_prevent_job_version_mutation"))
            try:
                conn.execute(sa.text("DELETE FROM public.job_versions WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            finally:
                conn.execute(sa.text("ALTER TABLE public.job_versions ENABLE TRIGGER trg_prevent_job_version_mutation"))
            conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = ANY(:ws)"), {"ws": ws_ids})
            conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = ANY(:ws)"), {"ws": ws_ids})

        if user_ids:
            conn.execute(
                sa.text("DELETE FROM public.audit_logs WHERE resource_id = ANY(:rids)"),
                {"rids": [str(u) for u in user_ids]},
            )
            conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:us)"), {"us": user_ids})

        if settings is not None and extra_emails:
            buckets = [derive_ip_bucket_hmac("127.0.0.1", settings)] + [
                derive_account_bucket_hmac(em, settings) for em in extra_emails
            ]
            conn.execute(
                sa.text("DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:bs)"),
                {"bs": buckets},
            )


# ---------------------------------------------------------------------------
# Offline Safety, B01 Integrity & RAG-Exclusion Gate Tests
# ---------------------------------------------------------------------------


def test_seeder_and_cleanup_reject_missing_unsafe_and_production_urls():
    # 1. Missing URLs -> never fall back silently
    with pytest.raises(SeederSafetyError):
        resolve_seeder_database_urls(
            target="test",
            env={
                "DATABASE_ADMIN_URL": "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_dev",
                "DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_dev",
            },
        )
    with pytest.raises(CleanupError):
        resolve_cleanup_database_url(
            target="test",
            env={"DATABASE_ADMIN_URL": "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_dev"},
        )

    # 2. Default 'test' target rejects production, postgres, or vera_dev DBs
    for unsafe_db in ("vera_prod", "production", "postgres", "vera_dev", "test_db_prod"):
        with pytest.raises(SeederSafetyError):
            resolve_seeder_database_urls(
                target="test",
                env={
                    "TEST_DATABASE_ADMIN_URL": f"postgresql+psycopg://vera_test_admin:pw@localhost:5432/{unsafe_db}",
                    "TEST_DATABASE_URL": f"postgresql+psycopg://vera_app:pw@localhost:5432/{unsafe_db}",
                },
            )
        with pytest.raises(CleanupError):
            resolve_cleanup_database_url(
                target="test",
                env={
                    "TEST_DATABASE_ADMIN_URL": f"postgresql+psycopg://vera_test_admin:pw@localhost:5432/{unsafe_db}",
                },
            )

    # 3. Malformed / non-PostgreSQL URLs rejected
    for bad_url in ("not-a-url", "sqlite:///tmp_test.db", "postgresql+psycopg://vera_test_admin:pw@localhost:5432/"):
        with pytest.raises(SeederSafetyError):
            resolve_seeder_database_urls(
                target="test",
                env={
                    "TEST_DATABASE_ADMIN_URL": bad_url,
                    "TEST_DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
                },
            )
    # 4. Aliasing between TEST_* and DATABASE_* rejected
    shared = "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_test"
    with pytest.raises(SeederSafetyError):
        resolve_seeder_database_urls(
            target="test",
            env={
                "TEST_DATABASE_ADMIN_URL": shared,
                "TEST_DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
                "DATABASE_ADMIN_URL": shared,
            },
        )
    # 5. Mismatched admin/app DBs rejected
    with pytest.raises(SeederSafetyError):
        resolve_seeder_database_urls(
            target="test",
            env={
                "TEST_DATABASE_ADMIN_URL": "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_a_test",
                "TEST_DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_b_test",
            },
        )

    # 6. Explicit '--target dev' rejects everything except exact 'vera_dev'
    for bad_dev_db in ("vera_prod", "vera_test", "postgres", "vera_dev_2"):
        with pytest.raises(SeederSafetyError):
            resolve_seeder_database_urls(
                target="dev",
                env={
                    "DATABASE_ADMIN_URL": f"postgresql+psycopg://vera_operator:pw@localhost:5432/{bad_dev_db}",
                    "DATABASE_URL": f"postgresql+psycopg://vera_app:pw@localhost:5432/{bad_dev_db}",
                },
            )
        with pytest.raises(CleanupError):
            resolve_cleanup_database_url(
                target="dev",
                env={"DATABASE_ADMIN_URL": f"postgresql+psycopg://vera_operator:pw@localhost:5432/{bad_dev_db}"},
            )

    # Valid 'test' and 'dev' URLs resolve cleanly
    t_adm, t_app = resolve_seeder_database_urls(
        target="test",
        env={
            "TEST_DATABASE_ADMIN_URL": "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_test",
            "TEST_DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test",
        },
    )
    assert t_adm.endswith("/vera_test") and t_app.endswith("/vera_test")

    d_adm, d_app = resolve_seeder_database_urls(
        target="dev",
        env={
            "DATABASE_ADMIN_URL": "postgresql+psycopg://vera_operator:pw@localhost:5432/vera_dev",
            "DATABASE_URL": "postgresql+psycopg://vera_app:pw@localhost:5432/vera_dev",
        },
    )
    assert d_adm.endswith("/vera_dev") and d_app.endswith("/vera_dev")

    # 7. Cleanup retention validation
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, session_days=0)  # type: ignore[arg-type]
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, attempt_days=-1)  # type: ignore[arg-type]

    # Reject non-integer retention values
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, session_days=1.5)  # type: ignore[arg-type]
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, attempt_days=2.5)  # type: ignore[arg-type]
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, session_days=True)  # type: ignore[arg-type]
    with pytest.raises(CleanupError):
        prune_expired_security_records(None, attempt_days="7")  # type: ignore[arg-type]





def test_b01_protected_files_and_legacy_routes_integrity_gate():
    proc = subprocess.run(
        [
            "git",
            "diff",
            "HEAD",
            "--",
            "app/pipeline.py",
            "app/scoring",
            "app/tools",
            "app/agents",
            "app/llm",
            "app/reporting/export.py",
            "tests/baseline",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "", f"Protected B01 files were modified:\n{proc.stdout}"

    from frontend.web_app import _RUN_CACHE, app as web_app

    assert isinstance(_RUN_CACHE, dict)
    registered_rules = {r.rule for r in web_app.url_map.iter_rules()}
    for legacy_rule in (
        "/",
        "/api/config",
        "/api/sample-jd",
        "/api/evaluate",
        "/api/export/<run_id>/<fmt>",
    ):
        assert legacy_rule in registered_rules


def test_rag_pgvector_embeddings_and_ask_vera_excluded():
    import ast

    req_txt = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for banned_dep in ("pgvector", "qdrant", "pinecone", "chromadb", "faiss", "weaviate", "sentence-transformers"):
        assert banned_dep not in req_txt

    forbidden_b05_re = re.compile(
        r"(?:\bask_vera\b|/api/v1/jobs/[^/]+/questions|/citations/)",
        re.I,
    )
    forbidden_vector_re = re.compile(
        r"(?:\bpgvector\b|vector\s*\(\s*\d+\s*\)|CREATE\s+EXTENSION\s+[^;]*\bvector\b)",
        re.I,
    )
    # B04-authorized pgvector paths; B01/B02/B03 modules and B05 Ask VERA remain excluded.
    b04_vector_allowed_relpaths = {
        "scripts/dba_bootstrap_b04_pgvector.sql",
        "alembic/versions/0004_b04_retrieval.py",
        "app/storage/models.py",
        "app/storage/embeddings.py",
        "app/retrieval/contracts.py",
        "app/retrieval/embeddings.py",
        "app/retrieval/lexical.py",
        "app/retrieval/vector.py",
        "app/retrieval/fusion.py",
        "app/retrieval/eval.py",
        "app/retrieval/benchmark.py",
    }
    scan_dirs = [ROOT / "app", ROOT / "alembic", ROOT / "scripts"]
    for base in scan_dirs:
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in (".py", ".sql"):
                continue
            rel = path.relative_to(ROOT).as_posix()
            allow_b04_vector = rel in b04_vector_allowed_relpaths
            raw = path.read_text(encoding="utf-8")
            if path.suffix == ".sql":
                no_block = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
                clean_sql = re.sub(r"--[^\r\n]*", "", no_block)
                assert not forbidden_b05_re.search(clean_sql), f"Forbidden B05 SQL artifact in {path}"
                if not allow_b04_vector:
                    assert not forbidden_vector_re.search(clean_sql), f"Forbidden vector SQL artifact in {path}"
                continue

            tree = ast.parse(raw, filename=str(path))
            docstring_nodes: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    if (
                        node.body
                        and isinstance(node.body[0], ast.Expr)
                        and isinstance(node.body[0].value, ast.Constant)
                        and isinstance(node.body[0].value.value, str)
                    ):
                        docstring_nodes.add(id(node.body[0].value))

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not forbidden_b05_re.search(alias.name), f"Forbidden import {alias.name!r} in {path}"
                        if not allow_b04_vector:
                            assert not forbidden_vector_re.search(alias.name), f"Forbidden vector import {alias.name!r} in {path}"
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    assert not forbidden_b05_re.search(mod), f"Forbidden import {mod!r} in {path}"
                    if not allow_b04_vector:
                        assert not forbidden_vector_re.search(mod), f"Forbidden vector import {mod!r} in {path}"
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    assert not forbidden_b05_re.search(node.name), f"Forbidden symbol {node.name!r} in {path}"
                    if not allow_b04_vector:
                        assert not forbidden_vector_re.search(node.name), f"Forbidden vector symbol {node.name!r} in {path}"
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstring_nodes:
                    low = node.value.lower()
                    if "zero rag" in low or "no rag" in low or "excluded" in low:
                        continue
                    # B01 skill taxonomy lists candidate resume keywords (e.g. 'pgvector') legitimately.
                    if path == ROOT / "app" / "tools" / "ontology.py" and node.value.strip().lower() == "pgvector":
                        continue
                    assert not forbidden_b05_re.search(node.value), f"Forbidden B05 string in {path}: {node.value[:120]!r}"
                    if not allow_b04_vector:
                        assert not forbidden_vector_re.search(node.value), f"Forbidden vector string in {path}: {node.value[:120]!r}"


# ---------------------------------------------------------------------------
# Live PostgreSQL T8 Verification Gate Tests (@pytest.mark.pg, ^.*_test$ ONLY)
# ---------------------------------------------------------------------------


def _ensure_test_db_at_0002(admin_engine, admin_url: str) -> str:
    import sqlalchemy as sa

    with admin_engine.connect() as conn:
        db_name, is_super = conn.execute(
            sa.text(
                "SELECT pg_catalog.current_database(), "
                "(SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user)"
            )
        ).one()
        assert TEST_DB_SUFFIX_RE.match(db_name)
        assert is_super is False
        current_rev = conn.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalar_one_or_none()

    if current_rev != "0002_security_rls_and_functions":
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0002_security_rls_and_functions")
    return str(db_name)


@pytest.mark.pg
@pytest.mark.usefixtures("offline_evaluation")
def test_pg_b02_t8_seeder_idempotency_rls_roles_and_cleanup(monkeypatch):
    import sqlalchemy as sa
    from sqlalchemy.exc import DBAPIError
    from app.auth.sessions import dispose_auth_engines
    from app.config import get_settings
    from app.db.session import bind_rls_context
    from app.services.persistence import create_idempotent_evaluation_run
    from frontend.web_app import app as web_app

    admin_url, app_url = _require_pg_t8_urls()
    admin_engine = sa.create_engine(admin_url, pool_pre_ping=True)
    app_engine = sa.create_engine(app_url, pool_pre_ping=True)

    db_name = _ensure_test_db_at_0002(admin_engine, admin_url)

    dispose_auth_engines()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    settings = get_settings(refresh=True)

    prefix = f"t8s-{uuid.uuid4().hex[:8]}"
    seed_pw = "SyntheticPilotPass#1"
    test_emails = [
        f"{prefix}-{tag}@synthetic.vera.invalid"
        for tag in (
            "alpha-owner",
            "alpha-admin",
            "alpha-recruiter",
            "alpha-hm",
            "alpha-interviewer",
            "alpha-viewer",
            "beta-owner",
            "beta-viewer",
        )
    ]

    sess_ids: list[uuid.UUID] = []
    attempt_keys: list[str] = []
    audit_res_ids: list[str] = []

    try:
        # 1. First execution creates full multi-workspace topology
        res1 = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        assert res1.database_name == db_name
        assert res1.counts["workspaces"]["created"] == 2
        assert res1.counts["users"]["created"] == 8
        assert res1.counts["memberships"]["created"] == 8
        assert res1.counts["jobs"]["created"] == 3
        assert res1.counts["job_versions"]["created"] == 5  # 3x v1 + 2x v2 drafts
        assert res1.counts["candidates"]["created"] == 4  # shared multi-job cand + 2 alpha + 1 beta
        assert res1.counts["applications"]["created"] == 5
        assert res1.counts["evaluation_runs"]["created"] == 3
        assert res1.counts["evaluation_tasks"]["created"] == 3
        assert res1.applications["alpha_restricted_cand_1"] != res1.applications["alpha_open_cand_1"]

        # 2. Second execution is strictly idempotent (zero new records created, identical UUIDs)
        res2 = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        assert res2.totals["created"] == 0
        assert res2.totals["failed"] == 0
        assert res2.totals["reused"] + res2.totals["skipped"] > 0
        assert res2.workspaces == res1.workspaces
        assert res2.users == res1.users
        assert res2.jobs == res1.jobs
        assert res2.job_versions == res1.job_versions
        assert res2.candidates == res1.candidates
        assert res2.applications == res1.applications
        assert res2.runs == res1.runs

        # 3. Partial run recovery safety: leave a queued run without results, verify seeder finishes safely
        ws_a = res1.workspaces["alpha"]
        ws_b = res1.workspaces["beta"]
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=res1.users["alpha_owner"], workspace_id=ws_a)
            # Confirm 3 runs exist before partial test
            run_cnt_before = conn.execute(
                sa.text("SELECT count(*) FROM public.evaluation_runs WHERE workspace_id = :w"),
                {"w": ws_a},
            ).scalar_one()
            assert run_cnt_before == 2

            # Temporarily reset task a2 to queued and delete its run_candidates to simulate mid-run partial seed?
            # Instead, insert a synthetic queued run via persistence and verify idempotency doesn't duplicate anything.
            partial_run = create_idempotent_evaluation_run(
                conn,
                workspace_id=ws_a,
                job_id=res1.jobs["alpha_open"],
                job_version_id=res1.job_versions["alpha_open_v1_approved"],
                triggered_by=res1.users["alpha_owner"],
                idempotency_key=f"{prefix}-partial-check",
                provider="mock",
                model="mock-heuristic",
                enrich=False,
                top_n=10,
                file_hashes=["a" * 64],
                trace_id="tr_seed_partial",
            )
            assert partial_run.created is True

        # Seeding again remains safe and does not fail on unrelated queued runs in workspace
        res3 = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        assert res3.totals["created"] == 0 and res3.totals["failed"] == 0

        # 4. Real PostgreSQL RLS Cross-Workspace & Restricted-Job Isolation (as vera_app, ZERO BYPASSRLS)
        with app_engine.begin() as conn:
            # Alpha owner cannot SELECT, UPDATE, or DELETE Beta records
            bind_rls_context(conn, user_id=res1.users["alpha_owner"], workspace_id=ws_a)
            assert conn.execute(
                sa.text("SELECT count(*) FROM public.workspaces WHERE id = :wb"),
                {"wb": ws_b},
            ).scalar_one() == 0
            assert conn.execute(
                sa.text("SELECT count(*) FROM public.jobs WHERE id = :jb"),
                {"jb": res1.jobs["beta_restricted"]},
            ).scalar_one() == 0
            assert conn.execute(
                sa.text("SELECT count(*) FROM public.run_candidates WHERE run_id = :rb"),
                {"rb": res1.runs["beta_restricted"]},
            ).scalar_one() == 0
            assert conn.execute(
                sa.text("UPDATE public.jobs SET title = 'Hacked' WHERE id = :jb"),
                {"jb": res1.jobs["beta_restricted"]},
            ).rowcount == 0
            assert conn.execute(
                sa.text("DELETE FROM public.workspace_memberships WHERE workspace_id = :wb"),
                {"wb": ws_b},
            ).rowcount == 0
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        sa.text(
                            "INSERT INTO public.jobs (workspace_id, title, is_restricted, created_by) "
                            "VALUES (:wb, 'CrossTenant', true, :uid)"
                        ),
                        {"wb": ws_b, "uid": res1.users["alpha_owner"]},
                    )

            # Alpha admin WITHOUT job_grant sees open Job A2 only, zero restricted Job A1 rows
            bind_rls_context(conn, user_id=res1.users["alpha_admin"], workspace_id=ws_a)
            visible_jobs = conn.execute(sa.text("SELECT id FROM public.jobs")).scalars().all()
            assert visible_jobs == [res1.jobs["alpha_open"]]
            assert conn.execute(
                sa.text("SELECT count(*) FROM public.run_candidates WHERE run_id = :ra1"),
                {"ra1": res1.runs["alpha_restricted"]},
            ).scalar_one() == 0

        # 5. API-level Role Permissions & Cross-Workspace Anti-Enumeration over seeded users
        def _login(email: str):
            c = web_app.test_client()
            r = c.post("/api/v1/auth/login", json={"email": email, "password": seed_pw}, base_url="https://localhost")
            assert r.status_code == 200
            return c, {"X-CSRF-Token": r.get_json()["csrf_token"]}

        admin_c, _ = _login(f"{prefix}-alpha-admin@synthetic.vera.invalid")
        rec_c, rec_hdr = _login(f"{prefix}-alpha-recruiter@synthetic.vera.invalid")
        hm_c, hm_hdr = _login(f"{prefix}-alpha-hm@synthetic.vera.invalid")
        int_c, int_hdr = _login(f"{prefix}-alpha-interviewer@synthetic.vera.invalid")
        view_c, view_hdr = _login(f"{prefix}-alpha-viewer@synthetic.vera.invalid")
        b_view_c, _ = _login(f"{prefix}-beta-viewer@synthetic.vera.invalid")

        job_a1 = str(res1.jobs["alpha_restricted"])
        run_a1 = str(res1.runs["alpha_restricted"])

        assert admin_c.get(f"/api/v1/jobs/{job_a1}", base_url="https://localhost").status_code == 404
        assert admin_c.get(f"/api/v1/runs/{run_a1}", base_url="https://localhost").status_code == 404
        assert b_view_c.get(f"/api/v1/jobs/{job_a1}", base_url="https://localhost").status_code == 404

        assert view_c.post(
            f"/api/v1/jobs/{job_a1}/versions",
            json={"role_title": "Denied Draft", "expected_version": 2},
            headers=view_hdr,
            base_url="https://localhost",
        ).status_code == 403
        assert int_c.get(f"/api/v1/runs/{run_a1}/export", base_url="https://localhost").status_code == 403
        assert int_c.post(
            f"/api/v1/jobs/{job_a1}/versions",
            json={"role_title": "Denied Draft", "expected_version": 2},
            headers=int_hdr,
            base_url="https://localhost",
        ).status_code == 403
        assert rec_c.get(f"/api/v1/runs/{run_a1}/export", base_url="https://localhost").status_code == 403
        assert rec_c.post(
            f"/api/v1/jobs/{job_a1}/approve",
            json={"expected_version": 2},
            headers=rec_hdr,
            base_url="https://localhost",
        ).status_code == 403

        exp_ok = view_c.get(f"/api/v1/runs/{run_a1}/export", base_url="https://localhost")
        assert exp_ok.status_code == 200
        exp_json = exp_ok.get_json()
        assert exp_json["status"] == "partial"
        assert exp_json["total_reviewed"] == 2
        assert any(c["status"] == "needs_attention" for c in exp_json["candidates"])

        # Recruiter creates draft v3, HM rejects stale expected_version (409) then approves v3 (200)
        v3_resp = rec_c.post(
            f"/api/v1/jobs/{job_a1}/versions",
            json={"role_title": "Synthetic Backend v3", "expected_version": 2},
            headers=rec_hdr,
            base_url="https://localhost",
        )
        assert v3_resp.status_code == 201
        v3_id = v3_resp.get_json()["job_version_id"]
        assert hm_c.post(
            f"/api/v1/jobs/{job_a1}/approve",
            json={"expected_version": 2, "job_version_id": v3_id},
            headers=hm_hdr,
            base_url="https://localhost",
        ).status_code == 409
        assert hm_c.post(
            f"/api/v1/jobs/{job_a1}/approve",
            json={"expected_version": 3, "job_version_id": v3_id},
            headers=hm_hdr,
            base_url="https://localhost",
        ).status_code == 200

        # 6. cleanup_b02.py prunes expired/revoked sessions & stale login attempts only
        now_utc = datetime.now(timezone.utc)
        old_ts = now_utc - timedelta(days=40)
        stale_att_ts = now_utc - timedelta(days=10)
        future_ts = now_utc + timedelta(hours=8)

        uid_owner = res1.users["alpha_owner"]
        s_exp = uuid.uuid4()
        s_rev = uuid.uuid4()
        s_act = uuid.uuid4()
        sess_ids.extend([s_exp, s_rev, s_act])
        k_stale = hashlib_sha(f"{prefix}-stale-att")
        k_fresh = hashlib_sha(f"{prefix}-fresh-att")
        attempt_keys.extend([k_stale, k_fresh])
        audit_res_ids.append(db_name)

        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(
                sa.text(
                    """
                    INSERT INTO vera_security.user_sessions (
                        id, user_id, active_workspace_id, session_token_hash, csrf_token, expires_at, revoked_at
                    )
                    VALUES
                        (:s1, :u, :w, :h1, 'c1', :old_t, NULL),
                        (:s2, :u, :w, :h2, 'c2', :fut_t, :old_t),
                        (:s3, :u, :w, :h3, 'c3', :fut_t, NULL)
                    """
                ),
                {
                    "s1": s_exp,
                    "s2": s_rev,
                    "s3": s_act,
                    "u": uid_owner,
                    "w": ws_a,
                    "h1": hashlib_sha(f"{prefix}-s1"),
                    "h2": hashlib_sha(f"{prefix}-s2"),
                    "h3": hashlib_sha(f"{prefix}-s3"),
                    "old_t": old_ts,
                    "fut_t": future_ts,
                },
            )
            conn.execute(
                sa.text(
                    """
                    INSERT INTO vera_security.auth_login_attempts (
                        bucket_key_hmac, scope, failed_count, first_failed_at, updated_at
                    )
                    VALUES
                        (:k1, 'ip', 3, :stale_t, :stale_t),
                        (:k2, 'ip', 1, :now_t, :now_t)
                    """
                ),
                {"k1": k_stale, "k2": k_fresh, "stale_t": stale_att_ts, "now_t": now_utc},
            )

        clean_res = prune_expired_security_records(admin_engine, target="test", session_days=30, attempt_days=7)
        assert clean_res.database_name == db_name
        assert clean_res.deleted_sessions >= 2
        assert clean_res.deleted_attempts >= 1

        with admin_engine.connect() as conn:
            remaining_s = conn.execute(
                sa.text("SELECT id FROM vera_security.user_sessions WHERE id = ANY(:ids)"),
                {"ids": sess_ids},
            ).scalars().all()
            assert remaining_s == [s_act]

            remaining_a = conn.execute(
                sa.text("SELECT bucket_key_hmac FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:ks)"),
                {"ks": attempt_keys},
            ).scalars().all()
            assert remaining_a == [k_fresh]

            audit_cnt = conn.execute(
                sa.text(
                    "SELECT count(*) FROM public.audit_logs "
                    "WHERE action = 'retention.cleanup.completed' AND resource_id = :db"
                ),
                {"db": db_name},
            ).scalar_one()
            assert audit_cnt >= 1
    finally:
        dispose_auth_engines()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            if sess_ids:
                conn.execute(sa.text("DELETE FROM vera_security.user_sessions WHERE id = ANY(:ids)"), {"ids": sess_ids})
            if attempt_keys:
                conn.execute(
                    sa.text("DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:ks)"),
                    {"ks": attempt_keys},
                )
            if audit_res_ids:
                conn.execute(
                    sa.text(
                        "DELETE FROM public.audit_logs "
                        "WHERE action IN ('retention.cleanup.completed', 'retention.cleanup.failed') "
                        "AND resource_id = ANY(:rids)"
                    ),
                    {"rids": audit_res_ids},
                )
        _cleanup_seeded_prefix(admin_engine, prefix=prefix, extra_emails=test_emails, settings=settings)
        admin_engine.dispose()
        app_engine.dispose()


def hashlib_sha(val: str) -> str:
    import hashlib

    return hashlib.sha256(val.encode("utf-8")).hexdigest()


@pytest.mark.pg
@pytest.mark.usefixtures("offline_evaluation")
def test_pg_b02_t8_full_release_gate_t06_recovery_and_t07_revocation_restart(monkeypatch, tmp_path):
    import sqlalchemy as sa
    from app.api.v1 import _READ_CACHE
    from app.auth.sessions import dispose_auth_engines
    from app.config import get_settings
    from app.db.session import bind_rls_context
    from app.services.persistence import StaleLeaseError, claim_next_task, commit_task_results, build_persistence_payload_from_run_result
    from app.services.run_uploads import run_next_queued_task
    from frontend.web_app import app as web_app

    admin_url, app_url = _require_pg_t8_urls()
    admin_engine = sa.create_engine(admin_url, pool_pre_ping=True)
    app_engine = sa.create_engine(app_url, pool_pre_ping=True)
    _ensure_test_db_at_0002(admin_engine, admin_url)

    dispose_auth_engines()
    _READ_CACHE.clear()
    sec_key_1 = _csprng()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", sec_key_1)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    settings = get_settings(refresh=True)

    upload_root = tmp_path / "t8_gate_uploads"
    web_app.config["VERA_UPLOAD_ROOT"] = str(upload_root)

    prefix = f"t8g-{uuid.uuid4().hex[:8]}"
    seed_pw = "GatePilotPass#1"
    test_emails = [
        f"{prefix}-{tag}@synthetic.vera.invalid"
        for tag in ("alpha-owner", "alpha-viewer")
    ]

    try:
        seeded = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        ws_a = seeded.workspaces["alpha"]
        owner_uid = seeded.users["alpha_owner"]
        job_a1 = str(seeded.jobs["alpha_restricted"])
        v1_id = str(seeded.job_versions["alpha_restricted_v1_approved"])

        owner_c = web_app.test_client()
        owner_login = owner_c.post(
            "/api/v1/auth/login",
            json={"email": f"{prefix}-alpha-owner@synthetic.vera.invalid", "password": seed_pw},
            base_url="https://localhost",
        )
        assert owner_login.status_code == 200
        owner_hdr = {"X-CSRF-Token": owner_login.get_json()["csrf_token"]}

        view_c = web_app.test_client()
        assert (
            view_c.post(
                "/api/v1/auth/login",
                json={"email": f"{prefix}-alpha-viewer@synthetic.vera.invalid", "password": seed_pw},
                base_url="https://localhost",
            ).status_code
            == 200
        )

        # Submit real multipart PDF + scanned PDF run (no direct worker temp files)
        res_dir = ROOT / "data" / "resumes"
        pdf_ok = (res_dir / "candidate_001.pdf").read_bytes()
        pdf_scanned = _make_pdf_bytes("Short scanned resume")

        sub_resp = owner_c.post(
            f"/api/v1/jobs/{job_a1}/runs",
            data={
                "job_version_id": v1_id,
                "idempotency_key": f"{prefix}-gate-run",
                "provider": "mock",
                "enrich": "false",
                "top_n": "1",
                "resumes": [(io.BytesIO(pdf_ok), "cand_ok.pdf"), (io.BytesIO(pdf_scanned), "cand_scan.pdf")],
            },
            headers=owner_hdr,
            base_url="https://localhost",
        )
        assert sub_resp.status_code == 202
        run_id = sub_resp.get_json()["run_id"]
        task_id = sub_resp.get_json()["task_id"]

        # Worker A claims short 0.3s lease & crashes before commit
        w1 = sa.create_engine(app_url, pool_pre_ping=True)
        try:
            with w1.begin() as conn:
                bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_a)
                stale_claim = claim_next_task(conn, worker_id="t8-worker-A", lease_seconds=0.3, workspace_id=ws_a)
                assert stale_claim is not None and str(stale_claim.task_id) == task_id
        finally:
            w1.dispose()

        time.sleep(0.45)

        # Worker B recovers after restart, processes uploaded files, and finishes
        w2 = sa.create_engine(app_url, pool_pre_ping=True)
        try:
            exec_res = run_next_queued_task(
                w2,
                actor_user_id=owner_uid,
                workspace_id=ws_a,
                worker_id="t8-worker-B",
                lease_seconds=60.0,
                upload_root=upload_root,
            )
            assert exec_res is not None
            assert exec_res.run_status == "partial"
            assert exec_res.total_reviewed == 1
            assert exec_res.failed_count == 1
        finally:
            w2.dispose()

        # Stale worker A commit is rejected with StaleLeaseError (clock_timestamp() fencing)
        from app.pipeline import RunResult

        dummy_payload = build_persistence_payload_from_run_result(
            RunResult(errors=["stale"]),
            application_ids=[uuid.uuid4()],
            config_snapshot={"provider": "mock"},
        )
        with pytest.raises(StaleLeaseError):
            commit_task_results(
                app_engine,
                actor_user_id=owner_uid,
                workspace_id=ws_a,
                task_id=stale_claim.task_id,
                claim_token=stale_claim.claim_token,
                lease_generation=stale_claim.lease_generation,
                payload=dummy_payload,
            )

        # Viewer reads terminal export (populates _READ_CACHE), then cache is cleared (restart),
        # and grant revocation immediately blocks export (403) + secret rotation invalidates session (401).
        assert view_c.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost").status_code == 200
        assert len(_READ_CACHE._store) >= 1
        _READ_CACHE.clear()

        view_rev = view_c.get("/api/v1/auth/me", base_url="https://localhost").get_json()["permission_revision"]
        assert (
            owner_c.post(
                f"/api/v1/jobs/{job_a1}/grants",
                json={"user_id": str(seeded.users["alpha_viewer"]), "job_role": "job_viewer", "can_export": False},
                headers=owner_hdr,
                base_url="https://localhost",
            ).status_code
            in (200, 201)
        )
        assert view_c.get(f"/api/v1/runs/{run_id}/export", base_url="https://localhost").status_code == 403
        assert (
            view_c.get(
                f"/api/v1/runs/{run_id}",
                headers={"X-Expected-Permission-Revision": str(view_rev)},
                base_url="https://localhost",
            ).status_code
            == 403
        )

        # Secret rotation immediately invalidates active session cookie
        monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
        get_settings(refresh=True)
        assert owner_c.get("/api/v1/auth/me", base_url="https://localhost").status_code == 401
    finally:
        web_app.config.pop("VERA_UPLOAD_ROOT", None)
        _READ_CACHE.clear()
        dispose_auth_engines()
        _cleanup_seeded_prefix(admin_engine, prefix=prefix, extra_emails=test_emails, settings=settings)
        admin_engine.dispose()
        app_engine.dispose()


@pytest.mark.pg
def test_pg_workers_claim_distinct_tasks_while_first_claim_is_uncommitted():
    import sqlalchemy as sa
    from app.db.session import bind_rls_context, create_rls_engine
    from app.services.persistence import (
        approve_job_version, claim_next_task, create_idempotent_evaluation_run, create_job,
    )
    from scripts.bootstrap_b02 import assert_operator_session, bootstrap_workspace_and_owner

    admin_url, app_url = _require_pg_t8_urls()
    admin = sa.create_engine(admin_url)
    app_engine = create_rls_engine(app_url)
    prefix = f"queue-{uuid.uuid4().hex[:12]}"
    try:
        with admin.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            boot = bootstrap_workspace_and_owner(
                conn, workspace_slug=f"{prefix}-alpha", workspace_name="Queue isolation",
                owner_email=f"{prefix}-owner@synthetic.vera.invalid",
                owner_password=secrets.token_urlsafe(24), bcrypt_cost=4,
            )
        ws, owner = boot.workspace_id, boot.owner_user_id

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=owner, workspace_id=ws)
            job = create_job(
                conn,
                workspace_id=ws,
                creator_user_id=owner,
                title=f"{prefix}: Queue test",
                role_title="Engineer",
                requirements=[{"id": "req_py", "skill": "Python", "kind": "must_have", "weight": 15, "aliases": []}],
                is_restricted=True,
                creator_job_role="hiring_manager",
                creator_can_export=True,
            )
            approve_job_version(
                conn,
                workspace_id=ws,
                job_id=job.job_id,
                approver_user_id=owner,
                expected_version=1,
                job_version_id=job.job_version_id,
            )
            # Metadata only: no provider resolution, evaluation or result fabrication.
            runs = [
                create_idempotent_evaluation_run(
                    conn, workspace_id=ws, job_id=job.job_id, job_version_id=job.job_version_id,
                    triggered_by=owner, idempotency_key=f"{prefix}-{tag}",
                    provider="mock", model="mock-heuristic", enrich=False, top_n=10,
                    file_hashes=[tag * 64], trace_id=f"{prefix}-{tag}",
                )
                for tag in ("a", "b")
            ]

        # Keep A's lock open while B polls the same queue, without timing sleeps.
        with app_engine.begin() as first:
            bind_rls_context(first, user_id=owner, workspace_id=ws)
            a = claim_next_task(first, workspace_id=ws, worker_id="worker-a")
            assert a is not None
            with app_engine.begin() as second:
                bind_rls_context(second, user_id=owner, workspace_id=ws)
                second.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
                b = claim_next_task(second, workspace_id=ws, worker_id="worker-b")
                assert b is not None and b.task_id != a.task_id
                assert b.claim_token != a.claim_token
                assert claim_next_task(second, workspace_id=ws, worker_id="worker-c") is None

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=owner, workspace_id=ws)
            rows = conn.execute(sa.text("""
                SELECT t.id, t.run_id, t.worker_id, t.claim_token, t.state, t.attempts,
                       t.lease_generation, t.lease_expires_at > clock_timestamp(), r.status
                FROM public.evaluation_tasks t JOIN public.evaluation_runs r
                  ON r.workspace_id = t.workspace_id AND r.id = t.run_id
                WHERE t.workspace_id = :ws AND r.job_id = :job
            """), {"ws": ws, "job": job.job_id}).all()
            assert {(row[0], row[1]) for row in rows} == {(r.task_id, r.run_id) for r in runs}
            assert set(rows) == {
                (c.task_id, c.run_id, worker, c.claim_token, "claimed", 1, 1, True, "running")
                for c, worker in ((a, "worker-a"), (b, "worker-b"))
            }
    finally:
        app_engine.dispose()
        try:
            _cleanup_seeded_prefix(admin, prefix=prefix)
        finally:
            admin.dispose()


@pytest.mark.pg
@pytest.mark.usefixtures("offline_evaluation")
def test_pg_seeder_claims_only_intended_task_without_touching_unrelated_or_exhausted_tasks(monkeypatch):
    import sqlalchemy as sa
    from app.auth.sessions import dispose_auth_engines
    from app.config import get_settings
    from app.db.session import bind_rls_context
    from app.services.persistence import (
        approve_job_version,
        claim_next_task,
        create_idempotent_evaluation_run,
        create_job,
    )
    from scripts.bootstrap_b02 import assert_operator_session
    from scripts.provision_user_b02 import assign_workspace_member, create_workspace, provision_user

    admin_url, app_url = _require_pg_t8_urls()
    admin_engine = sa.create_engine(admin_url, pool_pre_ping=True)
    app_engine = sa.create_engine(app_url, pool_pre_ping=True)
    _ensure_test_db_at_0002(admin_engine, admin_url)

    dispose_auth_engines()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    settings = get_settings(refresh=True)

    prefix = f"t8tc-{uuid.uuid4().hex[:8]}"
    seed_pw = "TaskClaimRegression#1"
    owner_email = f"{prefix}-alpha-owner@synthetic.vera.invalid"

    try:
        # 1. Pre-create workspace + owner + unrelated queued & exhausted tasks in the SAME workspace
        # before calling seed_synthetic_data() so both precede the synthetic tasks by created_at.
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            ws_a = create_workspace(conn, slug=f"{prefix}-alpha", name="VERA Synthetic Alpha Workspace")
            owner_uid = provision_user(conn, email=owner_email, password=seed_pw, bcrypt_cost=4)
            assign_workspace_member(conn, workspace_id=ws_a, user_id=owner_uid, role="owner", is_active=True)

        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_a)
            unrelated_job = create_job(
                conn,
                workspace_id=ws_a,
                creator_user_id=owner_uid,
                title=f"{prefix}: Unrelated Existing Job",
                role_title="Unrelated Engineer",
                requirements=[{"id": "req_py", "skill": "Python", "kind": "must_have", "weight": 15, "aliases": []}],
                is_restricted=True,
                creator_job_role="hiring_manager",
                creator_can_export=True,
            )
            approve_job_version(
                conn,
                workspace_id=ws_a,
                job_id=unrelated_job.job_id,
                approver_user_id=owner_uid,
                expected_version=1,
                job_version_id=unrelated_job.job_version_id,
            )
            unrelated_exhausted = create_idempotent_evaluation_run(
                conn,
                workspace_id=ws_a,
                job_id=unrelated_job.job_id,
                job_version_id=unrelated_job.job_version_id,
                triggered_by=owner_uid,
                idempotency_key=f"{prefix}-unrelated-exhausted",
                provider="mock",
                model="mock-heuristic",
                enrich=False,
                top_n=10,
                file_hashes=["c" * 64],
                trace_id="tr_unrel_exhausted",
                max_attempts=3,
            )
            # Mark attempts == max_attempts while remaining queued (exhausted-sweep candidate).
            conn.execute(
                sa.text(
                    "UPDATE public.evaluation_tasks SET attempts = max_attempts "
                    "WHERE workspace_id = :ws AND id = :tid"
                ),
                {"ws": ws_a, "tid": unrelated_exhausted.task_id},
            )
            unrelated_queued = create_idempotent_evaluation_run(
                conn,
                workspace_id=ws_a,
                job_id=unrelated_job.job_id,
                job_version_id=unrelated_job.job_version_id,
                triggered_by=owner_uid,
                idempotency_key=f"{prefix}-unrelated-queued",
                provider="mock",
                model="mock-heuristic",
                enrich=False,
                top_n=10,
                file_hashes=["d" * 64],
                trace_id="tr_unrel_queued",
                max_attempts=3,
            )

        # 2. Run seeder: must claim ONLY its intended synthetic tasks and leave both unrelated tasks intact.
        res1 = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        assert res1.workspaces["alpha"] == ws_a
        assert res1.counts["evaluation_runs"]["created"] == 3
        assert res1.counts["evaluation_tasks"]["created"] == 3

        with app_engine.connect() as conn:
            bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_a)
            q_task = conn.execute(
                sa.text(
                    "SELECT state, attempts, lease_generation, claim_token, worker_id, "
                    "lease_expires_at, last_error_code "
                    "FROM public.evaluation_tasks WHERE workspace_id = :ws AND id = :tid"
                ),
                {"ws": ws_a, "tid": unrelated_queued.task_id},
            ).one()
            assert q_task == ("queued", 0, 0, None, None, None, None)

            q_run_status = conn.execute(
                sa.text("SELECT status FROM public.evaluation_runs WHERE workspace_id = :ws AND id = :rid"),
                {"ws": ws_a, "rid": unrelated_queued.run_id},
            ).scalar_one()
            assert q_run_status == "queued"

            e_task = conn.execute(
                sa.text(
                    "SELECT state, attempts, max_attempts, claim_token, last_error_code "
                    "FROM public.evaluation_tasks WHERE workspace_id = :ws AND id = :tid"
                ),
                {"ws": ws_a, "tid": unrelated_exhausted.task_id},
            ).one()
            assert e_task == ("queued", 3, 3, None, None)

            e_run_status = conn.execute(
                sa.text("SELECT status FROM public.evaluation_runs WHERE workspace_id = :ws AND id = :rid"),
                {"ws": ws_a, "rid": unrelated_exhausted.run_id},
            ).scalar_one()
            assert e_run_status == "queued"

        # 3. Repeated seeding stays strictly idempotent and still does not disturb unrelated tasks.
        res2 = seed_synthetic_data(
            admin_engine,
            app_engine,
            target="test",
            prefix=prefix,
            seed_password=seed_pw,
            settings=settings,
        )
        assert res2.totals["created"] == 0
        assert res2.totals["failed"] == 0

        # 4. Calling claim_next_task() WITHOUT task_id preserves normal workspace-wide queue semantics.
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=owner_uid, workspace_id=ws_a)
            normal_claimed = claim_next_task(
                conn,
                worker_id="normal-queue-worker",
                lease_seconds=30.0,
                workspace_id=ws_a,
            )
            assert normal_claimed is not None
            assert normal_claimed.task_id == unrelated_queued.task_id
            assert normal_claimed.attempts == 1
            assert normal_claimed.lease_generation == 1

            e_after_normal = conn.execute(
                sa.text(
                    "SELECT state, last_error_code FROM public.evaluation_tasks "
                    "WHERE workspace_id = :ws AND id = :tid"
                ),
                {"ws": ws_a, "tid": unrelated_exhausted.task_id},
            ).one()
            assert e_after_normal == ("failed", "max_attempts_exceeded")
    finally:
        dispose_auth_engines()
        _cleanup_seeded_prefix(admin_engine, prefix=prefix, extra_emails=[owner_email], settings=settings)
        admin_engine.dispose()
        app_engine.dispose()
