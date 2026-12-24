# Local phase 1 and 2 checkpoint

A fresh local installation retained workspace selection and session across a restart. Operator-assisted recovery invalidated the earlier session. Sign-in with the replacement password and logout succeeded.

- The non-PostgreSQL run passed 353 tests. Four Playwright modules skipped. The 30 PostgreSQL tests were excluded from that command.
- Isolated database runs passed 14 core, eight vector and seven registration and onboarding tests. The two-browser access test remains unverified because Chromium installation failed during download.
- The static inventory covers 225 pages and 8,162 controls. Firefox inspected 450 desktop and mobile views with 15,938 visible control observations and 1,174 menu checks. No navigation issues were reported. These checks do not prove every business action or external integration.

## Former workspace menu

Legacy demo links open the authenticated workspace. Use these destinations for the corresponding tasks.

| Former destination | Current local path or limitation |
| --- | --- |
| Home, Jobs, Templates | Jobs and job creation. See operations for template management. |
| Sourcing, Candidates | Reference search and job applications. External discovery is deferred. |
| Review, Screening, Alden | Select a job to review applications and evaluation availability. |
| Interviews, Calls | Recruiting activity and local scheduling. Provider calls require integration. |
| Reports | Job activity, pipeline snapshots and permitted exports. |
| Outreach, Offers | Draft and approve in recruiting. Delivery needs a configured service. |
| Assistant, Knowledge | Evidence lookup and authorized sources. |
| Referrals | Local referral records. Payouts require a provider. |
| Team, Settings | Team, job grants and workspace operations. |

## Earlier implementation evidence

### First implementation pass

These checks used local source based on a529e84. No production installation or GitHub push was performed.

## What changed

- Flask redirects the root to the website. The old guest analyzer endpoints return 410 outside the Flask test harness. Use a signed-in workspace for live evaluations. Browser sample data was left untouched and has no path into workspace records.
- Registration calls the account API. New users can share their ID with an administrator who can add them under Team. The existing membership requirement remains. The updated registration installer must run on the target database. See [registration](../SIGNUP_REGISTRATION.md).
- The source page searches visible workspace job titles. It cannot search external candidates. The meeting page links to the public HTTPS calendar specified by VERA_BOOKING_URL. It does not confirm appointments locally. Alden shows actual evaluation configuration and describes planned features.
- Paid submissions require the server-selected model and provider plus explicit confirmation. The worker rejects changed configuration. No credentials were supplied and no paid inference was attempted. Availability checks do not validate provider credentials or establish a spending limit.

## Evidence

| Check | Result |
| --- | --- |
| Non-PostgreSQL pytest suite | 344 passed. Four Playwright test modules skipped in the project environment. |
| PostgreSQL 18, isolated registration database at revision 0002a plus registration migration | Five passed, including persistence, rollback, grants and rate limits |
| Separate core database through revision 0003 | 14 passed, with vector tests run separately |
| Core database upgraded to 0005 with pgvector | Eight vector and security tests passed |
| Headless Firefox using Flask and PostgreSQL | Registration, new-user access state, logout, login and legacy demo URL normalization verified |
| Headless Firefox public routes | Verified missing calendar, signed-out search, missing AI provider, home, signup and support pages |
| Static audit | 224 pages. No remaining direct sample workspace links or missing local file targets. This excludes runtime controls, external links and fragment validity. |

The worker log failures came from migration logging configuration disabling existing loggers. The eight résumé files have correct PDF offsets with LF. Converting line endings in memory reproduces every historical digest. Neither the fixtures nor recorded hashes were rewritten.

## Release blockers

The separate Linux development launcher supplies local database and auth settings. Production infrastructure still needs configuration. Operator provisioning, worker deployment, real calendar configuration and external service accounts remain necessary. Keep the public site unpublished until sample claims, customer material, legal text, generated interactions and downloads have been reviewed. The [roadmap](../../.gsd/ROADMAP.md) lists the required replacements and tests. Early guardrails and links do not complete those features.


## Workspace onboarding and manual intake

The Linux development launcher now uses a separate, persistent PostgreSQL 18 cluster with pgvector. It was initialized without test accounts and restarted successfully. No production infrastructure was changed.

Firefox and a disposable database verified registration, request submission, operator provisioning, automatic workspace selection, job creation, approval, manual application intake and a stage change that persisted after reload. A database integration test also verifies duplicate intake, CSRF rejection, stale edits and one-workspace eligibility. The latest offline run passed 345 tests with four browser modules skipped. Six existing PostgreSQL API, auth and seeder tests passed again. The new onboarding database test passed separately.

## Workspace access verification, 24 December 2026

**Verdict** — The invitation and membership checks passed locally. Phase 2 remains open for recovery and broader session and browser coverage. No production deployment or paid inference occurred. Both access installers ran against the Linux development database. Functional tests used disposable PostgreSQL databases and generated accounts.

| Acceptance check | Evidence |
| --- | --- |
| First workspace | The originating session selected the workspace before a browser selection request. The previous implementation returned a null workspace in this test. |
| Recipient binding and single use | PostgreSQL integration tests rejected another account and replay with 404, missing CSRF with 403, and duplicate invitation with 409. |
| Expiry and replacement | Two isolated Firefox sessions exercised creation (201), forced expiry in the disposable database, refusal (404), replacement (201) and acceptance (200). See the [recipient view](invitation.png). |
| Effective access | Firefox showed the role change after refresh (PATCH 200) and no workspace after removal (DELETE 200). API tests rejected stale revisions, owner grants, and use of an offer after its sender was removed. |
| Candidate lookup | Firefox found the persisted screened application by lowercase reference. A separate workspace returned zero matches in the database test. |
| Entry points | The sign-in, sourcing and generated menu links to the old sample dashboard were removed. Firefox normalized the legacy URL. The static inventory found 8,149 controls across 224 pages with zero direct demo or missing local links. Runtime behavior requires separate testing. |

The offline run passed 348 tests with four browser modules skipped and 28 PostgreSQL tests deselected. Targeted PostgreSQL runs passed five registration tests and one onboarding test on the signup database and six auth, API and seeder tests on the core database. The registration fixture now accepts the four core versions supported by the installer. This run exercised signup on revision 0003. The Firefox checks used WebDriver BiDi separately from the skipped Playwright modules.

Pending work includes account recovery, full browser automation, paid quotas, external services and the remaining release checks in the [roadmap](../../.gsd/ROADMAP.md). Invitations are delivered inside VERA to registered accounts only.

## Recruiting and operations implementation

The [recruiting guide](RECRUITING.md) describes the local workflow, database installer and external gateway contract. The local development database has the recruiting schema. No live provider was contacted.

- A focused PostgreSQL run passed three tests with `VERA_TEST_RECRUITING=1` on the isolated signup database. The onboarding scenario exercised access denial, saved reviews, approval and stale revisions, unavailable delivery, conflicting appointments, cancellation, reports, lookup, publication and withdrawal, worker polling and queued cancellation. The provider callback check used an isolated HTTP substitute and replayed the signed receipt.
- Firefox created a job and manual application, updated its stage, opened recruiting activity, saved a note and loaded Operations. See the [activity screenshot](recruiting-activity.png). Subsequent recording controls and the assistant refresh action received syntax checks only.
- The full Phase 4 regression matrix, live paid processing, external candidate discovery, provider sandbox delivery, financial reconciliation and end-to-end recording remain open. No production release or external delivery was performed.
