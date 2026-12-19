# VERA B04 — Retrieval Foundation

## Overview
VERA B04 implements scoped hybrid retrieval over B03's redacted `public.source_passages` without modifying B01's deterministic `score_candidate` logic, candidate ranks, verdicts, or official reports. The queued worker runs PostgreSQL retrieval separately after baseline evaluation when both shadow flags are enabled, then stores a passage-ID-only trace in the run configuration snapshot.

Retrieval operates in isolated, disabled-by-default shadow mode (`VERA_RETRIEVAL_ENABLED=false`, `VERA_RETRIEVAL_SHADOW_MODE=false`) and excludes all B05 claim-verification/Ask VERA endpoints (`/questions`, `/citations/`, `ask_vera`).

## Architecture & Pipeline
1. **Pre-Ranking Scope Resolution (`app/retrieval/scope.py`)**:
   - `resolve_authorized_retrieval_scope()` verifies session validity, workspace membership, live `permission_revision`, restricted-job `job_grants`, application ownership under `(workspace_id, job_id)`, and `sources.status = 'active' AND sources.is_withdrawn IS FALSE`.
   - Mixed comparison requests containing any unauthorized application ID fail closed as a whole before any search executes.
2. **Pre-Embedding PII Safety & Atomic Index Publishing (`app/storage/embeddings.py`)**:
   - `assert_safe_redacted_passage_text()` and `redacted_text_sha256` checks prevent unredacted emails, phones, or personal demographic strings from reaching any `EmbeddingClient`.
   - `index_application_passages()` computes all embeddings before database writes, then inserts and switches the active version inside one SQLAlchemy savepoint. It deactivates the previous application/model snapshot, then activates only rows whose source is active, current, chunked, and whose text hash and preprocessing metadata still match the B03 passage. The caller owns the outer transaction; database errors roll the savepoint back and preserve the previously published index.
   - `app/storage/sources.py::register_and_ingest_source()` invokes indexing after authorized B03 preparation has stored redacted, section-aware passages, but only when `VERA_RETRIEVAL_ENABLED=true`. The ingestion caller retains the outer transaction. Indexing errors are isolated and returned as a safe retry status; repeating an identical source upload retries indexing without creating another source version.
   - The indexer takes a PostgreSQL transaction-scoped advisory lock per workspace/application before reading its snapshot. This serializes concurrent indexing snapshots for one application. Embedding-provider calls therefore hold the source-ingestion transaction and lock while they run; if this becomes a latency concern, add a durable indexing queue in a later operational change rather than committing inside the repository function.
3. **Scoped Lexical FTS (`app/retrieval/lexical.py`)**:
   - Expands terms using requirement text, `aliases_for(skill)`, and technical synonyms, querying `public.source_passages.tsv` via `pg_catalog.ts_rank_cd` (capped at `<= 12` per application).
4. **Scoped pgvector Cosine Search (`app/retrieval/vector.py`)**:
   - Queries active `public.passage_embeddings` rows using cosine distance `<=>` filtered to authorized `(workspace_id, job_id, application_ids)` and active non-withdrawn sources BEFORE ranking (capped at `<= 12` per application).
5. **Reciprocal Rank Fusion, Dedup & Diverse Top-6 Budget (`app/retrieval/fusion.py`)**:
   - Fuses channels using `sum(1 / (60 + rank))` without comparing raw channel scores across rankers.
   - Collapses heavily overlapping spans (`>= 50%` within the same source version) while preserving contrary/negated passages.
   - Selects up to `6` diverse passages per application across `(source_id, section_kind)`, retaining contrary evidence and expanding immediate neighboring passages near date/negation cues.
6. **Worker shadow integration (`app/services/persistence.py`)**:
   - The worker derives its search query from the approved job-version requirements, resolves the authenticated actor's application/source scope, and runs `run_shadow_retrieval_postgres()` on the least-privilege application connection.
   - The saved trace contains IDs, ranks, counts, latency, model/index versions, and status. It does not contain passage text. Authorization, database, or provider errors are recorded by exception type and do not change the baseline result.

## Feature Flags (`.env.example` / `app/config.py`)
| Variable | Default | Purpose |
|---|---|---|
| `VERA_RETRIEVAL_ENABLED` | `false` | Master switch for B04 retrieval |
| `VERA_RETRIEVAL_SHADOW_MODE` | `false` | Enable shadow retrieval alongside official scoring |
| `VERA_EMBEDDING_PROVIDER` | `fake` | `fake` or `openai` |
| `VERA_EMBEDDING_MODEL` | `fake-b04-384` | Model name (e.g., `text-embedding-3-small` with 384 dims) |
| `VERA_EMBEDDING_DIMENSIONS` | `384` | Fixed vector dimension matching `public.vector(384)` |
| `VERA_RETRIEVAL_RRF_K` | `60` | RRF smoothing constant |
| `VERA_RETRIEVAL_LEXICAL_K` | `12` | Lexical candidate cap per application |
| `VERA_RETRIEVAL_VECTOR_K` | `12` | Vector candidate cap per application |
| `VERA_RETRIEVAL_BUDGET_PER_APP` | `6` | Final selected passages per application |

