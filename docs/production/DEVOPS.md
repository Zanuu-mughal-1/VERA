# VERA DevOps operations and release gates

This guide records the operational boundary that the repository supports today. It does not select a production host. Configure deployment only after the project owner confirms the provider, environment, budget, data location and operators.

## Current architecture

- Flask serves the website and APIs from `frontend/web_app.py`.
- PostgreSQL stores users, sessions, workspaces, jobs, applications, evaluation tasks and evidence metadata. Core migrations live in `alembic/`; registration has an independent migration history in `alembic_registration/`.
- `scripts/run_evaluation_worker.py` is a separate long-running process. The API and worker must use the same database, workspace scope and durable upload root.
- Restricted source files and queued upload bundles need persistent storage outside public web directories. A process-local upload folder or Flask run cache is not durable across replicas or restarts.
- Provider credentials are optional for local/manual workflows. Paid evaluation needs an explicitly configured provider, a workspace-approved request and operator-controlled spending limits.

## Configuration and secret handling

Use the variable names in `.env.example`. Keep `.env`, database URLs, session keys, rate-limit HMAC keys, provider keys and backup credentials in the selected host's secret store. Give the web process and worker only the credentials they need; migration and DBA credentials must be separate.

For authenticated service use, configure PostgreSQL and distinct random `SESSION_SECRET_KEY` and `RATE_LIMIT_HMAC_KEY` values. Use HTTPS with secure session cookies. Set proxy trust only when the selected ingress is known and its forwarded headers are restricted to that ingress. Never place credentials in workflow files, images, command arguments saved in shell history, or logs.

The repository does not define a production URL, host, network boundary, secret store, certificate setup, database service, object store, or alert destination. These are deployment inputs, not defaults to guess.

## Database change procedure

1. Test the exact migration chain against a disposable PostgreSQL database with the required extensions and least-privilege roles.
2. Take and verify a database backup before applying a production migration. Back up the private file store at a consistent point as well; metadata without source objects (or objects without metadata) can leave evidence unusable.
3. Apply core migrations with the documented `DATABASE_MIGRATION_URL` role and target checks. Apply the registration Alembic history separately. Run required DBA scripts as a DBA, never as the web application.
4. Verify Alembic revisions, authentication, workspace isolation, application submission, exports and source reads before enabling traffic.
5. Do not assume downgrade is a safe rollback. Several security migrations have explicit preconditions and some data changes are irreversible. For an incompatible release, restore the verified database and matching file-store backup into a controlled recovery environment or ship a reviewed forward fix.

Follow [B02 API operations](../B02_API.md), [registration setup](../SIGNUP_REGISTRATION.md) and [retrieval setup](../B04_RETRIEVAL.md) for the exact scripts and role requirements.

## Web and worker operations

Run the web service and worker as separate supervised processes. Set restart-on-failure, graceful termination and bounded resource limits in the eventual process manager. Keep both processes on the same release and database schema. Give the worker access only to its authorized workspace and the matching private upload root.

The worker emits structured lifecycle events such as `worker.started`, `worker.task_processed`, `worker.task_error` and `worker.integrity_error`. Route those logs to a protected central log system, alert on sustained task errors and queue age, and retain enough identifiers to diagnose retries without logging SQL URLs, provider keys, candidate content or resume text.

The current application does not expose a documented liveness/readiness endpoint or a production metrics/alerting integration. A deployment must add and verify checks for web process health, database connectivity, migration compatibility, worker heartbeat/queue age, private storage access and disk capacity before it can claim operational readiness. Do not use a page-load response as proof that the worker or database is ready.

## Backup and recovery

No production backup or restore automation is present in this repository. Before deployment, choose encrypted backup storage, retention, recovery objectives and an operator owner. Back up PostgreSQL and private source/upload storage, protect and rotate backup credentials, and test a restore into an isolated environment. Record the restored migration revisions and verify that a stored document can still be read through the authorized application path. A successful backup command without a restore exercise is not recovery evidence.

## CI and release checks

GitHub Actions has separate offline, browser, PostgreSQL, and dependency-audit jobs. The browser job runs fixture-backed Chromium journeys and the public-site Firefox/WebDriver BiDi check. The PostgreSQL job provisions a disposable pgvector service, applies core migrations, then configures a separate registration/onboarding database for registration, operator, recovery, recruiting and browser integration tests. Workflow permissions remain read-only unless a job has a documented need for more access.

Before release, require:

- a clean full offline suite with no unexplained failures or skips;
- PostgreSQL tests against the supported migration heads, including registration, RLS, worker, storage and retrieval paths;
- dependency vulnerability review with every unresolved finding assigned and dispositioned;
- browser verification of implemented user journeys and access boundaries;
- staging checks against the selected host, secret store, TLS, storage and worker supervision;
- a verified backup restore and a documented forward-fix or restore procedure;
- an explicit rollback/recovery owner and monitored alerts.

## Current blockers

- No production hosting provider or staging environment has been identified, so deployment, approvals, health probes and automated rollback cannot be configured safely.
- No production credentials, provider sandbox keys, database, persistent object store, backup target or monitoring destination were supplied.
- The local non-PostgreSQL run has four existing failures. See [verification evidence](VERIFICATION.md) and coordinate fixes with the feature owners; do not hide them in CI.
- `pip-audit` reports `pillow 13.0.0` (`CVE-2026-137940`) with no fix version. Pillow is pulled in by `reportlab`, which is used by `scripts/generate_resumes.py`; no application module imports Pillow or ReportLab. The advisory concerns a crash in Pillow `ImageMath` for crafted mode-I TIFF input, not a demonstrated VERA call path. Keep the audit finding visible until a patched dependency or approved dependency-boundary change is verified.
- The browser, PostgreSQL and onboarding CI jobs have not run on this branch. The current Windows environment lacks Node, Firefox, Playwright, Docker and PostgreSQL, so their runtime setup remains unverified locally.
