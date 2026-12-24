# VERA delivery plan

Read [specification](SPEC.md), [architecture](../docs/production/ARCHITECTURE.md), [environment](../docs/production/STACK.md) and [control inventory](../docs/production/controls.csv). All waves remain open until verified. Proposed paths for new modules and tests are implementation targets. Use isolated fixtures for tests, never customer data. Each wave adds failing tests for the expected outcomes before implementing handlers.

## Current progress

The [local launcher](../docs/production/LOCAL.md) supports self-service first workspace requests, isolated provisioning, manual candidate references and stage changes. Provisioning activates the requesting session in the owner transaction. Registered accounts can accept single-use, seven-day invitations. Candidate reference search respects job visibility. Local operator-assisted account recovery and invitation withdrawal are implemented. Phase 1 and 2 browser coverage is partial. Paid quotas, full activity history and remote services remain open. See [verification](../docs/production/VERIFICATION.md).

## 1. Establish a reproducible environment and remove simulated entry points

1. Reproduce the PDF digest failure in tests/test_baseline_regression.py and logging failures in tests/test_evaluation_worker.py. Establish provenance before changing fixtures. Provision separate core and registration migrations, private uploads, session secrets and worker health checks. Test a cold start and restart.
2. Make the website the main entry, retire the demo switch and browser database from Frontend Web/workspace.html. Update public links and generated menus. Preserve existing supported URLs and catalogue every displaced feature below.
3. Use scripts/audit_frontend.py and browser tests in tests/test_site_navigation.py to check all pages and dynamically rendered controls at desktop and mobile widths. Assert real outcomes, accessible names and keyboard navigation.

Gate — run `python -m pytest -m 'not pg' -q` and `python scripts/audit_frontend.py`. Require no simulated entry points or unexplained baseline failures. Record skipped browser coverage separately.

## 2. Connect identities and workspace access after 1

1. Wire Frontend Web/sign-up.html and account.js to registration. Handle duplicates, limits, password rules, expired sessions, logout, recovery and unavailable services. Never store credentials in browser storage.
2. Add workspace creation and invitation acceptance in app/api/v1.py and the corresponding migration. Create workspace, owner membership, audit event and active session atomically. Bind invitations to the recipient, expiry and one use. Connect team permissions and job grants to live.js.
3. Verify a fresh account reaches an empty workspace, can invite a second account and cannot read a third workspace. Exercise stale revisions, role changes and revocation with two browsers.

Gate — `python -m pytest tests/test_basic_registration_api.py tests/test_b02_auth.py tests/test_workspace_onboarding.py -q` plus the PostgreSQL suite.

## 3. Control AI availability and spend after 1, before enabling any paid key

1. Add a shared resolver in app/llm/availability.py for frontend/web_app.py, app/api/v1.py and the worker. A configured, eligible provider uses its server-approved model. With one key, auto-select it. With two keys, require an explicit selection. With none, offer the local adapter contract below. Reject unknown providers, fake embeddings and client overrides. Recheck before inference.
2. Require authentication, role checks, explicit submission and disclosure of outbound data. Reserve a per-workspace budget atomically before enqueueing. Cap input, generated tokens, retries and concurrent runs. Deduplicate repeated submits and reconcile actual usage. Never bill for page loads or automatic retries after ambiguous responses.
3. Test zero keys, one key, two keys, missing selected key, disabled account, invalid credentials, budget exhaustion, timeout and duplicate jobs with provider spies. Keep manual job management, candidate records, document parsing and previous exports available without inference.

Gate — `python -m pytest tests/test_ai_availability.py tests/test_ai_budget.py -q`. Require zero outbound calls for unavailable or denied requests. Paid smoke testing needs a configured test workspace and spending limit.

### Teammate handoff

Implement local inference behind the same task interface as the hosted client. Inputs include task type, validated structured input, authorized evidence references, output schema and request ID. Return validated structured results with provider, model, usage and evidence references or a typed failure. Until then return AI_UNAVAILABLE before uploading or queuing AI work. Keep embedding capability separate. On cloud errors report the failure without silently changing providers. Do not fabricate scores or recommendations. Require human confirmation of hiring decisions.

## 4. Complete the recruiting workflow after 2 and 3

1. Validate jobs, revisions, publishing, approvals, grants, manual candidate intake, deduplication and pipeline stage history in app/api/v1.py and Frontend Web/workspace/live.js. Preserve an independent manual intake path when grading is unavailable.
2. Connect resume uploads to worker health, queue status, cancellation, retry and results. Test job version consistency, evidence citations, source upload, passage paging, reindex, deletion and purge completion. Verify CSV and Excel values against the same authorized run.
3. Converge the legacy analyzer and quick review onto the protected flow. Remove sample submissions and isolate results by workspace. Test reload, multi-tab edits, worker failure, oversized files and revoked access.

Gate — `python -m pytest -m pg -q` on a disposable database and `python -m pytest -q tests/*browser_e2e.py` with browser dependencies. A skipped test is an open item.

## 5. Replace each browser-only module after 4

1. Replace workspace/recruiting.js and hiring.js simulations with workspace-scoped sourcing, review, candidate lists, career publishing, referral attribution and offer approval records. Use real applications and stage transitions. Require manual approval before outreach or offers.
2. Replace workspace/interviews.js and calls.js with scheduling, conflict checks, cancellations, notes, consent and recording access controls. Wire email, calendar and calls through provider adapters with delivery status, webhook verification and idempotent retries. Verify delivery in sandbox accounts.
3. Replace workspace/operations.js simulations with saved reports computed from persisted events, real exports, assistant history and permission-filtered knowledge retrieval, settings, audit, retention, notifications, subscriptions, referral rewards and billing. Validate billing and payout events against provider records. Keep local inference deferred.

Gate — `python -m pytest tests/test_recruiting_flows.py tests/test_provider_events.py tests/test_operations.py -q`. For each module require a persisted result after reload, an unauthorized case and a failed-service case. A disabled integration remains unfinished.

## 6. Public website and release after 5

1. Check Frontend Web/app.js, navigation.js, alden.js and every inventory row. Replace scripted results with live actions. Confirm support submissions, meeting bookings, career applications, referral links, pricing, downloads, legal links, mobile menus and outbound destinations. Require real confirmations or a clear prerequisite. Do not claim a booking, download or payment that did not occur.
2. Test every control as guest, new user, member and administrator as applicable. Capture request, response, persisted effect and screenshots. Include empty, invalid, denied, disconnected, retry and successful states. Verify tenant isolation, export access and deletion after restart.
3. Run the entire suite and a staging smoke test. Record migrations, backup restoration, rollback, alerting and costs. Release only with zero unverified visible actions, zero fabricated data, zero unexpected charges and no unexplained failures or skips.

Gate — `python -m pytest -q`, `python scripts/audit_frontend.py` and browser evidence for each control. External dependencies include approved delivery, scheduling, telephony, billing and hosting accounts. Their credentials stay server-side.

## Phase 4 and 5 implementation checkpoint

See the [recruiting and operations guide](../docs/production/RECRUITING.md) and [verification evidence](../docs/production/VERIFICATION.md). Local job activity, scheduling, publication, queue controls, reporting and provider request handling are implemented. The release gates remain open for full regression coverage, paid worker checks and external integrations.
