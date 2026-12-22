"""Independent, test-safe migration stream for basic registration prerequisites."""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.pool import NullPool

from app.db import assert_allowed_migration_session, resolve_alembic_database_url

config = context.config
VERSION_TABLE = "vera_registration_alembic_version"
TARGET_DATABASE = "vera_signup_test"


def _target() -> tuple[str, bool, str | None]:
    args = context.get_x_argument(as_dictionary=True)
    if "url" in args:
        raise RuntimeError("Passing a database URL through -x is prohibited.")
    target = (args.get("target") or "").strip().lower()
    if not target:
        raise RuntimeError("Registration migrations require -x target=test (or explicit -x target=dev|prod with -x confirm_db=<db>).")
    if target not in ("test", "dev", "prod"):
        raise RuntimeError(f"Unsupported registration migration target {target!r}; expected test, dev, or prod.")

    url, require_test = resolve_alembic_database_url(target=target)
    try:
        parsed = make_url(url)
    except Exception:
        raise RuntimeError("Registration migration URL is invalid; URL details suppressed.") from None

    if target == "test":
        if not require_test:
            raise RuntimeError("Registration test migrations require a test target.")
        if (parsed.drivername != "postgresql+psycopg" or parsed.host != "127.0.0.1"
                or parsed.port != 5432 or parsed.database != TARGET_DATABASE
                or parsed.username != "vera_test_admin"):
            raise RuntimeError(
                "Registration migrations require vera_test_admin at 127.0.0.1:5432/vera_signup_test; URL details suppressed."
            )
        return url, True, None

    # Explicit DBA-controlled dev/prod deployment path: never accept test URLs or test roles.
    confirm_db = (args.get("confirm_db") or "").strip()
    if not confirm_db:
        raise RuntimeError("Non-test registration migrations require -x confirm_db=<exact_database_name>.")
    if parsed.drivername != "postgresql+psycopg" or not parsed.database:
        raise RuntimeError("Registration migration URL is invalid; URL details suppressed.")
    if parsed.username in ("vera_test_admin", "vera_test_owner") or parsed.database.endswith("_test"):
        raise RuntimeError("Test credentials or *_test databases are prohibited for dev/prod registration migrations.")
    if parsed.database != confirm_db:
        raise RuntimeError("confirm_db does not match the configured database name; URL details suppressed.")
    return url, False, confirm_db


def run_migrations_online() -> None:
    url, require_test, confirm_db = _target()
    engine = create_engine(url, poolclass=NullPool)
    with engine.connect() as connection:
        row = connection.execute(text("""
            SELECT pg_catalog.current_database(), session_user,
                   COALESCE((SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user), false),
                   COALESCE((SELECT rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = session_user), false),
                   pg_catalog.pg_has_role(session_user, :target_role, 'USAGE'),
                   pg_catalog.pg_has_role(session_user, :target_role, 'SET'),
                   (pg_catalog.pg_has_role(session_user, 'vera_admin', 'MEMBER')
                    OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'USAGE')
                    OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'SET'))
        """), {"target_role": "vera_test_owner" if require_test else "vera_admin"}).one()
        db, session_user, is_superuser, bypass_rls, has_usage, has_set, has_dev_admin_reach = row
        if require_test:
            if db != TARGET_DATABASE:
                raise RuntimeError(
                    f"Registration migrations are restricted to {TARGET_DATABASE!r}; current database is {db!r}."
                )
        elif db != confirm_db:
            raise RuntimeError(
                f"Registration migration confirm_db {confirm_db!r} does not match current_database() {db!r}."
            )
        target_role = assert_allowed_migration_session(
            session_user=session_user, rolsuper=bool(is_superuser), rolbypassrls=bool(bypass_rls),
            has_target_usage=bool(has_usage), has_target_set=bool(has_set),
            has_dev_admin_reach=bool(has_dev_admin_reach), current_db=db, require_test_db=require_test,
        )
        connection.execute(text(f"SET ROLE {target_role}"))
        effective_user = connection.execute(text("SELECT current_user")).scalar_one()
        if effective_user != target_role:
            raise RuntimeError("Registration migration role assumption failed.")
        if confirm_db is not None:
            connection.execute(
                text("SELECT pg_catalog.set_config('vera.registration_allow_db', :db, false)"),
                {"db": confirm_db},
            )
        connection.commit()
        _run(connection)
    engine.dispose()


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=None,
                      version_table=VERSION_TABLE, version_table_schema="public")
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    raise RuntimeError("Registration migrations require an online preflight of the core Alembic revision.")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
