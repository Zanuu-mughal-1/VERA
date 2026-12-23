"""Backend tests for P4 authenticated CSV and Excel evaluation run exports."""

from __future__ import annotations

import csv
import io
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Dict

import openpyxl
import pytest
from flask import Flask

from app.api.v1 import v1_bp
from app.auth.rbac import AuthorizationError, ResourceNotFoundError, UnauthenticatedError
from app.auth.sessions import SESSION_COOKIE_NAME, SessionIdentity
from app.config import get_settings
from app.reporting.run_export import (
    AUTH_RANKING_COLUMNS,
    AUTH_REQUIREMENT_COLUMNS,
    AUTH_RUN_COLUMNS,
    sanitize_spreadsheet_cell,
)


def _csprng() -> str:
    return secrets.token_hex(32)


APP_ID = "33333333-4444-5555-6666-777777777777"


def _build_export_payload(
    *,
    ws_id: uuid.UUID,
    job_id: uuid.UUID,
    jv_id: uuid.UUID,
    run_id: uuid.UUID,
    candidates: list[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    return {
        "run_id": str(run_id),
        "workspace_id": str(ws_id),
        "job_id": str(job_id),
        "job_version_id": str(jv_id),
        "permission_revision": 3,
        "status": "completed",
        "provider": "mock",
        "model": "mock-heuristic",
        "config_snapshot": {"top_n": 10},
        "total_submitted": 1 if candidates is None else len(candidates),
        "total_reviewed": 1 if candidates is None else len(candidates),
        "failed_count": 0,
        "candidates": (
            [
                {
                    "application_id": APP_ID,
                    "candidate_label": "CAND-001",
                    "status": "ranked",
                    "rank": 1,
                    "score": 88.5,
                    "verdict": "=CMD|' /C calc'!A0",
                    "breakdown": {
                        "must_have_coverage": 45.0,
                        "nice_to_have_coverage": 15.0,
                        "experience_fit": 20.0,
                        "external_evidence": 8.5,
                    },
                    "flag_kinds": ["+SUM(1,2)", "verified_timeline"],
                    "error_code": None,
                    "matches": [
                        {
                            "requirement_id": "req_1",
                            "skill": "@HYPERLINK('http://evil.example','click')",
                            "strength": "strong_production_evidence",
                            "source": "resume",
                            "verified": True,
                            "years_claimed": 5,
                        }
                    ],
                }
            ]
            if candidates is None
            else candidates
        ),
    }


def _make_client(monkeypatch: pytest.MonkeyPatch, *, export_behavior: Any):
    app = Flask(__name__)
    app.register_blueprint(v1_bp)
    client = app.test_client()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_test")
    monkeypatch.setenv("SESSION_SECRET_KEY", _csprng())
    monkeypatch.setenv("RATE_LIMIT_HMAC_KEY", _csprng())
    get_settings(refresh=True)

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    jv_id = uuid.uuid4()
    run_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)

    ident = SessionIdentity(
        user_id=actor_id,
        email="owner@example.com",
        active_workspace_id=ws_id,
        csrf_token=_csprng(),
        expires_at=now,
        permission_revision=3,
        workspace_role="owner",
    )
    monkeypatch.setattr("app.auth.lookup_session", lambda *_a, **_kw: ident, raising=False)

    class _FakeBegin:
        def __enter__(self):
            return object()

        def __exit__(self, *_args):
            return False

    class _FakeEngine:
        def begin(self):
            return _FakeBegin()

    monkeypatch.setattr("app.api.v1.get_auth_engine", lambda *_a, **_kw: _FakeEngine())

    def _fake_export(*_a, **_kw):
        if isinstance(export_behavior, Exception):
            raise export_behavior
        if callable(export_behavior):
            return export_behavior(ws_id, job_id, jv_id, run_id)
        return export_behavior

    monkeypatch.setattr("app.api.v1.export_run_results_checked", _fake_export)
    client.set_cookie(SESSION_COOKIE_NAME, "valid-session-token")
    return client, ws_id, job_id, jv_id, run_id


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=SUM(A1:A2)", "'=SUM(A1:A2)"),
        ("+1+1", "'+1+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(1)", "'@SUM(1)"),
        ("\t=1", "'\t=1"),
        ("\r=1", "'\r=1"),
        ("  =1+1", "'  =1+1"),
        ("\n=SUM(1,2)", "'\n=SUM(1,2)"),
        ("\r\n+1+1", "'\r\n+1+1"),
        (" \n\t-2+3", "' \n\t-2+3"),
        ("\n\r@SUM(1)", "'\n\r@SUM(1)"),
        ("safe text", "safe text"),
        (88.5, 88.5),
        (1, 1),
        (None, None),
    ],
)
def test_sanitize_spreadsheet_cell_neutralizes_formula_injection(raw: Any, expected: Any) -> None:
    assert sanitize_spreadsheet_cell(raw) == expected


def test_export_csv_authorized_headers_data_and_formula_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    client, ws_id, job_id, jv_id, run_id = _make_client(
        monkeypatch,
        export_behavior=lambda w, j, jv, r: _build_export_payload(ws_id=w, job_id=j, jv_id=jv, run_id=r),
    )
    resp = client.get(f"/api/v1/runs/{run_id}/export?format=csv")
    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == "text/csv; charset=utf-8"
    assert resp.headers["Content-Disposition"] == f'attachment; filename="vera-run-{run_id}.csv"'
    assert resp.headers["Cache-Control"] == "no-store"

    text = resp.get_data(as_text=True)
    for forbidden in ("idempotency_key", "request_fingerprint", "claim_token", "quote"):
        assert forbidden not in text

    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(csv.reader(io.StringIO(text)))[0] == AUTH_RANKING_COLUMNS
    assert len(rows) == 1
    assert rows[0]["Candidate"] == "CAND-001"
    assert rows[0]["Score"] == "88.5"
    assert rows[0]["Verdict"] == "'=CMD|' /C calc'!A0"
    assert rows[0]["Flags"] == "'+SUM(1,2), verified_timeline"


