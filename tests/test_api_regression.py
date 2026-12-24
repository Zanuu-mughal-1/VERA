"""B01 regression tests: the Flask API (frontend/web_app.py).

Flask's built-in test client calls the routes directly, with no real server and
no network. Evaluation uses the offline mock provider with enrich=false.

Fragile things are deliberately NOT asserted: timestamps and the exact export
file name (it contains the current date and time). Only the stable parts of the
name are checked.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.reporting.export import RANKING_COLUMNS, REQUIREMENT_COLUMNS

pytestmark = pytest.mark.b01

SCORE_TOL = 0.05
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Part of the response that never changes between runs.
NAME_PREFIX = r"evaluation_Senior_AI_Engineer_\d{8}_\d{4}"

EVALUATE_FORM = {
    "provider": "mock",
    "enrich": "false",
    "use_sample_jd": "true",
    "use_sample_resumes": "true",
}

CANDIDATE_KEYS = {
    "rank", "candidate_id", "display_name", "score", "verdict", "breakdown",
    "experience_years", "links", "enrichment_notes", "flags", "matches",
}
TOP_LEVEL_KEYS = {
    "run_id", "total_reviewed", "top_n", "job", "candidates", "failed",
    "requirement_table", "requirement_columns", "has_excel",
}


def _evaluate(client, **overrides):
    form = dict(EVALUATE_FORM)
    form.update(overrides)
    return client.post("/api/evaluate", data=form)


def _filename(response):
    match = re.search(r'filename="([^"]+)"', response.headers["Content-Disposition"])
    assert match, "Content-Disposition has no filename"
    return match.group(1)


# ============================================================ /api/evaluate

def test_evaluate_success_response_structure(client, snapshot):
    response = _evaluate(client)
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    body = response.get_json()

    assert set(body) == TOP_LEVEL_KEYS
    assert re.fullmatch(r"[0-9a-f]{12}", body["run_id"])
    assert body["total_reviewed"] == 8
    assert body["top_n"] == 10
    assert body["failed"] == []
    assert body["has_excel"] is True
    assert body["requirement_columns"] == REQUIREMENT_COLUMNS
    assert body["requirement_table"], "requirement table should not be empty"

    job = body["job"]
    assert job["role_title"] == "Senior AI Engineer"
    assert job["minimum_experience_years"] == 5.0
    assert [r["id"] for r in job["must_haves"]] == [r["id"] for r in snapshot["job"]["must_haves"]]
    assert {"id", "skill", "weight", "kind"} == set(job["must_haves"][0])


def test_evaluate_candidates_match_the_baseline(client, snapshot):
    body = _evaluate(client).get_json()
    candidates = body["candidates"]
    assert len(candidates) == 8
    assert [c["rank"] for c in candidates] == list(range(1, 9))
    assert [c["candidate_id"] for c in candidates] == [r["candidate_id"] for r in snapshot["ranking"]]
    for api, base in zip(candidates, snapshot["ranking"]):
        assert set(api) == CANDIDATE_KEYS
        assert api["display_name"] == base["display_name"]
        assert api["score"] == pytest.approx(base["score"], abs=SCORE_TOL), base["file"]
        labels = [row["label"] for row in api["breakdown"]]
        assert labels == [
            "Must-have coverage", "Nice-to-have coverage", "Experience fit", "External evidence",
        ]
        assert [row["value"] for row in api["breakdown"]] == pytest.approx(
            [base["breakdown"][k] for k in (
                "must_have_coverage", "nice_to_have_coverage", "experience_fit", "external_evidence")],
            abs=SCORE_TOL,
        )
        assert set(api["matches"]) == set(base["requirements"])
        for req_id, strength in base["requirements"].items():
            assert api["matches"][req_id]["strength"] == strength
    assert candidates[0]["verdict"] is not None
    assert {"label", "tone", "headline", "must_have_hit", "must_have_total"} <= set(candidates[0]["verdict"])


def test_evaluate_run_id_can_be_used_for_exports(client):
    run_id = _evaluate(client).get_json()["run_id"]
    for fmt in ("requirements_csv", "ranking_csv", "xlsx", "json"):
        assert client.get(f"/api/export/{run_id}/{fmt}").status_code == 200, fmt


def test_evaluate_run_ids_are_unique(client):
    first = _evaluate(client).get_json()["run_id"]
    second = _evaluate(client).get_json()["run_id"]
    assert first != second


@pytest.mark.parametrize(
    "top_n,expected_shown",
    [("5", 5), ("1", 3), ("999", 8), ("not-a-number", 8)],  # clamped to 3..50; bad value -> 10
)
def test_evaluate_top_n_limits_candidates_shown_but_not_reviewed(client, top_n, expected_shown):
    body = _evaluate(client, top_n=top_n).get_json()
    assert len(body["candidates"]) == expected_shown
    assert body["total_reviewed"] == 8


def test_evaluate_without_a_job_description_is_rejected(client):
    response = client.post("/api/evaluate", data={"provider": "mock", "use_sample_resumes": "true"})
    assert response.status_code == 400
    assert "job description" in response.get_json()["error"].lower()


def test_evaluate_too_short_job_description_text_is_rejected(client):
    response = _evaluate(client, jd_text="Too short", use_sample_jd="false")
    assert response.status_code == 400
    assert "job description" in response.get_json()["error"].lower()


def test_evaluate_without_resumes_is_rejected(client):
    response = client.post("/api/evaluate", data={"provider": "mock", "use_sample_jd": "true"})
    assert response.status_code == 400
    assert "resume" in response.get_json()["error"].lower()


def test_evaluate_cleans_uploaded_files_after_success(
    client, web_app, monkeypatch, tmp_path, resume_paths, sample_run
):
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(web_app, "UPLOAD_ROOT", upload_root)
    seen_paths = []

    def fake_run(jd_source, paths, **kwargs):
        seen_paths.extend([Path(jd_source), *(Path(path) for path in paths)])
        assert all(path.is_file() for path in seen_paths)
        return sample_run

    monkeypatch.setattr(web_app, "run", fake_run)
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock",
            "enrich": "false",
            "use_sample_jd": "false",
            "jd_file": (io.BytesIO(b"uploaded job description"), "job.txt"),
            "resumes": (io.BytesIO(resume_paths[0].read_bytes()), "uploaded.pdf"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert seen_paths and all(not path.exists() for path in seen_paths)
    assert list(upload_root.iterdir()) == []


def test_evaluate_cleans_uploads_after_validation_failure(client, web_app, monkeypatch, tmp_path):
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(web_app, "UPLOAD_ROOT", upload_root)
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock",
            "use_sample_jd": "false",
            "jd_file": (io.BytesIO(b"job description"), "job.txt"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert "resume" in response.get_json()["error"].lower()
    assert list(upload_root.iterdir()) == []


def test_evaluate_cleans_uploads_and_preserves_evaluator_exception(
    client, web_app, monkeypatch, tmp_path, resume_paths
):
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(web_app, "UPLOAD_ROOT", upload_root)

    def fail_run(*args, **kwargs):
        raise RuntimeError("offline evaluator failure")

    monkeypatch.setattr(web_app, "run", fail_run)
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock",
            "use_sample_jd": "true",
            "resumes": (io.BytesIO(resume_paths[0].read_bytes()), "uploaded.pdf"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 500
    assert response.get_json() == {"error": "Evaluation failed: offline evaluator failure"}
    assert list(upload_root.iterdir()) == []


@pytest.mark.parametrize(
    "outcome,expected_status,expected_message",
    [
        (SimpleNamespace(job=None, errors=["invalid job"]), 400, "invalid job"),
        (SimpleNamespace(job=object(), ranked=[], failed=[]), 400, "No resumes could be processed."),
    ],
)
def test_evaluate_cleans_uploads_when_evaluator_returns_no_results(
    client, web_app, monkeypatch, tmp_path, resume_paths, outcome, expected_status, expected_message
):
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(web_app, "UPLOAD_ROOT", upload_root)
    monkeypatch.setattr(web_app, "run", lambda *args, **kwargs: outcome)
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock",
            "use_sample_jd": "true",
            "resumes": (io.BytesIO(resume_paths[0].read_bytes()), "uploaded.pdf"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == expected_status
    assert expected_message in response.get_json()["error"]
    assert list(upload_root.iterdir()) == []


@pytest.mark.parametrize(
    "provider,key_name",
    [("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")],
)
def test_evaluate_with_unconfigured_real_provider_is_rejected_before_any_call(client, provider, key_name):
    response = _evaluate(client, provider=provider)
    assert response.status_code == 400
    assert key_name in response.get_json()["error"]


def test_evaluate_with_only_an_unreadable_resume_reports_failure(client):
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock", "enrich": "false", "use_sample_jd": "true",
            "resumes": (io.BytesIO(b"this is not a pdf"), "broken.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    body = response.get_json()
    assert body["error"] == "No resumes could be processed."
    assert [f["name"] for f in body["failed"]] == ["broken.pdf"]


def test_evaluate_one_bad_file_does_not_stop_the_good_one(client, resume_paths):
    good = resume_paths[0]
    response = client.post(
        "/api/evaluate",
        data={
            "provider": "mock", "enrich": "false", "use_sample_jd": "true",
            "resumes": [(io.BytesIO(good.read_bytes()), good.name),
                        (io.BytesIO(b"this is not a pdf"), "broken.pdf")],
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["total_reviewed"] == 1
    assert [f["name"] for f in body["failed"]] == ["broken.pdf"]


# ================================================================ exports

def test_export_requirements_csv(client, cached_run_id):
    response = client.get(f"/api/export/{cached_run_id}/requirements_csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert "charset=utf-8" in response.headers["Content-Type"].lower()
    assert re.fullmatch(NAME_PREFIX + r"_requirements\.csv", _filename(response))
    assert response.headers["Content-Disposition"].startswith("attachment;")

    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert rows[0] == REQUIREMENT_COLUMNS
    body = rows[1:]
    assert len(body) > 8
    assert {r[0] for r in body} == {str(i) for i in range(1, 9)}   # every rank present


def test_export_ranking_csv(client, cached_run_id, snapshot):
    response = client.get(f"/api/export/{cached_run_id}/ranking_csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert "charset=utf-8" in response.headers["Content-Type"].lower()
    assert re.fullmatch(NAME_PREFIX + r"_ranking\.csv", _filename(response))

    rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
    assert list(rows[0].keys()) == RANKING_COLUMNS
    assert [r["Rank"] for r in rows] == [str(i) for i in range(1, 9)]
    assert [r["Candidate"] for r in rows] == [r["display_name"] for r in snapshot["ranking"]]
    for row, base in zip(rows, snapshot["ranking"]):
        assert float(row["Score /100"]) == pytest.approx(base["score"], abs=SCORE_TOL)


def test_export_excel(client, cached_run_id, snapshot):
    from openpyxl import load_workbook

    response = client.get(f"/api/export/{cached_run_id}/xlsx")
    assert response.status_code == 200
    assert response.mimetype == XLSX_MIME
    assert re.fullmatch(NAME_PREFIX + r"\.xlsx", _filename(response))
    data = response.get_data()
    assert data[:2] == b"PK", "an .xlsx file is a zip archive"

    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Ranking", "Requirements", "Job"]
    ranking = list(wb["Ranking"].iter_rows(values_only=True))
    assert list(ranking[0]) == RANKING_COLUMNS
    assert len(ranking) == 9                                  # header + 8 candidates
    score_col = RANKING_COLUMNS.index("Score /100")
    assert ranking[1][score_col] == pytest.approx(snapshot["ranking"][0]["score"], abs=SCORE_TOL)
    assert wb["Requirements"].max_row > 8


def test_export_json(client, cached_run_id, snapshot):
    response = client.get(f"/api/export/{cached_run_id}/json")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert "charset=utf-8" in response.headers["Content-Type"].lower()
    assert re.fullmatch(NAME_PREFIX + r"\.json", _filename(response))

    payload = json.loads(response.get_data(as_text=True))
    assert set(payload) == {"role", "minimum_experience_years", "candidates"}
    assert payload["role"] == "Senior AI Engineer"
    assert payload["minimum_experience_years"] == 5.0
    assert len(payload["candidates"]) == 8
    first = payload["candidates"][0]
    assert set(first) == {"rank", "name", "score", "verdict", "breakdown", "matches", "flags"}
    assert [c["rank"] for c in payload["candidates"]] == list(range(1, 9))
    for exported, base in zip(payload["candidates"], snapshot["ranking"]):
        assert exported["name"] == base["display_name"]
        assert exported["score"] == pytest.approx(base["score"], abs=SCORE_TOL)
        assert exported["breakdown"] == pytest.approx(base["breakdown"], abs=SCORE_TOL)


def test_export_unsupported_format(client, cached_run_id):
    response = client.get(f"/api/export/{cached_run_id}/pdf")
    assert response.status_code == 400
    assert response.mimetype == "application/json"
    assert response.get_json() == {"error": "Unsupported export format."}


@pytest.mark.parametrize("fmt", ["requirements_csv", "ranking_csv", "xlsx", "json", "pdf"])
def test_export_unknown_run_id_is_not_found(client, fmt):
    response = client.get(f"/api/export/doesnotexist/{fmt}")
    assert response.status_code == 404
    assert response.mimetype == "application/json"
    assert response.get_json() == {
        "error": "Evaluation session expired. Please run the evaluation again."
    }


def test_export_run_cache_keeps_only_the_most_recent_12_runs(client, web_app, sample_run):
    ids = [web_app._cache_run(sample_run) for _ in range(13)]
    assert len(web_app._RUN_CACHE) == 12
    assert client.get(f"/api/export/{ids[0]}/json").status_code == 404      # oldest evicted
    assert client.get(f"/api/export/{ids[-1]}/json").status_code == 200    # newest kept


def test_export_and_evaluate_reject_the_wrong_http_method(client, cached_run_id):
    assert client.post(f"/api/export/{cached_run_id}/json").status_code == 405
    assert client.get("/api/evaluate").status_code == 405


# =========================================================== other routes

def test_config_route_defaults_to_offline_mock(client):
    response = client.get("/api/config")
    assert response.status_code == 200
    assert response.get_json() == {
        "provider": "mock",
        "model": "mock-heuristic",
        "configured": True,
        "has_openai_key": False,
        "has_anthropic_key": False,
    }


def test_config_route_reports_unconfigured_real_provider(client):
    body = client.get("/api/config?provider=openai").get_json()
    assert body["provider"] == "openai"
    assert body["configured"] is False


def test_sample_jd_route(client):
    response = client.get("/api/sample-jd")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert "Senior AI Engineer" in response.get_json()["text"]


def test_index_page_renders(client):
    response = client.get("/", follow_redirects=True)
    assert response.request.path == "/web/"
    assert response.status_code == 200
    assert response.mimetype == "text/html"
