# Recruiting and operations

New Linux development installations include the recruiting schema. For an existing local installation run `bash scripts/vera-local.sh upgrade-recruiting` once, then start the updated server and workers. Other databases need core revision 0003 or later. A DBA must set `vera.recruiting_allow_db` to the exact target database name and run `scripts/dba_recruiting.sql`. The script is transactional. Back up the database before deployment.

## Workspace use

Open a job and select **Recruiting activity and reports**. The page shows stage totals and recent intake and stage changes. Select **Review and schedule** on an application to preselect it in forms. The record filter searches the latest 500 returned records. Use candidate references and avoid unnecessary personal information in free text.

- Candidate lists group applications by a saved list name. Enter that name in the filter to find members. Reviews and notes are shared with authorized job writers.
- The recruiting assistant looks up current redacted evidence by phrase or shows live stage totals for `/pipeline`. Only the request is stored in private history. Refreshing a lookup rechecks job access and source visibility. It does not run a language model or search external networks.
- A manager can publish a career page with approved public copy and an HTTPS employer application link. First approve the job and make it visible to the workspace under Manage job. This expands access to its applications. The public page shows only the approved title, description and application link. Closing, restricting or changing the job version hides the page. Unpublish to retire the link permanently.
- Interviews and calls reserve local slots for the signed-in host and the application. Adjacent slots are allowed. Scheduling checks the local database only. Recording defaults to off. A manager can load a recording through VERA only after explicit consent and confirmed completion. Revoking VERA access does not delete a provider copy.
- Email and offers require review, approval and separate confirmation. A draft does not contact a candidate. Confirming a connected service can incur charges. A failed delivery can be retried explicitly. Resolve unknown outcomes with the provider before any other attempt.
- Pipeline snapshots store actual totals and a transition count. The current stage CSV requires the job export grant. Activity history shows the latest 500 application events.
- Operations shows recent worker polls, personal updates, preferences, administrative events and subscription drafts. The manual retention action permanently deletes expired accessible notes, reviews and the acting administrator’s private searches. It does not purge other accounts’ private history, source documents or provider copies.

## Evaluation queue

A recent worker poll lasts 90 seconds and does not guarantee capacity. Paid submissions use one claim attempt to avoid automatic reprocessing after an uncertain charge. The worker rechecks the approved job version. Only an unclaimed queued review can be cancelled. The task records `cancelled_by_user` and staged files are cleaned up on a best-effort basis. A retry starts a new submission with fresh uploads and explicit cost confirmation. Check previous charges first. Keep paid evaluation disabled until spending controls are in place.

## Provider contract

No vendor accounts or gateway service are bundled. Integration controls are enabled per workspace only when the corresponding server configuration exists. For each of EMAIL, CALENDAR, TELEPHONY, BILLING and PAYOUT, use the following environment variable pattern.

```text
VERA_EMAIL_GATEWAY=https://gateway.example.org/email
VERA_EMAIL_SECRET=
VERA_EMAIL_WORKSPACES=
```

Supply a separate server secret of at least 32 characters per channel and a comma-separated list of approved workspace UUIDs without spaces. Configure a trusted HTTPS gateway implementing the contract below. Keep credentials outside source control.

1. VERA posts JSON with workspace_id, record_id, revision, actor, kind, operation, starts_at, ends_at and details. The operation is send or withdraw. Deduplicate against the Idempotency-Key header, formed from record ID and operation. The gateway must bind each workspace to its own provider account, validate plan, currency and reward limits, respect recording consent and refuse unsupported requests. Return 200, 201 or 202 for accepted requests. Report the outcome asynchronously after the response.
2. Both directions use X-Vera-Time in Unix seconds and X-Vera-Signature containing lowercase hexadecimal HMAC-SHA256 over the timestamp, a period and the exact body bytes. VERA accepts a five-minute time window. Redeliver a callback with a fresh timestamp if it fails.
3. POST signed JSON to `/integrations/events`. Echo workspace_id, actor, record_id, kind, operation and integer revision. Include a unique receipt and outcome. Email accepts delivered, calendar booked, telephony completed, billing active and payout paid. Withdrawals accept cancelled. Use failed only for a confirmed failure. A request timeout remains unknown pending reconciliation. Revoked dispatcher access requires operator reconciliation.
4. For billing and payout success, VERA sends a signed request containing workspace_id and receipt to the gateway’s `/receipts` suffix. Return signed JSON with matching event identifiers, revision, operation, outcome and plan or exact amount, currency and referral. The gateway must retrieve authoritative provider data.
5. For an authorized recording request the telephony gateway receives a signed POST to its `/recording` suffix with workspace_id, record_id and receipt. Return audio/mpeg, audio/ogg or audio/wav up to 32 MiB, or an error when unavailable.

Sandbox delivery, provider-side conflict handling, receipt reconciliation and paid evaluation remain unverified. No external service should be treated as operational until its sandbox checks pass.
