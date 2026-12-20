"""Out-of-band Operator CLI for initial workspace + owner bootstrap (B02-T5).

Connects strictly as narrow-privilege `vera_operator` (`DATABASE_ADMIN_URL`, NOINHERIT,
NOSUPERUSER, NOBYPASSRLS, zero `vera_admin` membership, zero `SET ROLE vera_admin`).
Test suites explicitly pass `--target-test-db` / `allow_test_admin=True` on `^.*_test$` DBs.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auth.passwords import DEFAULT_BCRYPT_COST, PasswordValidationError, hash_password_pgcrypto  # noqa: E402
from app.auth.rbac import record_audit_event  # noqa: E402

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")
FORBIDDEN_OPERATOR_ROLES = frozenset({"vera_migrator", "vera_app"})


class BootstrapError(RuntimeError):
    """Raised when operator environment, role privileges, or bootstrap inputs fail closed."""


@dataclass(frozen=True)
class BootstrapResult:
    workspace_id: uuid.UUID
    owner_user_id: uuid.UUID
    workspace_slug: str
    owner_email: str


def resolve_operator_database_url(
    *,
    target_test_db: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Resolve `DATABASE_ADMIN_URL` (or `TEST_DATABASE_ADMIN_URL` for *_test) with zero fallback."""
    source = env
    if source is None:
        load_dotenv()
        source = os.environ

    if target_test_db:
        url = (source.get("TEST_DATABASE_ADMIN_URL") or "").strip()
        if not url:
            raise BootstrapError("TEST_DATABASE_ADMIN_URL is required when target_test_db=True.")
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            raise BootstrapError(f"Refusing test operator action on non-_test database: {db_name!r}")
        return url

    url = (source.get("DATABASE_ADMIN_URL") or "").strip()
    if not url:
        raise BootstrapError(
            "DATABASE_ADMIN_URL is not set. Operator CLI never falls back to DATABASE_URL or DATABASE_MIGRATION_URL."
        )
    return url


def assert_operator_session(conn: Any, *, allow_test_admin: bool = False) -> str:
    """Verify least-privilege operator (or *_test harness role) and forbid vera_admin escalation."""
    sess_user, cur_user, is_super, is_bypass, has_dev_admin, db_name = conn.execute(
        text(
            """
            SELECT session_user,
                   current_user,
                   (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user),
                   (SELECT rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = session_user),
                   (
                       pg_catalog.pg_has_role(session_user, 'vera_admin', 'MEMBER')
                       OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'USAGE')
                       OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'SET')
                   ),
                   pg_catalog.current_database()
            """
        )
    ).one()

    if is_super or is_bypass:
        raise BootstrapError(f"Operator CLI must run without SUPERUSER or BYPASSRLS (session_user={sess_user!r}).")
    if sess_user in FORBIDDEN_OPERATOR_ROLES:
        raise BootstrapError(f"Role {sess_user!r} cannot run Operator CLI; use DATABASE_ADMIN_URL (vera_operator).")
    if has_dev_admin or cur_user == "vera_admin":
        raise BootstrapError(f"Operator role {sess_user!r} must hold zero vera_admin membership or SET ROLE.")

    if allow_test_admin:
        if not TEST_DB_SUFFIX_RE.match(db_name):
            raise BootstrapError(f"Test operator session refused on non-_test database: {db_name!r}")
        if sess_user == "vera_test_admin":
            conn.execute(text("SET LOCAL ROLE vera_test_owner"))
            return "vera_test_owner"
        if sess_user != "vera_operator":
            raise BootstrapError(f"Unsupported test operator role: {sess_user!r}")
        return "vera_operator"

    if sess_user != "vera_operator":
        raise BootstrapError(f"Expected session_user='vera_operator' on dev/prod database {db_name!r}, got {sess_user!r}.")
    return "vera_operator"


def create_operator_engine(*, target_test_db: bool = False) -> Engine:
    url = resolve_operator_database_url(target_test_db=target_test_db)
    return create_engine(url, pool_pre_ping=True)


def prompt_operator_password(*, password_env: Optional[str] = None, label: str = "Password") -> str:
    """Obtain password via env var or masked `getpass` prompt (never via CLI literal flag)."""
    if password_env:
        pw = os.environ.get(password_env, "")
        if not pw:
            raise BootstrapError(f"Environment variable {password_env!r} is unset or empty.")
        return pw

    pw1 = getpass.getpass(f"{label}: ")
    pw2 = getpass.getpass(f"Confirm {label.lower()}: ")
    if pw1 != pw2:
        raise BootstrapError("Entered passwords do not match.")
    return pw1


