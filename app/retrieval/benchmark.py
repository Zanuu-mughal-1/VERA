"""Latency & cost concurrency benchmark for VERA B04 (`T08`, `app/retrieval/benchmark.py`).

Simulates 100 indexed applications (`num_applications * passages_per_app`) queried by 5
concurrent reviewers (`ThreadPoolExecutor(max_workers=5)`), measuring lexical-only vs hybrid
p50/p95 latencies and per-query estimated cost.
"""

from __future__ import annotations

import math
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Optional

from app.retrieval.contracts import EmbeddingClient, RetrievalQuery, RetrievalScope
from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
from app.retrieval.fusion import hybrid_retrieve_scoped
from app.retrieval.lexical import search_lexical_memory


@dataclass(frozen=True)
class RetrievalBenchmarkReport:
    num_applications: int
    passages_per_app: int
    total_passages: int
    concurrency: int
    total_queries: int
    lexical_p50_ms: float
    lexical_p95_ms: float
    hybrid_p50_ms: float
    hybrid_p95_ms: float
    total_wall_ms: float
    estimated_cost_per_query_usd: float
    estimated_total_cost_usd: float
    embedding_model: str


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(math.ceil((pct / 100.0) * len(sorted_vals))) - 1))
    return round(float(sorted_vals[idx]), 3)


