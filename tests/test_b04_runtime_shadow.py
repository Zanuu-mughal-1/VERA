"""Unit checks for the worker's isolated B04 shadow retrieval hook."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from app.config import Settings


class _Engine:
    def __init__(self):
        self.begin_calls = 0

    @contextmanager
    def begin(self):
        self.begin_calls += 1
        yield object()


def _patch_worker_basics(monkeypatch, *, trace_runner):
    import app.pipeline
    import app.retrieval.scope
    import app.retrieval.shadow
    import app.services.persistence as persistence

    pipeline_result = object()
    monkeypatch.setattr(app.pipeline, "run", lambda **kwargs: pipeline_result)
    monkeypatch.setattr(persistence, "bind_rls_context", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        app.retrieval.scope,
        "resolve_authorized_retrieval_scope",
        lambda *args, **kwargs: "authorized-scope",
    )
    monkeypatch.setattr(app.retrieval.shadow, "run_shadow_retrieval_postgres", trace_runner)

    captured = {}
    payload = object()
    monkeypatch.setattr(
        persistence,
        "build_persistence_payload_from_run_result",
        lambda result, **kwargs: captured.update(result=result, **kwargs) or payload,
    )
    committed = object()
    monkeypatch.setattr(persistence, "commit_task_results", lambda *args, **kwargs: committed)
    return persistence, pipeline_result, captured, payload, committed


def _worker_kwargs(settings):
    return {
        "actor_user_id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "job_id": uuid.uuid4(),
        "approved_requirements": [{"skill": "Kafka", "aliases": ["event streaming"]}],
        "task_id": uuid.uuid4(),
        "claim_token": uuid.uuid4(),
        "lease_generation": 3,
        "jd_source": "approved role rubric",
        "resume_paths": (),
        "application_ids": [uuid.uuid4()],
        "base_settings": settings,
    }


def test_worker_executes_postgres_shadow_and_persists_separate_trace(monkeypatch):
    calls = []
    trace = SimpleNamespace(
        trace_id="b04-shadow-test",
        workspace_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        application_budgets={"app": 6},
        selected_by_application={},
        lexical_count=2,
        vector_count=1,
        duration_ms=3.2,
        estimated_cost_usd=0.0,
        embedding_model="fake-b04-384",
        index_version="b04.idx.v1",
    )

    def run_trace(settings, **kwargs):
        calls.append((settings, kwargs))
        return trace

    persistence, pipeline_result, captured, payload, committed = _patch_worker_basics(
        monkeypatch, trace_runner=run_trace
    )
    engine = _Engine()
    result = persistence.execute_and_commit_task(
        engine,
        **_worker_kwargs(Settings(retrieval_enabled=True, retrieval_shadow_mode=True)),
    )

    assert result is committed
    assert len(calls) == 1
    assert calls[0][1]["query"].query_text == "Kafka"
    assert calls[0][1]["query"].aliases == ("event streaming",)
    assert engine.begin_calls == 1
    assert captured["result"] is pipeline_result
    snapshot = captured["config_snapshot"]
    assert snapshot["retrieval_shadow_active"] is True
    assert snapshot["retrieval_shadow_trace"]["status"] == "completed"
    assert snapshot["retrieval_shadow_trace"]["trace_id"] == trace.trace_id
    assert payload is not None


def test_worker_shadow_failure_does_not_break_official_persistence(monkeypatch, capsys):
    """Check B04 shadow error handling only; legacy pipeline errors remain B01-owned."""
    private_detail = "synthetic shadow provider secret and SQL detail"

    def fail_trace(*args, **kwargs):
        raise RuntimeError(private_detail)

    persistence, pipeline_result, captured, _, committed = _patch_worker_basics(
        monkeypatch, trace_runner=fail_trace
    )
    engine = _Engine()
    result = persistence.execute_and_commit_task(
        engine,
        **_worker_kwargs(Settings(retrieval_enabled=True, retrieval_shadow_mode=True)),
    )

    assert result is committed
    assert captured["result"] is pipeline_result
    trace_record = captured["config_snapshot"]["retrieval_shadow_trace"]
    assert trace_record == {"status": "failed", "error_type": "RuntimeError"}
    output = capsys.readouterr()
    assert private_detail not in repr(trace_record)
    assert private_detail not in output.out
    assert private_detail not in output.err
    assert "Traceback" not in output.err


def test_worker_disabled_shadow_does_not_open_database_connection(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("disabled shadow retrieval must not execute")

    persistence, pipeline_result, captured, _, committed = _patch_worker_basics(
        monkeypatch, trace_runner=fail_if_called
    )
    engine = _Engine()
    result = persistence.execute_and_commit_task(
        engine,
        **_worker_kwargs(Settings(retrieval_enabled=False, retrieval_shadow_mode=True)),
    )

    assert result is committed
    assert engine.begin_calls == 0
    assert captured["result"] is pipeline_result
    assert "retrieval_shadow_trace" not in captured["config_snapshot"]


def test_shadow_toggle_preserves_official_scores_order_and_report(monkeypatch):
    from app.retrieval.contracts import ShadowRetrievalTrace

    official_result = {
        "applications": [
            {"application_id": "app-a", "score": 82, "rank": 1, "verdict": "strong"},
            {"application_id": "app-b", "score": 61, "rank": 2, "verdict": "review"},
        ],
        "report": {"summary": "baseline report", "scores": [82, 61]},
    }
    pipeline_result = official_result.copy()
    pipeline_result["applications"] = [dict(row) for row in official_result["applications"]]
    pipeline_result["report"] = dict(official_result["report"])

    def _trace_runner(*args, **kwargs):
        return ShadowRetrievalTrace(
            trace_id="shadow-only",
            workspace_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            application_budgets={},
            selected_by_application={},
            lexical_count=0,
            vector_count=0,
            duration_ms=0.1,
            estimated_cost_usd=0.0,
        )

    persistence, _, captured, _, committed = _patch_worker_basics(
        monkeypatch, trace_runner=_trace_runner
    )
    monkeypatch.setattr("app.pipeline.run", lambda **kwargs: pipeline_result)
    disabled_result = persistence.execute_and_commit_task(
        _Engine(),
        **_worker_kwargs(Settings(retrieval_enabled=True, retrieval_shadow_mode=False)),
    )
    disabled_official = captured["result"]
    assert disabled_result is committed
    assert disabled_official == official_result

    enabled_result = persistence.execute_and_commit_task(
        _Engine(),
        **_worker_kwargs(Settings(retrieval_enabled=True, retrieval_shadow_mode=True)),
    )
    enabled_official = captured["result"]
    assert enabled_result is committed
    assert enabled_official == disabled_official
    assert enabled_official["applications"] == disabled_official["applications"]
    assert enabled_official["report"] == disabled_official["report"]
    assert "retrieval_shadow_trace" in captured["config_snapshot"]
    assert "retrieval_shadow_trace" not in enabled_official
