# VERA B02 Versioned Workspace API (`/api/v1`)

Versioned, workspace-isolated backend API (`app/api/v1.py`, `app/services/run_uploads.py`, `app/auth/__init__.py`) backed by Minimal Pilot Auth, PostgreSQL `FORCE ROW LEVEL SECURITY`, and B02-T6 persistence. The website opens at `/web/`. Standalone evaluation, sample and process-cache export routes return HTTP 410 outside the offline test harness.

---

## 1. Authentication Flow, Cookies & CSRF

- [Registration](SIGNUP_REGISTRATION.md) creates a user and session. Operators still provision initial workspaces and membership.
- **Fail-Closed Runtime Config (`503 AUTH_UNAVAILABLE`)**: Missing `DATABASE_URL` or weak/missing/placeholder/duplicate `SESSION_SECRET_KEY` / `RATE_LIMIT_HMAC_KEY` fail closed with HTTP `503` across all `/api/v1/*` routes.
- **Session Cookie (`vera_session`)**:
  - Issued as a 256-bit CSPRNG opaque token stored in `vera_security.user_sessions` as `HMAC-SHA256(key=SESSION_SECRET_KEY, msg=token)`.
  - Attributes: `HttpOnly=True`, `Secure=True` in production (`SESSION_COOKIE_SECURE`, defaults `True`), `SameSite=Lax`, `Path=/`, `Max-Age=28800` (8 hours).
  - Rotating `SESSION_SECRET_KEY` immediately invalidates previously issued cookies (`401 UNAUTHENTICATED`).
- **CSRF Protection**:
  - Every authenticated mutating `/api/v1/*` request (`POST`, `PUT`, `PATCH`, `DELETE`) requires `X-CSRF-Token` matching the session's CSPRNG token via constant-time `hmac.compare_digest` (`403 CSRF_INVALID` otherwise). Public login, registration and recovery requests are exempt.
  - Spoofed `X-User-Id` headers are ignored; identity derives solely from the verified DB session.

### Auth Endpoints
- `POST /api/v1/auth/recover` accepts `email`, `code` and `password`. The local operator issues a single-use code valid for 15 minutes. Recovery is rate limited and revokes existing sessions. Sign in again after success.
- `POST /api/v1/auth/login` — Authenticates with trusted-proxy HMAC IP/account rate limiting (`429 RATE_LIMITED` + `Retry-After` on lockout; uniform `401 INVALID_CREDENTIALS` on invalid email/password), sets `vera_session`, and returns `user`, `active_workspace_id`, `csrf_token`, and `expires_in`.
- `POST /api/v1/auth/logout` — CSRF-checked; immediately revokes the session row in PostgreSQL (`revoked_at = now()`) and clears the cookie.
- `GET /api/v1/auth/me` — Returns authenticated `user`, `active_workspace_id`, `csrf_token`, `permission_revision`, `workspace_role`, and `expires_at`.
- `POST /api/v1/auth/workspace` — CSRF-checked; verifies active workspace membership (`404 NOT_FOUND` if non-member) before updating `active_workspace_id`.

---

## 2. Workspaces & Membership RBAC

- **Workspace Rank Hierarchy**: `owner (4) > admin (3) > recruiter (2) = hiring_manager (2) > interviewer (1) = viewer (1)`.
- Members cannot modify themselves or create/modify/remove equal or higher ranked roles (`403 FORBIDDEN`); runtime `owner` mutations are denied (`403`), and DB triggers unconditionally protect the last active owner.
- Cross-workspace access attempts return **`404 NOT_FOUND`** before binding `app.current_workspace_id`.
- **Strict JSON Boolean Validation**: All JSON boolean parameters (`is_active`, `is_restricted`, `can_export`, `creator_can_export`) accept only native JSON `true`/`false`. Passing `"false"`, `"true"`, `0`, `1`, or `null` returns `422 VALIDATION_ERROR`.