def bootstrap_workspace_and_owner(
    conn: Any,
    *,
    workspace_slug: str,
    workspace_name: str,
    owner_email: str,
    owner_password: str,
    bcrypt_cost: int = DEFAULT_BCRYPT_COST,
) -> BootstrapResult:
    """Atomically bootstrap an initial workspace and first owner under FORCE RLS."""
    slug = (workspace_slug or "").strip().lower()
    name = (workspace_name or "").strip()
    email = (owner_email or "").strip().lower()
    if not slug or not name or not email or "@" not in email:
        raise BootstrapError("workspace_slug, workspace_name, and valid owner_email are required.")

    existing_ws = conn.execute(
        text("SELECT id FROM public.workspaces WHERE slug = :slug"),
        {"slug": slug},
    ).scalar_one_or_none()
    if existing_ws is not None:
        raise BootstrapError(f"Workspace slug {slug!r} already exists.")

    existing_user = conn.execute(
        text("SELECT id FROM public.users WHERE pg_catalog.lower(email) = :email"),
        {"email": email},
    ).scalar_one_or_none()
    if existing_user is not None:
        raise BootstrapError(f"User email {email!r} already exists; use provision_user_b02.py for existing users.")

    try:
        pw_hash = hash_password_pgcrypto(conn, owner_password, cost=bcrypt_cost)
    except PasswordValidationError as exc:
        raise BootstrapError(str(exc)) from exc

    ws_id = uuid.uuid4()
    owner_uid = uuid.uuid4()

    conn.execute(
        text("INSERT INTO public.workspaces (id, slug, name, permission_revision) VALUES (:id, :slug, :name, 1)"),
        {"id": ws_id, "slug": slug, "name": name},
    )
    conn.execute(
        text("INSERT INTO public.users (id, email, password_hash, is_active) VALUES (:id, :email, :pw_hash, true)"),
        {"id": owner_uid, "email": email, "pw_hash": pw_hash},
    )
    conn.execute(
        text(
            "INSERT INTO public.workspace_memberships (workspace_id, user_id, role, is_active) "
            "VALUES (:ws_id, :uid, 'owner', true)"
        ),
        {"ws_id": ws_id, "uid": owner_uid},
    )

    record_audit_event(
        conn,
        workspace_id=ws_id,
        actor_user_id=None,
        action="workspace.created",
        resource_type="workspace",
        resource_id=str(ws_id),
        metadata={"workspace_slug": slug, "permission_revision": 1},
    )
    record_audit_event(
        conn,
        workspace_id=None,
        actor_user_id=None,
        action="user.provisioned",
        resource_type="user",
        resource_id=str(owner_uid),
        metadata={"is_active": True},
    )
    record_audit_event(
        conn,
        workspace_id=ws_id,
        actor_user_id=None,
        action="membership.created",
        resource_type="workspace_membership",
        resource_id=str(owner_uid),
        metadata={"role": "owner", "target_user_id": str(owner_uid)},
    )

    return BootstrapResult(
        workspace_id=ws_id,
        owner_user_id=owner_uid,
        workspace_slug=slug,
        owner_email=email,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VERA B02 Operator CLI: bootstrap initial workspace and owner.",
        allow_abbrev=False,
    )
    parser.add_argument("--workspace-slug", required=True)
    parser.add_argument("--workspace-name", required=True)
    parser.add_argument("--owner-email", required=True)
    parser.add_argument("--password-env", default=None, help="Optional env var name holding password (never pass raw secret in argv).")
    parser.add_argument("--target-test-db", action="store_true", help="Run against TEST_DATABASE_ADMIN_URL (*_test DB only).")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    password = prompt_operator_password(password_env=args.password_env, label="Initial owner password")
    engine = create_operator_engine(target_test_db=args.target_test_db)
    try:
        with engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=args.target_test_db)
            res = bootstrap_workspace_and_owner(
                conn,
                workspace_slug=args.workspace_slug,
                workspace_name=args.workspace_name,
                owner_email=args.owner_email,
                owner_password=password,
            )
    finally:
        engine.dispose()

    print(
        f"Bootstrapped workspace={res.workspace_slug} ({res.workspace_id}) "
        f"owner_user_id={res.owner_user_id}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
