"""B02-T8 Retention Cleanup CLI (scripts/cleanup_b02.py).

Prunes expired/revoked `vera_security.user_sessions` (> 30 days by default) and stale
`vera_security.auth_login_attempts` (> 7 days by default) via the bounded
`vera_security.auth_prune_expired(p_session_days, p_attempt_days)` SECURITY DEFINER helper.

Safety & Least-Privilege Contract:
- Default target (`--target test`) strictly requires `TEST_DATABASE_ADMIN_URL` targeting a
  `^.*_test$` database.
- Explicit `--target dev` strictly requires `DATABASE_ADMIN_URL` targeting exact database `vera_dev`.
- Never silently falls back to `DATABASE_URL`, `DATABASE_MIGRATION_URL`, or another target.
- Never runs as `SUPERUSER`, `BYPASSRLS`, `vera_app`, `vera_migrator`, or `SET ROLE vera_admin`.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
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

from app.auth.rbac import record_audit_event  # noqa: E402
from scripts.bootstrap_b02 import BootstrapError, assert_operator_session  # noqa: E402

logger = logging.getLogger(__name__)

TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")
ALLOWED_CLEANUP_TARGETS = frozenset({"test", "dev"})
EXACT_DEV_DB_NAME = "vera_dev"
DEFAULT_SESSION_RETENTION_DAYS = 30
DEFAULT_ATTEMPT_RETENTION_DAYS = 7


class CleanupError(RuntimeError):
    """Raised when retention cleanup environment, target safety, or execution fails closed."""


@dataclass(frozen=True)
class CleanupResult:
    database_name: str
    target: str
    session_days: int
    attempt_days: int
    deleted_sessions: int
    deleted_attempts: int


def _extract_db_name(url: str, *, label: str) -> str:

    parsed = urlparse(url)

    if not parsed.scheme or not parsed.netloc:
        raise CleanupError(f"{label} must be a valid PostgreSQL connection URL.")

    if parsed.scheme != "postgresql" and not parsed.scheme.startswith("postgresql+"):
        raise CleanupError(
            f"{label} must use a PostgreSQL driver scheme, got {parsed.scheme!r}."
        )

    db_name = parsed.path.lstrip("/")
    if not db_name or "/" in db_name:
        raise CleanupError(f"{label} must specify a valid single database name.")

    return db_name


def resolve_cleanup_database_url(
    *,
    target: str = "test",
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Resolve admin URL fail-closed with zero silent fallbacks across targets or credentials."""
    clean_target = (target or "").strip().lower()
    if clean_target not in ALLOWED_CLEANUP_TARGETS:
        raise CleanupError(f"Unsupported cleanup target {target!r}; allowed: 'test', 'dev'.")

    source = env
    if source is None:
        load_dotenv()
        source = os.environ

    if clean_target == "test":
        url = (source.get("TEST_DATABASE_ADMIN_URL") or "").strip()
        if not url:
            raise CleanupError(
                "TEST_DATABASE_ADMIN_URL is required for default/test cleanup (no fallback to DATABASE_ADMIN_URL or DATABASE_URL)."
            )
        for forbidden_key in ("DATABASE_URL", "DATABASE_ADMIN_URL", "DATABASE_MIGRATION_URL"):
            forbidden_val = (source.get(forbidden_key) or "").strip()
            if forbidden_val and url == forbidden_val:
                raise CleanupError(f"TEST_DATABASE_ADMIN_URL must not alias {forbidden_key}.")
        db_name = _extract_db_name(url, label="TEST_DATABASE_ADMIN_URL")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            raise CleanupError(f"Refusing test cleanup on non-_test database: {db_name!r}")
        return url

    # Explicit target == "dev"
    url = (source.get("DATABASE_ADMIN_URL") or "").strip()
    if not url:
        raise CleanupError(
            "DATABASE_ADMIN_URL is required for explicit '--target dev' cleanup (no fallback to DATABASE_URL)."
        )
    for forbidden_key in ("TEST_DATABASE_ADMIN_URL", "TEST_DATABASE_URL", "DATABASE_URL", "DATABASE_MIGRATION_URL"):
        forbidden_val = (source.get(forbidden_key) or "").strip()
        if forbidden_val and url == forbidden_val:
            raise CleanupError(f"DATABASE_ADMIN_URL must not alias {forbidden_key}.")
    db_name = _extract_db_name(url, label="DATABASE_ADMIN_URL")
    if db_name != EXACT_DEV_DB_NAME:
        raise CleanupError(
            f"Refusing '--target dev' cleanup on database {db_name!r}; exact database name 'vera_dev' is required."
        )
    return url


