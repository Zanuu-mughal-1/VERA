"""Standalone evaluation worker for VERA queued `/api/v1/jobs/<id>/runs` tasks.

Polls the existing PostgreSQL-backed `public.evaluation_tasks` queue for a
configured workspace and authorized actor using `run_next_queued_task()`.

Run:
    python scripts/run_evaluation_worker.py --workspace-id <UUID> --actor-user-id <UUID>
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import signal
import socket
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Union

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings, get_settings  # noqa: E402
from app.db.session import create_rls_engine  # noqa: E402
from app.services.persistence import StaleLeaseError  # noqa: E402
from app.services.run_uploads import (  # noqa: E402
    RunUploadIntegrityError,
    run_next_queued_task,
)

LOGGER = logging.getLogger("vera.evaluation_worker")


def _default_worker_id() -> str:
    host = (socket.gethostname() or "worker").strip()
    pid = os.getpid()
    suffix = uuid.uuid4().hex[:8]
    return f"{host}-{pid}-{suffix}"[:128]


def _parse_uuid_arg(raw: str) -> uuid.UUID:
    value = (raw or "").strip()
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a valid UUID") from exc


def _parse_positive_float(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive number") from exc
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite positive number")
    return value


def _parse_worker_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise argparse.ArgumentTypeError("must be non-empty")
    return cleaned[:128]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the standalone VERA evaluation task worker."
    )
    parser.add_argument(
        "--workspace-id",
        required=True,
        type=_parse_uuid_arg,
        help="Target workspace UUID for RLS-scoped queue polling.",
    )
    parser.add_argument(
        "--actor-user-id",
        required=True,
        type=_parse_uuid_arg,
        help="Authorized actor user UUID for RLS-scoped task execution.",
    )
    parser.add_argument(
        "--worker-id",
        default=None,
        type=_parse_worker_id,
        help="Optional worker identifier (default: <hostname>-<pid>-<short-uuid>).",
    )
    parser.add_argument(
        "--lease-seconds",
        default=60.0,
        type=_parse_positive_float,
        help="Task lease duration in seconds (default: 60, must be > 0).",
    )
    parser.add_argument(
        "--poll-interval",
        default=2.0,
        type=_parse_positive_float,
        help="Idle/retry wait interval in seconds (default: 2, must be > 0).",
    )
    parser.add_argument(
        "--upload-root",
        default=None,
        type=Path,
        help="Optional durable upload root matching the API server VERA_UPLOAD_ROOT.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process at most one queued task and exit.",
    )
    return parser


def _install_signal_handlers(stop_event: threading.Event) -> list[tuple[int, Any]]:
    previous: list[tuple[int, Any]] = []

    def _handle_stop(_signum: int, _frame: Any) -> None:
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            old_handler = signal.getsignal(sig)
            signal.signal(sig, _handle_stop)
            previous.append((sig, old_handler))
        except (ValueError, OSError):
            # Signal registration is only allowed on the main thread.
            pass
    return previous


def _restore_signal_handlers(previous: list[tuple[int, Any]]) -> None:
    for sig, old_handler in previous:
        try:
            signal.signal(sig, old_handler)
        except (ValueError, OSError):
            pass


def run_worker(
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    worker_id: str,
    lease_seconds: float = 60.0,
    poll_interval: float = 2.0,
    upload_root: Optional[Union[str, Path]] = None,
    once: bool = False,
    settings: Optional[Settings] = None,
    stop_event: Optional[threading.Event] = None,
    engine_factory: Callable[[str], Any] = create_rls_engine,
    task_runner: Callable[..., Any] = run_next_queued_task,
) -> int:
    """Connect as `vera_app` via `DATABASE_URL` and poll queued evaluation tasks."""
    if lease_seconds <= 0 or not math.isfinite(lease_seconds):
        LOGGER.error("Invalid lease_seconds; must be finite and positive.")
        return 2
    if poll_interval <= 0 or not math.isfinite(poll_interval):
        LOGGER.error("Invalid poll_interval; must be finite and positive.")
        return 2
    clean_worker_id = (worker_id or "").strip()[:128]
    if not clean_worker_id:
        LOGGER.error("Invalid worker_id; must be non-empty.")
        return 2

    eff_settings = settings if settings is not None else get_settings()
    if not eff_settings.db_configured():
        LOGGER.error("DATABASE_URL is not configured; evaluation worker cannot start.")
        return 1

    shutdown = stop_event if stop_event is not None else threading.Event()
    previous_handlers = _install_signal_handlers(shutdown)

    engine: Any = None
    exit_code = 0
    try:
        engine = engine_factory(eff_settings.database_url)
        LOGGER.info(
            "worker.started worker_id=%s workspace_id=%s lease_seconds=%s poll_interval=%s once=%s",
            clean_worker_id,
            workspace_id,
            lease_seconds,
            poll_interval,
            once,
        )

        while not shutdown.is_set():
            try:
                result = task_runner(
                    engine,
                    actor_user_id=actor_user_id,
                    workspace_id=workspace_id,
                    worker_id=clean_worker_id,
                    lease_seconds=lease_seconds,
                    base_settings=eff_settings,
                    upload_root=upload_root,
                )
            except StaleLeaseError:
                LOGGER.warning(
                    "worker.stale_lease worker_id=%s workspace_id=%s",
                    clean_worker_id,
                    workspace_id,
                )
                if once:
                    exit_code = 1
                    break
                shutdown.wait(poll_interval)
                continue
            except RunUploadIntegrityError:
                LOGGER.error(
                    "worker.integrity_error worker_id=%s workspace_id=%s error_type=%s",
                    clean_worker_id,
                    workspace_id,
                    RunUploadIntegrityError.__name__,
                )
                if once:
                    exit_code = 1
                    break
                shutdown.wait(poll_interval)
                continue
            except Exception as exc:
                # Log only exception class name; messages may contain SQL, URLs, or source data.
                LOGGER.error(
                    "worker.task_error worker_id=%s workspace_id=%s error_type=%s",
                    clean_worker_id,
                    workspace_id,
                    type(exc).__name__,
                )
                if once:
                    exit_code = 1
                    break
                shutdown.wait(poll_interval)
                continue

            if result is None:
                if once:
                    LOGGER.info(
                        "worker.idle worker_id=%s workspace_id=%s mode=once",
                        clean_worker_id,
                        workspace_id,
                    )
                    break
                shutdown.wait(poll_interval)
                continue

            LOGGER.info(
                "worker.task_processed worker_id=%s workspace_id=%s task_id=%s run_id=%s task_state=%s run_status=%s total_reviewed=%s failed_count=%s",
                clean_worker_id,
                workspace_id,
                result.task_id,
                result.run_id,
                result.task_state,
                result.run_status,
                result.total_reviewed,
                result.failed_count,
            )
            if once:
                break

        LOGGER.info("worker.stopped worker_id=%s workspace_id=%s exit_code=%s", clean_worker_id, workspace_id, exit_code)
        return exit_code
    finally:
        if engine is not None:
            engine.dispose()
        _restore_signal_handlers(previous_handlers)


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    args = build_parser().parse_args(argv)
    worker_id = args.worker_id or _default_worker_id()
    return run_worker(
        workspace_id=args.workspace_id,
        actor_user_id=args.actor_user_id,
        worker_id=worker_id,
        lease_seconds=args.lease_seconds,
        poll_interval=args.poll_interval,
        upload_root=args.upload_root,
        once=args.once,
    )


if __name__ == "__main__":
    raise SystemExit(main())
