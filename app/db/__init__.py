"""Database package and fail-closed Alembic migration connection/role guards."""

from __future__ import annotations

import os
import re
from typing import Mapping, Optional, Tuple
from urllib.parse import urlparse

from dotenv import load_dotenv

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")
FORBIDDEN_MIGRATION_ROLES = frozenset({"vera_operator", "vera_app"})


def resolve_alembic_database_url(
    target: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, bool]:
    """Resolve Alembic's connection URL without falling back to Operator or runtime URLs.

    Returns ``(url, require_test_db)``.
    """
    source = env
    if source is None:
        load_dotenv()
        source = os.environ

    normalized_target = (target or "").strip().lower()
    if normalized_target == "test":
        url = (source.get("TEST_DATABASE_ADMIN_URL") or "").strip()
        if not url:
            raise RuntimeError(
                "TEST_DATABASE_ADMIN_URL is required when running Alembic with -x target=test."
            )
        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            raise RuntimeError(
                f"Refusing Alembic -x target=test on non-_test database: {db_name!r}"
            )
        return url, True

    if normalized_target and normalized_target not in {"default", "dev", "migration"}:
        raise RuntimeError(f"Unsupported Alembic -x target value: {target!r}")

    url = (source.get("DATABASE_MIGRATION_URL") or "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_MIGRATION_URL is not set. Alembic never falls back to "
            "DATABASE_ADMIN_URL (vera_operator) or DATABASE_URL (vera_app)."
        )
    return url, False


def assert_allowed_migration_session(
    *,
    session_user: str,
    rolsuper: bool,
    rolbypassrls: bool,
    has_target_usage: bool,
    has_target_set: bool,
    has_dev_admin_reach: bool,
    current_db: str,
    require_test_db: bool,
) -> str:
    """Fail closed unless connected as an isolated non-superuser migrator; returns target owner role."""
    if rolsuper or rolbypassrls:
        raise RuntimeError(
            f"Migrations must run without SUPERUSER or BYPASSRLS (session_user={session_user!r})."
        )
    if session_user in FORBIDDEN_MIGRATION_ROLES:
        raise RuntimeError(
            f"Role {session_user!r} cannot execute migrations; use DATABASE_MIGRATION_URL (vera_migrator)."
        )

    if require_test_db:
        if not TEST_DB_SUFFIX_RE.match(current_db):
            raise RuntimeError(
                f"Refusing destructive/test migration on non-_test database: {current_db!r}"
            )
        if session_user == "vera_migrator":
            raise RuntimeError(
                "Development role 'vera_migrator' cannot execute test migrations; use TEST_DATABASE_ADMIN_URL (vera_test_admin)."
            )
        if has_dev_admin_reach:
            raise RuntimeError(
                f"Test role {session_user!r} must NOT hold membership or privileges in development 'vera_admin'."
            )
        target_owner_role = "vera_test_owner"
    else:
        if session_user.startswith("vera_test_"):
            raise RuntimeError(
                f"Test role {session_user!r} cannot execute migrations against non-test database {current_db!r}."
            )
        target_owner_role = "vera_admin"

    if not (has_target_usage and has_target_set):
        raise RuntimeError(
            f"Role {session_user!r} must hold USAGE and SET options on {target_owner_role!r} to execute SET ROLE {target_owner_role}."
        )
    return target_owner_role
