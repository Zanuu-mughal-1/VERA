"""PostgreSQL RLS context helpers and connection-pool GUC cleanup listeners."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any, Iterator, Optional, Union

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import Pool

UUIDLike = Union[str, uuid.UUID]

SET_CONTEXT_SQL = (
    "SELECT pg_catalog.set_config('app.current_user_id', :uid, true), "
    "pg_catalog.set_config('app.current_workspace_id', :ws_id, true)"
)
RESET_USER_SQL = "RESET app.current_user_id"
RESET_WORKSPACE_SQL = "RESET app.current_workspace_id"
RESET_CONTEXT_SQL = f"{RESET_USER_SQL}; {RESET_WORKSPACE_SQL};"


def _normalize_uuid(value: UUIDLike, *, field_name: str) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            try:
                return str(uuid.UUID(stripped))
            except ValueError as exc:
                raise ValueError(f"Invalid {field_name} UUID: {value!r}") from exc
    raise ValueError(f"Invalid {field_name} UUID: {value!r}")


def bind_rls_context(
    executor: Any,
    *,
    user_id: UUIDLike,
    workspace_id: UUIDLike,
) -> None:
    """Bind transaction-local app.current_user_id and app.current_workspace_id via bound params."""
    uid = _normalize_uuid(user_id, field_name="user_id")
    ws_id = _normalize_uuid(workspace_id, field_name="workspace_id")
    executor.execute(text(SET_CONTEXT_SQL), {"uid": uid, "ws_id": ws_id})


def _clear_dbapi_rls_context(dbapi_connection: Any) -> None:
    if dbapi_connection is None or getattr(dbapi_connection, "closed", False):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(RESET_USER_SQL)
        cursor.execute(RESET_WORKSPACE_SQL)
        # Ensure pooled connection does not leave an implicit transaction open after RESET
        if not getattr(dbapi_connection, "autocommit", True):
            dbapi_connection.commit()
    finally:
        cursor.close()


def _on_pool_checkin(dbapi_connection: Any, _connection_record: Any) -> None:
    _clear_dbapi_rls_context(dbapi_connection)


def _on_pool_reset(dbapi_connection: Any, _connection_record: Any, _reset_state: Any = None) -> None:
    _clear_dbapi_rls_context(dbapi_connection)


def attach_rls_reset_listeners(target: Union[Engine, Pool]) -> None:
    """Ensure every pooled connection clears app.current_* GUCs on checkin and reset."""
    if not event.contains(target, "checkin", _on_pool_checkin):
        event.listen(target, "checkin", _on_pool_checkin)
    if not event.contains(target, "reset", _on_pool_reset):
        event.listen(target, "reset", _on_pool_reset)


def create_rls_engine(database_url: str, **engine_kwargs: Any) -> Engine:
    """Create a SQLAlchemy Engine with pool_pre_ping and RLS GUC reset listeners."""
    kwargs = {"pool_pre_ping": True}
    kwargs.update(engine_kwargs)
    engine = create_engine(database_url, **kwargs)
    attach_rls_reset_listeners(engine)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a bound SQLAlchemy 2.0 Session factory."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def workspace_transaction(
    session: Session,
    *,
    user_id: UUIDLike,
    workspace_id: UUIDLike,
) -> Iterator[Session]:
    """Run a unit of work inside a single DB transaction with bound RLS GUCs."""
    with session.begin():
        bind_rls_context(session, user_id=user_id, workspace_id=workspace_id)
        yield session