def test_export_csv_empty_results_returns_headers_only(monkeypatch: pytest.MonkeyPatch) -> None:
    client, ws_id, job_id, jv_id, run_id = _make_client(
        monkeypatch,
        export_behavior=lambda w, j, jv, r: _build_export_payload(ws_id=w, job_id=j, jv_id=jv, run_id=r, candidates=[]),
    )
    resp = client.get(f"/api/v1/runs/{run_id}/export?format=csv")
    assert resp.status_code == 200
    parsed = list(csv.reader(io.StringIO(resp.get_data(as_text=True))))
    assert parsed == [AUTH_RANKING_COLUMNS]


def test_export_xlsx_authorized_workbook_sheets_and_formula_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    client, ws_id, job_id, jv_id, run_id = _make_client(
        monkeypatch,
        export_behavior=lambda w, j, jv, r: _build_export_payload(ws_id=w, job_id=j, jv_id=jv, run_id=r),
    )
    resp = client.get(f"/api/v1/runs/{run_id}/export?format=xlsx")
    assert resp.status_code == 200
    assert resp.headers["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert resp.headers["Content-Disposition"] == f'attachment; filename="vera-run-{run_id}.xlsx"'
    assert resp.headers["Cache-Control"] == "no-store"

    wb = openpyxl.load_workbook(io.BytesIO(resp.get_data()), data_only=False)
    assert wb.sheetnames == ["Ranking", "Requirements", "Run"]

    ws_rank = wb["Ranking"]
    assert [c.value for c in ws_rank[1]] == AUTH_RANKING_COLUMNS
    verdict_cell = ws_rank.cell(row=2, column=AUTH_RANKING_COLUMNS.index("Verdict") + 1)
    assert verdict_cell.data_type == "s"
    assert verdict_cell.value == "'=CMD|' /C calc'!A0"
    flags_cell = ws_rank.cell(row=2, column=AUTH_RANKING_COLUMNS.index("Flags") + 1)
    assert flags_cell.data_type == "s"
    assert flags_cell.value == "'+SUM(1,2), verified_timeline"

    ws_req = wb["Requirements"]
    assert [c.value for c in ws_req[1]] == AUTH_REQUIREMENT_COLUMNS
    skill_cell = ws_req.cell(row=2, column=AUTH_REQUIREMENT_COLUMNS.index("Skill") + 1)
    assert skill_cell.data_type == "s"
    assert skill_cell.value == "'@HYPERLINK('http://evil.example','click')"

    ws_run = wb["Run"]
    assert [c.value for c in ws_run[1]] == AUTH_RUN_COLUMNS
    assert ws_run.cell(row=2, column=2).value == str(run_id)


def test_export_xlsx_empty_results_is_valid_workbook(monkeypatch: pytest.MonkeyPatch) -> None:
    client, ws_id, job_id, jv_id, run_id = _make_client(
        monkeypatch,
        export_behavior=lambda w, j, jv, r: _build_export_payload(ws_id=w, job_id=j, jv_id=jv, run_id=r, candidates=[]),
    )
    resp = client.get(f"/api/v1/runs/{run_id}/export?format=xlsx")
    assert resp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(resp.get_data()), data_only=False)
    assert wb.sheetnames == ["Ranking", "Requirements", "Run"]
    assert wb["Ranking"].max_row == 1
    assert [c.value for c in wb["Ranking"][1]] == AUTH_RANKING_COLUMNS
    assert wb["Requirements"].max_row == 1


def test_export_json_compatibility_and_invalid_format(monkeypatch: pytest.MonkeyPatch) -> None:
    client, ws_id, job_id, jv_id, run_id = _make_client(
        monkeypatch,
        export_behavior=lambda w, j, jv, r: _build_export_payload(ws_id=w, job_id=j, jv_id=jv, run_id=r),
    )
    resp_default = client.get(f"/api/v1/runs/{run_id}/export")
    resp_json = client.get(f"/api/v1/runs/{run_id}/export?format=json")
    assert resp_default.status_code == 200
    assert resp_json.status_code == 200
    assert resp_default.get_json() == resp_json.get_json()
    assert resp_default.get_json()["run_id"] == str(run_id)

    bad = client.get(f"/api/v1/runs/{run_id}/export?format=pdf")
    assert bad.status_code == 422
    assert bad.get_json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("fmt", ["json", "csv", "xlsx"])
@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (UnauthenticatedError("Authentication required."), 401, "UNAUTHENTICATED"),
        (AuthorizationError("Export permission denied."), 403, "FORBIDDEN"),
        (ResourceNotFoundError("Job not found."), 404, "NOT_FOUND"),
    ],
)
def test_export_enforces_auth_and_export_permissions_for_all_formats(
    monkeypatch: pytest.MonkeyPatch,
    fmt: str,
    exc: Exception,
    expected_status: int,
    expected_code: str,
) -> None:
    client, _w, _j, _jv, run_id = _make_client(monkeypatch, export_behavior=exc)
    resp = client.get(f"/api/v1/runs/{run_id}/export?format={fmt}")
    assert resp.status_code == expected_status
    assert resp.get_json()["error"]["code"] == expected_code
