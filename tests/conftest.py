"""Shared test setup (pytest loads this file automatically).

Why this file exists
--------------------
The backend keeps some settings in module-level "global" objects (for example
`get_settings()` and the Flask run cache). Without care, one test can leave
behind a changed setting that breaks the next test. This file makes every test
start from the same known, offline state:

  * provider = mock          (no LLM, no API key, no network)
  * API keys blank           (so "provider is not configured" tests are stable
                              even if your real .env contains keys)
  * Flask run cache empty
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# These must be set BEFORE app.config is imported anywhere. python-dotenv does
# not overwrite variables that already exist, so a developer's .env cannot
# switch the tests to a real provider.
os.environ["LLM_PROVIDER"] = "mock"
for _key in (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GITHUB_TOKEN",
    "DATABASE_URL",
    "DATABASE_MIGRATION_URL",
    "DATABASE_ADMIN_URL",
    "SESSION_SECRET_KEY",
    "SESSION_COOKIE_SECURE",
    "RATE_LIMIT_HMAC_KEY",
    "TRUSTED_PROXY_COUNT",
    "TRUSTED_PROXY_CIDRS",
    "VERA_SOURCE_STORAGE_ROOT",
    "VERA_UPLOAD_ROOT",
    "VERA_RETRIEVAL_ENABLED",
    "VERA_RETRIEVAL_SHADOW_MODE",
    "VERA_EMBEDDING_PROVIDER",
    "VERA_EMBEDDING_MODEL",
    "VERA_EMBEDDING_DIMENSIONS",
    "VERA_RETRIEVAL_RRF_K",
    "VERA_RETRIEVAL_LEXICAL_K",
    "VERA_RETRIEVAL_VECTOR_K",
    "VERA_RETRIEVAL_BUDGET_PER_APP",
):
    os.environ[_key] = ""

from app.config import get_settings, override  # noqa: E402

JD_PATH = ROOT / "data" / "jd" / "senior_ai_engineer.md"
RESUME_DIR = ROOT / "data" / "resumes"
SNAPSHOT_PATH = ROOT / "tests" / "baseline" / "baseline_snapshot.json"


@pytest.fixture(autouse=True)
def _clean_offline_state():
    """Runs around EVERY test (existing ones included): reset settings to mock
    and empty the Flask run cache if the web app has been imported."""
    get_settings(refresh=True)
    override(provider="mock")
    web_app = sys.modules.get("frontend.web_app")
    if web_app is not None:
        web_app._RUN_CACHE.clear()
    yield
    get_settings(refresh=True)
    override(provider="mock")
    web_app = sys.modules.get("frontend.web_app")
    if web_app is not None:
        web_app._RUN_CACHE.clear()


@pytest.fixture(scope="session")
def jd_path() -> Path:
    return JD_PATH


@pytest.fixture(scope="session")
def resume_paths():
    """The eight sample resumes, sorted by name (same order the API uses)."""
    return sorted(RESUME_DIR.glob("*.pdf"))


@pytest.fixture(scope="session")
def sample_run(jd_path, resume_paths):
    """ONE evaluation of the sample JD + 8 resumes, shared by many tests so the
    suite stays fast. Mock provider, enrich=False. Treat it as read-only."""
    from app.pipeline import run

    get_settings(refresh=True)
    override(provider="mock")
    return run(str(jd_path), [str(p) for p in resume_paths], enrich=False)


@pytest.fixture(scope="session")
def snapshot():
    """The frozen baseline written by scripts/capture_baseline.py."""
    if not SNAPSHOT_PATH.exists():
        pytest.fail(
            "Baseline snapshot not found: tests/baseline/baseline_snapshot.json\n"
            "Create it once with:  python scripts/capture_baseline.py",
            pytrace=False,
        )
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def web_app():
    return importlib.import_module("frontend.web_app")


@pytest.fixture()
def client(web_app, monkeypatch):
    monkeypatch.setitem(web_app.app.config, "TESTING", True)
    return web_app.app.test_client()


@pytest.fixture()
def cached_run_id(web_app, sample_run):
    """Put the shared sample run into the Flask cache without re-evaluating,
    and return its run id (for export tests)."""
    run_id = "b01samplerun"
    web_app._RUN_CACHE[run_id] = sample_run
    return run_id


@pytest.fixture
def offline_evaluation(monkeypatch):
    """Inject deterministic grading into database integration tests only."""
    from app.llm.availability import Evaluation

    def offline(settings):
        return Evaluation("mock", "mock-heuristic")

    monkeypatch.setattr("app.api.v1.resolve_evaluation", offline)
    monkeypatch.setattr("app.services.run_uploads.resolve_evaluation", offline)
