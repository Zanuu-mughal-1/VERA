"""Out-of-band Operator CLI for workspaces, users, memberships, and password resets (B02-T5).

Uses narrow-privilege `vera_operator` (`DATABASE_ADMIN_URL`) with zero `vera_admin` membership
and zero `SET ROLE vera_admin`. Public HTTP user registration remains disabled.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.auth.passwords import DEFAULT_BCRYPT_COST, PasswordValidationError, hash_password_pgcrypto  # noqa: E402
from app.auth.rbac import get_workspace_role_rank, record_audit_event  # noqa: E402
from scripts.bootstrap_b02 import (  # noqa: E402
    BootstrapError,
    assert_operator_session,
    create_operator_engine,
    prompt_operator_password,
    resolve_operator_database_url,
)

__all__ = [
    "assign_workspace_member",
    "create_workspace",
    "provision_user",
    "remove_workspace_member",
    "reset_user_password",
    "resolve_operator_database_url",
    "set_user_active_status",
]


def create_workspace(conn: Any, *, slug: str, name: str) -> uuid.UUID:
    clean_slug = (slug or "").strip().lower()
    clean_name = (name or "").strip()
    if not clean_slug or not clean_name:
        raise BootstrapError("Workspace slug and name are required.")

    existing = conn.execute(
        text("SELECT id FROM public.workspaces WHERE slug = :slug"),
        {"slug": clean_slug},
    ).scalar_one_or_none()
    if existing is not None:
        raise BootstrapError(f"Workspace slug {clean_slug!r} already exists.")

    ws_id = uuid.uuid4()
    conn.execute(
        text("INSERT INTO public.workspaces (id, slug, name, permission_revision) VALUES (:id, :slug, :name, 1)"),
        {"id": ws_id, "slug": clean_slug, "name": clean_name},
    )
    record_audit_event(
        conn,
        workspace_id=ws_id,
        actor_user_id=None,
        action="workspace.created",
        resource_type="workspace",
        resource_id=str(ws_id),
        metadata={"workspace_slug": clean_slug, "permission_revision": 1},
    )
    return ws_id


def provision_user(
    conn: Any,
    *,
    email: str,
    password: str,
    is_active: bool = True,
    bcrypt_cost: int = DEFAULT_BCRYPT_COST,
) -> uuid.UUID:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise BootstrapError("Valid email address is required.")

    existing = conn.execute(
        text("SELECT id FROM public.users WHERE pg_catalog.lower(email) = :email"),
        {"email": clean_email},
    ).scalar_one_or_none()
    if existing is not None:
        raise BootstrapError(f"User {clean_email!r} already exists.")

    try:
        pw_hash = hash_password_pgcrypto(conn, password, cost=bcrypt_cost)
    except PasswordValidationError as exc:
        raise BootstrapError(str(exc)) from exc

    uid = uuid.uuid4()
    conn.execute(
        text("INSERT INTO public.users (id, email, password_hash, is_active) VALUES (:id, :email, :pw_hash, :active)"),
        {"id": uid, "email": clean_email, "pw_hash": pw_hash, "active": bool(is_active)},
    )
    record_audit_event(
        conn,
        workspace_id=None,
        actor_user_id=None,
        action="user.provisioned",
        resource_type="user",
        resource_id=str(uid),
        metadata={"is_active": bool(is_active)},
    )
    return uid


def assign_workspace_member(
    conn: Any,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    is_active: bool = True,
) -> str:
    """Assign or update a workspace member (`trg_02` enforces last-owner & session cleanup; `trg_03` bumps revision)."""
    get_workspace_role_rank(role)

    existing_role = conn.execute(
        text(
            "SELECT role FROM public.workspace_memberships "
            "WHERE workspace_id = :ws_id AND user_id = :uid"
        ),
        {"ws_id": workspace_id, "uid": user_id},
    ).scalar_one_or_none()

    if existing_role is None:
        conn.execute(
            text(
                "INSERT INTO public.workspace_memberships (workspace_id, user_id, role, is_active) "
                "VALUES (:ws_id, :uid, :role, :active)"
            ),
            {"ws_id": workspace_id, "uid": user_id, "role": role, "active": bool(is_active)},
        )
        record_audit_event(
            conn,
            workspace_id=workspace_id,
            actor_user_id=None,
            action="membership.created",
            resource_type="workspace_membership",
            resource_id=str(user_id),
            metadata={"role": role, "is_active": bool(is_active), "target_user_id": str(user_id)},
        )
        return "created"

    conn.execute(
        text(
            "UPDATE public.workspace_memberships "
            "SET role = :role, is_active = :active, updated_at = pg_catalog.now() "
            "WHERE workspace_id = :ws_id AND user_id = :uid"
        ),
        {"ws_id": workspace_id, "uid": user_id, "role": role, "active": bool(is_active)},
    )
    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=None,
        action="membership.updated",
        resource_type="workspace_membership",
        resource_id=str(user_id),
        metadata={
            "previous_role": str(existing_role),
            "new_role": role,
            "is_active": bool(is_active),
            "target_user_id": str(user_id),
        },
    )
    return "updated"


def remove_workspace_member(conn: Any, *, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Remove a membership (`trg_02` blocks deleting the last active owner on active workspaces)."""
    row = conn.execute(
        text(
            "DELETE FROM public.workspace_memberships "
            "WHERE workspace_id = :ws_id AND user_id = :uid "
            "RETURNING role"
        ),
        {"ws_id": workspace_id, "uid": user_id},
    ).one_or_none()
    if row is None:
        return False

    record_audit_event(
        conn,
        workspace_id=workspace_id,
        actor_user_id=None,
        action="membership.removed",
        resource_type="workspace_membership",
        resource_id=str(user_id),
        metadata={"previous_role": str(row[0]), "target_user_id": str(user_id)},
    )
    return True


