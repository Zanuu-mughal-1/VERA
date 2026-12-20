# B01 - Backend Baseline and Regression Testing

Branch: `feature/backend-b01`
Scope: capture and protect the **existing** backend behaviour. No application code, scoring logic, ranking behaviour or API format was changed by B01.

> **Source of truth for numbers:** `tests/baseline/baseline_snapshot.json`, generated from the real code by `scripts/capture_baseline.py`. The tables below mirror it. If this document and the snapshot ever disagree, trust the snapshot and fix the document.

---

## 1. How to reproduce

## 1. How to reproduce

All commands run from the project root using the project's `.venv` Python interpreter (PowerShell).

| Purpose | Command |
|---|---|
| Create the snapshot (once; refuses to overwrite) | `.\.venv\Scripts\python.exe scripts/capture_baseline.py` |
| **Run only the B01 baseline tests (repeatable baseline command)** | `.\.venv\Scripts\python.exe -m pytest -m b01 -q` |
| Run the whole test suite | `.\.venv\Scripts\python.exe -m pytest -q` |
| Compare live ranking with the hand-labelled ground truth | `.\.venv\Scripts\python.exe scripts/compare_ground_truth.py` |

Deliberately updating the snapshot (only for an approved behaviour change, never to "make a test pass"): `.\.venv\Scripts\python.exe scripts/capture_baseline.py --force`, then review the diff of `baseline_snapshot.json` in Git.

## 2. Test configuration

