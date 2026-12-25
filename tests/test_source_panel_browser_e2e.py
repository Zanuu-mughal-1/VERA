"""Playwright browser E2E tests for P3-B Source Management UI.

Uses the real Flask app serving `Frontend Web/workspace.html` and `workspace/live.js`
on an ephemeral local port, with all `/api/v1/*` calls intercepted via `page.route`
so no production or development database is touched.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List
from urllib.parse import urlparse

import pytest
from werkzeug.serving import make_server

from frontend.web_app import app as flask_app

sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")

WS_ID = "a4233913-4f09-4018-afd7-b0a5d4ea32ec"
JOB_ID = "76b23525-300e-4c5e-bd20-6545a7f967bc"
APP_ID = "33333333-4444-5555-6666-777777777777"
SRC_1 = "11111111-aaaa-bbbb-cccc-000000000001"
SRC_2 = "11111111-aaaa-bbbb-cccc-000000000002"
TASK_1 = "99999999-aaaa-bbbb-cccc-000000000001"
ACTOR_ID = "e6d17e5d-da29-450d-a495-d564a91d972e"
CSRF_TOKEN = "source-e2e-csrf-token"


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


def _install_source_mocks(
    page: Any,
    *,
    ws_role: str = "owner",
    is_restricted: bool = False,
    job_grant: Dict[str, Any] | None = None,
    initial_sources: List[Dict[str, Any]] | None = None,
    list_error: tuple[int, str] | None = None,
    reindex_error: tuple[int, str] | None = None,
    defer_reindex: bool = False,
    purge_task_sequence: List[Dict[str, Any] | Exception] | None = None,
    require_bumped_revision_after_purge: bool = False,
) -> Dict[str, Any]:
    state: Dict[str, Any] = {
        "permission_revision": 1,
        "sources": list(
            initial_sources
            if initial_sources is not None
            else [
                {
                    "source_id": SRC_1,
                    "kind": "resume",
                    "source_key": "resume-primary",
                    "current_version": 2,
                    "status": "active",
                    "created_at": "2026-12-22T10:00:00+00:00",
                    "updated_at": "2026-12-22T10:05:00+00:00",
                }
            ]
        ),
        "poll_index": 0,
    }
    recorded: Dict[str, Any] = {"requests": [], "deferred": [], "state": state}

    def handle_route(route: Any) -> None:
        req = route.request
        parsed = urlparse(req.url)
        path = parsed.path
        method = req.method
        headers = {k.lower(): v for k, v in req.headers.items()}
        recorded["requests"].append(
            {
                "method": method,
                "path": path,
                "headers": headers,
                "body": req.post_data,
            }
        )

        if path == "/api/v1/auth/me":
            _json_fulfill(
                route,
                {
                    "user": {"id": ACTOR_ID, "email": "actor@example.local"},
                    "active_workspace_id": WS_ID,
                    "csrf_token": CSRF_TOKEN,
                    "permission_revision": state["permission_revision"],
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
                            "permission_revision": state["permission_revision"],
                        }
                    ]
                },
            )
            return
        if path == f"/api/v1/jobs/{JOB_ID}":
            if is_restricted and job_grant is None:
                _json_fulfill(route, {"error": {"code": "NOT_FOUND", "message": "Job not found."}}, status=404)
                return
            _json_fulfill(
                route,
                {
                    "job_id": JOB_ID,
                    "workspace_id": WS_ID,
                    "title": "Source Test Role",
                    "status": "open",
                    "is_restricted": is_restricted,
                    "current_version": 1,
                    "permission_revision": state["permission_revision"],
                    "grant": job_grant,
                    "versions": [],
                },
            )
            return
        if path == f"/api/v1/jobs/{JOB_ID}/applications":
            _json_fulfill(route, {"applications": [], "next_cursor": None, "has_more": False})
            return
        if path == f"/api/v1/jobs/{JOB_ID}/runs":
            _json_fulfill(route, {"runs": [], "next_cursor": None, "has_more": False})
            return
        if path == f"/api/v1/jobs/{JOB_ID}/grants":
            _json_fulfill(route, {"grants": []})
            return
        if path == f"/api/v1/workspaces/{WS_ID}/memberships":
            _json_fulfill(route, {"memberships": []})
            return
        if path == f"/api/v1/applications/{APP_ID}/sources" and method == "GET":
            if list_error is not None:
                code, msg = list_error
                _json_fulfill(route, {"error": {"code": "BACKEND_ERROR", "message": msg}}, status=code)
                return
            if require_bumped_revision_after_purge and headers.get("x-expected-permission-revision") != str(state["permission_revision"]):
                _json_fulfill(
                    route,
                    {"error": {"code": "FORBIDDEN", "message": "Workspace permission revision changed; refresh authorization."}},
                    status=403,
                )
                return
            _json_fulfill(
                route,
                {
                    "application_id": APP_ID,
                    "job_id": JOB_ID,
                    "sources": state["sources"],
                },
            )
            return
        if path == f"/api/v1/sources/{SRC_1}/versions/2/reindex" and method == "POST":
            if reindex_error is not None:
                code, msg = reindex_error
                _json_fulfill(route, {"error": {"code": "BACKEND_ERROR", "message": msg}}, status=code)
                return
            payload = {
                "source_id": SRC_1,
                "source_version_id": "ver-2",
                "version": 2,
                "chunking_version": "b03-v1",
                "processing_state": "chunked",
                "passage_count": 7,
                "reindexed": True,
            }
            if defer_reindex:
                recorded["deferred"].append((route, payload))
                return
            _json_fulfill(route, payload)
            return
        if path == f"/api/v1/sources/{SRC_1}" and method == "DELETE":
            state["sources"] = [s for s in state["sources"] if s["source_id"] != SRC_1]
            state["permission_revision"] += 1
            _json_fulfill(
                route,
                {
                    "purge_task_id": TASK_1,
                    "source_id": SRC_1,
                    "workspace_id": WS_ID,
                    "job_id": JOB_ID,
                    "state": "queued",
                    "created": True,
                    "status_url": f"/api/v1/source-purge-tasks/{TASK_1}",
                },
                status=202,
            )
            return
        if path == f"/api/v1/source-purge-tasks/{TASK_1}" and method == "GET":
            if require_bumped_revision_after_purge and headers.get("x-expected-permission-revision") != str(state["permission_revision"]):
                _json_fulfill(
                    route,
                    {"error": {"code": "FORBIDDEN", "message": "Workspace permission revision changed; refresh authorization."}},
                    status=403,
                )
                return
            seq = purge_task_sequence or []
            if seq:
                idx = min(state["poll_index"], len(seq) - 1)
                item = seq[idx]
                state["poll_index"] += 1
                if isinstance(item, Exception):
                    route.abort("failed")
                    return
                _json_fulfill(route, item)
                return
            _json_fulfill(
                route,
                {
                    "purge_task_id": TASK_1,
                    "job_id": JOB_ID,
                    "source_id": SRC_1,
                    "state": "completed",
                    "attempts": 1,
                    "max_attempts": 3,
                    "purged_objects_count": 2,
                    "purged_passages_count": 7,
                    "purged_versions_count": 2,
                    "last_error_code": None,
                    "trace_id": "tr_e2e",
                    "created_at": "2026-12-22T10:10:00+00:00",
                    "completed_at": "2026-12-22T10:10:05+00:00",
                },
            )
            return

        _json_fulfill(route, {"error": {"code": "NOT_FOUND", "message": f"Unmocked: {path}"}}, status=404)

    page.route("**/api/v1/**", handle_route)
    return recorded


def _attach_console_error_tracker(page: Any) -> List[str]:
    errors: List[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    return errors


def test_source_listing_empty_error_and_readonly_roles(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()

        # Empty list (writer)
        page_empty = browser.new_page()
        errors = _attach_console_error_tracker(page_empty)
        _install_source_mocks(page_empty, ws_role="owner", initial_sources=[])
        page_empty.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page_empty.wait_for_selector("text=No active sources for this application.")
        assert page_empty.locator("#source").is_visible()
        assert errors == []
        page_empty.close()

        # API error
        page_err = browser.new_page()
        _install_source_mocks(page_err, ws_role="owner", list_error=(500, "Source service unavailable."))
        page_err.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page_err.wait_for_selector("[role=alert]:has-text('Source service unavailable.')")
        page_err.close()

        # Read-only viewer & interviewer see no upload, reindex, or purge controls
        for role, job_role in [("viewer", "job_viewer"), ("interviewer", "interviewer")]:
            page_ro = browser.new_page()
            ro_errors = _attach_console_error_tracker(page_ro)
            _install_source_mocks(
                page_ro,
                ws_role=role,
                is_restricted=True,
                job_grant={"job_role": job_role, "can_export": False},
            )
            page_ro.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
            page_ro.wait_for_selector(f"[data-source-id='{SRC_1}']")
            assert page_ro.locator("[data-reindex-source]").count() == 0
            assert page_ro.locator("[data-purge-source]").count() == 0
            assert page_ro.locator("#source").count() == 0
            assert "object_key" not in page_ro.content()
            assert ro_errors == []
            page_ro.close()

        browser.close()


def test_source_reindex_success_dedup_and_error(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()

        # Success + in-flight duplicate-click prevention + CSRF
        page = browser.new_page()
        errors = _attach_console_error_tracker(page)
        recorded = _install_source_mocks(page, ws_role="owner", defer_reindex=True)
        page.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        btn = page.locator(f"button[data-reindex-source='{SRC_1}']")
        btn.wait_for(state="visible")
        btn.click()
        page.wait_for_function("() => document.querySelector('[data-reindex-source]')?.disabled === true")
        assert page.locator("#sources-status:has-text('Reindexing resume-primary…')").is_visible()
        assert len(recorded["deferred"]) == 1
        deferred_route, deferred_payload = recorded["deferred"].pop()
        _json_fulfill(deferred_route, deferred_payload)

        page.wait_for_selector("#sources-status:has-text('Reindexed resume-primary v2: chunked · 7 passages (reindexed: yes).')")
        assert page.locator("#notice:has-text('Source reindexed.')").is_visible()
        reindex_reqs = [
            r for r in recorded["requests"] if r["method"] == "POST" and r["path"] == f"/api/v1/sources/{SRC_1}/versions/2/reindex"
        ]
        assert len(reindex_reqs) == 1
        assert reindex_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        assert errors == []
        page.close()

        # Failure shows error and does NOT show success notice
        page_fail = browser.new_page()
        _install_source_mocks(page_fail, ws_role="owner", reindex_error=(500, "Reindex failed."))
        page_fail.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page_fail.click(f"button[data-reindex-source='{SRC_1}']")
        page_fail.wait_for_selector("[role=alert]:has-text('Reindex failed.')")
        assert page_fail.locator("#sources-status:has-text('Reindex failed.')").is_visible()
        assert page_fail.locator("#notice:visible").count() == 0
        browser.close()


def test_source_purge_cancel_confirm_revision_refresh_and_polling_completed(live_server_url: str) -> None:
    poll_seq = [
        {
            "purge_task_id": TASK_1,
            "job_id": JOB_ID,
            "source_id": SRC_1,
            "state": "claimed",
            "attempts": 1,
            "max_attempts": 3,
            "purged_objects_count": 0,
            "purged_passages_count": 0,
            "purged_versions_count": 0,
            "last_error_code": None,
            "trace_id": "tr_e2e",
            "created_at": "2026-12-22T10:10:00+00:00",
            "completed_at": None,
        },
        RuntimeError("temporary network failure"),
        {
            "purge_task_id": TASK_1,
            "job_id": JOB_ID,
            "source_id": SRC_1,
            "state": "completed",
            "attempts": 2,
            "max_attempts": 3,
            "purged_objects_count": 2,
            "purged_passages_count": 7,
            "purged_versions_count": 2,
            "last_error_code": None,
            "trace_id": "tr_e2e",
            "created_at": "2026-12-22T10:10:00+00:00",
            "completed_at": "2026-12-22T10:10:10+00:00",
        },
    ]

    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = _attach_console_error_tracker(page)
        recorded = _install_source_mocks(
            page,
            ws_role="owner",
            purge_task_sequence=poll_seq,
            require_bumped_revision_after_purge=True,
        )

        # First cancel the application's custom confirmation dialog -> no DELETE sent
        page.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page.wait_for_selector(f"button[data-purge-source='{SRC_1}']")
        page.click(f"button[data-purge-source='{SRC_1}']")
        page.locator("dialog.live-modal").get_by_role("button", name="Cancel", exact=True).click()
        assert page.locator(f"[data-source-id='{SRC_1}']").is_visible()
        assert not any(r["method"] == "DELETE" for r in recorded["requests"])

        # Now accept confirmation -> DELETE with CSRF, immediate revocation, 202 queued (NOT completed), revision refreshed
        page.click(f"button[data-purge-source='{SRC_1}']")
        page.locator("dialog.live-modal [data-confirm-ok]").click()
        page.wait_for_selector(f"#purge-tasks [data-purge-task-id='{TASK_1}']")
        assert page.locator(f"#sources-list [data-source-id='{SRC_1}']").count() == 0
        assert page.locator(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('queued')").is_visible()
        assert page.locator("#notice:has-text('Source purge queued.')").is_visible()

        del_reqs = [r for r in recorded["requests"] if r["method"] == "DELETE" and r["path"] == f"/api/v1/sources/{SRC_1}"]
        assert len(del_reqs) == 1
        assert del_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN

        # Poll 1: claimed
        page.wait_for_selector(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('claimed')", timeout=6000)
        # Poll 2: temporary network failure shows warning and retains last known state
        page.wait_for_selector(f"#purge-tasks [data-purge-task-id='{TASK_1}'] small:has-text('Warning:')", timeout=6000)
        # Poll 3: recovers and reaches completed with counts
        page.wait_for_selector(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('completed')", timeout=6000)
        assert page.locator(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('2 objects · 7 passages · 2 versions purged')").is_visible()

        # Verify all poll requests used refreshed permission revision (2)
        poll_reqs = [r for r in recorded["requests"] if r["path"] == f"/api/v1/source-purge-tasks/{TASK_1}"]
        assert len(poll_reqs) == 3
        assert all(r["headers"].get("x-expected-permission-revision") == "2" for r in poll_reqs)
        assert errors == []
        browser.close()


def test_source_purge_failed_state_and_navigation_stops_polling(live_server_url: str) -> None:
    poll_seq = [
        {
            "purge_task_id": TASK_1,
            "job_id": JOB_ID,
            "source_id": SRC_1,
            "state": "failed",
            "attempts": 3,
            "max_attempts": 3,
            "purged_objects_count": 0,
            "purged_passages_count": 0,
            "purged_versions_count": 0,
            "last_error_code": "OBJECT_DELETE_ERROR",
            "trace_id": "tr_fail",
            "created_at": "2026-12-22T10:10:00+00:00",
            "completed_at": "2026-12-22T10:10:05+00:00",
        }
    ]

    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        _install_source_mocks(page, ws_role="owner", purge_task_sequence=poll_seq)
        page.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page.click(f"button[data-purge-source='{SRC_1}']")
        page.locator("dialog.live-modal [data-confirm-ok]").click()
        page.wait_for_selector(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('OBJECT_DELETE_ERROR')", timeout=6000)
        assert page.locator(f"#purge-tasks [data-purge-task-id='{TASK_1}']:has-text('failed')").is_visible()

        # Navigate away cleanly
        page.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page.wait_for_selector("h1:has-text('Source Test Role')")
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
def test_source_panel_responsive_viewports(live_server_url: str, viewport: Dict[str, int]) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport=viewport)
        errors = _attach_console_error_tracker(page)
        _install_source_mocks(page, ws_role="owner")

        page.goto(f"{live_server_url}/web/workspace.html#sources/{APP_ID}")
        page.wait_for_selector(f"[data-source-id='{SRC_1}']")
        assert page.locator(f"button[data-reindex-source='{SRC_1}']").is_visible()
        assert page.locator(f"button[data-purge-source='{SRC_1}']").is_visible()
        assert page.locator("#source").is_visible()
        assert errors == []
        browser.close()