### Endpoints
- `GET /api/v1/workspaces` — Lists active workspaces and the authenticated account’s unexpired invitations. The response includes `invitations_enabled`.
- `POST /api/v1/workspaces/{ws_id}/invitations` accepts `user_id` and `role`. A successful request creates one seven-day in-app invitation for a registered account. Existing membership or an outstanding invitation returns 409.
- `DELETE /api/v1/workspaces/{ws_id}/invitations/{id}` lets the sender withdraw a pending invitation. The membership list includes `sent_invitations`.
- `POST /api/v1/invitations/{id}/accept` requires the recipient’s authenticated session and CSRF token. Acceptance checks the inviter’s current authority and consumes the invitation, creates membership, selects the workspace and records acceptance atomically. Unavailable, expired and previously used invitations return 404.
- `GET /api/v1/applications?reference=CAND-1042` returns the job ID, title and stage for each matching application visible in the selected workspace.
- `GET /api/v1/workspaces/{ws_id}/memberships` — Lists workspace members (for active members of `ws_id`).
- `POST /api/v1/workspaces/{ws_id}/memberships` — Adds a workspace member (`{"user_id", "role"}`).
- `PATCH /api/v1/workspaces/{ws_id}/memberships/{user_id}` — Updates role or `is_active` (`{"role", "is_active"}`), bumping `permission_revision`.
- `DELETE /api/v1/workspaces/{ws_id}/memberships/{user_id}` — Removes a non-owner subordinate membership.

---

## 3. Jobs, Versioning, Approval & `job_grants`

- New jobs default to `is_restricted = true` and create a `v1` `'draft'` `job_versions` row plus the creator's `job_grants` row.
- **Least-Privilege Creator Self-Grant (`POST /api/v1/jobs`)**:
  - `creator_can_export` defaults to `false` (matching `job_grants.can_export DEFAULT false`).
  - Default `creator_job_role` is `"job_recruiter"` when called by a workspace `recruiter`, and `"hiring_manager"` when called by workspace `hiring_manager`, `admin`, or `owner`.
  - Workspace `recruiter` callers attempting to self-assign `creator_job_role: "hiring_manager"` or `creator_can_export: true` are rejected with `403 FORBIDDEN`.
- **Anti-enumeration**: Restricted jobs (`is_restricted = true`) without an explicit `job_grants` row return **`404 NOT_FOUND`** even for workspace `owner` or `admin`.
- **Writer-role enforcement on `POST /api/v1/jobs/{id}/versions`**: Enforces explicit writer authorization (`job_recruiter` or `hiring_manager` grant on restricted jobs; non-readonly role on open jobs) **before** creating a draft version — `job_viewer` and `interviewer` are denied with `403 FORBIDDEN`.
- **Approval (`POST /api/v1/jobs/{id}/approve`)**: Strictly requires `hiring_manager` `job_grant` (`403` otherwise) and optimistic `expected_version` (`409 CONFLICT` on stale edits). Approved `job_versions` rows are immutable via PostgreSQL trigger.

### Endpoints
- `GET /api/v1/jobs` — Lists accessible jobs in the active workspace.
- `POST /api/v1/jobs` — Creates job + `v1` draft + creator grant (`201`).
- `GET /api/v1/jobs/{id}` — Returns job metadata, versions, and caller's grant (`404` if restricted & ungranted).
- `PATCH /api/v1/jobs/{id}` — Updates metadata (`title`, `status`, `is_restricted`; writer role required).
- `POST /api/v1/jobs/{id}/versions` — Creates next `'draft'` version with optional `expected_version` (`201`, `403` on readonly grants, `409` on stale version).
- `POST /api/v1/jobs/{id}/approve` — Approves `'draft'` version (`hiring_manager` + `expected_version` required).
- `POST /api/v1/jobs/{id}/grants` — Upserts `job_grants` (`job_role` in `job_recruiter | hiring_manager | interviewer | job_viewer`, `can_export` defaulting `false`; `interviewer` always coerced to `can_export=false`), bumping `permission_revision`.
- `DELETE /api/v1/jobs/{id}/grants/{user_id}` — Revokes a user's `job_grants` row, bumping `permission_revision`.

---

## 4. Evaluation Runs, Durable Upload Storage, Pagination, `top_n` & Exports

