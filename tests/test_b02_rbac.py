"""B02-T5 tests for Operator CLI provisioning, workspace/job RBAC, pre-GUC gates, revisions, and audit sanitization."""

from __future__ import annotations

import os
import re
import secrets
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import pytest

from app.auth.rbac import (
    AuditSanitizationError,
    AuthorizationError,
    JobGrantContext,
    PreGucGateResult,
    ResourceNotFoundError,
    UnauthenticatedError,
    ValidationRbacError,
    WorkspaceContext,
    assert_can_approve_job_version,
    assert_can_export_job,
    assert_can_manage_membership,
    can_access_restricted_job,
    coerce_job_grant_export,
    get_workspace_role_rank,
    normalize_job_grant,
    record_audit_event,
    sanitize_audit_metadata,
    verify_and_bind_workspace_context,
)
from app.auth.sessions import SessionIdentity, dispose_auth_engines, generate_csrf_token, hash_session_token
from app.config import Settings, get_settings
from scripts.bootstrap_b02 import BootstrapError, assert_operator_session, bootstrap_workspace_and_owner
from scripts.provision_user_b02 import (
    assign_workspace_member,
    create_workspace,
    provision_user,
    remove_workspace_member,
    reset_user_password,
    resolve_operator_database_url,
    set_user_active_status,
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


def _require_pg_rbac_urls() -> tuple[str, str, str]:
    """Return (test_admin_url, app_url, optional_dev_url_for_reject_checks).

    Always validates that TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL target *_test DBs
    and never alias DATABASE_URL / DATABASE_MIGRATION_URL / DATABASE_ADMIN_URL.
    """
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
    return admin_url, app_url, os.environ.get("DATABASE_ADMIN_URL", "").strip()


# ---------------------------------------------------------------------------
# Offline Unit Tests: Workspace RBAC, Job Grants, Audit Sanitizer & CLI Guards
# ---------------------------------------------------------------------------


def test_workspace_role_hierarchy_and_anti_escalation():
    assert get_workspace_role_rank("owner") == 4
    assert get_workspace_role_rank("admin") == 3
    assert get_workspace_role_rank("recruiter") == 2
    assert get_workspace_role_rank("hiring_manager") == 2
    assert get_workspace_role_rank("interviewer") == 1
    assert get_workspace_role_rank("viewer") == 1

    with pytest.raises(ValidationRbacError):
        get_workspace_role_rank("superuser")

    actor = uuid.uuid4()
    other = uuid.uuid4()

    # Self-modification blocked at runtime
    with pytest.raises(AuthorizationError):
        assert_can_manage_membership(
            actor_role="admin",
            target_current_role="viewer",
            target_new_role="recruiter",
            actor_user_id=actor,
            target_user_id=actor,
        )

    # Admin can manage recruiter/hiring_manager/interviewer/viewer, NEVER owner or another admin
    assert_can_manage_membership(
        actor_role="admin",
        target_current_role="viewer",
        target_new_role="recruiter",
        actor_user_id=actor,
        target_user_id=other,
    )
    for forbidden_target in ("admin", "owner"):
        with pytest.raises(AuthorizationError):
            assert_can_manage_membership(
                actor_role="admin",
                target_current_role="viewer",
                target_new_role=forbidden_target,
                actor_user_id=actor,
                target_user_id=other,
            )
        with pytest.raises(AuthorizationError):
            assert_can_manage_membership(
                actor_role="admin",
                target_current_role=forbidden_target,
                target_new_role="viewer",
                actor_user_id=actor,
                target_user_id=other,
            )

    # Recruiter cannot modify hiring_manager (equal rank 2) or admin (rank 3)
    with pytest.raises(AuthorizationError):
        assert_can_manage_membership(
            actor_role="recruiter",
            target_current_role="hiring_manager",
            target_new_role="viewer",
            actor_user_id=actor,
            target_user_id=other,
        )
    # Recruiter can demote/promote viewer <-> interviewer only? Wait: recruiter (2) > interviewer (1) & viewer (1),
    # so assigning viewer/interviewer (1 < 2) succeeds, while assigning recruiter (2 <= 2) is denied.
    assert_can_manage_membership(
        actor_role="recruiter",
        target_current_role="viewer",
        target_new_role="interviewer",
        actor_user_id=actor,
        target_user_id=other,
    )
    with pytest.raises(AuthorizationError):
        assert_can_manage_membership(
            actor_role="recruiter",
            target_current_role="viewer",
            target_new_role="recruiter",
            actor_user_id=actor,
            target_user_id=other,
        )


def test_job_grant_matrix_hiring_manager_approval_and_can_export_enforcement():
    # Normalization forces can_export=False for interviewer and validates roles
    assert normalize_job_grant("job_recruiter") == ("job_recruiter", False)
    assert normalize_job_grant("hiring_manager", True) == ("hiring_manager", True)
    assert normalize_job_grant("interviewer", True) == ("interviewer", False)
    assert coerce_job_grant_export("interviewer", True) is False

    with pytest.raises(ValidationRbacError):
        normalize_job_grant("owner", True)

    ws_owner = WorkspaceContext(workspace_id=uuid.uuid4(), role="owner", is_active=True, permission_revision=1)
    ws_admin = WorkspaceContext(workspace_id=ws_owner.workspace_id, role="admin", is_active=True, permission_revision=1)

    # Restricted job denies owner & admin without explicit job_grant -> 404
    assert can_access_restricted_job(True, ws_owner, None) is False
    assert can_access_restricted_job(True, ws_admin, None) is False
    assert can_access_restricted_job(False, ws_admin, None) is True

    # Rubric approval strictly requires hiring_manager job_grant
    hm_grant = JobGrantContext(job_id=uuid.uuid4(), job_role="hiring_manager", can_export=False)
    assert_can_approve_job_version(hm_grant)

    for non_hm in ("job_recruiter", "interviewer", "job_viewer"):
        with pytest.raises(AuthorizationError):
            assert_can_approve_job_version(
                JobGrantContext(job_id=hm_grant.job_id, job_role=non_hm, can_export=True)
            )
    with pytest.raises(ResourceNotFoundError):
        assert_can_approve_job_version(None, is_restricted=True)
    with pytest.raises(AuthorizationError):
        assert_can_approve_job_version(None, is_restricted=False)

    # Export requires can_export=True and never permits interviewer even if misconfigured
    assert_can_export_job(
        is_restricted=True,
        job_grant=JobGrantContext(job_id=hm_grant.job_id, job_role="job_viewer", can_export=True),
    )
    with pytest.raises(ResourceNotFoundError):
        assert_can_export_job(is_restricted=True, job_grant=None)
    with pytest.raises(AuthorizationError):
        assert_can_export_job(is_restricted=False, job_grant=None)
    with pytest.raises(AuthorizationError):
        assert_can_export_job(
            is_restricted=True,
            job_grant=JobGrantContext(job_id=hm_grant.job_id, job_role="job_recruiter", can_export=False),
        )
    with pytest.raises(AuthorizationError):
        assert_can_export_job(
            is_restricted=True,
            job_grant=JobGrantContext(job_id=hm_grant.job_id, job_role="interviewer", can_export=True),
        )


def test_audit_sanitizer_rejects_sensitive_and_unallowlisted_metadata():
    clean = sanitize_audit_metadata(
        {
            "workspace_slug": "acme-pilot",
            "role": "owner",
            "permission_revision": 2,
            "can_export": False,
        }
    )
    assert clean == {
        "workspace_slug": "acme-pilot",
        "role": "owner",
        "permission_revision": 2,
        "can_export": False,
    }

    forbidden_payloads = [
        {"password": "secret"},
        {"password_hash": "$2b$12$abc"},
        {"session_token": "tok"},
        {"session_token_hash": "a" * 64},
        {"csrf_token": "csrf"},
        {"X-CSRF-Token": "csrf"},
        {"raw_resume": "John Doe resume"},
        {"resume_text": "text"},
        {"redacted_text": "Candidate did X"},
        {"raw_contact": {"email": "a@b.com"}},
        {"email": "user@example.com"},
        {"phone": "555-0100"},
        {"quote": "Built distributed systems"},
        {"verbatim_quote": "Managed 5 engineers"},
        {"client_ip": "203.0.113.5"},
        {"x_forwarded_for": "198.51.100.2"},
        {"unknown_arbitrary_key": "value"},
    ]
    for bad in forbidden_payloads:
        with pytest.raises(AuditSanitizationError):
            sanitize_audit_metadata(bad)


def test_operator_cli_url_resolution_and_forbidden_role_checks(monkeypatch):
    # CLI never falls back from TEST_DATABASE_ADMIN_URL or DATABASE_ADMIN_URL to DATABASE_URL / DATABASE_MIGRATION_URL
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_dev")
    monkeypatch.setenv("DATABASE_MIGRATION_URL", "postgresql+psycopg://vera_migrator:pw@localhost:5432/vera_dev")
    monkeypatch.setenv("DATABASE_ADMIN_URL", "")
    monkeypatch.setenv("TEST_DATABASE_ADMIN_URL", "")

    with pytest.raises(BootstrapError):
        resolve_operator_database_url(target_test_db=False)
    with pytest.raises(BootstrapError):
        resolve_operator_database_url(target_test_db=True)

    # Test harness mode refuses non-_test databases
    monkeypatch.setenv("TEST_DATABASE_ADMIN_URL", "postgresql+psycopg://vera_test_admin:pw@localhost:5432/vera_dev")
    with pytest.raises(BootstrapError, match="_test"):
        resolve_operator_database_url(target_test_db=True)

    # Rejects forbidden roles (vera_migrator, vera_app, SUPERUSER, BYPASSRLS, or vera_admin membership)
    class _FakeConn:
        def __init__(self, row):
            self._row = row
            self.executed = []

        def execute(self, stmt, params=None):
            sql = str(stmt)
            self.executed.append(sql)
            if "SELECT session_user" in sql:
                row = self._row

                class _Res:
                    def one(self_inner):
                        return row

                return _Res()
            return None

    # 1. Reject vera_migrator / vera_app
    for bad_role in ("vera_migrator", "vera_app"):
        c = _FakeConn((bad_role, bad_role, False, False, False, "vera_dev"))
        with pytest.raises(BootstrapError):
            assert_operator_session(c, allow_test_admin=False)

    # 2. Reject SUPERUSER or BYPASSRLS
    for flags in ((True, False), (False, True)):
        c = _FakeConn(("vera_operator", "vera_operator", flags[0], flags[1], False, "vera_dev"))
        with pytest.raises(BootstrapError):
            assert_operator_session(c, allow_test_admin=False)

    # 3. Reject vera_operator holding vera_admin membership
    c_admin_mem = _FakeConn(("vera_operator", "vera_operator", False, False, True, "vera_dev"))
    with pytest.raises(BootstrapError, match="vera_admin"):
        assert_operator_session(c_admin_mem, allow_test_admin=False)

    # 4. Valid vera_operator executes ZERO SET ROLE vera_admin
    c_ok_op = _FakeConn(("vera_operator", "vera_operator", False, False, False, "vera_dev"))
    eff_role = assert_operator_session(c_ok_op, allow_test_admin=False)
    assert eff_role == "vera_operator"
    assert not any("SET LOCAL ROLE" in s or "SET ROLE" in s for s in c_ok_op.executed)

    # Valid vera_test_admin on *_test switches to vera_test_owner, never vera_admin
    c_ok_test = _FakeConn(("vera_test_admin", "vera_test_admin", False, False, False, "vera_test"))
    eff_test_role = assert_operator_session(c_ok_test, allow_test_admin=True)
    assert eff_test_role == "vera_test_owner"
    assert any("SET LOCAL ROLE vera_test_owner" in s for s in c_ok_test.executed)
    assert not any("vera_admin" in s for s in c_ok_test.executed if "SET ROLE" in s or "SET LOCAL ROLE" in s)

    # CLI rejects literal --password flag and uses masked getpass prompts interactively
    from scripts import bootstrap_b02

    with pytest.raises(SystemExit):
        bootstrap_b02._build_parser().parse_args(
            ["--workspace-slug", "s", "--workspace-name", "n", "--owner-email", "a@b.com", "--password", "raw-leak"]
        )
    prompts = iter(["StrongMaskPass1!", "StrongMaskPass1!"])
    monkeypatch.setattr("scripts.bootstrap_b02.getpass.getpass", lambda _p: next(prompts))
    assert bootstrap_b02.prompt_operator_password() == "StrongMaskPass1!"

    mismatched = iter(["StrongMaskPass1!", "DifferentPass2!"])
    monkeypatch.setattr("scripts.bootstrap_b02.getpass.getpass", lambda _p: next(mismatched))
    with pytest.raises(BootstrapError, match="do not match"):
        bootstrap_b02.prompt_operator_password()


def test_pre_guc_gate_never_binds_context_on_forged_workspace_or_missing_session(monkeypatch):
    s = _valid_settings("postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    uid = uuid.uuid4()
    authorized_ws = uuid.uuid4()
    forged_ws = uuid.uuid4()
    csrf = generate_csrf_token()

    monkeypatch.setattr(
        "app.auth.rbac.lookup_session",
        lambda tok, _s, engine=None: SessionIdentity(
            user_id=uid,
            email="user@example.com",
            active_workspace_id=authorized_ws,
            csrf_token=csrf,
            expires_at=datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc),
            permission_revision=2,
            workspace_role="admin",
        )
        if tok == "valid-tok"
        else None,
    )

    executed: list[str] = []

    class _FakeConn:
        def execute(self, stmt, params=None):
            sql = str(stmt)
            executed.append(sql)

            class _Res:
                def __init__(self, val):
                    self._val = val

                def one_or_none(self):
                    return self._val

            if "FROM vera_security.list_user_workspaces()" in sql:
                if params and params.get("ws_id") == authorized_ws:
                    return _Res((authorized_ws, "admin", 2))
                return _Res(None)
            return _Res(None)

    conn = _FakeConn()

    # 1. Missing or invalid session cookie fails 401 before touching DB context
    with pytest.raises(UnauthenticatedError):
        verify_and_bind_workspace_context(
            conn,
            raw_token=None,
            method="GET",
            provided_csrf=None,
            target_workspace_id=authorized_ws,
            settings=s,
        )
    assert executed == []

    # 2. Mutating request with forged CSRF fails 403 before workspace query or GUC binding
    with pytest.raises(AuthorizationError):
        verify_and_bind_workspace_context(
            conn,
            raw_token="valid-tok",
            method="POST",
            provided_csrf="wrong-csrf",
            target_workspace_id=authorized_ws,
            settings=s,
        )
    assert executed == []

    # 3. Forged workspace_id fails 404 WITHOUT binding app.current_workspace_id
    with pytest.raises(ResourceNotFoundError):
        verify_and_bind_workspace_context(
            conn,
            raw_token="valid-tok",
            method="GET",
            provided_csrf=None,
            target_workspace_id=forged_ws,
            settings=s,
        )
    assert not any("app.current_workspace_id" in q for q in executed)
    assert any("RESET app.current_user_id" in q for q in executed)

    # 4. Stale cached permission_revision fails 403 BEFORE binding app.current_workspace_id
    executed.clear()
    with pytest.raises(AuthorizationError):
        verify_and_bind_workspace_context(
            conn,
            raw_token="valid-tok",
            method="GET",
            provided_csrf=None,
            target_workspace_id=authorized_ws,
            settings=s,
            expected_permission_revision=1,
        )
    assert not any("app.current_workspace_id" in q for q in executed)

    # 5. Valid session + authorized workspace binds both app.current_user_id and app.current_workspace_id
    executed.clear()
    gate = verify_and_bind_workspace_context(
        conn,
        raw_token="valid-tok",
        method="POST",
        provided_csrf=csrf,
        target_workspace_id=authorized_ws,
        settings=s,
        expected_permission_revision=2,
    )
    assert isinstance(gate, PreGucGateResult)
    assert gate.workspace.workspace_id == authorized_ws
    assert gate.workspace.permission_revision == 2
    assert any("app.current_workspace_id" in q and "set_config" in q for q in executed)


# ---------------------------------------------------------------------------
# Live PostgreSQL Security Tests (@pytest.mark.pg, *_test DB only)
# ---------------------------------------------------------------------------


@pytest.mark.pg
def test_pg_operator_bootstrap_grants_rbac_revisions_and_pre_guc_gate(monkeypatch):
    import sqlalchemy as sa
    from sqlalchemy.exc import DBAPIError
    from app.auth.sessions import authenticate_and_issue_session
    from app.db.session import bind_rls_context, create_rls_engine

    admin_url, app_url, _dev_admin_url = _require_pg_rbac_urls()
    admin_engine = sa.create_engine(admin_url)

    # Ensure 0002 is active on *_test if an earlier 0001 schema roundtrip downgraded vera_test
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
        from pathlib import Path
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
        cfg.attributes["vera_require_test_db"] = True
        command.upgrade(cfg, "0002_security_rls_and_functions")

    dispose_auth_engines()
    sec_key = _csprng()
    rl_key = _csprng()
    monkeypatch.setenv("DATABASE_URL", app_url)
    monkeypatch.setenv("SESSION_SECRET_KEY", sec_key)
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", rl_key)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    settings = get_settings(refresh=True)

    app_engine = create_rls_engine(app_url)
    slug = f"rbac-{uuid.uuid4().hex[:8]}"
    other_slug = f"rbac-other-{uuid.uuid4().hex[:8]}"
    owner_email = f"own-{slug}@example.com"
    admin_email = f"adm-{slug}@example.com"
    hm_email = f"hm-{slug}@example.com"
    rec_email = f"rec-{slug}@example.com"
    int_email = f"int-{slug}@example.com"
    view_email = f"vw-{slug}@example.com"
    pw1 = "OperatorPilotPass#1"
    pw2 = "OperatorResetPass#2"

    ws_id = None
    other_ws_id = None
    user_ids: list[uuid.UUID] = []
    job_restr_id = uuid.uuid4()
    job_open_id = uuid.uuid4()

    try:
        # 1. Verify vera_operator lacks BYPASSRLS & vera_admin membership in PG catalog
        with admin_engine.connect() as conn:
            op_super, op_bypass, op_inherit = conn.execute(
                sa.text("SELECT rolsuper, rolbypassrls, rolinherit FROM pg_catalog.pg_roles WHERE rolname = 'vera_operator'")
            ).one()
            assert (op_super, op_bypass, op_inherit) == (False, False, False)
            for opt in ("MEMBER", "USAGE", "SET"):
                assert (
                    conn.execute(
                        sa.text("SELECT pg_catalog.pg_has_role('vera_operator', 'vera_admin', :opt)"),
                        {"opt": opt},
                    ).scalar_one()
                    is False
                )

        # 2. Bootstrap workspace + first owner under FORCE RLS via *_test harness (vera_test_admin -> vera_test_owner)
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            boot = bootstrap_workspace_and_owner(
                conn,
                workspace_slug=slug,
                workspace_name="RBAC Test WS",
                owner_email=owner_email,
                owner_password=pw1,
                bcrypt_cost=4,
            )
            ws_id = boot.workspace_id
            user_ids.append(boot.owner_user_id)

            other_ws_id = create_workspace(conn, slug=other_slug, name="Other Isolation WS")

            admin_uid = provision_user(conn, email=admin_email, password=pw1, bcrypt_cost=4)
            hm_uid = provision_user(conn, email=hm_email, password=pw1, bcrypt_cost=4)
            rec_uid = provision_user(conn, email=rec_email, password=pw1, bcrypt_cost=4)
            int_uid = provision_user(conn, email=int_email, password=pw1, bcrypt_cost=4)
            view_uid = provision_user(conn, email=view_email, password=pw1, bcrypt_cost=4)
            user_ids.extend([admin_uid, hm_uid, rec_uid, int_uid, view_uid])

            assign_workspace_member(conn, workspace_id=ws_id, user_id=admin_uid, role="admin")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=hm_uid, role="hiring_manager")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=rec_uid, role="recruiter")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=int_uid, role="interviewer")
            assign_workspace_member(conn, workspace_id=ws_id, user_id=view_uid, role="viewer")

        # 3. Last-owner protection blocks removing the single active owner on active workspace
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            with pytest.raises(DBAPIError):
                remove_workspace_member(conn, workspace_id=ws_id, user_id=boot.owner_user_id)

        # 4. Create restricted (DEFAULT true) & open jobs + job_grants; verify FORCE RLS & RBAC gate
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(
                sa.text("INSERT INTO public.jobs (id, workspace_id, title) VALUES (:jr, :w, 'Restricted Job')"),
                {"jr": job_restr_id, "w": ws_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO public.jobs (id, workspace_id, title, is_restricted) VALUES (:jo, :w, 'Open Job', false)"
                ),
                {"jo": job_open_id, "w": ws_id},
            )
            # Note: owner_user_id and admin_uid intentionally have NO job_grant on job_restr_id!
            conn.execute(
                sa.text(
                    "INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role, can_export) VALUES "
                    "(:w, :j, :hm, 'hiring_manager', true), "
                    "(:w, :j, :rec, 'job_recruiter', false), "
                    "(:w, :j, :intv, 'interviewer', false), "
                    "(:w, :j, :vw, 'job_viewer', true)"
                ),
                {"w": ws_id, "j": job_restr_id, "hm": hm_uid, "rec": rec_uid, "intv": int_uid, "vw": view_uid},
            )

        # Issue real sessions for admin, hiring_manager, recruiter, interviewer, and viewer
        def _login(email: str, password: str) -> str:
            res = authenticate_and_issue_session(
                email=email,
                password=password,
                ip_hmac="a" * 64,
                acct_hmac=hashlib_hex(email),
                settings=settings,
                engine=app_engine,
            )
            assert res.outcome == "ok" and res.raw_token
            return res.raw_token

        def hashlib_hex(v: str) -> str:
            import hashlib

            return hashlib.sha256(v.encode("utf-8")).hexdigest()

        admin_tok = _login(admin_email, pw1)
        hm_tok = _login(hm_email, pw1)
        rec_tok = _login(rec_email, pw1)
        int_tok = _login(int_email, pw1)
        view_tok = _login(view_email, pw1)

        # Admin without job_grant -> 404 on restricted job (both app gate and PostgreSQL RLS)
        with app_engine.begin() as conn:
            with pytest.raises(ResourceNotFoundError):
                verify_and_bind_workspace_context(
                    conn,
                    raw_token=admin_tok,
                    method="GET",
                    provided_csrf=None,
                    target_workspace_id=ws_id,
                    settings=settings,
                    job_id=job_restr_id,
                )

            # Admin attacking forged/ungranted other_ws_id -> 404 BEFORE GUC binding
            with pytest.raises(ResourceNotFoundError):
                verify_and_bind_workspace_context(
                    conn,
                    raw_token=admin_tok,
                    method="GET",
                    provided_csrf=None,
                    target_workspace_id=other_ws_id,
                    settings=settings,
                )
            assert (
                conn.execute(sa.text("SELECT pg_catalog.current_setting('app.current_workspace_id', true)")).scalar_one()
                or ""
            ) == ""

        # hiring_manager approved for rubric approval; job_recruiter / interviewer / job_viewer denied 403
        with app_engine.begin() as conn:
            hm_gate = verify_and_bind_workspace_context(
                conn,
                raw_token=hm_tok,
                method="GET",
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                job_id=job_restr_id,
                require_approve=True,
            )
            assert hm_gate.job_grant is not None and hm_gate.job_grant.job_role == "hiring_manager"
            rev_before_grant_change = hm_gate.workspace.permission_revision

        for deny_tok in (rec_tok, int_tok, view_tok):
            with app_engine.begin() as conn:
                with pytest.raises(AuthorizationError):
                    verify_and_bind_workspace_context(
                        conn,
                        raw_token=deny_tok,
                        method="GET",
                        provided_csrf=None,
                        target_workspace_id=ws_id,
                        settings=settings,
                        job_id=job_restr_id,
                        require_approve=True,
                    )

        # Export matrix: job_viewer (can_export=True) allowed; job_recruiter (can_export=False) & interviewer denied 403
        with app_engine.begin() as conn:
            vw_gate = verify_and_bind_workspace_context(
                conn,
                raw_token=view_tok,
                method="GET",
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                job_id=job_restr_id,
                require_export=True,
            )
            assert vw_gate.job_grant and vw_gate.job_grant.can_export is True

        for no_exp_tok in (rec_tok, int_tok):
            with app_engine.begin() as conn:
                with pytest.raises(AuthorizationError):
                    verify_and_bind_workspace_context(
                        conn,
                        raw_token=no_exp_tok,
                        method="GET",
                        provided_csrf=None,
                        target_workspace_id=ws_id,
                        settings=settings,
                        job_id=job_restr_id,
                        require_export=True,
                    )

        # 5. Permission revision bumps once per job_grant / is_restricted / is_active change -> immediate invalidation
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(
                sa.text("UPDATE public.job_grants SET can_export = true WHERE workspace_id = :w AND job_id = :j AND user_id = :u"),
                {"w": ws_id, "j": job_restr_id, "u": rec_uid},
            )
        with app_engine.begin() as conn:
            with pytest.raises(AuthorizationError, match="permission revision"):
                verify_and_bind_workspace_context(
                    conn,
                    raw_token=hm_tok,
                    method="GET",
                    provided_csrf=None,
                    target_workspace_id=ws_id,
                    settings=settings,
                    expected_permission_revision=rev_before_grant_change,
                )
            # Recruiter now has can_export=True
            rec_gate = verify_and_bind_workspace_context(
                conn,
                raw_token=rec_tok,
                method="GET",
                provided_csrf=None,
                target_workspace_id=ws_id,
                settings=settings,
                job_id=job_restr_id,
                require_export=True,
            )
            assert rec_gate.workspace.permission_revision == rev_before_grant_change + 1

        # DB CHECK constraint blocks interviewer with can_export=True even directly in SQL
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            with pytest.raises(DBAPIError):
                conn.execute(
                    sa.text("UPDATE public.job_grants SET can_export = true WHERE workspace_id = :w AND job_id = :j AND user_id = :u"),
                    {"w": ws_id, "j": job_restr_id, "u": int_uid},
                )

        # Flipping jobs.is_restricted bumps permission_revision once; workspace_memberships update bumps once
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(
                sa.text("UPDATE public.jobs SET is_restricted = true WHERE id = :j"),
                {"j": job_open_id},
            )
            rev_after_job_restr = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"),
                {"w": ws_id},
            ).scalar_one()
            assert rev_after_job_restr == rev_before_grant_change + 2

            assert_operator_session(conn, allow_test_admin=True)
            assign_workspace_member(conn, workspace_id=ws_id, user_id=view_uid, role="hiring_manager")
            rev_after_member_upd = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"),
                {"w": ws_id},
            ).scalar_one()
            assert rev_after_member_upd == rev_after_job_restr + 1

        # 6. Password reset atomically revokes sessions, bumps permission_revision once, and enables login with pw2
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            revoked_cnt = reset_user_password(conn, user_id=view_uid, new_password=pw2, bcrypt_cost=4)
            assert revoked_cnt >= 1
            rev_after_pw_reset = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"),
                {"w": ws_id},
            ).scalar_one()
            assert rev_after_pw_reset == rev_after_member_upd + 1

        # Old viewer token is immediately rejected (401); old password rejected; new password succeeds
        with app_engine.begin() as conn:
            with pytest.raises(UnauthenticatedError):
                verify_and_bind_workspace_context(
                    conn,
                    raw_token=view_tok,
                    method="GET",
                    provided_csrf=None,
                    target_workspace_id=ws_id,
                    settings=settings,
                )
        old_pw_res = authenticate_and_issue_session(
            email=view_email,
            password=pw1,
            ip_hmac="b" * 64,
            acct_hmac="c" * 64,
            settings=settings,
            engine=app_engine,
        )
        assert old_pw_res.outcome == "invalid_credentials"
        _login(view_email, pw2)

        # 7. Deactivating user bumps permission_revision + revokes sessions immediately
        with admin_engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=True)
            set_user_active_status(conn, user_id=int_uid, is_active=False)
        with app_engine.begin() as conn:
            with pytest.raises(UnauthenticatedError):
                verify_and_bind_workspace_context(
                    conn,
                    raw_token=int_tok,
                    method="GET",
                    provided_csrf=None,
                    target_workspace_id=ws_id,
                    settings=settings,
                )

        # 8. Verify sanitized audit_logs rows were persisted without raw passwords/tokens
        with admin_engine.connect() as conn:
            audit_actions = conn.execute(
                sa.text(
                    "SELECT action, metadata_json::text FROM public.audit_logs "
                    "WHERE workspace_id = :w OR resource_id = ANY(:rids)"
                ),
                {"w": ws_id, "rids": [str(u) for u in user_ids]},
            ).all()
            actions_set = {a for a, _ in audit_actions}
            assert {"workspace.created", "user.provisioned", "membership.created", "user.password_reset", "user.status_updated"} <= actions_set
            for _, meta_txt in audit_actions:
                assert pw1 not in meta_txt and pw2 not in meta_txt
    finally:
        dispose_auth_engines()
        app_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            ws_del = [w for w in (ws_id, other_ws_id) if w is not None]
            if ws_del:
                conn.execute(sa.text("DELETE FROM public.audit_logs WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id = ANY(:ws)"), {"ws": ws_del})
                conn.execute(sa.text("DELETE FROM public.workspaces WHERE id = ANY(:ws)"), {"ws": ws_del})
            if user_ids:
                conn.execute(
                    sa.text("DELETE FROM public.audit_logs WHERE resource_id = ANY(:rids)"),
                    {"rids": [str(u) for u in user_ids]},
                )
                conn.execute(sa.text("DELETE FROM public.users WHERE id = ANY(:us)"), {"us": user_ids})
            conn.execute(
                sa.text(
                    "DELETE FROM vera_security.auth_login_attempts WHERE bucket_key_hmac = ANY(:bs)"
                ),
                {"bs": ["a" * 64, "b" * 64, "c" * 64] + [
                    __import__("hashlib").sha256(em.encode("utf-8")).hexdigest()
                    for em in (owner_email, admin_email, hm_email, rec_email, int_email, view_email)
                ]},
            )
