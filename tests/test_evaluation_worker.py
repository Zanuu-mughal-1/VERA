"""Unit tests for the standalone VERA evaluation worker (no real PostgreSQL required)."""

from __future__ import annotations

import logging
import signal
import threading
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.services.persistence import StaleLeaseError, TaskExecutionResult
from app.services.run_uploads import RunUploadIntegrityError
from scripts import run_evaluation_worker as worker

SECRET_DB_URL = "postgresql+psycopg://vera_app:super-secret-password@db.internal:5432/vera"
SENSITIVE_MARKER = "CONFIDENTIAL_RESUME_TEXT_AND_DB_PASSWORD"


def _make_settings(*, database_url: str = SECRET_DB_URL) -> Settings:
    return Settings(
        provider="mock",
        database_url=database_url,
        session_secret_key="",
        rate_limit_hmac_key="",
    )


def _make_result() -> TaskExecutionResult:
    return TaskExecutionResult(
        task_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        task_state="completed",
        run_status="completed",
        total_reviewed=2,
        failed_count=0,
    )


def test_required_uuid_arguments_enforced():
    parser = worker.build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args([])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--workspace-id", str(uuid.uuid4())])
    assert exc.value.code == 2

    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--actor-user-id", str(uuid.uuid4())])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--workspace-id", "not-a-uuid", "--actor-user-id", str(uuid.uuid4())],
        ["--workspace-id", str(uuid.uuid4()), "--actor-user-id", "bad-actor"],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--lease-seconds",
            "0",
        ],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--lease-seconds",
            "-5",
        ],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--lease-seconds",
            "nan",
        ],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--poll-interval",
            "0",
        ],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--poll-interval",
            "inf",
        ],
        [
            "--workspace-id",
            str(uuid.uuid4()),
            "--actor-user-id",
            str(uuid.uuid4()),
            "--worker-id",
            "   ",
        ],
    ],
)
def test_invalid_cli_arguments_rejected_before_db_connect(bad_args, monkeypatch):
    engine_factory = MagicMock()
    monkeypatch.setattr(worker, "create_rls_engine", engine_factory)
    with pytest.raises(SystemExit) as exc:
        worker.main(bad_args)
    assert exc.value.code == 2
    engine_factory.assert_not_called()


def test_missing_database_url_fails_safely(caplog):
    engine_factory = MagicMock()
    task_runner = MagicMock()
    with caplog.at_level(logging.INFO, logger=worker.LOGGER.name):
        code = worker.run_worker(
            workspace_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            worker_id="unit-worker",
            settings=_make_settings(database_url=""),
            engine_factory=engine_factory,
            task_runner=task_runner,
        )
    assert code == 1
    engine_factory.assert_not_called()
    task_runner.assert_not_called()
    assert "DATABASE_URL" in caplog.text


def test_once_mode_processes_single_task_without_web_secrets(caplog):
    ws_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    upload_root = Path("out/custom_uploads")
    engine = MagicMock()
    engine_factory = MagicMock(return_value=engine)
    result = _make_result()
    task_runner = MagicMock(return_value=result)
    settings = _make_settings()

    with caplog.at_level(logging.INFO, logger=worker.LOGGER.name):
        code = worker.run_worker(
            workspace_id=ws_id,
            actor_user_id=actor_id,
            worker_id="w-once",
            lease_seconds=90.0,
            poll_interval=1.5,
            upload_root=upload_root,
            once=True,
            settings=settings,
            engine_factory=engine_factory,
            task_runner=task_runner,
        )

    assert code == 0
    engine_factory.assert_called_once_with(SECRET_DB_URL)
    task_runner.assert_called_once_with(
        engine,
        actor_user_id=actor_id,
        workspace_id=ws_id,
        worker_id="w-once",
        lease_seconds=90.0,
        base_settings=settings,
        upload_root=upload_root,
    )
    engine.dispose.assert_called_once()
    assert str(result.task_id) in caplog.text
    assert str(result.run_id) in caplog.text
    assert SECRET_DB_URL not in caplog.text
    assert "super-secret-password" not in caplog.text


def test_once_mode_exits_zero_when_queue_empty(caplog):
    engine = MagicMock()
    task_runner = MagicMock(return_value=None)

    with caplog.at_level(logging.INFO, logger=worker.LOGGER.name):
        code = worker.run_worker(
            workspace_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            worker_id="w-empty",
            once=True,
            settings=_make_settings(),
            engine_factory=lambda _url: engine,
            task_runner=task_runner,
        )

    assert code == 0
    task_runner.assert_called_once()
    engine.dispose.assert_called_once()
    assert "worker.idle" in caplog.text


def test_continuous_mode_drains_multiple_tasks_before_waiting():
    stop_event = threading.Event()
    wait_calls: list[float] = []

    class _FakeStopEvent:
        def __init__(self) -> None:
            self._stopped = False

        def is_set(self) -> bool:
            return self._stopped

        def set(self) -> None:
            self._stopped = True

        def wait(self, timeout: float | None = None) -> bool:
            wait_calls.append(float(timeout or 0.0))
            self._stopped = True
            return True

    fake_stop = _FakeStopEvent()
    engine = MagicMock()
    results = [_make_result(), _make_result(), None]
    task_runner = MagicMock(side_effect=results)

    code = worker.run_worker(
        workspace_id=uuid.uuid4(),
        actor_user_id=uuid.uuid4(),
        worker_id="w-drain",
        poll_interval=3.5,
        once=False,
        settings=_make_settings(),
        stop_event=fake_stop,  # type: ignore[arg-type]
        engine_factory=lambda _url: engine,
        task_runner=task_runner,
    )

    assert code == 0
    assert task_runner.call_count == 3
    assert wait_calls == [3.5]
    engine.dispose.assert_called_once()
    assert not stop_event.is_set()


