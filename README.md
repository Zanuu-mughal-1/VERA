# VERA — Verified Evidence Resume Analyzer

VERA helps recruiters compare résumés with a job description. It ranks candidates,
shows evidence for each requirement, and flags gaps for human review. The recruiter
makes the hiring decision.

The original website lives in [Frontend Web](Frontend%20Web/README.md). Flask serves
it at **`/web/`** alongside the evaluation and workspace APIs. The standalone
analyzer remains available at `/`.

## Run locally

From the repository root, create a virtual environment and install the dependencies.
The sample review works without PostgreSQL, an account, or API keys.

### Linux and macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m flask --app frontend.web_app run --port 8501
```

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app frontend.web_app run --port 8501
```

After installation, Windows users can also run [Run-VERA.cmd](Run-VERA.cmd).
It opens the original website on a free local port. Use the port it prints
in place of `8501` in the links below.

## Try a review with eight sample résumés

1. Open [Quick review](http://127.0.0.1:8501/web/workspace.html#analyze).
2. Select **Load sample job** and check **Use sample résumés if no files are selected**.
3. Keep **Offline · mock** selected and external link checks off.
4. Select **Review résumés**. Expand a candidate to inspect the evidence and gaps.
5. Download the rankings or requirements as CSV, or export JSON or Excel.

For your own review, paste a job description of at least 40 characters or upload
a PDF, DOCX, TXT, or Markdown file. Upload résumés as PDF or DOCX. Flask limits
the entire request to 50 MB.

**Data handling**

Quick review runs outside workspace access controls. Flask
removes temporary uploads after the request and caches up to 12 recent runs in
server memory. Restarting the server clears those results. Use synthetic files
for testing. Cloud providers receive job and résumé content, and enabling link
checks makes external requests.

## Which interface should I use?

| Interface | What it does | Requirements |
|---|---|---|
| [Original website](http://127.0.0.1:8501/web/) | Product pages and entry points for sign-in and review | Flask |
| [Quick review](http://127.0.0.1:8501/web/workspace.html#analyze) | One-time analysis, rankings, evidence, and exports | Flask and the bundled offline provider |
| [Recruiting workspace](http://127.0.0.1:8501/web/sign-in.html) | Sign-in, workspace switching, job management, applications, team listings, and evidence sources | Configured PostgreSQL, session secrets, and a provisioned account |
| [Sample workspace](http://127.0.0.1:8501/web/workspace.html?demo=1) | Explore simulated recruiting workflows with browser-local data | Sample data only |
| [Standalone analyzer](http://127.0.0.1:8501/) | Earlier Flask interface for one-time evaluations | Flask |


Queued evaluation runs submitted via `POST /api/v1/jobs/<id>/runs` require the
standalone worker in addition to the Flask server. See
[docs/B02_API.md](docs/B02_API.md#running-the-standalone-evaluation-worker) for
startup flags and configuration.

The sample workspace stores changes separately in the browser. Its calls,
outreach, interview scheduling, referrals, offers, assistant, and billing screens
are previews. Sample records do not sync to the authenticated workspace.


## Configure backend features

For optional settings, copy [.env.example](.env.example) to `.env` if you do
not already have one. Keep credentials out of Git. Restart Flask after changes.

| Capability | Configuration and behavior |
|---|---|
| Model providers | Offline mode uses local rules. Set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` before selecting that provider. `GITHUB_TOKEN` is optional for GitHub enrichment. |
| Authentication | Configure a migrated PostgreSQL database with `DATABASE_URL`. Set distinct random values for `SESSION_SECRET_KEY` and `RATE_LIMIT_HMAC_KEY`. Session cookies default to secure, so use HTTPS for sign-in. |
| Accounts and roles | An operator creates the first workspace and owner, then provisions users and memberships. Public self-registration is unavailable. |
| Persistent evaluations | A hiring manager approves a job version. An authorized worker processes queued uploads. The API and worker must share the same upload storage. |
| Evidence sources | `VERA_SOURCE_STORAGE_ROOT` controls restricted original-file storage. Keep it outside public web directories. |
| Hybrid retrieval | PostgreSQL full-text search and pgvector are available for shadow evaluation. Retrieval is disabled by default and does not change official rankings. |

For database roles, permissions, and worker requirements, start with the
[workspace API guide](docs/B02_API.md). See the operator commands in
[bootstrap_b02.py](scripts/bootstrap_b02.py) and
[provision_user_b02.py](scripts/provision_user_b02.py). If sign-in reports
incomplete authentication settings, check the database and both secrets before
retrying. Quick review is independent of this setup.

## Backend implementation

| Phase | Implemented scope |
|---|---|
| [B01 · Baseline](docs/B01_BASELINE.md) | Regression checks for parsing, matching, scoring, rankings, and exports |
| [B02 · Workspace API](docs/B02_API.md) | Sessions, workspace permissions, job versions and approvals, applications, queued runs, and exports |
| [B03 · Evidence storage](docs/B03_DATA_FOUNDATION.md) | Versioned originals, personal data redaction, passage locations, reindexing, revocation, and purge tasks |
| [B04 · Retrieval](docs/B04_RETRIEVAL.md) | Permission-scoped keyword and vector search, result merging, and evaluation benchmarks |

The authenticated frontend uses a subset of the [versioned API](app/api/v1.py).
For example, it lists team members, while membership changes are available through
the API. Ask VERA question answering and citation endpoints are still pending.

## How scoring works

VERA parses the job description into weighted requirements and extracts candidate
profiles. It can check GitHub and portfolio links for additional evidence.
LinkedIn URLs are recorded for manual review. Python validates matches and
computes the final score using the following default weights.

| Component | Points |
|---|---:|
| Must-have coverage | 70 |
| Nice-to-have coverage | 10 |
| Experience fit | 15 |
| Verified external evidence | 5 |

A skill listed without supporting work earns less credit than documented production
experience. See the [evidence levels](app/schemas/evidence.py) and
[scoring implementation](app/scoring/score.py) for the exact rules.

## The synthetic dataset

One JD (`data/jd/senior_ai_engineer.md`) and eight resumes designed so that a
naive keyword or cosine-similarity system gets the ranking *wrong*:

| # | Persona | What it tests |
|---|---|---|
| 001 | Strong agentic AI engineer | the obvious top result |
| 002 | Strong classical ML, thin GenAI | seniority ≠ relevance |
| 003 | Deep GenAI, no production/cloud | depth vs. deployability |
| 004 | Strong backend/cloud, moderate AI | partial-fit handling |
| 005 | Excellent RAG work, only 2 years | experience gate should cap, not delete |
| 006 | Keyword-stuffed, no accomplishments | **must not** reach the top 3 |
| 007 | Plain resume, excellent GitHub | link enrichment must move them up |
| 008 | Data analyst | clear non-fit |

`data/synthetic/ground_truth.json` holds hand-labelled evidence strengths per
candidate per requirement, plus the expected rank order. These are evaluation
targets. The offline provider can produce a different ranking.

## Tests and verification

Run these commands from the repository root with the virtual environment active.

```bash
# Website, evaluation API, and authentication checks without PostgreSQL
python -m pytest -q tests/test_original_frontend.py tests/test_api_regression.py tests/test_b02_auth.py -m "not pg"

# Full suite excluding PostgreSQL integration tests
python -m pytest -q -m "not pg"

# Compare sample rankings with the hand-labelled dataset
python scripts/compare_ground_truth.py
```

The baseline checks file hashes. The committed sample job uses LF line endings,
while the saved baseline expects CRLF. This can cause
`test_sample_dataset_is_unchanged` to fail even when the job text is unchanged.

For PostgreSQL tests, follow the [database verification guide](docs/B02_VERIFICATION.md)
and configure dedicated test databases before running `python -m pytest -q -m pg`.

## Repository layout

| Path | Purpose |
|---|---|
| [Frontend Web/](Frontend%20Web/) | Original site, account pages, connected workspace, and browser demo |
| [frontend/web_app.py](frontend/web_app.py) | Flask entry point, original site routing, standalone analysis, and exports |
| [app/auth/](app/auth/) and [app/api/](app/api/) | Sessions, access controls, and versioned HTTP endpoints |
| [app/agents/](app/agents/), [app/scoring/](app/scoring/), [app/reporting/](app/reporting/) | Extraction, matching, scoring, and reports |
| [app/services/](app/services/), [app/storage/](app/storage/), [app/retrieval/](app/retrieval/) | Persistent evaluations, evidence storage, and search |
| [alembic/](alembic/) | Database migrations |
| [data/](data/), [scripts/](scripts/), [tests/](tests/) | Synthetic fixtures, operator tools, and automated checks |
