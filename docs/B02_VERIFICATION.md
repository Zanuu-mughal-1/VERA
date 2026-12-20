# VERA B02 Synthetic Seeding, Retention Cleanup & Verification Gate (`B02-T8`)

Reference guide for the idempotent multi-workspace synthetic seeder (`scripts/seed_b02_synthetic.py`), retention pruning CLI (`scripts/cleanup_b02.py`), and end-to-end verification suite (`tests/test_b02_seeder.py`).

> **Strict Safety Invariant**: Never execute `scripts/seed_b02_synthetic.py` against a production database. Default execution strictly targets `*_test` via `TEST_DATABASE_ADMIN_URL` and `TEST_DATABASE_URL`, with zero silent credential fallback.

---

## 1. Idempotent Synthetic Multi-Workspace Seeder (`scripts/seed_b02_synthetic.py`)

### Target Selection & Fail-Closed Guards
- **Default (`--target test`)**:
  - Reads **only** `TEST_DATABASE_ADMIN_URL` (`vera_test_admin` -> `SET LOCAL ROLE vera_test_owner`) and `TEST_DATABASE_URL` (`vera_app`).
  - Rejects missing/malformed URLs, non-`_test` database names (`^.*_test$`), mismatched admin/app database names, or aliasing with `DATABASE_URL` / `DATABASE_ADMIN_URL` / `DATABASE_MIGRATION_URL`.
  - Verifies on live connections that `current_database()` ends in `_test`, `rolsuper = false`, `rolbypassrls = false`, and `vera_app` holds schema `USAGE` from migration `0002`.
- **Explicit Development (`--target dev`)**:
  - Permitted **only** when `--target dev` is passed explicitly.
  - Reads **only** `DATABASE_ADMIN_URL` (`vera_operator`, `NOINHERIT`, zero `vera_admin` membership) and `DATABASE_URL` (`vera_app`).
  - Rejects any database name not strictly equal to `vera_dev`.

### Seeded Topology (Zero Real PII, Synthetic Only)
Creates two isolated workspaces (`<prefix>-alpha` and `<prefix>-beta`) with synthetic `@synthetic.vera.invalid` accounts:
- **Workspace Alpha**: `owner`, `admin` (deliberately **without** a `job_grant` on restricted Job A1 to verify `T01` `404`/0-row non-disclosure), `recruiter`, `hiring_manager`, `interviewer`, and `viewer`.
  - **Job A1** (`is_restricted = true`): `v1` `'approved'`, `v2` `'draft'`, `job_grants` (`can_export=true` and `can_export=false`), plus a `partial` `evaluation_run` (`total_reviewed = 2`, plus 1 `needs_attention` row for `F07`).
  - **Job A2** (`is_restricted = false`): `v1` `'approved'`, `completed` `evaluation_run`.
  - **Multi-Job Durable Candidate**: `CAND-001` (`<prefix>-CAND-001`) applies to both Job A1 and Job A2 under the same `candidate_id` with two independent `application_id`s.
- **Workspace Beta**: `owner` and `viewer`, plus restricted **Job B1** (`v1` `'approved'`, `v2` `'draft'`, `completed` `evaluation_run`).

### Repeatability & CLI Usage
Repeated invocations reuse existing workspaces, users, memberships, jobs, approved/draft versions, grants, candidates, applications, and completed runs/tasks without creating duplicates (`created=0` on rerun) or leaving partially finished runs stalled.

```powershell
# Isolated _test database (default)
.\.venv\Scripts\python.exe scripts\seed_b02_synthetic.py --prefix b02-synth --password-env VERA_SYNTH_PASSWORD

# Explicit local development database (exact vera_dev only)
.\.venv\Scripts\python.exe scripts\seed_b02_synthetic.py --target dev --prefix dev-synth --password-env VERA_SYNTH_PASSWORD
```

---

## 2. Retention Cleanup CLI (`scripts/cleanup_b02.py`)

Prunes expired or revoked sessions (`> 30` days by default) and stale login-attempt buckets (`> 7` days by default) through `vera_security.auth_prune_expired(p_session_days, p_attempt_days)` without touching active sessions, `audit_logs`, or domain tables:


- Default (`--target test`) requires `TEST_DATABASE_ADMIN_URL` on a PostgreSQL URL targeting a `^.*_test$` DB (`vera_test_admin`). Rejects SQLite, MySQL, and other non-PostgreSQL URL schemes.

- Explicit `--target dev` requires `DATABASE_ADMIN_URL` on exact `vera_dev` (`vera_operator`).
- Records `retention.cleanup.completed` (or `retention.cleanup.failed`) in `public.audit_logs` using allowlisted non-PII metadata.

```powershell
.\.venv\Scripts\python.exe scripts\cleanup_b02.py --target test --session-days 30 --attempt-days 7
```

---

## 3. Release Verification Gate (`tests/test_b02_seeder.py`)

Covers all B02 verification criteria:
1. **Safety & Target Guards**: Rejects missing credentials, production names, `postgres`, non-`_test` URLs on test mode, non-`vera_dev` URLs on `--target dev`, silent fallbacks, and `< 1` retention days.
2. **Seeder Idempotency & Multi-Workspace RLS (`T01`)**: Runs against `vera_test` with `NOSUPERUSER` `vera_test_admin` and `vera_app`; verifies cross-workspace `SELECT`/`UPDATE`/`DELETE`/`INSERT` blocking, restricted-job non-disclosure for ungranted workspace `admin`, role/export enforcement (`403`/`404`/`409`), and retention cleanup.
3. **Worker Recovery (`T06`) & Live Revocation (`T07`)**: Submits multipart uploads through `/api/v1/jobs/{id}/runs`, simulates worker lease claim + crash + restart recovery via `clock_timestamp()` and `run_next_queued_task`, asserts `StaleLeaseError` on stale worker commit, tests `_READ_CACHE` eviction/restart + `permission_revision` invalidation (`403`) and secret rotation (`401`).
4. **B01 Integrity (`T02`) & RAG Exclusion**: Verifies `git diff HEAD` on protected B01 modules is empty, legacy B01 routes + `_RUN_CACHE` remain intact, and zero `pgvector`/embedding/vector-table/`Ask VERA` artifacts exist in `requirements.txt`, `app/`, `alembic/`, or `scripts/`.

> **Database Safety Warning:** The full test suite includes schema tests that may drop and recreate database objects through Alembic migrations. Run the full suite only when all configured database URLs point to a disposable test database (`vera_test`). Never run it against `vera_dev` or production.

### Verification Commands

```powershell
.\.venv\Scripts\python.exe -m py_compile scripts\seed_b02_synthetic.py scripts\cleanup_b02.py tests\test_b02_seeder.py
.\.venv\Scripts\python.exe -m pytest -m "not pg" tests/test_b02_seeder.py -q
.\.venv\Scripts\python.exe -m pytest -m pg tests/test_b02_seeder.py -q
.\.venv\Scripts\python.exe -m pytest -m b01 -q
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest -m pg -q
```
