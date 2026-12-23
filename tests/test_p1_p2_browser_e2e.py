"""Playwright browser E2E tests for P1 grant management and P2 evaluation run history.

Uses the real Flask app serving `Frontend Web/workspace.html` and `workspace/live.js`
on an ephemeral local port, with all `/api/v1/*` calls intercepted via `page.route`
so no production or development database is touched.

Install prerequisites to execute in Chromium:
    .\\.venv\\Scripts\\pip.exe install playwright
    .\\.venv\\Scripts\\playwright.exe install chromium
    .\\.venv\\Scripts\\pytest.exe -vv tests/test_p1_p2_browser_e2e.py
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List
from urllib.parse import parse_qs, urlparse

import pytest
from werkzeug.serving import make_server

from frontend.web_app import app as flask_app

sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")

WS_ID = "a4233913-4f09-4018-afd7-b0a5d4ea32ec"
JOB_ID = "76b23525-300e-4c5e-bd20-6545a7f967bc"
OWNER_ID = "e6d17e5d-da29-450d-a495-d564a91d972e"
MEMBER_ID = "11111111-2222-3333-4444-555555555555"
CSRF_TOKEN = "e2e-csrf-token-value"
RUN_1 = "aaaa1111-1111-1111-1111-111111111111"
RUN_2 = "bbbb2222-2222-2222-2222-222222222222"
RUN_3 = "cccc3333-3333-3333-3333-333333333333"
RUN_4 = "dddd4444-4444-4444-4444-444444444444"
CURSOR_1 = "cursor-page-2"
CURSOR_2 = "cursor-page-3"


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


def _install_api_mocks(
    page: Any,
    *,
    ws_role: str = "owner",
    is_restricted: bool = True,
    job_grant: Dict[str, Any] | None = None,
    initial_grants: List[Dict[str, Any]] | None = None,
    runs_pages: Dict[str, Dict[str, Any]] | None = None,
    grant_post_error: tuple[int, str] | None = None,
    grant_delete_error: tuple[int, str] | None = None,
    fail_runs_cursor: str | None = None,
    defer_runs_cursor: str | None = None,
) -> Dict[str, Any]:
    recorded: Dict[str, Any] = {"requests": [], "deferred": []}
    grants = list(initial_grants or [])
    pages = runs_pages or {
        "": {
            "workspace_id": WS_ID,
            "job_id": JOB_ID,
            "permission_revision": 1,
            "runs": [
                {
                    "run_id": RUN_1,
                    "job_version_id": "v1",
                    "status": "completed",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 2,
                    "total_reviewed": 2,
                    "failed_count": 0,
                    "created_at": "2026-12-22T10:00:00+00:00",
                    "completed_at": "2026-12-22T10:01:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_1}",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        }
    }

    def handle_route(route: Any) -> None:
        req = route.request
        parsed = urlparse(req.url)
        path = parsed.path
        method = req.method
        qs = parse_qs(parsed.query)
        recorded["requests"].append(
            {
                "method": method,
                "path": path,
                "query": qs,
                "headers": dict(req.headers),
                "body": req.post_data,
            }
        )

        if path == "/api/v1/auth/me":
            _json_fulfill(
                route,
                {
                    "user": {"id": OWNER_ID, "email": "owner@example.local"},
                    "active_workspace_id": WS_ID,
                    "csrf_token": CSRF_TOKEN,
                    "permission_revision": 1,
                    "workspace_role": ws_role,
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
                            "role": ws_role,
                            "permission_revision": 1,
                        }
                    ]
                },
            )
            return
        if path == f"/api/v1/workspaces/{WS_ID}/memberships":
            _json_fulfill(
                route,
                {
                    "workspace_id": WS_ID,
                    "permission_revision": 1,
                    "memberships": [
                        {"user_id": OWNER_ID, "email": "owner@example.local", "role": ws_role, "is_active": True},
                        {"user_id": MEMBER_ID, "email": "member@example.local", "role": "recruiter", "is_active": True},
                    ],
                },
            )
            return
        if path == f"/api/v1/jobs/{JOB_ID}":
            _json_fulfill(
                route,
                {
                    "job_id": JOB_ID,
                    "workspace_id": WS_ID,
                    "title": "Senior Python Engineer",
                    "status": "open",
                    "is_restricted": is_restricted,
                    "current_version": 1,
                    "permission_revision": 1,
                    "grant": job_grant,
                    "versions": [
                        {
                            "job_version_id": "22222222-3333-4444-5555-666666666666",
                            "version": 1,
                            "status": "approved",
                            "role_title": "Senior Python Engineer",
                            "location": "Remote",
                        }
                    ],
                },
            )
            return
        if path == f"/api/v1/jobs/{JOB_ID}/applications":
            _json_fulfill(route, {"applications": [], "next_cursor": None, "has_more": False})
            return
        if path == f"/api/v1/jobs/{JOB_ID}/grants":
            if method == "GET":
                _json_fulfill(
                    route,
                    {"workspace_id": WS_ID, "job_id": JOB_ID, "permission_revision": 1, "grants": grants},
                )
                return
            if method == "POST":
                if grant_post_error is not None:
                    code, msg = grant_post_error
                    _json_fulfill(route, {"error": {"code": "FORBIDDEN", "message": msg}}, status=code)
                    return
                body = json.loads(req.post_data or "{}")
                grants[:] = [g for g in grants if g["user_id"] != body["user_id"]]
                grants.append(
                    {
                        "user_id": body["user_id"],
                        "job_role": body["job_role"],
                        "can_export": bool(body.get("can_export")) and body["job_role"] != "interviewer",
                    }
                )
                _json_fulfill(
                    route,
                    {
                        "workspace_id": WS_ID,
                        "job_id": JOB_ID,
                        "user_id": body["user_id"],
                        "job_role": body["job_role"],
                        "can_export": bool(body.get("can_export")) and body["job_role"] != "interviewer",
                    },
                    status=201,
                )
                return
        if path.startswith(f"/api/v1/jobs/{JOB_ID}/grants/") and method == "DELETE":
            if grant_delete_error is not None:
                code, msg = grant_delete_error
                _json_fulfill(route, {"error": {"code": "FORBIDDEN", "message": msg}}, status=code)
                return
            target_uid = path.rsplit("/", 1)[-1]
            grants[:] = [g for g in grants if g["user_id"] != target_uid]
            _json_fulfill(route, {"deleted": True, "job_id": JOB_ID, "user_id": target_uid})
            return
        if path == f"/api/v1/jobs/{JOB_ID}/runs":
            cursor = (qs.get("cursor") or [""])[0]
            if fail_runs_cursor and cursor == fail_runs_cursor:
                _json_fulfill(
                    route,
                    {"error": {"code": "BACKEND_ERROR", "message": "Unable to load more runs."}},
                    status=500,
                )
                return
            payload = pages.get(cursor, {"runs": [], "next_cursor": None, "has_more": False})
            if defer_runs_cursor and cursor == defer_runs_cursor:
                recorded["deferred"].append((route, payload))
                return
            _json_fulfill(route, payload)
            return

        _json_fulfill(route, {"error": {"code": "NOT_FOUND", "message": f"Unmocked: {path}"}}, status=404)

    page.route("**/api/v1/**", handle_route)
    return recorded


def test_p1_grant_management_add_interviewer_guard_and_remove(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        recorded = _install_api_mocks(
            page,
            ws_role="owner",
            is_restricted=True,
            job_grant={"job_role": "hiring_manager", "can_export": True},
            initial_grants=[{"user_id": OWNER_ID, "job_role": "hiring_manager", "can_export": True}],
        )

        page.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page.wait_for_selector("summary:has-text('Access & export grants')")
        page.click("summary:has-text('Access & export grants')")

        # Interviewer disables & unchecks export checkbox
        page.select_option("#grant select[name='user_id']", MEMBER_ID)
        page.check("#grant input[name='can_export']")
        page.select_option("#grant select[name='job_role']", "interviewer")
        assert page.is_disabled("#grant input[name='can_export']")
        assert not page.is_checked("#grant input[name='can_export']")

        # Switch to job_recruiter, enable export, submit grant
        page.select_option("#grant select[name='job_role']", "job_recruiter")
        page.check("#grant input[name='can_export']")
        page.click("#grant button:has-text('Save grant')")
        page.wait_for_selector("[data-remove-grant='" + MEMBER_ID + "']")

        post_reqs = [
            r for r in recorded["requests"] if r["method"] == "POST" and r["path"] == f"/api/v1/jobs/{JOB_ID}/grants"
        ]
        assert len(post_reqs) == 1
        assert post_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        assert json.loads(post_reqs[0]["body"]) == {
            "user_id": MEMBER_ID,
            "job_role": "job_recruiter",
            "can_export": True,
        }
        assert page.locator("#grants-panel strong", has_text="member@example.local").is_visible()
        assert page.locator("#notice:has-text('Job grant saved.')").is_visible()
        assert page.locator("#grants-panel").evaluate("el => el.open")

        # Remove the grant and verify DELETE includes X-CSRF-Token
        page.click(f"[data-remove-grant='{MEMBER_ID}']")
        page.wait_for_selector(f"[data-remove-grant='{MEMBER_ID}']", state="detached")
        assert page.locator("#notice:has-text('Job grant removed.')").is_visible()
        assert page.locator("#grants-panel").evaluate("el => el.open")
        del_reqs = [
            r
            for r in recorded["requests"]
            if r["method"] == "DELETE" and r["path"] == f"/api/v1/jobs/{JOB_ID}/grants/{MEMBER_ID}"
        ]
        assert len(del_reqs) == 1
        assert del_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        browser.close()


def test_p1_unauthorized_hidden_and_owner_non_hm_visible_and_error_handling(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()

        # Unauthorized viewer cannot see grant controls
        page_viewer = browser.new_page()
        _install_api_mocks(
            page_viewer,
            ws_role="viewer",
            is_restricted=False,
            job_grant={"job_role": "job_viewer", "can_export": False},
        )
        page_viewer.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_viewer.wait_for_selector("h1:has-text('Senior Python Engineer')")
        assert page_viewer.locator("#grant").count() == 0
        page_viewer.close()

        # Owner with non-hiring_manager grant on restricted job DOES see grant panel
        page_owner = browser.new_page()
        _install_api_mocks(
            page_owner,
            ws_role="owner",
            is_restricted=True,
            job_grant={"job_role": "job_viewer", "can_export": False},
            initial_grants=[{"user_id": MEMBER_ID, "job_role": "job_viewer", "can_export": False}],
            grant_post_error=(403, "Export grant denied by policy."),
            grant_delete_error=(403, "Grant removal denied by policy."),
        )
        page_owner.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_owner.wait_for_selector("summary:has-text('Access & export grants')")
        page_owner.click("summary:has-text('Access & export grants')")
        page_owner.click("#grant button:has-text('Save grant')")
        page_owner.wait_for_selector("[role=alert]:has-text('Export grant denied by policy.')")
        assert page_owner.locator("#grant-status:has-text('Export grant denied by policy.')").is_visible()
        assert page_owner.locator("#grants-panel").evaluate("el => el.open")
        page_owner.click(f"[data-remove-grant='{MEMBER_ID}']")
        page_owner.wait_for_selector("[role=alert]:has-text('Grant removal denied by policy.')")
        assert page_owner.locator("#grant-status:has-text('Grant removal denied by policy.')").is_visible()
        assert page_owner.locator("#grants-panel").evaluate("el => el.open")
        assert page_owner.locator("h1:has-text('Senior Python Engineer')").is_visible()
        browser.close()


def test_p2_evaluation_run_history_pagination_dedup_and_error_state(live_server_url: str) -> None:
    runs_pages = {
        "": {
            "workspace_id": WS_ID,
            "job_id": JOB_ID,
            "permission_revision": 1,
            "runs": [
                {
                    "run_id": RUN_1,
                    "job_version_id": "v1",
                    "status": "completed",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 3,
                    "total_reviewed": 3,
                    "failed_count": 0,
                    "created_at": "2026-12-22T10:00:00+00:00",
                    "completed_at": "2026-12-22T10:01:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_1}",
                }
            ],
            "next_cursor": CURSOR_1,
            "has_more": True,
        },
        CURSOR_1: {
            "workspace_id": WS_ID,
            "job_id": JOB_ID,
            "permission_revision": 1,
            "runs": [
                # Duplicate RUN_1 must not render twice
                {
                    "run_id": RUN_1,
                    "job_version_id": "v1",
                    "status": "completed",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 3,
                    "total_reviewed": 3,
                    "failed_count": 0,
                    "created_at": "2026-12-22T10:00:00+00:00",
                    "completed_at": "2026-12-22T10:01:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_1}",
                },
                {
                    "run_id": RUN_2,
                    "job_version_id": "v1",
                    "status": "partial",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 2,
                    "total_reviewed": 1,
                    "failed_count": 1,
                    "created_at": "2026-12-22T09:00:00+00:00",
                    "completed_at": "2026-12-22T09:01:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_2}",
                },
                # Duplicate RUN_2 within the same incoming page must not render twice
                {
                    "run_id": RUN_2,
                    "job_version_id": "v1",
                    "status": "partial",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 2,
                    "total_reviewed": 1,
                    "failed_count": 1,
                    "created_at": "2026-12-22T09:00:00+00:00",
                    "completed_at": "2026-12-22T09:01:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_2}",
                },
                {
                    "run_id": RUN_4,
                    "job_version_id": "v1",
                    "status": "completed",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 4,
                    "total_reviewed": 4,
                    "failed_count": 0,
                    "created_at": "2026-12-22T08:30:00+00:00",
                    "completed_at": "2026-12-22T08:31:00+00:00",
                    "status_url": f"/api/v1/runs/{RUN_4}",
                },
            ],
            "next_cursor": CURSOR_2,
            "has_more": True,
        },
        CURSOR_2: {
            "workspace_id": WS_ID,
            "job_id": JOB_ID,
            "permission_revision": 1,
            "runs": [
                {
                    "run_id": RUN_3,
                    "job_version_id": "v1",
                    "status": "queued",
                    "provider": "mock",
                    "model": "mock-heuristic",
                    "total_submitted": 1,
                    "total_reviewed": 0,
                    "failed_count": 0,
                    "created_at": "2026-12-22T08:00:00+00:00",
                    "completed_at": None,
                    "status_url": f"/api/v1/runs/{RUN_3}",
                }
            ],
            "next_cursor": None,
            "has_more": False,
        },
    }

    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        recorded = _install_api_mocks(
            page,
            ws_role="owner",
            is_restricted=True,
            job_grant={"job_role": "hiring_manager", "can_export": True},
            runs_pages=runs_pages,
            defer_runs_cursor=CURSOR_1,
        )

        page.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page.wait_for_selector(f"#runs-list [data-run-id='{RUN_1}']")
        assert page.locator(f"#runs-list a[href='#run/{RUN_1}']").is_visible()
        assert page.locator("#load-more-runs").is_visible()

        # Click Load more -> verify button stays disabled while request is in flight
        page.click("#load-more-runs")
        page.wait_for_function("() => document.querySelector('#load-more-runs')?.disabled === true")
        assert page.is_disabled("#load-more-runs")
        assert page.locator("#runs-status:has-text('Loading more runs…')").is_visible()
        assert len(recorded["deferred"]) == 1
        deferred_route, deferred_payload = recorded["deferred"].pop()
        _json_fulfill(deferred_route, deferred_payload)

        # Verify cursor sent, duplicate RUN_1 & repeated incoming RUN_2 filtered, order preserved
        page.wait_for_selector(f"#runs-list [data-run-id='{RUN_2}']")
        assert page.locator(f"#runs-list [data-run-id='{RUN_1}']").count() == 1
        assert page.locator(f"#runs-list [data-run-id='{RUN_2}']").count() == 1
        assert page.locator(f"#runs-list [data-run-id='{RUN_4}']").count() == 1
        assert page.eval_on_selector_all(
            "#runs-list [data-run-id]",
            "els => els.map(el => el.dataset.runId)",
        ) == [RUN_1, RUN_2, RUN_4]

        # Load final page -> button disappears
        page.click("#load-more-runs")
        page.wait_for_selector(f"#runs-list [data-run-id='{RUN_3}']")
        assert page.locator("#load-more-runs").count() == 0
        assert page.eval_on_selector_all(
            "#runs-list [data-run-id]",
            "els => els.map(el => el.dataset.runId)",
        ) == [RUN_1, RUN_2, RUN_4, RUN_3]

        cursors_sent = [
            (r["query"].get("cursor") or [""])[0]
            for r in recorded["requests"]
            if r["method"] == "GET" and r["path"] == f"/api/v1/jobs/{JOB_ID}/runs"
        ]
        assert cursors_sent == ["", CURSOR_1, CURSOR_2]
        page.close()

        # Failed next-page request keeps existing rows intact and shows error
        page_err = browser.new_page()
        _install_api_mocks(
            page_err,
            ws_role="owner",
            is_restricted=True,
            job_grant={"job_role": "hiring_manager", "can_export": True},
            runs_pages=runs_pages,
            fail_runs_cursor=CURSOR_1,
        )
        page_err.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_err.wait_for_selector("#load-more-runs")
        page_err.click("#load-more-runs")
        page_err.wait_for_selector("#runs-status:has-text('Unable to load more runs.')")
        assert page_err.locator(f"#runs-list [data-run-id='{RUN_1}']").count() == 1
        assert page_err.locator("#load-more-runs").is_visible()
        browser.close()


def test_job_access_summary_and_team_link_visibility(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()

        # 1. Interviewer: sees read-only summary with Export denied, NO grants panel, NO team link, NO writer controls
        page_int = browser.new_page()
        _install_api_mocks(
            page_int,
            ws_role="interviewer",
            is_restricted=True,
            job_grant={"job_role": "interviewer", "can_export": True},  # even if stale flag were true, UI denies
        )
        page_int.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_int.wait_for_selector("#job-access-summary")
        assert page_int.locator("#job-access-summary").inner_text() == "Your access: Interviewer · Read-only · Export denied"
        assert page_int.locator("#grants-panel").count() == 0
        assert page_int.locator("#manage-team-link").count() == 0
        assert page_int.locator("#metadata").count() == 0
        assert page_int.locator("#run").count() == 0
        assert page_int.locator("#runs-list").is_visible()
        page_int.close()

        # 2. Job viewer: read-only summary
        page_viewer = browser.new_page()
        _install_api_mocks(
            page_viewer,
            ws_role="viewer",
            is_restricted=True,
            job_grant={"job_role": "job_viewer", "can_export": False},
        )
        page_viewer.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_viewer.wait_for_selector("#job-access-summary")
        assert page_viewer.locator("#job-access-summary").inner_text() == "Your access: Job viewer · Read-only · Export denied"
        assert page_viewer.locator("#grants-panel").count() == 0
        assert page_viewer.locator("#manage-team-link").count() == 0
        page_viewer.close()

        # 3. Job recruiter with export allowed: can edit, NO grants panel, NO team link
        page_rec = browser.new_page()
        _install_api_mocks(
            page_rec,
            ws_role="recruiter",
            is_restricted=True,
            job_grant={"job_role": "job_recruiter", "can_export": True},
        )
        page_rec.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page_rec.wait_for_selector("#job-access-summary")
        assert page_rec.locator("#job-access-summary").inner_text() == "Your access: Job recruiter · Can edit · Export allowed"
        assert page_rec.locator("#grants-panel").count() == 0
        assert page_rec.locator("#manage-team-link").count() == 0
        page_rec.close()

        # 4. Hiring manager grant with workspace role recruiter or hiring_manager (rank > 1): sees grants panel AND #manage-team-link
        for ws_role in ("recruiter", "hiring_manager"):
            page_hm = browser.new_page()
            _install_api_mocks(
                page_hm,
                ws_role=ws_role,
                is_restricted=True,
                job_grant={"job_role": "hiring_manager", "can_export": True},
            )
            page_hm.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
            page_hm.wait_for_selector("#job-access-summary")
            assert page_hm.locator("#job-access-summary").inner_text() == "Your access: Hiring manager · Can edit · Export allowed"
            page_hm.click("summary:has-text('Access & export grants')")
            assert page_hm.locator("#grant").is_visible()
            team_link = page_hm.locator("#manage-team-link")
            assert team_link.is_visible()
            assert team_link.get_attribute("href") == "#team"
            page_hm.close()

        # 4b. Hiring manager grant with workspace role interviewer or viewer (rank 1): sees grants panel, NO #manage-team-link
        for ws_role in ("interviewer", "viewer"):
            page_hm_low = browser.new_page()
            _install_api_mocks(
                page_hm_low,
                ws_role=ws_role,
                is_restricted=True,
                job_grant={"job_role": "hiring_manager", "can_export": True},
            )
            page_hm_low.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
            page_hm_low.wait_for_selector("#job-access-summary")
            page_hm_low.click("summary:has-text('Access & export grants')")
            assert page_hm_low.locator("#grant").is_visible()
            assert page_hm_low.locator("#manage-team-link").count() == 0
            page_hm_low.close()

        # 5. Owner / admin: sees grants panel AND #manage-team-link pointing to #team
        for ws_role, expected_label in [("owner", "Hiring manager"), ("admin", "Hiring manager")]:
            page_adm = browser.new_page()
            _install_api_mocks(
                page_adm,
                ws_role=ws_role,
                is_restricted=True,
                job_grant={"job_role": "hiring_manager", "can_export": True},
            )
            page_adm.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
            page_adm.wait_for_selector("#job-access-summary")
            assert page_adm.locator("#job-access-summary").inner_text() == f"Your access: {expected_label} · Can edit · Export allowed"
            page_adm.click("summary:has-text('Access & export grants')")
            team_link = page_adm.locator("#manage-team-link")
            assert team_link.is_visible()
            assert team_link.get_attribute("href") == "#team"
            page_adm.close()

        browser.close()
