"""B04-T6 TDD tests for T03 Recall@6 evaluation harness and T08 100-app x 5-reviewer benchmark."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "tests" / "fixtures" / "b04_eval_dataset.json"


def test_eval_recall_at_6_reports_numerator_denominator_source_breakdown_and_unsupported():
    from app.retrieval.eval import evaluate_recall_at_6

    assert DATASET_PATH.exists()
    report = evaluate_recall_at_6(DATASET_PATH)

    assert report.lexical_total >= 10
    assert report.hybrid_total == report.lexical_total
    assert report.hybrid_recovered <= report.hybrid_total
    assert report.hybrid_recall_at_6 >= report.lexical_recall_at_6
    assert report.hybrid_recall_at_6 >= 0.9
    assert {"resume", "github", "portfolio"} <= set(report.per_source_kind.keys())
    assert report.contrary_total >= 1
    assert report.contrary_preserved_count == report.contrary_total
    assert report.unsupported_total >= 2
    assert report.unsupported_nonempty_lexical == 0


def test_benchmark_100_indexed_apps_5_concurrent_reviewers_reports_latency_and_cost():
    from app.retrieval.benchmark import run_retrieval_benchmark

    bench = run_retrieval_benchmark(
        num_applications=100,
        concurrency=5,
        queries_per_reviewer=3,
        passages_per_app=12,
    )
    assert bench.num_applications == 100
    assert bench.total_passages == 1200
    assert bench.concurrency == 5
    assert bench.total_queries == 15
    assert bench.lexical_p50_ms >= 0.0
    assert bench.lexical_p95_ms >= bench.lexical_p50_ms
    assert bench.hybrid_p50_ms >= 0.0
    assert bench.hybrid_p95_ms >= bench.hybrid_p50_ms
    assert bench.estimated_cost_per_query_usd >= 0.0
    assert bench.hybrid_p95_ms < 2000.0