def reset_user_password(
    conn: Any,
    *,
    user_id: uuid.UUID,
    new_password: str,
    bcrypt_cost: int = DEFAULT_BCRYPT_COST,
) -> int:
    """Update password hash, atomically revoke all user sessions, and bump workspace permission_revisions."""
    try:
        pw_hash = hash_password_pgcrypto(conn, new_password, cost=bcrypt_cost)
    except PasswordValidationError as exc:
        raise BootstrapError(str(exc)) from exc

    updated_id = conn.execute(
        text(
            "UPDATE public.users SET password_hash = :pw_hash, updated_at = pg_catalog.now() "
            "WHERE id = :uid RETURNING id"
        ),
        {"pw_hash": pw_hash, "uid": user_id},
    ).scalar_one_or_none()
    if updated_id is None:
        raise BootstrapError(f"User {user_id} not found.")

    revoked_count = int(
        conn.execute(
            text("SELECT vera_security.auth_revoke_all_user_sessions(:uid)"),
            {"uid": user_id},
        ).scalar_one()
    )

    # Touch user's memberships so B02-T3 trigger `trg_03_bump_perm_rev_memberships` increments
    # `permission_revision` once per workspace without requiring direct UPDATE on public.workspaces.
    conn.execute(
        text("UPDATE public.workspace_memberships SET updated_at = pg_catalog.now() WHERE user_id = :uid"),
        {"uid": user_id},
    )

    record_audit_event(
        conn,
        workspace_id=None,
        actor_user_id=None,
        action="user.password_reset",
        resource_type="user",
        resource_id=str(user_id),
        metadata={"revoked_sessions_count": revoked_count, "target_user_id": str(user_id)},
    )
    return revoked_count


def set_user_active_status(conn: Any, *, user_id: uuid.UUID, is_active: bool) -> int:
    """Activate or deactivate user (`trg_03_bump_perm_rev_users` bumps permission_revision on change)."""
    updated_id = conn.execute(
        text(
            "UPDATE public.users SET is_active = :active, updated_at = pg_catalog.now() "
            "WHERE id = :uid RETURNING id"
        ),
        {"active": bool(is_active), "uid": user_id},
    ).scalar_one_or_none()
    if updated_id is None:
        raise BootstrapError(f"User {user_id} not found.")

    revoked_count = 0
    if not is_active:
        revoked_count = int(
            conn.execute(
                text("SELECT vera_security.auth_revoke_all_user_sessions(:uid)"),
                {"uid": user_id},
            ).scalar_one()
        )

    record_audit_event(
        conn,
        workspace_id=None,
        actor_user_id=None,
        action="user.status_updated",
        resource_type="user",
        resource_id=str(user_id),
        metadata={"is_active": bool(is_active), "revoked_sessions_count": revoked_count, "target_user_id": str(user_id)},
    )
    return revoked_count


