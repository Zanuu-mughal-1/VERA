# VERA B03 Data Foundation (`0003_b03_data_foundation`)

Technical reference for VERA's B03 Data Foundation: durable source identity, restricted immutable original storage, pre-indexing PII redaction, section-aware passage chunking, exact location mapping, idempotent reindexing, and immediate revocation with lease-fenced purge (`T04`, `T07`).

> **Scope Boundary**: B03 implements ingestion, redaction, chunking, location mapping, immutable storage, and purge only. Lexical/vector search & `pgvector` indexing (`B04`), **Ask VERA** claim verification & `/citations/` (`B05`), frontend workflows (`B06`), and production rollout (`B07`) remain decoupled and excluded. B01 scoring, ranking, pipelines, and legacy exports are untouched.

---

## 1. Relational Schema (`alembic/versions/0003_b03_data_foundation.py`)

Extends B02 (`0002_security_rls_and_functions`) with zero extra DBA superuser scripts (`vera_security` DBA function set remains unmodified; `0003` runs strictly via `vera_migrator` -> `SET ROLE vera_admin` on dev/prod or `vera_test_admin` -> `SET ROLE vera_test_owner` on `^.*_test$`):

1. **`public.sources`**:
   - Durable `source_id` bound via composite FK `(workspace_id, job_id, application_id)` to `public.applications(workspace_id, job_id, id)`.
   - Uniqueness `(workspace_id, application_id, kind, source_key)`; tracks `current_version`, `status` (`'active' | 'withdrawn' | 'revoked' | 'purged'`), `is_withdrawn`, `revoked_at`, `purged_at`.
   - `AFTER UPDATE OF status, is_withdrawn` fires `vera_security.trg_bump_permission_revision()` so revocation immediately increments `workspaces.permission_revision` and invalidates cached reads.
2. **`public.source_versions`**:
   - Immutable versioned capture (`version >= 1`, `content_sha256`, `object_key`, `byte_size`, `mime_type`, optional `origin_ref_hmac`, `captured_at`, `retention_until`, `extraction_version`, `redaction_version`, `chunking_version`, `processing_state`, `error_code`, `page_count`, canonical `redacted_text`, `redacted_text_sha256`, `location_map_json`, `source_metadata_json`).
   - `UNIQUE (workspace_id, source_id, content_sha256)` guarantees identical content re-registration reuses the existing version idempotently without creating duplicates.
   - Trigger `public.prevent_source_version_mutation()` seals prepared/chunked versions against content/hash/object tampering while permitting explicit transition to `'purged'` (which scrubs `redacted_text`, `redacted_text_sha256`, `object_key`, `location_map_json`, and `source_metadata_json`).
3. **`public.source_passages`**:
   - Section-aware redacted passages with durable `passage_id`, `chunking_version`, `passage_index`, `section_kind`, `section_title`, `heading_path`, `redacted_text`, `text_sha256`, half-open character spans `[char_start, char_end)` (`char_end > char_start`), `page_number`/`page_start`/`page_end` (PDF only — never fabricated for DOCX/external), `paragraph_start`/`paragraph_end`, and `locator_json`.
   - `UNIQUE (workspace_id, source_version_id, chunking_version, passage_index)` and `(..., char_start, char_end)` prevent duplicate passages on reindexing.
4. **`public.source_purge_tasks`**:
   - Idempotent (`UNIQUE (workspace_id, source_id, idempotency_key)`) purge queue using `pg_catalog.clock_timestamp()`, `FOR UPDATE SKIP LOCKED`, monotonic `lease_generation`, UUID `claim_token`, and purge counts (`purged_objects_count`, `purged_passages_count`, `purged_versions_count`).

### RLS & Privilege Hardening
- `REVOKE ALL FROM PUBLIC, vera_operator, vera_security_owner, vera_rls_reader` on all 4 B03 tables.
- `vera_app` has `SELECT, INSERT, UPDATE` on `sources`, `source_versions`, `source_purge_tasks` (no `DELETE`) and `SELECT, INSERT, DELETE` on `source_passages`.
- `ENABLE` + `FORCE ROW LEVEL SECURITY` on all 4 tables enforcing `vera_security.is_job_accessible(workspace_id, job_id)`.
- `public.source_passages` `SELECT` RLS additionally requires `s.status = 'active' AND s.is_withdrawn IS FALSE`, blocking reads immediately upon revocation even before async purge finishes.

