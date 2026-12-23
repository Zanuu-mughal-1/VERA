"""Playwright browser E2E tests for P5 authenticated CSV and Excel export buttons.

Uses the real Flask app serving `Frontend Web/workspace.html` and `workspace/live.js`
on an ephemeral local port, with all `/api/v1/*` calls intercepted via `page.route`
so no production or development database is touched.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse

import pytest
from werkzeug.serving import make_server

from frontend.web_app import app as flask_app

sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")

WS_ID = "a4233913-4f09-4018-afd7-b0a5d4ea32ec"
JOB_ID = "76b23525-300e-4c5e-bd20-6545a7f967bc"
RUN_ID = "aaaa1111-1111-1111-1111-111111111111"
ACTOR_ID = "e6d17e5d-da29-450d-a495-d564a91d972e"
CSRF_TOKEN = "p5-export-csrf-token"


@pytest.fixture(scope="module")
def live_server_url():
    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()


def _json_fulfill(route: Any, payload: Dict[str, Any], status: int = 200) -> None:
    route.fulfill(
        status=status,
        content_type="application/json",
        body=json.dumps(payload),
    )


def _install_run_mocks(
    page: Any,
    *,
    export_error: tuple[int, str, str] | None = None,
) -> Dict[str, Any]:
    recorded: Dict[str, Any] = {"requests": []}
    run_payload = {
        "run_id": RUN_ID,
        "workspace_id": WS_ID,
        "job_id": JOB_ID,
        "job_version_id": "22222222-3333-4444-5555-666666666666",
        "permission_revision": 2,
        "status": "completed",
        "provider": "mock",
        "model": "mock-heuristic",
        "total_submitted": 1,
        "total_reviewed": 1,
        "failed_count": 0,
        "candidates": [
            {
                "application_id": "33333333-4444-5555-6666-777777777777",
                "candidate_label": "CAND-001",
                "status": "ranked",
                "rank": 1,
                "score": 88.5,
                "verdict": "Strong match",
                "matches": {},
            }
        ],
    }

    def handle_route(route: Any) -> None:
        req = route.request
        parsed = urlparse(req.url)
        path = parsed.path
        qs = parse_qs(parsed.query)
        headers = {k.lower(): v for k, v in req.headers.items()}
        recorded["requests"].append({"method": req.method, "path": path, "query": qs, "headers": headers})

        if path == "/api/v1/auth/me":
            _json_fulfill(
                route,
                {
                    "user": {"id": ACTOR_ID, "email": "owner@example.local"},
                    "active_workspace_id": WS_ID,
                    "csrf_token": CSRF_TOKEN,
                    "permission_revision": 2,
                    "workspace_role": "owner",
                },
            )
            return
        if path == "/api/v1/workspaces":
            _json_fulfill(
                route,
                {
                    "workspaces": [
                        {
                            "workspace_id": WS_ID,
                            "name": "E2E Workspace",
                            "role": "owner",
                            "permission_revision": 2,
                        }
                    ]
                },
            )
            return
        if path == f"/api/v1/runs/{RUN_ID}":
            _json_fulfill(route, run_payload)
            return
        if path == f"/api/v1/runs/{RUN_ID}/export":
            if export_error is not None:
                status, code, msg = export_error
                _json_fulfill(route, {"error": {"code": code, "message": msg}}, status=status)
                return
            fmt = (qs.get("format") or ["json"])[0]
            if fmt == "csv":
                route.fulfill(
                    status=200,
                    content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="vera-run-{RUN_ID}.csv"'},
                    body="Rank,Candidate,Score\n1,CAND-001,88.5\n",
                )
                return
            if fmt == "xlsx":
                route.fulfill(
                    status=200,
                    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="vera-run-{RUN_ID}.xlsx"'},
                    body=b"PK\x03\x04fake-xlsx-bytes",
                )
                return
            _json_fulfill(route, run_payload)
            return

        _json_fulfill(route, {"error": {"code": "NOT_FOUND", "message": f"Unmocked: {path}"}}, status=404)

    page.route("**/api/v1/**", handle_route)
    return recorded


def _track_errors(page: Any) -> List[str]:
    errors: List[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    return errors


def test_run_export_buttons_download_csv_xlsx_and_json(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(accept_downloads=True)
        errors = _track_errors(page)
        recorded = _install_run_mocks(page)

        page.goto(f"{live_server_url}/web/workspace.html#run/{RUN_ID}")
        page.wait_for_selector("#export")
        assert page.locator("#export-csv").is_visible()
        assert page.locator("#export-xlsx").is_visible()

        with page.expect_download() as csv_dl:
            page.click("#export-csv")
        assert csv_dl.value.suggested_filename == f"vera-run-{RUN_ID}.csv"
        page.wait_for_selector("#notice:has-text('CSV export downloaded.')")

        with page.expect_download() as xlsx_dl:
            page.click("#export-xlsx")
        assert xlsx_dl.value.suggested_filename == f"vera-run-{RUN_ID}.xlsx"
        page.wait_for_selector("#notice:has-text('XLSX export downloaded.')")

        with page.expect_download() as json_dl:
            page.click("#export")
        assert json_dl.value.suggested_filename == "evaluation.json"

        export_reqs = [r for r in recorded["requests"] if r["path"] == f"/api/v1/runs/{RUN_ID}/export"]
        assert len(export_reqs) == 3
        for req in export_reqs:
            assert req["headers"].get("x-workspace-id") == WS_ID
            assert req["headers"].get("x-expected-permission-revision") == "2"
        assert errors == []
        browser.close()


def test_run_export_buttons_show_error_on_forbidden(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = _track_errors(page)
        _install_run_mocks(page, export_error=(403, "FORBIDDEN", "Export permission denied."))

        page.goto(f"{live_server_url}/web/workspace.html#run/{RUN_ID}")
        page.wait_for_selector("#export-csv")
        page.click("#export-csv")
        page.wait_for_selector("[role=alert]:has-text('Export permission denied.')")
        assert page.locator("#notice:visible").count() == 0

        page.click("#export-xlsx")
        page.wait_for_selector("[role=alert]:has-text('Export permission denied.')")
        assert page.locator("#notice:visible").count() == 0
        assert errors == []
        browser.close()


@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 768, "height": 1024},
        {"width": 1280, "height": 800},
    ],
    ids=["mobile-390", "tablet-768", "desktop-1280"],
)
def test_run_export_buttons_responsive_viewports(live_server_url: str, viewport: Dict[str, int]) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport=viewport)
        errors = _track_errors(page)
        _install_run_mocks(page)

        page.goto(f"{live_server_url}/web/workspace.html#run/{RUN_ID}")
        page.wait_for_selector("#export")
        assert page.locator("#export").is_visible()
        assert page.locator("#export-csv").is_visible()
        assert page.locator("#export-xlsx").is_visible()
        assert errors == []
        browser.close()
