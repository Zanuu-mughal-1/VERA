"""Alembic environment for VERA B02 enforcing NOSUPERUSER vera_admin ownership."""

from __future__ import annotations

from logging.config import fileConfig
from typing import Tuple

from alembic import context
from sqlalchemy import create_engine, pool, text

from app.db import TEST_DB_SUFFIX_RE, assert_allowed_migration_session, resolve_alembic_database_url
from app.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_url_and_mode() -> Tuple[str, bool]:
    """Use programmatic sqlalchemy.url when set by test fixtures, else DATABASE_MIGRATION_URL / -x target=test."""
    x_args = context.get_x_argument(as_dictionary=True)
    if "url" in x_args:
        raise RuntimeError(
            "Passing credentials via '-x url=...' is prohibited. "
            "Use DATABASE_MIGRATION_URL or '-x target=test' (reads TEST_DATABASE_ADMIN_URL from env)."
        )

    configured_url = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured_url:
        require_test_db = bool(config.attributes.get("vera_require_test_db", False))
        return configured_url, require_test_db

    return resolve_alembic_database_url(target=x_args.get("target"))


def run_migrations_offline() -> None:
    url, require_test_db = _resolve_url_and_mode()
    if require_test_db:
        from urllib.parse import urlparse

        db_name = urlparse(url).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            raise RuntimeError(f"Offline test migration refused for non-_test DB: {db_name!r}")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url, require_test_db = _resolve_url_and_mode()
    connectable = create_engine(url, poolclass=pool.NullPool)
    expected_owner_role = "vera_test_owner" if require_test_db else "vera_admin"

    with connectable.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT pg_catalog.current_database(),
                       session_user,
                       COALESCE((SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = session_user), false),
                       COALESCE((SELECT rolbypassrls FROM pg_catalog.pg_roles WHERE rolname = session_user), false),
                       pg_catalog.pg_has_role(session_user, :target_role, 'USAGE'),
                       pg_catalog.pg_has_role(session_user, :target_role, 'SET'),
                       (
                           pg_catalog.pg_has_role(session_user, 'vera_admin', 'MEMBER')
                           OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'USAGE')
                           OR pg_catalog.pg_has_role(session_user, 'vera_admin', 'SET')
                       )
                """
            ),
            {"target_role": expected_owner_role},
        ).one()
        (
            current_db,
            session_user,
            rolsuper,
            rolbypassrls,
            has_usage,
            has_set,
            has_dev_admin_reach,
        ) = row

        target_owner_role = assert_allowed_migration_session(
            session_user=session_user,
            rolsuper=bool(rolsuper),
            rolbypassrls=bool(rolbypassrls),
            has_target_usage=bool(has_usage),
            has_target_set=bool(has_set),
            has_dev_admin_reach=bool(has_dev_admin_reach),
            current_db=current_db,
            require_test_db=require_test_db,
        )

        if target_owner_role == "vera_test_owner":
            connection.execute(text("SET ROLE vera_test_owner"))
        else:
            connection.execute(text("SET ROLE vera_admin"))

        effective_user = connection.execute(text("SELECT current_user")).scalar_one()
        if effective_user != target_owner_role:
            raise RuntimeError(
                f"Expected current_user={target_owner_role!r} after SET ROLE, got {effective_user!r}"
            )
        connection.commit()

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