---

## 2. Restricted Immutable Storage & Preparation Modules

- **`app/storage/object_store.py`**: Stores original payloads outside `frontend/` (`VERA_SOURCE_STORAGE_ROOT`, default `out/b03_sources/<workspace_id>/<source_id>/v<N>_<sha16>.<ext>`) with write-once immutability (`SourceImmutabilityError` on mismatched overwrite), SHA-256 read verification, strict path/symlink containment, `0o700`/`0o600` POSIX permissions, and idempotent object deletion. Raw filesystem paths (`object_key`) are never exposed via `/api/v1/` responses.
- **`app/retrieval/prep.py`**:
  - **PDF**: Extracts pages via `pymupdf`, marks `< 200` non-whitespace char scans as `needs_attention` (`insufficient_extracted_text`), strips PII metadata, redacts names/emails/phones/addresses/DOB/pronouns and `mailto:`/URL secret query params segment-by-segment BEFORE joining, preserving date ranges (e.g., `2022-01`), and records page-to-char boundary spans.
  - **DOCX**: Preserves `Heading 1`/`2` hierarchy (`heading_path`) and paragraph spans while leaving `page_count` and passage `page_number` `NULL` (never invented).
  - **External (`github`, `portfolio`, `linkedin`, `other_external`)**: Redacts JSON/text snapshots prior to assembly and flags prompt-injection patterns in non-PII `source_metadata_json`.
- **`app/retrieval/chunker.py`**: Splits by cohesive sections (`experience`, `project`, `education`, `skills`, `external_summary`), keeps bullets/dates intact, splits oversized sections at ~350 tokens with ~50-token line-aligned overlap, and guarantees `canonical_redacted_text[char_start:char_end] == passage.redacted_text` for `T04` round-trip verification.

---

## 3. Versioned API Endpoints (`/api/v1`)

| Method & Path | Role & Security Contract |
|---|---|
| `POST /api/v1/applications/{id}/sources` | Session + CSRF + `permission_revision` + job writer grant (`404` ungranted restricted, `403` viewer/interviewer, `409` if revoked/purged); returns `201` new / `200` idempotent duplicate. |
| `GET /api/v1/applications/{id}/sources` | Session + job access check; lists active non-revoked sources (`404` otherwise). |
| `GET /api/v1/sources/{id}` | Session + job access + live `permission_revision`; returns metadata/versions/locators (never `object_key`), `404` if revoked/purged. |
| `GET /api/v1/sources/{id}/versions/{v}/passages` | Returns redacted passages & optional `?highlight_start=&highlight_end=` `T04` span verification; `404` immediately on revocation. |
| `POST /api/v1/sources/{id}/versions/{v}/reindex` | Session + CSRF + writer grant; idempotently re-runs chunking without creating duplicate versions or passages. |
| `DELETE /api/v1/sources/{id}` | Session + CSRF + writer grant; immediately sets `status='revoked'`, bumps `permission_revision`, queues idempotent `source_purge_tasks`, returns `202 Accepted`. |
| `GET /api/v1/source-purge-tasks/{id}` | Polls purge state (`queued`, `claimed`, `completed`, `failed`) and purge counts. |

---

## 4. Operational Rollback & Backup-Restore Safety

- **Test/Dev Migration Rollback (`^.*_test$` or `vera_dev` only)**:
  1. Disable/revert B03 `/api/v1` routes in code.
  2. Run `.\.venv\Scripts\python.exe -m alembic -x target=test downgrade 0002_security_rls_and_functions` (or `DATABASE_MIGRATION_URL` for `vera_dev`).
  3. Remove unreferenced objects under `VERA_SOURCE_STORAGE_ROOT`.
- **Production Backup/Restore Rule**: Never drop production source tombstones (`sources.status = 'purged'`). If restoring a database or object-store backup, replay `source_purge_tasks` / purge tombstone IDs against the restored object store BEFORE re-enabling runtime traffic so deleted sources cannot revive (`T07`).