def run_retrieval_benchmark(
    *,
    num_applications: int = 100,
    concurrency: int = 5,
    queries_per_reviewer: int = 4,
    passages_per_app: int = 12,
    embedding_client: Optional[EmbeddingClient] = None,
) -> RetrievalBenchmarkReport:
    """Measure lexical vs hybrid retrieval p50/p95 latency and cost at 100 apps / 5 reviewers."""

    client = embedding_client or DeterministicFakeEmbeddingClient(dimensions=384)
    ws_id = uuid.UUID("aaaaaaaa-0000-0000-0000-0000000000b4")
    job_id = uuid.UUID("bbbbbbbb-0000-0000-0000-0000000000b4")
    uid = uuid.UUID("cccccccc-0000-0000-0000-0000000000b4")

    app_ids: list[uuid.UUID] = []
    source_ids: list[uuid.UUID] = []
    sv_ids: list[uuid.UUID] = []
    passages: list[dict[str, Any]] = []

    topics = [
        "PostgreSQL streaming replication autovacuum tuning and pgvector HNSW indexing.",
        "Python FastAPI microservices with asyncio worker leases and retry backoff.",
        "Kubernetes EKS rolling helm releases and PodDisruptionBudget manifests.",
        "Kafka dead-letter recovery consumers and telemetry tracing pipelines.",
    ]

    texts_to_embed: list[str] = []
    for a_idx in range(num_applications):
        app_id = uuid.uuid5(uuid.NAMESPACE_OID, f"bench-app-{a_idx}")
        src_id = uuid.uuid5(uuid.NAMESPACE_OID, f"bench-src-{a_idx}")
        sv_id = uuid.uuid5(uuid.NAMESPACE_OID, f"bench-sv-{a_idx}")
        app_ids.append(app_id)
        source_ids.append(src_id)
        sv_ids.append(sv_id)
        for p_idx in range(passages_per_app):
            txt = f"App {a_idx} segment {p_idx}: {topics[(a_idx + p_idx) % len(topics)]}"
            texts_to_embed.append(txt)
            passages.append(
                {
                    "id": uuid.uuid5(uuid.NAMESPACE_OID, f"bench-pas-{a_idx}-{p_idx}"),
                    "passage_id": uuid.uuid5(uuid.NAMESPACE_OID, f"bench-pas-{a_idx}-{p_idx}"),
                    "workspace_id": ws_id,
                    "job_id": job_id,
                    "application_id": app_id,
                    "source_id": src_id,
                    "source_version_id": sv_id,
                    "source_kind": "resume",
                    "passage_index": p_idx,
                    "char_start": p_idx * 100,
                    "char_end": p_idx * 100 + len(txt),
                    "section_kind": "experience",
                    "section_name": "Experience",
                    "redacted_text": txt,
                    "embedding_model": client.model_name,
                    "index_version": "b04.idx.v1",
                    "is_active": True,
                    "status": "active",
                    "is_withdrawn": False,
                    "processing_state": "chunked",
                }
            )

    vecs = client.embed_texts(texts_to_embed).vectors
    for rec, vec in zip(passages, vecs):
        rec["embedding"] = vec

    # Build a small index per application so concurrent reviewers hit realistic scoped subsets without O(N*M) full-table linear scan
    by_app: dict[uuid.UUID, list[dict[str, Any]]] = {aid: [] for aid in app_ids}
    for rec in passages:
        by_app[rec["application_id"]].append(rec)

    bench_queries = [
        RetrievalQuery(query_text="PostgreSQL replication and pgvector indexing", skill="postgresql"),
        RetrievalQuery(query_text="FastAPI microservices async workers", skill="backend_api"),
        RetrievalQuery(query_text="Kubernetes helm rolling upgrades", skill="kubernetes"),
        RetrievalQuery(query_text="Kafka DLQ consumer tracing", skill="kafka"),
    ]

    total_queries = int(concurrency) * int(queries_per_reviewer)
    wall_start = time.perf_counter()

    def _run_reviewer(worker_idx: int) -> tuple[list[float], list[float], float]:
        lex_times: list[float] = []
        hyb_times: list[float] = []
        cost_sum = 0.0
        for q_idx in range(queries_per_reviewer):
            target_idx = (worker_idx * queries_per_reviewer + q_idx) % num_applications
            target_app = app_ids[target_idx]
            scoped_recs = by_app[target_app]
            scope = RetrievalScope(
                workspace_id=ws_id,
                job_id=job_id,
                job_version_id=None,
                application_ids=(target_app,),
                source_ids=(source_ids[target_idx],),
                source_version_ids=(sv_ids[target_idx],),
                actor_user_id=uid,
                permission_revision=1,
                is_restricted=False,
            )
            query = bench_queries[(worker_idx + q_idx) % len(bench_queries)]

            t0 = time.perf_counter()
            search_lexical_memory(scoped_recs, scope=scope, query=query, top_k=12)
            lex_times.append((time.perf_counter() - t0) * 1000.0)

            t1 = time.perf_counter()
            trace = hybrid_retrieve_scoped(
                scope=scope,
                query=query,
                passages=scoped_recs,
                embedding_records=scoped_recs,
                embedding_client=client,
                rrf_k=60,
                lexical_top_k=12,
                vector_top_k=12,
                budget_per_app=6,
            )
            hyb_times.append((time.perf_counter() - t1) * 1000.0)
            cost_sum += float(trace.estimated_cost_usd)
        return lex_times, hyb_times, cost_sum

    all_lex: list[float] = []
    all_hyb: list[float] = []
    total_cost = 0.0
    with ThreadPoolExecutor(max_workers=max(1, int(concurrency))) as pool:
        for l_t, h_t, c_sum in pool.map(_run_reviewer, range(concurrency)):
            all_lex.extend(l_t)
            all_hyb.extend(h_t)
            total_cost += c_sum

    wall_ms = (time.perf_counter() - wall_start) * 1000.0
    all_lex.sort()
    all_hyb.sort()
    per_q_cost = round(total_cost / total_queries, 8) if total_queries else 0.0

    return RetrievalBenchmarkReport(
        num_applications=num_applications,
        passages_per_app=passages_per_app,
        total_passages=len(passages),
        concurrency=concurrency,
        total_queries=total_queries,
        lexical_p50_ms=_percentile(all_lex, 50.0),
        lexical_p95_ms=_percentile(all_lex, 95.0),
        hybrid_p50_ms=_percentile(all_hyb, 50.0),
        hybrid_p95_ms=_percentile(all_hyb, 95.0),
        total_wall_ms=round(wall_ms, 3),
        estimated_cost_per_query_usd=per_q_cost,
        estimated_total_cost_usd=round(total_cost, 8),
        embedding_model=client.model_name,
    )


__all__ = ["RetrievalBenchmarkReport", "run_retrieval_benchmark"]