| Item | Value |
|---|---|
| LLM provider | `mock` (forced by `tests/conftest.py`; a developer `.env` cannot change it) |
| Model name reported | `mock-heuristic` |
| Enrichment | `enrich=False` (no GitHub / portfolio network calls) |
| API keys | blanked for the test process (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`) |
| Network | not required |
| Python / OS (original check) | 3.13.7, Windows, `.venv` |

The mock provider is rule-based and deterministic for fixed inputs (`app/llm/mock.py`).

## 3. Sample dataset

* Job description: `data/jd/senior_ai_engineer.md` - role **Senior AI Engineer**, minimum experience **5.0 years**.
* Resumes: `data/resumes/candidate_001.pdf` ... `candidate_008.pdf` (8 files).
* File fingerprints (SHA-256) are stored in the snapshot; `test_sample_dataset_is_unchanged` fails if any sample file changes.
* Candidate ids (`CAND-001`...) are assigned by position in the sorted file list, so `CAND-00N` = `candidate_00N.pdf`.

## 4. Scoring weights (verified in `app/config.py`)

| Component | Points |
|---|---:|
| Must-have coverage | 70 |
| Nice-to-have coverage | 10 |
| Experience fit | 15 |
| External evidence | 5 |
| **Total** | **100** |

Evidence-strength multipliers (`app/scoring/score.py`): NOT_FOUND 0.0, MENTIONED 0.25, PROJECT 0.60, PROFESSIONAL 0.85, STRONG_PRODUCTION 1.0.
Experience: full points at or above the minimum; below it, `max(0.3, years / required)` of the points; unknown years = 70%.
External evidence: 2.5 points per distinct verified non-resume source (GitHub, portfolio), capped at 5.
`rank()` orders by score, then by number of STRONG_PRODUCTION matches.

## 5. Ranking and score baseline (mock, enrich=False)

| Rank | File | Candidate | Score |
|---|---|---|---:|
| 1 | candidate_001.pdf | Aarav Menon | 76.2 |
| 2 | candidate_002.pdf | Priya Ramanathan | 63.6 |
| 3 | candidate_004.pdf | Daniel Okafor | 51.8 |
| 4 | candidate_005.pdf | Sneha Iyer | 42.7 |
| 5 | candidate_007.pdf | Meera Krishnan | 36.3 |
| 6 | candidate_003.pdf | Rohit Verma | 32.8 |
| 7 | candidate_006.pdf | Vikram Shetty | 30.1 |
| 8 | candidate_008.pdf | Arjun Desai | 23.0 |

Per-candidate breakdowns, evidence strengths per requirement, validator flags and verdict labels are in the snapshot. Tolerance used by tests: +/- 0.05 (scores are rounded to one decimal).

## 6. Ground-truth comparison - the "4/8" figure

The original manual notes recorded "ground-truth exact matches: 4/8" without defining the measure. B01 re-examined it against `data/synthetic/ground_truth.json`:

| Measure | Result |
|---|---|
| Candidates in exactly the ground-truth position | **5 / 8** (positions 1, 3, 5, 7, 8) |
| Candidates within one position | 5 / 8 |
| Top-3 overlap as a set | 2 / 3 |
| Spearman rank correlation | 0.714 |

Ground truth order: 001, 005, 004, 003, 007, 002, 006, 008. Baseline order: 001, 002, 004, 005, 007, 003, 006, 008. The disagreements are candidates 002, 005 and 003 (positions 2, 4, 6).

**Status of 4/8: not reproduced by any rank-order measure above.** It may come from a different measure (for example a per-requirement count). It is therefore **not** used as a baseline number. If someone can state how 4/8 was computed, add it here.

Findings that affect any future ground-truth work:

* `ground_truth.json` labels 17 requirements per candidate using ids such as `req_python`, `req_rag`. The requirement ids produced by the current mock JD analyser overlap with only **4 of those 17** per candidate, so a per-requirement comparison covers just 32 of 136 labels (22 exact agreements, 26 within one level in the dry run). It cannot yet be used as a full accuracy measure.
* `ground_truth.json` says it is used by `scripts/evaluate.py`; that script does not exist in the repository.
* The ground truth is a hand-labelled *expectation*, not the baseline. The baseline is what the code currently does. The two differ on purpose and B01 does not change either.

## 7. API verification (`tests/test_api_regression.py`, Flask test client)

| Check | Expected (verified) |
|---|---|
| `POST /api/evaluate`, mock, enrich=false, sample JD + resumes | 200, JSON; keys `run_id, total_reviewed, top_n, job, candidates, failed, requirement_table, requirement_columns, has_excel`; 8 reviewed; 12-hex-char `run_id` |
| Candidate scores / order / breakdown labels / evidence strengths in the response | match the snapshot |
| `top_n` handling | clamped to 3..50; invalid value falls back to 10; `total_reviewed` unaffected |
| No JD / JD text shorter than 40 chars | 400 with "job description" message |
| No resumes | 400 with "resume" message |
| `provider=openai` / `anthropic` without key | 400 naming the missing key, before any model call |
| Only an unreadable file | 400, `"No resumes could be processed."`, failed list |
| One bad file among good ones | 200; good file reviewed; bad file listed in `failed` |
| `GET /api/config`, `/api/sample-jd`, `/` | 200 |
| Wrong HTTP method on `/api/evaluate`, export | 405 |

## 8. Export verification

| Format (`/api/export/<run_id>/<fmt>`) | Status | Content type | Filename pattern |
|---|---|---|---|
| `requirements_csv` | 200 | `text/csv; charset=utf-8` | `evaluation_Senior_AI_Engineer_<YYYYMMDD>_<HHMM>_requirements.csv` |
| `ranking_csv` | 200 | `text/csv; charset=utf-8` | `..._ranking.csv` |
| `xlsx` | 200 | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` | `....xlsx` |
| `json` | 200 | `application/json; charset=utf-8` | `....json` |

Contents checked: CSV headers equal `REQUIREMENT_COLUMNS` / `RANKING_COLUMNS`; ranking CSV, Excel and JSON all show rank 1 = Aarav Menon, score 76.2; the workbook has sheets `Ranking`, `Requirements`, `Job` with header + 8 ranking rows; JSON has keys `role, minimum_experience_years, candidates` and each candidate has `rank, name, score, verdict, breakdown, matches, flags`.
Tests check only the stable part of the file name; the date/time part is matched by a pattern.

## 9. Error-handling verification

| Scenario | Status | Body |
|---|---|---|
| Unsupported format (valid run id) | 400 | `{"error": "Unsupported export format."}` |
| Unknown / expired run id (any format) | 404 | `{"error": "Evaluation session expired. Please run the evaluation again."}` |
| Run cache limit | - | Only the 12 most recent runs are kept; the oldest returns 404 |

Note: the run id is checked **before** the format, so an unsupported format with an unknown run id returns 404, not 400.

## 10. Test-suite result



The full test suite was executed on the project machine using the `.venv` Python interpreter.

| | Count |
|---|---:|
| Before B01 (original test suite) | 41 passed |
| New B01 regression tests | 66 |
| Expected total | 107 |
| **Actual result on the project machine** | **107 passed (8.80 seconds)** |

- Passed: **107**
- Failed: **0**
- Skipped: **0**

Verification command:

`.\.venv\Scripts\python.exe -m pytest -q`

The full test suite completed successfully.



## 11. Known limitations and observations (nothing here was changed)

1. **Duplicate charset.** CSV `Content-Type` shows `charset=utf-8` twice because the code passes a mimetype that already contains a charset and Flask adds its own. Harmless; recorded only. Tests assert `charset=utf-8` is present, not how many times.
2. **Settings are global state.** `override()` changes a shared settings object. `/api/evaluate` with `provider=openai` and `GET /api/config?provider=...` therefore switch the provider for every later request until restart. Tests reset this before each test (`tests/conftest.py`). Whether the server should do this is a B02 design question.
3. **Run cache is in memory.** 12 runs, lost on restart (the feature-gap brief's B02 topic).
4. **Candidate labels restart at `CAND-001` every run**, so ids are not durable.
5. **Timestamps in outputs.** Export filenames and the Excel `Job` sheet ("Evaluated on") contain the current time; tests do not assert them.
6. **LinkedIn handler** runs even when `enrich=False`; it does not call the network (it supplies an empty string).
7. `README.md` says 32 tests; the suite had 41 at the start of B01. README not edited.
8. See section 6 for ground-truth limitations.
9. The dry-run in section 6 and the mutation checks were performed with a substitute PDF text extractor in a scratch copy; the **authoritative numbers are those produced on the project machine** with PyMuPDF.

## 12. Files added by B01

| File | Role |
|---|---|
| `pytest.ini` | registers the `b01` marker; `testpaths = tests` |
| `tests/conftest.py` | forces offline mock state, resets globals per test, shared fixtures |
| `tests/baseline/summary.py` | one shared function that describes a run (used by script and tests) |
| `tests/baseline/baseline_snapshot.json` | frozen baseline (generated on the project machine) |
| `tests/test_baseline_regression.py` | pipeline, scoring and ranking regression tests |
| `tests/test_api_regression.py` | Flask API and export regression tests |
| `scripts/capture_baseline.py` | writes the snapshot from the real code |
| `scripts/compare_ground_truth.py` | read-only ground-truth investigation |
| `docs/B01_BASELINE.md` | this document |