def test_idle_polling_waits_configured_interval():
    wait_calls: list[float] = []

    class _FakeStopEvent:
        def __init__(self) -> None:
            self._count = 0

        def is_set(self) -> bool:
            return self._count >= 2

        def set(self) -> None:
            self._count = 2

        def wait(self, timeout: float | None = None) -> bool:
            wait_calls.append(float(timeout or 0.0))
            self._count += 1
            return self._count >= 2

    engine = MagicMock()
    task_runner = MagicMock(return_value=None)

    code = worker.run_worker(
        workspace_id=uuid.uuid4(),
        actor_user_id=uuid.uuid4(),
        worker_id="w-idle",
        poll_interval=4.25,
        once=False,
        settings=_make_settings(),
        stop_event=_FakeStopEvent(),  # type: ignore[arg-type]
        engine_factory=lambda _url: engine,
        task_runner=task_runner,
    )

    assert code == 0
    assert task_runner.call_count == 2
    assert wait_calls == [4.25, 4.25]
    engine.dispose.assert_called_once()


def test_stale_lease_error_handling_once_and_continuous(caplog):
    engine = MagicMock()
    with caplog.at_level(logging.INFO, logger=worker.LOGGER.name):
        code = worker.run_worker(
            workspace_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            worker_id="w-stale",
            once=True,
            settings=_make_settings(),
            engine_factory=lambda _url: engine,
            task_runner=MagicMock(side_effect=StaleLeaseError(SENSITIVE_MARKER)),
        )
    assert code == 1
    assert "worker.stale_lease" in caplog.text
    assert SENSITIVE_MARKER not in caplog.text
    engine.dispose.assert_called_once()

    wait_calls: list[float] = []

    class _OneWaitStopEvent:
        def __init__(self) -> None:
            self._stopped = False

        def is_set(self) -> bool:
            return self._stopped

        def set(self) -> None:
            self._stopped = True

        def wait(self, timeout: float | None = None) -> bool:
            wait_calls.append(float(timeout or 0.0))
            self._stopped = True
            return True

    engine_cont = MagicMock()
    code_cont = worker.run_worker(
        workspace_id=uuid.uuid4(),
        actor_user_id=uuid.uuid4(),
        worker_id="w-stale-cont",
        poll_interval=2.5,
        once=False,
        settings=_make_settings(),
        stop_event=_OneWaitStopEvent(),  # type: ignore[arg-type]
        engine_factory=lambda _url: engine_cont,
        task_runner=MagicMock(side_effect=StaleLeaseError(SENSITIVE_MARKER)),
    )
    assert code_cont == 0
    assert wait_calls == [2.5]
    engine_cont.dispose.assert_called_once()


@pytest.mark.parametrize(
    "exc_instance,expected_event,expected_type",
    [
        (RunUploadIntegrityError(SENSITIVE_MARKER), "worker.integrity_error", "RunUploadIntegrityError"),
        (RuntimeError(f"{SECRET_DB_URL} {SENSITIVE_MARKER}"), "worker.task_error", "RuntimeError"),
    ],
)
def test_integrity_and_unexpected_errors_do_not_leak_sensitive_details(
    caplog, exc_instance, expected_event, expected_type
):
    wait_calls: list[float] = []

    class _OneWaitStopEvent:
        def __init__(self) -> None:
            self._stopped = False

        def is_set(self) -> bool:
            return self._stopped

        def set(self) -> None:
            self._stopped = True

        def wait(self, timeout: float | None = None) -> bool:
            wait_calls.append(float(timeout or 0.0))
            self._stopped = True
            return True

    engine_once = MagicMock()
    with caplog.at_level(logging.INFO, logger=worker.LOGGER.name):
        code_once = worker.run_worker(
            workspace_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            worker_id="w-err-once",
            once=True,
            settings=_make_settings(),
            engine_factory=lambda _url: engine_once,
            task_runner=MagicMock(side_effect=exc_instance),
        )
    assert code_once == 1
    assert expected_event in caplog.text
    assert expected_type in caplog.text
    assert SECRET_DB_URL not in caplog.text
    assert "super-secret-password" not in caplog.text
    assert SENSITIVE_MARKER not in caplog.text
    engine_once.dispose.assert_called_once()

    engine_cont = MagicMock()
    code_cont = worker.run_worker(
        workspace_id=uuid.uuid4(),
        actor_user_id=uuid.uuid4(),
        worker_id="w-err-cont",
        poll_interval=1.25,
        once=False,
        settings=_make_settings(),
        stop_event=_OneWaitStopEvent(),  # type: ignore[arg-type]
        engine_factory=lambda _url: engine_cont,
        task_runner=MagicMock(side_effect=exc_instance),
    )
    assert code_cont == 0
    assert wait_calls == [1.25]
    engine_cont.dispose.assert_called_once()


def test_signal_handlers_trigger_graceful_shutdown_and_restore():
    stop_event = threading.Event()
    prev_int = signal.getsignal(signal.SIGINT)
    engine = MagicMock()

    def _send_sigint(*_args, **_kwargs):
        handler = signal.getsignal(signal.SIGINT)
        assert callable(handler)
        handler(signal.SIGINT, None)
        return _make_result()

    code = worker.run_worker(
        workspace_id=uuid.uuid4(),
        actor_user_id=uuid.uuid4(),
        worker_id="w-sig",
        once=False,
        settings=_make_settings(),
        stop_event=stop_event,
        engine_factory=lambda _url: engine,
        task_runner=_send_sigint,
    )

    assert code == 0
    assert stop_event.is_set()
    assert signal.getsignal(signal.SIGINT) is prev_int
    engine.dispose.assert_called_once()