def _verify_live_cleanup_target(conn: Any, *, target: str) -> str:
    try:
        assert_operator_session(conn, allow_test_admin=(target == "test"))
    except BootstrapError as exc:
        raise CleanupError(str(exc)) from exc

    db_name = str(conn.execute(text("SELECT pg_catalog.current_database()")).scalar_one())
    if target == "test" and not TEST_DB_SUFFIX_RE.match(db_name):
        raise CleanupError(f"Live database {db_name!r} does not end with '_test'.")
    if target == "dev" and db_name != EXACT_DEV_DB_NAME:
        raise CleanupError(f"Live database {db_name!r} is not exact 'vera_dev'.")
    return db_name


def prune_expired_security_records(
    engine: Engine,
    *,
    target: str = "test",
    session_days: int = DEFAULT_SESSION_RETENTION_DAYS,
    attempt_days: int = DEFAULT_ATTEMPT_RETENTION_DAYS,
) -> CleanupResult:
    """Execute `vera_security.auth_prune_expired` and audit completion/failure fail-closed."""
    clean_target = (target or "").strip().lower()
    if clean_target not in ALLOWED_CLEANUP_TARGETS:
        raise CleanupError(f"Unsupported cleanup target {target!r}.")
    if type(session_days) is not int or type(attempt_days) is not int:
        raise CleanupError("Retention days must be positive integers.")

    if session_days < 1 or attempt_days < 1:
        raise CleanupError("Retention thresholds must be >= 1 day.")

    s_days = session_days
    a_days = attempt_days
    try:
        with engine.begin() as conn:
            db_name = _verify_live_cleanup_target(conn, target=clean_target)
            del_sessions, del_attempts = conn.execute(
                text(
                    "SELECT deleted_sessions, deleted_attempts "
                    "FROM vera_security.auth_prune_expired(:s_days, :a_days)"
                ),
                {"s_days": s_days, "a_days": a_days},
            ).one()
            record_audit_event(
                conn,
                workspace_id=None,
                actor_user_id=None,
                action="retention.cleanup.completed",
                resource_type="retention_cleanup",
                resource_id=db_name,
                metadata={"operation": "retention_cleanup", "outcome": "completed"},
            )
    except Exception as exc:
        try:
            with engine.begin() as audit_conn:
                fail_db = _verify_live_cleanup_target(audit_conn, target=clean_target)
                record_audit_event(
                    audit_conn,
                    workspace_id=None,
                    actor_user_id=None,
                    action="retention.cleanup.failed",
                    resource_type="retention_cleanup",
                    resource_id=fail_db,
                    metadata={"operation": "retention_cleanup", "outcome": "failed", "reason": "prune_failed"},
                )
        except Exception:
            logger.warning("Failed to record retention.cleanup.failed audit event.")
        if isinstance(exc, CleanupError):
            raise
        raise CleanupError(f"Retention cleanup failed: {type(exc).__name__}") from exc

    logger.info(
        "Retention cleanup completed on %s: deleted_sessions=%d deleted_attempts=%d",
        db_name,
        int(del_sessions),
        int(del_attempts),
    )
    return CleanupResult(
        database_name=db_name,
        target=clean_target,
        session_days=s_days,
        attempt_days=a_days,
        deleted_sessions=int(del_sessions),
        deleted_attempts=int(del_attempts),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VERA B02 Retention Cleanup CLI (prunes expired sessions and stale login attempts only).",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--target",
        choices=("test", "dev"),
        default="test",
        help="Target environment ('test' uses TEST_DATABASE_ADMIN_URL on *_test; 'dev' requires DATABASE_ADMIN_URL on vera_dev).",
    )
    parser.add_argument(
        "--session-days",
        type=int,
        default=DEFAULT_SESSION_RETENTION_DAYS,
        help="Prune expired/revoked sessions older than N days (default: 30).",
    )
    parser.add_argument(
        "--attempt-days",
        type=int,
        default=DEFAULT_ATTEMPT_RETENTION_DAYS,
        help="Prune login-attempt buckets older than N days (default: 7).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = _build_parser().parse_args(argv)
    try:
        url = resolve_cleanup_database_url(target=args.target)
        engine = create_engine(url, pool_pre_ping=True)
        try:
            res = prune_expired_security_records(
                engine,
                target=args.target,
                session_days=args.session_days,
                attempt_days=args.attempt_days,
            )
        finally:
            engine.dispose()
    except CleanupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"Cleanup completed on {res.database_name} (target={res.target}): "
        f"deleted_sessions={res.deleted_sessions}, deleted_attempts={res.deleted_attempts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
