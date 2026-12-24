# VERA — Verified Evidence Resume Analyzer

VERA helps recruiters compare résumés with a job description. It ranks candidates,
shows evidence for each requirement, and flags gaps for human review. The recruiter
makes the hiring decision.

The original website lives in [Frontend Web](Frontend%20Web/README.md). Flask serves
it at **`/web/`** alongside the evaluation and workspace APIs. The root URL redirects to `/web/`.

## Local Linux workspace

On the configured Linux machine run `bash scripts/vera-local.sh` from the repository root.
Open [VERA](http://127.0.0.1:8501/) and sign up. Create a workspace or share
your account ID with an administrator. You can add a job, approve its version,
add candidate references, attach sources and update stages without an AI key.
The [local setup guide](docs/production/LOCAL.md) covers first installation,
database persistence, operator-assisted password recovery and optional provider approval.

## Run with manually configured PostgreSQL and authentication

If you used the [Linux setup guide](docs/production/LOCAL.md), start VERA with
`bash scripts/vera-local.sh` on every restart. Plain Flask skips the launcher's
`DATABASE_URL`, `SESSION_SECRET_KEY` and `RATE_LIMIT_HMAC_KEY`, which causes
`AUTH_UNAVAILABLE` unless you supply those settings separately.

From the repository root, create a virtual environment and install the dependencies.
Account access requires PostgreSQL and the authentication secrets described below.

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

## Open the workspace

[Register](http://127.0.0.1:8501/web/sign-up.html) after applying the
[registration setup](docs/SIGNUP_REGISTRATION.md). Create your first workspace when enabled or ask an administrator for
workspace membership. [Sign in](http://127.0.0.1:8501/web/sign-in.html),
select a workspace and open an approved job to submit résumés.
An evaluation sends documents to the configured provider and may incur charges.
There is no guest evaluation or sample workspace in the live site.
See the [delivery plan](.gsd/ROADMAP.md) for outstanding features.

Queued evaluation runs submitted via `POST /api/v1/jobs/<id>/runs` require the
standalone worker in addition to the Flask server. See
[docs/B02_API.md](docs/B02_API.md#running-the-standalone-evaluation-worker) for
startup flags and configuration.

## Configure backend features

For optional settings, copy [.env.example](.env.example) to `.env` if you do
not already have one. Keep credentials out of Git. Restart Flask after changes.

| Capability | Configuration and behavior |
|---|---|
| Model providers | With `LLM_PROVIDER=auto`, configure one of `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`. With both, select `openai` or `anthropic`. Without keys, AI review stays unavailable until local ML is implemented. `GITHUB_TOKEN` is optional for GitHub enrichment. |
| Authentication | Configure a migrated PostgreSQL database with `DATABASE_URL`. Set distinct random values for `SESSION_SECRET_KEY` and `RATE_LIMIT_HMAC_KEY`. Session cookies default to secure, so use HTTPS for sign-in. |
| Accounts and roles | An operator creates the first workspace and owner, then provisions users and memberships. Self-registration creates an account without workspace membership. |
| Persistent evaluations | A hiring manager approves a job version. An authorized worker processes queued uploads. The API and worker must share the same upload storage. |
| Evidence sources | `VERA_SOURCE_STORAGE_ROOT` controls restricted original-file storage. Keep it outside public web directories. |
| Hybrid retrieval | PostgreSQL full-text search and pgvector are available for shadow evaluation. Retrieval is disabled by default and does not change official rankings. |

For database roles, permissions, and worker requirements, start with the
[workspace API guide](docs/B02_API.md). See the operator commands in
[bootstrap_b02.py](scripts/bootstrap_b02.py) and
[provision_user_b02.py](scripts/provision_user_b02.py). If sign-in reports
incomplete authentication settings, check the database and both secrets before
retrying.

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

The résumé fixture hashes were recorded with CRLF line endings. The regression
test also checks LF copies against those exact historical hashes in memory.
Keep the PDFs unchanged so their internal offsets remain valid.

For PostgreSQL tests, follow the [database verification guide](docs/B02_VERIFICATION.md)
and configure dedicated test databases before running `python -m pytest -q -m pg`.

## Repository layout

| Path | Purpose |
|---|---|
| [Frontend Web/](Frontend%20Web/) | Original site, account pages, and connected workspace |
| [frontend/web_app.py](frontend/web_app.py) | Flask entry point, website routing and APIs |
| [app/auth/](app/auth/) and [app/api/](app/api/) | Sessions, access controls, and versioned HTTP endpoints |
| [app/agents/](app/agents/), [app/scoring/](app/scoring/), [app/reporting/](app/reporting/) | Extraction, matching, scoring, and reports |
| [app/services/](app/services/), [app/storage/](app/storage/), [app/retrieval/](app/retrieval/) | Persistent evaluations, evidence storage, and search |
| [alembic/](alembic/) | Database migrations |
| [data/](data/), [scripts/](scripts/), [tests/](tests/) | Synthetic fixtures, operator tools, and automated checks |