- **`POST /api/v1/jobs/{id}/runs`** (`202 Accepted`):
  - Accepts `multipart/form-data` with `.pdf` / `.docx` files (`resumes`), max `50` documents per batch, and max `50 MB` total upload size (`413 PAYLOAD_TOO_LARGE` / `422 VALIDATION_ERROR`). Empty files are rejected (`422`).
  - **Duplicate-file rule**: Submitting identical resume bytes (same SHA-256) in a single batch **without** `external_refs` is rejected with `422 VALIDATION_ERROR` to prevent application collisions. Identical files **with** distinct, non-empty `external_refs` create distinct candidate/application records and execute independently. Duplicate or blank `external_refs` within a batch return `422 VALIDATION_ERROR`.
  - Requires an `'approved'` `job_version_id` (`422` if draft) and `idempotency_key`.
  - **Durable Upload Handoff (`app/services/run_uploads.py`)**:
    - For newly created runs (`created=True`), raw upload bytes are written atomically before transaction commit outside the public web root (`VERA_UPLOAD_ROOT`, defaulting to `out/b02_uploads/`) under `<workspace_id>/<run_id>/` using deterministic non-PII filenames (`item_001.pdf`, ...) and an atomic `manifest.json` linking each item to its `application_id` and SHA-256 digest.
    - Storage failures raise `503 BACKEND_ERROR` (`retryable: true`) and roll back the database transaction so no unusable queued task is committed. DB commit failures clean up only the aborted run's directory.
    - Idempotent retries (`created=False`) do not duplicate or overwrite existing stored files; conflicting payloads with the same `idempotency_key` return **`409 CONFLICT`**.
    - Workers running in separate processes or after restarts claim tasks via `claim_next_task()`, load `manifest.json` and `job_versions`, verify path containment, file SHA-256 digests, and `evaluation_runs.request_fingerprint`, execute `app.pipeline.run` inside `scoped_settings(...)`, and remove transient uploaded files only after the lease-fenced commit succeeds.
  - Returns `run_id`, `task_id`, `status`, `created`, `top_n`, and `status_url`.
