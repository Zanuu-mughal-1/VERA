"""B02-T6 tests: ContextVar scoped_settings, persistence repository, durable applications,
job_versions draft/approve lifecycle, idempotent runs, lease-fenced clock_timestamp() worker recovery,
permission-checked reads/exports, B01 parity, and zero-PII/zero-RAG invariants.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import pytest

from app.config import Settings, get_settings, override, run_in_scoped_executor, scoped_settings
from app.services.persistence import (
    ConflictError,
    PersistenceReadCache,
    StaleLeaseError,
    approve_job_version,
    claim_next_task,
    commit_task_results,
    compute_request_fingerprint,
    create_draft_version,
    create_idempotent_evaluation_run,
    create_job,
    derive_external_ref_hmac,
    execute_and_commit_task,
    export_run_results_checked,
    get_run_results_checked,
    renew_task_lease,
    upsert_candidate_and_application,
)

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _csprng() -> str:
    return secrets.token_urlsafe(32)


def _valid_settings(db_url: str) -> Settings:
    return Settings(
        database_url=db_url,
        session_secret_key=_csprng(),
        rate_limit_hmac_key=_csprng(),
        session_cookie_secure=True,
    )


def _require_pg_persistence_urls() -> tuple[str, str]:
    from dotenv import load_dotenv

    load_dotenv()
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL", "").strip()
    app_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL / TEST_DATABASE_URL not configured; live PG verification pending")

    for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (os.environ.get(forbidden_key) or "").strip()
        if forbidden_val and app_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_URL must not alias {forbidden_key}", pytrace=False)
        if forbidden_val and admin_url == forbidden_val:
            pytest.fail(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}", pytrace=False)

    for label, url in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg on non-_test DB for {label}: {db_name!r}", pytrace=False)
    return admin_url, app_url


# ---------------------------------------------------------------------------
# Offline Unit Tests
# ---------------------------------------------------------------------------


def test_scoped_settings_thread_isolation_nesting_exception_and_override():
    base_global = get_settings(refresh=True)
    assert base_global.provider == "mock"

    # Nested scopes + exception-safe restoration
    with scoped_settings(provider="openai", model="gpt-4o-outer") as outer:
        assert get_settings() is outer
        assert outer.provider == "openai"
        assert outer.openai_model == "gpt-4o-outer"
        assert base_global.provider == "mock"

        with pytest.raises(RuntimeError, match="boom"):
            with scoped_settings(provider="anthropic", model="claude-inner") as inner:
                assert get_settings() is inner
                assert inner.provider == "anthropic"
                assert inner.anthropic_model == "claude-inner"
                raise RuntimeError("boom")

        assert get_settings() is outer
        assert get_settings().provider == "openai"

    assert get_settings().provider == "mock"

    # Thread isolation + ThreadPoolExecutor context propagation
    barrier = threading.Barrier(2)
    observed: dict[str, tuple[str, str]] = {}

    def _worker(tag: str, prov: str, mdl: str) -> None:
        with scoped_settings(provider=prov, model=mdl):
            barrier.wait(timeout=5)
            cur = get_settings()
            observed[tag] = (cur.provider, cur.model_name())

            with ThreadPoolExecutor(max_workers=1) as pool:
                fut = run_in_scoped_executor(pool, lambda: (get_settings().provider, get_settings().model_name()))
                assert fut.result(timeout=5) == (prov, mdl)

    t1 = threading.Thread(target=_worker, args=("t1", "openai", "gpt-4o-thread1"))
    t2 = threading.Thread(target=_worker, args=("t2", "anthropic", "claude-thread2"))
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert observed == {
        "t1": ("openai", "gpt-4o-thread1"),
        "t2": ("anthropic", "claude-thread2"),
    }
    assert get_settings().provider == "mock"

    # get_settings(refresh=True) bypasses scoped view, while legacy override() works outside scope
    with scoped_settings(provider="openai", model="gpt-4o-temp"):
        assert get_settings(refresh=False).provider == "openai"
        assert get_settings(refresh=True).provider == "mock"
    assert get_settings().provider == "mock"

    override(provider="openai", model="gpt-4o-legacy")
    try:
        assert get_settings().provider == "openai"
        assert get_settings().openai_model == "gpt-4o-legacy"
    finally:
        get_settings(refresh=True)


def test_request_fingerprint_and_keyed_external_ref_hmac():
    jv_id = uuid.uuid4()
    fp1 = compute_request_fingerprint(
        job_version_id=jv_id,
        provider="mock",
        model="mock-heuristic",
        enrich=True,
        top_n=10,
        file_hashes=["bbb", "AAA"],
    )
    fp2 = compute_request_fingerprint(
        job_version_id=jv_id,
        provider="MOCK",
        model="mock-heuristic",
        enrich=True,
        top_n=10,
        file_hashes=["aaa", "bbb"],
    )
    fp_diff = compute_request_fingerprint(
        job_version_id=jv_id,
        provider="mock",
        model="mock-heuristic",
        enrich=False,
        top_n=10,
        file_hashes=["aaa", "bbb"],
    )
    assert fp1 == fp2
    assert len(fp1) == 64
    assert fp1 != fp_diff

    s1 = _valid_settings("postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    s2 = _valid_settings("postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    ext_h1 = derive_external_ref_hmac("ATS-CAND-9001", s1)
    ext_h2 = derive_external_ref_hmac("ATS-CAND-9001", s2)
    assert re.fullmatch(r"[0-9a-f]{64}", ext_h1)
    assert ext_h1 != ext_h2
    assert "ATS-CAND-9001" not in ext_h1

    with pytest.raises(Exception):
        derive_external_ref_hmac("ATS-CAND-9001", Settings(rate_limit_hmac_key=""))


def _write_short_pdf(path: Path, body: str = "Scanned short text") -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), body)
    doc.save(str(path))
    doc.close()
    return path


def test_b01_score_rank_parity_and_bounded_permission_cache(tmp_path):
    from app.pipeline import run as pipeline_run
    from app.services.persistence import build_persistence_payload_from_run_result

    root = Path(__file__).resolve().parents[1]
    jd_path = root / "data" / "jd" / "senior_ai_engineer.md"
    resume_paths = sorted((root / "data" / "resumes").glob("*.pdf"))
    assert len(resume_paths) >= 2

    scanned_pdf = _write_short_pdf(tmp_path / "scanned_short.pdf", "Too short scanned text")

    # Baseline direct B01 run
    direct_res = pipeline_run(jd_path, resume_paths[:2], jd_is_text=False, enrich=False)

    # Scoped persistence payload parity + scanned short-text classification
    all_paths = resume_paths[:2] + [scanned_pdf]
    app_ids = [uuid.uuid4() for _ in all_paths]
    with scoped_settings(provider="mock"):
        scoped_res = pipeline_run(jd_path, all_paths, jd_is_text=False, enrich=False)

    payload = build_persistence_payload_from_run_result(
        scoped_res,
        application_ids=app_ids,
        config_snapshot={"provider": "mock", "model": "mock-heuristic"},
    )
    ranked_rows = [c for c in payload.candidates if c.status == "ranked"]
    attn_rows = [c for c in payload.candidates if c.status == "needs_attention"]
    assert len(ranked_rows) == 2
    assert len(attn_rows) == 1
    assert attn_rows[0].rank is None
    assert attn_rows[0].error_code is not None

    direct_scores = [(r.report.score, r.report.candidate_id) for r in direct_res.ranked]
    persisted_scores = [(c.score, c.candidate_label) for c in sorted(ranked_rows, key=lambda x: x.rank or 999)]
    assert persisted_scores == direct_scores

    # Zero verbatim quote / reasoning / raw text in persisted DTOs
    for cand in payload.candidates:
        serialized = repr(cand).lower()
        assert "raw_resume" not in serialized
        assert "blinded_text" not in serialized
        for m in cand.matches:
            assert not hasattr(m, "quote")
            assert not hasattr(m, "reasoning")
            assert not hasattr(m, "context")

    # Bounded LRU cache key safety
    cache = PersistenceReadCache(maxsize=4)
    ws_id, job_id, jv_id, run_id, uid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    k_rev1 = cache.make_key(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=1,
        user_id=uid,
        can_export=False,
    )
    k_rev2 = cache.make_key(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=2,
        user_id=uid,
        can_export=False,
    )
    k_exp = cache.make_key(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=jv_id,
        run_id=run_id,
        permission_revision=2,
        user_id=uid,
        can_export=True,
    )
    cache.set(k_rev1, {"exportable": False})
    assert cache.get(k_rev1) == {"exportable": False}
    assert cache.get(k_rev2) is None
    assert cache.get(k_exp) is None


def test_persistence_module_contains_zero_rag_or_raw_pii_columns():
    import ast

    raw_src = (Path(__file__).resolve().parents[1] / "app" / "services" / "persistence.py").read_text(encoding="utf-8")
    tree = ast.parse(raw_src)

    # Collect imports, identifiers, and non-docstring string constants
    docstring_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstring_nodes.add(id(first.value))

    tokens: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tokens.extend(alias.name.lower() for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            tokens.append(node.module.lower())
            tokens.extend(alias.name.lower() for alias in node.names)
        elif isinstance(node, ast.Name):
            tokens.append(node.id.lower())
        elif isinstance(node, ast.Attribute):
            tokens.append(node.attr.lower())
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstring_nodes:
            tokens.append(node.value.lower())

    joined = "\n".join(tokens)
    for banned in ("pgvector", "vector(", "embedding", "raw_resume", "resume_text", "redacted_text", "blinded_text", "verbatim_quote"):
        assert banned not in joined


# ---------------------------------------------------------------------------
# Live PostgreSQL Integration & Concurrency Tests (@pytest.mark.pg, *_test DB)
# ---------------------------------------------------------------------------


@pytest.mark.pg
def test_pg_b02_t6_persistence_lifecycle_idempotency_lease_fencing_and_permissions(monkeypatch, tmp_path):
    import sqlalchemy as sa
    from sqlalchemy.exc import IntegrityError
    from app.auth.sessions import authenticate_and_issue_session, dispose_auth_engines
    from app.db.session import bind_rls_context, create_rls_engine
    from scripts.bootstrap_b02 import assert_operator_session, bootstrap_workspace_and_owner
    from scripts.provision_user_b02 import assign_workspace_member, provision_user

    admin_url, app_url = _require_pg_persistence_urls()
    admin_engine = sa.create_engine(admin_url)

    # Ensure 0002 head on *_test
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

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0002_security_rls_and_functions")

    dispose_auth_engines()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    settings = get_settings(refresh=True)

    app_engine = create_rls_engine(app_url, pool_size=8, max_overflow=4)
    slug = f"t6-{uuid.uuid4().hex[:8]}"
    hm_email = f"hm-{slug}@example.com"
    rec_email = f"rec-{slug}@example.com"
    pw = "PersistencePilotPass#1"

    ws_id = None
    user_ids: list[uuid.UUID] = []

    try:
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            boot = bootstrap_workspace_and_owner(
                conn,
                workspace_slug=slug,
                workspace_name="T6 Persistence WS",
                owner_email=hm_email,
                owner_password=pw,
                bcrypt_cost=4,
            )
            ws_id = boot.workspace_id
            hm_uid = boot.owner_user_id
            rec_uid = provision_user(conn, email=rec_email, password=pw, bcrypt_cost=4)
            user_ids.extend([hm_uid, rec_uid])
            assign_workspace_member(conn, workspace_id=ws_id, user_id=rec_uid, role="recruiter")

        # 1. Job creation (is_restricted=true default) + draft/approve lifecycle + 409 + DB immutability trigger
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            job_a = create_job(
                conn,
                workspace_id=ws_id,
                creator_user_id=hm_uid,
                title="Staff ML Engineer",
                role_title="Staff ML Engineer",
                responsibilities=["Design evaluation systems"],
                requirements=[
                    {
                        "id": "req_python",
                        "skill": "Python",
                        "kind": "must_have",
                        "weight": 10,
                        "aliases": ["py"],
                    }
                ],
                is_restricted=True,
                creator_job_role="hiring_manager",
                creator_can_export=True,
            )
            job_b = create_job(
                conn,
                workspace_id=ws_id,
                creator_user_id=hm_uid,
                title="Backend Security Engineer",
                role_title="Backend Security Engineer",
                responsibilities=["Harden RLS"],
                requirements=[
                    {
                        "id": "req_postgres",
                        "skill": "PostgreSQL",
                        "kind": "must_have",
                        "weight": 10,
                        "aliases": ["postgres"],
                    }
                ],
                is_restricted=True,
                creator_job_role="hiring_manager",
                creator_can_export=False,
            )

            # Grant rec_uid job_recruiter (can_export=False) on job_a only
            conn.execute(
                sa.text(
                    "INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role, can_export, granted_by) "
                    "VALUES (:w, :j, :u, 'job_recruiter', false, :gb)"
                ),
                {"w": ws_id, "j": job_a.job_id, "u": rec_uid, "gb": hm_uid},
            )

            # Stale expected_version -> 409 ConflictError
            with pytest.raises(ConflictError):
                approve_job_version(
                    conn,
                    workspace_id=ws_id,
                    job_id=job_a.job_id,
                    approver_user_id=hm_uid,
                    expected_version=99,
                    job_version_id=job_a.job_version_id,
                )

            # Non-hiring_manager -> 403 AuthorizationError
            from app.auth.rbac import AuthorizationError

            with pytest.raises(AuthorizationError):
                approve_job_version(
                    conn,
                    workspace_id=ws_id,
                    job_id=job_a.job_id,
                    approver_user_id=rec_uid,
                    expected_version=1,
                    job_version_id=job_a.job_version_id,
                )

            approved_a = approve_job_version(
                conn,
                workspace_id=ws_id,
                job_id=job_a.job_id,
                approver_user_id=hm_uid,
                expected_version=1,
                job_version_id=job_a.job_version_id,
            )
            assert approved_a.status == "approved"

            approved_b = approve_job_version(
                conn,
                workspace_id=ws_id,
                job_id=job_b.job_id,
                approver_user_id=hm_uid,
                expected_version=1,
                job_version_id=job_b.job_version_id,
            )
            assert approved_b.status == "approved"

            # Draft v2 with expected_version check (stale fails 409, valid succeeds)
            with pytest.raises(ConflictError):
                create_draft_version(
                    conn,
                    workspace_id=ws_id,
                    job_id=job_b.job_id,
                    expected_version=99,
                    role_title="Updated Role",
                )
            draft_b2 = create_draft_version(
                conn,
                workspace_id=ws_id,
                job_id=job_b.job_id,
                expected_version=1,
                role_title="Backend Security Engineer v2",
            )
            assert draft_b2.version == 2 and draft_b2.status == "draft"

        # Approved version cannot be modified or deleted via SQL (trigger immutability)
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(
                        sa.text("UPDATE public.job_versions SET role_title = 'Tampered' WHERE id = :jv"),
                        {"jv": approved_a.job_version_id},
                    )
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(
                        sa.text("DELETE FROM public.job_versions WHERE id = :jv"),
                        {"jv": approved_a.job_version_id},
                    )

        # 2. Durable candidate & multi-job application isolation
        ext_hmac = derive_external_ref_hmac("EXT-CAND-42", settings)
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            cand_a, app_a_id = upsert_candidate_and_application(
                conn,
                workspace_id=ws_id,
                job_id=job_a.job_id,
                synthetic_label="SYNTH-042",
                display_label="CAND-001",
                external_ref_hmac=ext_hmac,
            )
            cand_b, app_b_id = upsert_candidate_and_application(
                conn,
                workspace_id=ws_id,
                job_id=job_b.job_id,
                synthetic_label="SYNTH-042",
                display_label="CAND-001",
                external_ref_hmac=ext_hmac,
            )
            assert cand_a == cand_b
            assert app_a_id != app_b_id
            # Job B application starts 'submitted' and stays isolated from Job A runs
            stage_b_before = conn.execute(
                sa.text("SELECT stage FROM public.applications WHERE id = :a"),
                {"a": app_b_id},
            ).scalar_one()
            assert stage_b_before == "submitted"

        # 3. Concurrent idempotency_key creation + 409 payload mismatch
        idem_key = f"idem-{uuid.uuid4().hex[:12]}"
        root = Path(__file__).resolve().parents[1]
        jd_path = root / "data" / "jd" / "senior_ai_engineer.md"
        good_resumes = sorted((root / "data" / "resumes").glob("*.pdf"))
        r1_path = good_resumes[0]
        r2_path = _write_short_pdf(tmp_path / "scanned_resume.pdf", "Scanned short text")

        # Also create second candidate+application for Job A so we have 2 files (1 ranked, 1 needs_attention)
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            _, app_a2_id = upsert_candidate_and_application(
                conn,
                workspace_id=ws_id,
                job_id=job_a.job_id,
                synthetic_label="SYNTH-043",
                display_label="CAND-002",
                external_ref_hmac=derive_external_ref_hmac("EXT-CAND-43", settings),
            )

        file_hashes = [
            hashlib.sha256(r1_path.read_bytes()).hexdigest(),
            hashlib.sha256(r2_path.read_bytes()).hexdigest(),
        ]

        start_barrier = threading.Barrier(2)

        def _submit_run():
            with app_engine.begin() as c:
                bind_rls_context(c, user_id=hm_uid, workspace_id=ws_id)
                start_barrier.wait(timeout=5)
                return create_idempotent_evaluation_run(
                    c,
                    workspace_id=ws_id,
                    job_id=job_a.job_id,
                    job_version_id=approved_a.job_version_id,
                    triggered_by=hm_uid,
                    idempotency_key=idem_key,
                    provider="mock",
                    model="mock-heuristic",
                    enrich=False,
                    top_n=10,
                    file_hashes=file_hashes,
                    trace_id="tr_concurrent_1",
                    total_submitted=2,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_submit_run)
            f2 = pool.submit(_submit_run)
            res1, res2 = f1.result(timeout=10), f2.result(timeout=10)

        assert res1.run_id == res2.run_id
        assert res1.task_id == res2.task_id
        assert sorted([res1.created, res2.created]) == [False, True]

        # Same idempotency_key with changed payload -> 409 ConflictError
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            with pytest.raises(ConflictError):
                create_idempotent_evaluation_run(
                    conn,
                    workspace_id=ws_id,
                    job_id=job_a.job_id,
                    job_version_id=approved_a.job_version_id,
                    triggered_by=hm_uid,
                    idempotency_key=idem_key,
                    provider="mock",
                    model="mock-heuristic",
                    enrich=True,
                    top_n=10,
                    file_hashes=file_hashes,
                    trace_id="tr_conflict",
                )

        # 4. clock_timestamp() expiration inside single transaction + competing workers + stale lease rejection
        claim_barrier = threading.Barrier(2)

        def _claim_short(worker_name: str):
            with app_engine.begin() as c:
                bind_rls_context(c, user_id=hm_uid, workspace_id=ws_id)
                claim_barrier.wait(timeout=5)
                return claim_next_task(c, worker_id=worker_name, lease_seconds=0.6)

        with ThreadPoolExecutor(max_workers=2) as pool:
            ca_fut = pool.submit(_claim_short, "worker-A")
            cb_fut = pool.submit(_claim_short, "worker-B")
            claims = [ca_fut.result(timeout=10), cb_fut.result(timeout=10)]

        winners = [c for c in claims if c is not None]
        assert len(winners) == 1
        claim_a = winners[0]
        assert claim_a.attempts == 1 and claim_a.lease_generation == 1

        # Prove clock_timestamp() sees expiration inside a single open transaction where now() lags behind
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            init_unexpired = conn.execute(
                sa.text(
                    "SELECT (lease_expires_at > pg_catalog.now()) "
                    "FROM public.evaluation_tasks WHERE id = :tid"
                ),
                {"tid": claim_a.task_id},
            ).scalar_one()
            assert init_unexpired is True

            time.sleep(0.75)

            now_expired, clk_expired = conn.execute(
                sa.text(
                    "SELECT (lease_expires_at < pg_catalog.now()), "
                    "(lease_expires_at < pg_catalog.clock_timestamp()) "
                    "FROM public.evaluation_tasks WHERE id = :tid"
                ),
                {"tid": claim_a.task_id},
            ).one()
            assert now_expired is False
            assert clk_expired is True
            # Inside the same open transaction, clock_timestamp()-based reclaim succeeds
            claim_b = claim_next_task(conn, worker_id="worker-B-reclaim", lease_seconds=30.0)
            assert claim_b is not None
            assert claim_b.task_id == claim_a.task_id
            assert claim_b.attempts == 2
            assert claim_b.lease_generation == 2
            assert claim_b.claim_token != claim_a.claim_token

        # Stale worker A heartbeat & commit must fail with StaleLeaseError and write 0 rows
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            with pytest.raises(StaleLeaseError):
                renew_task_lease(
                    conn,
                    workspace_id=ws_id,
                    task_id=claim_a.task_id,
                    claim_token=claim_a.claim_token,
                    lease_generation=claim_a.lease_generation,
                    lease_seconds=30.0,
                )

        # Copy transient upload files so worker B cleanup deletes them on terminal commit
        transient_1 = tmp_path / "up_1.pdf"
        transient_2 = tmp_path / "up_2.pdf"
        transient_1.write_bytes(r1_path.read_bytes())
        transient_2.write_bytes(r2_path.read_bytes())

        from app.pipeline import run as pipeline_run
        from app.services.persistence import build_persistence_payload_from_run_result

        with scoped_settings(provider="mock"):
            run_out = pipeline_run(jd_path, [transient_1, transient_2], jd_is_text=False, enrich=False)
        stale_payload = build_persistence_payload_from_run_result(
            run_out,
            application_ids=[app_a_id, app_a2_id],
            config_snapshot={"provider": "mock", "model": "mock-heuristic"},
        )

        with pytest.raises(StaleLeaseError):
            commit_task_results(
                app_engine,
                actor_user_id=hm_uid,
                workspace_id=ws_id,
                task_id=claim_a.task_id,
                claim_token=claim_a.claim_token,
                lease_generation=claim_a.lease_generation,
                payload=stale_payload,
                transient_paths=[transient_1, transient_2],
            )
        # Transient files still intact and zero run_candidates written by stale worker A
        assert transient_1.exists() and transient_2.exists()
        with app_engine.connect() as conn:
            with conn.begin():
                bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
                assert conn.execute(
                    sa.text("SELECT count(*) FROM public.run_candidates WHERE run_id = :r"),
                    {"r": claim_a.run_id},
                ).scalar_one() == 0

        # Worker B executes & commits atomically using scoped_settings + transient cleanup
        exec_res = execute_and_commit_task(
            app_engine,
            actor_user_id=hm_uid,
            workspace_id=ws_id,
            task_id=claim_b.task_id,
            claim_token=claim_b.claim_token,
            lease_generation=claim_b.lease_generation,
            jd_source=jd_path,
            resume_paths=[transient_1, transient_2],
            application_ids=[app_a_id, app_a2_id],
            provider="mock",
            model="mock-heuristic",
            enrich=False,
            transient_paths=[transient_1, transient_2],
        )
        assert exec_res.run_status == "partial"
        assert exec_res.total_reviewed == 1
        assert exec_res.failed_count == 1
        assert not transient_1.exists() and not transient_2.exists()

        # Stale worker A commit AFTER Worker B completed also fails with StaleLeaseError; Worker B results stay intact
        with pytest.raises(StaleLeaseError):
            commit_task_results(
                app_engine,
                actor_user_id=hm_uid,
                workspace_id=ws_id,
                task_id=claim_a.task_id,
                claim_token=claim_a.claim_token,
                lease_generation=claim_a.lease_generation,
                payload=stale_payload,
            )
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM public.run_candidates WHERE run_id = :r"),
                    {"r": claim_b.run_id},
                ).scalar_one()
                == 2
            )
            # Job B's application for the same durable candidate was untouched
            assert (
                conn.execute(
                    sa.text("SELECT stage FROM public.applications WHERE id = :a"),
                    {"a": app_b_id},
                ).scalar_one()
                == "submitted"
            )
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM public.run_candidates WHERE application_id = :a"),
                    {"a": app_b_id},
                ).scalar_one()
                == 0
            )

        # Verify duplicate plain INSERT inside commit_task_results fails loudly with IntegrityError and rolls back atomically
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            dup_run = create_idempotent_evaluation_run(
                conn,
                workspace_id=ws_id,
                job_id=job_b.job_id,
                job_version_id=approved_b.job_version_id,
                triggered_by=hm_uid,
                idempotency_key=f"idem-dup-rc-{uuid.uuid4().hex[:8]}",
                provider="mock",
                model="mock-heuristic",
                enrich=False,
                top_n=5,
                file_hashes=["a" * 64, "b" * 64],
                trace_id="tr_dup_rc",
                max_attempts=2,
            )
            dup_claim = claim_next_task(conn, worker_id="worker-dup-test", lease_seconds=30.0)
            assert dup_claim is not None and dup_claim.task_id == dup_run.task_id

        dup_payload = build_persistence_payload_from_run_result(
            run_out,
            application_ids=[app_b_id, app_b_id],
            config_snapshot={"provider": "mock", "model": "mock-heuristic"},
        )
        with pytest.raises(IntegrityError):
            commit_task_results(
                app_engine,
                actor_user_id=hm_uid,
                workspace_id=ws_id,
                task_id=dup_claim.task_id,
                claim_token=dup_claim.claim_token,
                lease_generation=dup_claim.lease_generation,
                payload=dup_payload,
            )
        # Complete rollback: 0 run_candidates written and task remains 'claimed'
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM public.run_candidates WHERE run_id = :r"),
                    {"r": dup_claim.run_id},
                ).scalar_one()
                == 0
            )
            assert (
                conn.execute(
                    sa.text("SELECT state FROM public.evaluation_tasks WHERE id = :tid"),
                    {"tid": dup_claim.task_id},
                ).scalar_one()
                == "claimed"
            )
            # Mark dup_claim failed/done cleanly by exhausting or completing so fail_run claim works next
            conn.execute(
                sa.text(
                    "UPDATE public.evaluation_tasks SET state = 'failed', claim_token = NULL, "
                    "lease_expires_at = NULL WHERE id = :tid"
                ),
                {"tid": dup_claim.task_id},
            )

        # 5. Live permission_revision & job_grants / can_export checks on reads/exports
        hm_login = authenticate_and_issue_session(
            email=hm_email, password=pw, ip_hmac="d" * 64, acct_hmac="e" * 64, settings=settings, engine=app_engine
        )
        rec_login = authenticate_and_issue_session(
            email=rec_email, password=pw, ip_hmac="d" * 64, acct_hmac="f" * 64, settings=settings, engine=app_engine
        )
        assert hm_login.raw_token and rec_login.raw_token

        cache = PersistenceReadCache(maxsize=16)
        with app_engine.begin() as conn:
            read_hm = get_run_results_checked(
                conn,
                raw_token=hm_login.raw_token,
                method="GET",
                provided_csrf=None,
                workspace_id=ws_id,
                run_id=claim_b.run_id,
                settings=settings,
                cache=cache,
            )
            assert read_hm["status"] == "partial"
            exp_hm = export_run_results_checked(
                conn,
                raw_token=hm_login.raw_token,
                method="GET",
                provided_csrf=None,
                workspace_id=ws_id,
                run_id=claim_b.run_id,
                settings=settings,
                cache=cache,
            )
            assert len(exp_hm["candidates"]) == 2

        # Recruiter has can_export=False -> 403 on export, and 404 on ungranted job_b
        from app.auth.rbac import AuthorizationError, ResourceNotFoundError

        with app_engine.begin() as conn:
            with pytest.raises(AuthorizationError):
                export_run_results_checked(
                    conn,
                    raw_token=rec_login.raw_token,
                    method="GET",
                    provided_csrf=None,
                    workspace_id=ws_id,
                    run_id=claim_b.run_id,
                    settings=settings,
                    cache=cache,
                )

        # Bump permission_revision by granting can_export=True -> stale expected_permission_revision rejected 403, live succeeds
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            conn.execute(
                sa.text(
                    "UPDATE public.job_grants SET can_export = true "
                    "WHERE workspace_id = :w AND job_id = :j AND user_id = :u"
                ),
                {"w": ws_id, "j": job_a.job_id, "u": rec_uid},
            )
        with app_engine.begin() as conn:
            with pytest.raises(AuthorizationError):
                export_run_results_checked(
                    conn,
                    raw_token=rec_login.raw_token,
                    method="GET",
                    provided_csrf=None,
                    workspace_id=ws_id,
                    run_id=claim_b.run_id,
                    settings=settings,
                    expected_permission_revision=1,
                    cache=cache,
                )
            exp_rec = export_run_results_checked(
                conn,
                raw_token=rec_login.raw_token,
                method="GET",
                provided_csrf=None,
                workspace_id=ws_id,
                run_id=claim_b.run_id,
                settings=settings,
                cache=cache,
            )
            assert len(exp_rec["candidates"]) == 2

        # 6. Exhausted max_attempts transitions both task and run to failed visibly
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            fail_run = create_idempotent_evaluation_run(
                conn,
                workspace_id=ws_id,
                job_id=job_b.job_id,
                job_version_id=approved_b.job_version_id,
                triggered_by=hm_uid,
                idempotency_key=f"idem-exhaust-{uuid.uuid4().hex[:8]}",
                provider="mock",
                model="mock-heuristic",
                enrich=False,
                top_n=5,
                file_hashes=["c" * 64],
                trace_id="tr_exhaust",
                max_attempts=1,
            )
            c_ex = claim_next_task(conn, worker_id="worker-crash", lease_seconds=0.05)
            assert c_ex is not None and c_ex.task_id == fail_run.task_id
        time.sleep(0.15)
        with app_engine.begin() as conn:
            bind_rls_context(conn, user_id=hm_uid, workspace_id=ws_id)
            assert claim_next_task(conn, worker_id="worker-sweep", lease_seconds=30.0) is None
            t_state, t_err = conn.execute(
                sa.text("SELECT state, last_error_code FROM public.evaluation_tasks WHERE id = :tid"),
                {"tid": fail_run.task_id},
            ).one()
            r_state = conn.execute(
                sa.text("SELECT status FROM public.evaluation_runs WHERE id = :rid"),
                {"rid": fail_run.run_id},
            ).scalar_one()
            assert t_state == "failed"
            assert t_err == "max_attempts_exceeded"
            assert r_state == "failed"

        # Recruiter cannot read run from ungranted job_b -> 404
        with app_engine.begin() as conn:
            with pytest.raises(ResourceNotFoundError):
                get_run_results_checked(
                    conn,
                    raw_token=rec_login.raw_token,
                    method="GET",
                    provided_csrf=None,
                    workspace_id=ws_id,
                    run_id=fail_run.run_id,
                    settings=settings,
                )
    finally:
        dispose_auth_engines()
        app_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            if ws_id is not None:
                conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.run_candidate_matches WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.run_candidates WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.evaluation_tasks WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.evaluation_runs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("ALTER TABLE public.job_versions DISABLE TRIGGER trg_prevent_job_version_mutation"))
                try:
                    conn.execute(sa.text("DELETE FROM public.job_versions WHERE workspace_id = :w"), {"w": ws_id})
                finally:
                    conn.execute(sa.text("ALTER TABLE public.job_versions ENABLE TRIGGER trg_prevent_job_version_mutation"))
                conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = :w"), {"w": ws_id})
                conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = :w"), {"w": ws_id})
            if user_ids:
                conn.execute(
                    sa.text("DELETE FROM public.audit_logs WHERE resource_id = ANY(:rids)"),
                    {"rids": [str(u) for u in user_ids]},
                )
                conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:us)"), {"us": user_ids})
            conn.execute(
                sa.text("DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:bs)"),
                {"bs": ["d" * 64, "e" * 64, "f" * 64]},
            )