## Database Migration & Rollback
PostgreSQL marks `pgvector` (`vector`) with `trusted = false`. A superuser (`postgres`) must execute the out-of-band bootstrap once per database before Alembic runs `0004_b04_retrieval`:

```sql
\i scripts/dba_bootstrap_b04_pgvector.sql
```

Then run Alembic upgrade/downgrade under the normal migration owner role:

```powershell
# Upgrade
.\.venv\Scripts\python.exe -m alembic -x target=test upgrade 0004_b04_retrieval

# Rollback
.\.venv\Scripts\python.exe -m alembic -x target=test downgrade 0003_b03_data_foundation
```

`0004_b04_retrieval` also updates `public.purge_revoked_source_passages(uuid, uuid)` so derived `public.passage_embeddings` rows are deleted together with `public.source_passages` during source purge, and `downgrade()` cleanly restores the `0003` purge function before dropping `public.passage_embeddings` and `source_passages.tsv`.

## Evaluation & Benchmark Results
The bundled fixture `tests/fixtures/b04_eval_dataset.json` is synthetic validation data, not an approved representative held-out evaluation set. The current offline harness uses `DeterministicFakeEmbeddingClient(dimensions=384)` and reports these fixture-only results (`b04.eval.v1`):
- **Lexical-only Recall@6**: `12 / 12` (`1.0`)
- **Hybrid RRF Recall@6**: `12 / 12` (`1.0`)
- **Per-source breakdown**: `resume: 7/7`, `github: 4/4`, `portfolio: 1/1`
- **Contrary/negation preserved**: `1 / 1`
- **Unsupported questions**: `2` (`unsupported_nonempty_lexical: 0`, `unsupported_high_confidence_hybrid: 0`, `unsupported_nonempty_hybrid: 2` raw unthresholded cosine hits)

The in-memory latency benchmark (`run_retrieval_benchmark(num_applications=100, concurrency=5, queries_per_reviewer=4, passages_per_app=12)` = `1200` synthetic passages, `20` total queries across 5 threads) previously reported:
- **Lexical latency**: `p50 = 0.688 ms`, `p95 = 0.825 ms`
- **Hybrid latency**: `p50 = 2.669 ms`, `p95 = 3.384 ms`
- **Total wall time**: `70.623 ms`
- **Estimated query cost (`fake-b04-384`)**: `$0.00 / query`

These figures are not PostgreSQL retrieval latency, end-to-end worker latency, or a measured paid-provider cost. Therefore T03 and T08 acceptance remain unverified until an approved held-out dataset and representative deployed workload/provider measurements are available.

Live PostgreSQL verification used synthetic fixture records in the isolated temporary database `vera_b03_live_3ceab4b5ab_test`, not the long-lived `vera_test`. The `@pytest.mark.pg` tests execute the actual lexical, vector, PostgreSQL hybrid, scope, and index-publication paths with fixture setup/cleanup under `vera_test_owner` and retrieval under `vera_app`. These tests verify query behavior and rollback semantics; they are not a live latency benchmark.

## Known Scope & Environment Limitations
- Do not run the migration as part of these tests. `vera_test` must already have revision `0004_b04_retrieval` and pgvector installed in `public`.
- Offline Recall@6 and concurrency measurements use the in-memory `DeterministicFakeEmbeddingClient` over synthetic passages. The fixture is not suitable evidence of production-quality recall. The live PostgreSQL integration tests validate retrieval behavior, but no production-sized live HNSW latency benchmark, end-to-end worker p50/p95 measurement, or OpenAI embedding cost measurement has been performed.
- Shadow retrieval is best-effort. A failed trace is stored with a safe error type while official scoring and persistence continue.
- Source ingestion indexes synchronously inside its existing caller-owned database transaction when retrieval is enabled. A durable background indexing queue and operational retry scheduler do not yet exist; a repeated idempotent source-upload request retries a failed index.
- T01 has focused RLS, scope, source-lifecycle, and no-PII tests, but a system-wide zero-leak acceptance across all exports, caches, logs, and future downstream workflows has not been proven.
- The legacy `/api/export/<run_id>/<fmt>` cache is bound to a random per-browser HttpOnly owner cookie and API responses are marked `no-store`; this protects cached runs across browser clients. It is an anonymous browser capability, not an authenticated VERA user identity, so it does not replace account-level authorization for a public multi-user deployment.
- Legacy pipeline and API failures now return safe messages and do not print exception messages that could contain uploaded paths or document excerpts.