def _lookup_workspace_id(conn: Any, slug: str) -> uuid.UUID:
    ws_id = conn.execute(
        text("SELECT id FROM public.workspaces WHERE slug = :slug"),
        {"slug": slug.strip().lower()},
    ).scalar_one_or_none()
    if ws_id is None:
        raise BootstrapError(f"Workspace {slug!r} not found.")
    return ws_id


def _lookup_user_id(conn: Any, email: str) -> uuid.UUID:
    uid = conn.execute(
        text("SELECT id FROM public.users WHERE pg_catalog.lower(email) = :email"),
        {"email": email.strip().lower()},
    ).scalar_one_or_none()
    if uid is None:
        raise BootstrapError(f"User {email!r} not found.")
    return uid


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VERA B02 Operator Provisioning CLI",
        allow_abbrev=False,
    )
    parser.add_argument("--target-test-db", action="store_true", help="Run against TEST_DATABASE_ADMIN_URL (*_test DB only).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ws = sub.add_parser("create-workspace")
    p_ws.add_argument("--slug", required=True)
    p_ws.add_argument("--name", required=True)

    p_usr = sub.add_parser("create-user")
    p_usr.add_argument("--email", required=True)
    p_usr.add_argument("--inactive", action="store_true")
    p_usr.add_argument("--password-env", default=None)

    p_assign = sub.add_parser("assign-member")
    p_assign.add_argument("--workspace-slug", required=True)
    p_assign.add_argument("--email", required=True)
    p_assign.add_argument("--role", required=True)
    p_assign.add_argument("--inactive", action="store_true")

    p_rm = sub.add_parser("remove-member")
    p_rm.add_argument("--workspace-slug", required=True)
    p_rm.add_argument("--email", required=True)

    p_pw = sub.add_parser("reset-password")
    p_pw.add_argument("--email", required=True)
    p_pw.add_argument("--password-env", default=None)

    p_act = sub.add_parser("set-active")
    p_act.add_argument("--email", required=True)
    group = p_act.add_mutually_exclusive_group(required=True)
    group.add_argument("--active", action="store_true")
    group.add_argument("--inactive", action="store_true")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    engine = create_operator_engine(target_test_db=args.target_test_db)
    try:
        with engine.begin() as conn:
            assert_operator_session(conn, allow_test_admin=args.target_test_db)
            if args.command == "create-workspace":
                ws_id = create_workspace(conn, slug=args.slug, name=args.name)
                print(f"Created workspace {args.slug} ({ws_id})")
            elif args.command == "create-user":
                pw = prompt_operator_password(password_env=args.password_env, label="User password")
                uid = provision_user(conn, email=args.email, password=pw, is_active=not args.inactive)
                print(f"Provisioned user {args.email} ({uid})")
            elif args.command == "assign-member":
                ws_id = _lookup_workspace_id(conn, args.workspace_slug)
                uid = _lookup_user_id(conn, args.email)
                status = assign_workspace_member(
                    conn,
                    workspace_id=ws_id,
                    user_id=uid,
                    role=args.role,
                    is_active=not args.inactive,
                )
                print(f"Membership {status}: workspace={ws_id} user={uid} role={args.role}")
            elif args.command == "remove-member":
                ws_id = _lookup_workspace_id(conn, args.workspace_slug)
                uid = _lookup_user_id(conn, args.email)
                removed = remove_workspace_member(conn, workspace_id=ws_id, user_id=uid)
                print(f"Membership removed={removed}: workspace={ws_id} user={uid}")
            elif args.command == "reset-password":
                uid = _lookup_user_id(conn, args.email)
                pw = prompt_operator_password(password_env=args.password_env, label="New password")
                cnt = reset_user_password(conn, user_id=uid, new_password=pw)
                print(f"Password reset user={uid}; revoked_sessions={cnt}")
            elif args.command == "set-active":
                uid = _lookup_user_id(conn, args.email)
                cnt = set_user_active_status(conn, user_id=uid, is_active=bool(args.active))
                print(f"Updated user={uid} is_active={bool(args.active)}; revoked_sessions={cnt}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