- **`GET /api/v1/runs/{id}`**:
  - Exposes task status metadata (`task_id`, `state`, `attempts`, `max_attempts`, `last_error_code` — never internal `claim_token` or secrets), run counts (`total_submitted`, `total_reviewed`, `failed_count`), and API-level `top_n` presentation slicing of ranked candidates (`?top_n=1..50` or run's configured `top_n`) without modifying complete B01 rankings in PostgreSQL.
  - Read caching uses `_TerminalOnlyReadCache` so `queued` and `running` runs never populate or hit `_READ_CACHE`; terminal runs (`completed`, `partial`, `failed`) cache keyed on live `(workspace_id, job_id, job_version_id, run_id, permission_revision, user_id, can_export)`.
- **`GET /api/v1/jobs/{id}/applications`**:
  - Keyset cursor pagination (`limit` `1..100`, default `20`; `next_cursor`, `has_more`) ordered deterministically (`created_at DESC, id DESC`).
  - Cursors are integrity-protected with `HMAC-SHA256` and bound to `(workspace_id, job_id, filters)`; tampered, cross-job, or filter-mismatched cursors fail with `422 VALIDATION_ERROR`.
  - Supports filters `stage`, `owner` (UUID), and `status` (`ranked | needs_attention | failed`), always including `needs_attention` and `failed` rows.
- **`GET /api/v1/runs/{id}/export`**:
  - Rechecks live `permission_revision`, `jobs.is_restricted` (`404`), and `can_export = true` (`403` for `can_export=false` or `interviewer`). Returns zero raw resumes, `RawContact`, or verbatim quotes, and applies terminal-only caching.
- **Immediate `permission_revision` invalidation**:
  - Every request evaluates live `permission_revision` and `job_grants` from PostgreSQL (never trusting stale cookies or caches), and passing `X-Expected-Permission-Revision` / `expected_permission_revision` rejects stale revisions with `403 FORBIDDEN`.

---

## 5. Operational Notes & Deployment Requirements

- **Shared Durable Storage**: When API servers and workers run in separate processes or containers, both must point `app.config["VERA_UPLOAD_ROOT"]` (default `out/b02_uploads/`) to the same persistent filesystem mount outside the web root (`frontend/`).
- **Worker Identity under RLS**: Standalone worker invocations (`process_claimed_run_task` / `run_next_queued_task`) connect as `vera_app` and bind RLS context (`app.current_user_id`, `app.current_workspace_id`) for an authorized job member.
- **No Public Web Exposure**: Uploaded files are stored with deterministic `item_NNN.<ext>` names and `0o700`/`0o600` POSIX permissions outside `frontend/static` and `frontend/templates`, and are deleted automatically after terminal worker commit.

### Running the Standalone Evaluation Worker

`POST /api/v1/jobs/{id}/runs` enqueues work in `public.evaluation_tasks` and returns `202 Accepted`; it does not execute queued runs inside the Flask process. Run the standalone worker alongside the web server:

```powershell
python scripts/run_evaluation_worker.py `
  --workspace-id <WORKSPACE_UUID> `
  --actor-user-id <ACTOR_USER_UUID>
```

- **Required identities**: `--workspace-id` and `--actor-user-id` must be valid UUIDs for the target workspace and an authorized job member (bound per transaction for PostgreSQL `FORCE ROW LEVEL SECURITY`).
- **Database configuration**: Reads `DATABASE_URL` via `app.config.get_settings()` and connects with `create_rls_engine()` using the `vera_app` role. Web-session secrets (`SESSION_SECRET_KEY`, `RATE_LIMIT_HMAC_KEY`) are not required for the worker.
- **Polling & options**: Continuously drains eligible queued/expired tasks via `run_next_queued_task()`, waiting `--poll-interval` seconds (default `2`) when idle or after an error. Optional flags: `--worker-id`, `--lease-seconds` (default `60`), `--upload-root` (must match the API server's `VERA_UPLOAD_ROOT`), and `--once` (process at most one task and exit).
- **Safe shutdown**: Send `Ctrl+C` (`SIGINT`) or `SIGTERM`; the worker finishes the current task (if any), disposes its SQLAlchemy engine, and exits cleanly.

---

## 6. Error Envelope

All `/api/v1/*` error responses (`401`, `403`, `404`, `409`, `413`, `422`, `429`, `503`) return `Cache-Control: no-store` and:

```json
{
  "error": {
    "code": "FORBIDDEN",
    "message": "Export permission denied.",
    "retryable": false,
    "trace_id": "tr_0123456789abcdef"
  }
}
```

---

## 7. Frontend Fetch Examples

```javascript
// 1. Login -> sets HttpOnly vera_session cookie and returns csrf_token
const login = await fetch('/api/v1/auth/login', {
  method: 'POST',
  credentials: 'same-origin',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email, password })
}).then(r => r.json());

// 2. Approve draft rubric version (Hiring Manager) with expected_version
const approved = await fetch(`/api/v1/jobs/${jobId}/approve`, {
  method: 'POST',
  credentials: 'same-origin',
  headers: {
    'Content-Type': 'application/json',
    'X-CSRF-Token': login.csrf_token
  },
  body: JSON.stringify({ expected_version: 1, job_version_id: versionId })
}).then(r => r.json());

// 3. Submit idempotent evaluation run -> 202 Accepted
const form = new FormData();
form.append('job_version_id', approved.job_version_id);
form.append('idempotency_key', crypto.randomUUID());
form.append('top_n', '10');
for (const file of fileInput.files) {
  form.append('resumes', file);
}
const submitted = await fetch(`/api/v1/jobs/${jobId}/runs`, {
  method: 'POST',
  credentials: 'same-origin',
  headers: { 'X-CSRF-Token': login.csrf_token },
  body: form
}).then(r => r.json());

// 4. Paginate applications & fetch top_n run results
const appsPage = await fetch(
  `/api/v1/jobs/${jobId}/applications?limit=25&status=needs_attention`,
  { credentials: 'same-origin' }
).then(r => r.json());

const runStatus = await fetch(submitted.status_url, {
  credentials: 'same-origin'
}).then(r => r.json());
```

## Paid evaluations

Read `GET /api/config` for the configured provider and model. The endpoint never returns keys. A configured provider indicates that server credentials are present. The first paid submission can still fail if the credentials are invalid. Never submit automatically.

An authenticated multipart submission to `POST /api/v1/jobs/<id>/runs` requires the displayed `provider`, `model` and `confirm_paid=true` for hosted inference. Keep the same idempotency key when retrying a submission. External enrichment defaults to off. A missing provider returns `503 AI_UNAVAILABLE` for valid input before storage and queueing. The worker checks the configured provider and model again before processing. No local model is included yet.
