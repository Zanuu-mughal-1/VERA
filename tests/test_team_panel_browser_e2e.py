"""Playwright browser E2E tests for Team Management panel visibility, role matrix, and responsive layout.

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
CSRF_TOKEN = "team-e2e-csrf-token"

ACTOR_ID = "00000000-0000-0000-0000-000000000001"
OTHER_OWNER_ID = "00000000-0000-0000-0000-000000000002"
ADMIN_ID = "00000000-0000-0000-0000-000000000003"
RECRUITER_ID = "00000000-0000-0000-0000-000000000004"
HM_ID = "00000000-0000-0000-0000-000000000005"
INTERVIEWER_ID = "00000000-0000-0000-0000-000000000006"
VIEWER_ID = "00000000-0000-0000-0000-000000000007"
NEW_USER_ID = "00000000-0000-0000-0000-000000000099"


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


def _install_team_mocks(
    page: Any,
    *,
    ws_role: str = "owner",
    memberships: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    recorded: Dict[str, Any] = {"requests": []}
    members = list(
        memberships
        if memberships is not None
        else [
            {"user_id": ACTOR_ID, "email": "actor@example.local", "role": ws_role, "is_active": True},
            {"user_id": OTHER_OWNER_ID, "email": "owner2@example.local", "role": "owner", "is_active": True},
            {"user_id": ADMIN_ID, "email": "admin@example.local", "role": "admin", "is_active": True},
            {"user_id": RECRUITER_ID, "email": "recruiter@example.local", "role": "recruiter", "is_active": True},
            {"user_id": HM_ID, "email": "hm@example.local", "role": "hiring_manager", "is_active": True},
            {"user_id": INTERVIEWER_ID, "email": "interviewer@example.local", "role": "interviewer", "is_active": True},
            {"user_id": VIEWER_ID, "email": "viewer@example.local", "role": "viewer", "is_active": False},
        ]
    )

    def handle_route(route: Any) -> None:
        req = route.request
        parsed = urlparse(req.url)
        path = parsed.path
        method = req.method
        recorded["requests"].append(
            {
                "method": method,
                "path": path,
                "headers": dict(req.headers),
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
            if method == "GET":
                _json_fulfill(
                    route,
                    {"workspace_id": WS_ID, "permission_revision": 1, "memberships": members},
                )
                return
            if method == "POST":
                body = json.loads(req.post_data or "{}")
                members.append(
                    {
                        "user_id": body["user_id"],
                        "email": "new@example.local",
                        "role": body["role"],
                        "is_active": True,
                    }
                )
                _json_fulfill(route, {"workspace_id": WS_ID, "user_id": body["user_id"], "role": body["role"]}, status=201)
                return
        if path.startswith(f"/api/v1/workspaces/{WS_ID}/memberships/"):
            uid = path.rsplit("/", 1)[-1]
            if method == "PATCH":
                body = json.loads(req.post_data or "{}")
                for m in members:
                    if m["user_id"] == uid:
                        m["role"] = body.get("role", m["role"])
                        m["is_active"] = bool(body.get("is_active", m["is_active"]))
                _json_fulfill(route, {"workspace_id": WS_ID, "user_id": uid, **body})
                return
            if method == "DELETE":
                members[:] = [m for m in members if m["user_id"] != uid]
                _json_fulfill(route, {"deleted": True, "workspace_id": WS_ID, "user_id": uid})
                return
        if path == f"/api/v1/jobs/{JOB_ID}":
            _json_fulfill(
                route,
                {
                    "job_id": JOB_ID,
                    "workspace_id": WS_ID,
                    "title": "Responsive Test Role",
                    "status": "open",
                    "is_restricted": False,
                    "current_version": 1,
                    "permission_revision": 1,
                    "grant": {"job_role": "hiring_manager", "can_export": True},
                    "versions": [
                        {
                            "job_version_id": "22222222-3333-4444-5555-666666666666",
                            "version": 1,
                            "status": "approved",
                            "role_title": "Responsive Test Role",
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
            _json_fulfill(route, {"workspace_id": WS_ID, "job_id": JOB_ID, "permission_revision": 1, "grants": []})
            return
        if path == f"/api/v1/jobs/{JOB_ID}/runs":
            _json_fulfill(
                route,
                {
                    "workspace_id": WS_ID,
                    "job_id": JOB_ID,
                    "permission_revision": 1,
                    "runs": [
                        {
                            "run_id": "aaaa1111-1111-1111-1111-111111111111",
                            "job_version_id": "v1",
                            "status": "completed",
                            "provider": "mock",
                            "model": "mock-heuristic",
                            "total_submitted": 1,
                            "total_reviewed": 1,
                            "failed_count": 0,
                            "created_at": "2026-12-22T10:00:00+00:00",
                            "completed_at": "2026-12-22T10:01:00+00:00",
                            "status_url": "/api/v1/runs/aaaa1111-1111-1111-1111-111111111111",
                        }
                    ],
                    "next_cursor": "cursor-2",
                    "has_more": True,
                },
            )
            return

        _json_fulfill(route, {"error": {"code": "NOT_FOUND", "message": f"Unmocked: {path}"}}, status=404)

    page.route("**/api/v1/**", handle_route)
    return recorded


@pytest.mark.parametrize(
    "viewport",
    [
        {"width": 390, "height": 844},
        {"width": 768, "height": 1024},
        {"width": 1280, "height": 800},
    ],
    ids=["mobile-390", "tablet-768", "desktop-1280"],
)
def test_team_controls_and_p1_p2_visible_across_viewports(live_server_url: str, viewport: Dict[str, int]) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport=viewport)
        _install_team_mocks(page, ws_role="owner")

        # Team panel controls must be visible on mobile, tablet, and desktop
        page.goto(f"{live_server_url}/web/workspace.html#team")
        form = page.locator(f"form[data-member-form='{RECRUITER_ID}']")
        form.wait_for(state="visible")
        assert form.locator("select[name='role']").is_visible()
        assert form.locator("input[name='is_active']").is_visible()
        assert form.locator("button:has-text('Update')").is_visible()
        assert form.locator(f"button[data-remove-member='{RECRUITER_ID}']").is_visible()
        assert page.locator("#member-add").is_visible()

        # P1 & P2 panels remain visible across all three viewports
        page.goto(f"{live_server_url}/web/workspace.html#job/{JOB_ID}")
        page.wait_for_selector("summary:has-text('Access & export grants')")
        page.click("summary:has-text('Access & export grants')")
        assert page.locator("#grant").is_visible()
        assert page.locator("#runs-list [data-run-id='aaaa1111-1111-1111-1111-111111111111']").is_visible()
        assert page.locator("#load-more-runs").is_visible()
        browser.close()


@pytest.mark.parametrize(
    ("ws_role", "expected_manageable", "expected_assignable", "can_add"),
    [
        ("owner", {ADMIN_ID, RECRUITER_ID, HM_ID, INTERVIEWER_ID, VIEWER_ID}, ["admin", "recruiter", "hiring_manager", "interviewer", "viewer"], True),
        ("admin", {RECRUITER_ID, HM_ID, INTERVIEWER_ID, VIEWER_ID}, ["recruiter", "hiring_manager", "interviewer", "viewer"], True),
        ("recruiter", {INTERVIEWER_ID, VIEWER_ID}, ["interviewer", "viewer"], True),
        ("hiring_manager", {INTERVIEWER_ID, VIEWER_ID}, ["interviewer", "viewer"], True),
        ("interviewer", set(), [], False),
        ("viewer", set(), [], False),
    ],
)
def test_team_role_matrix_visibility(
    live_server_url: str,
    ws_role: str,
    expected_manageable: set[str],
    expected_assignable: List[str],
    can_add: bool,
) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        _install_team_mocks(page, ws_role=ws_role)

        page.goto(f"{live_server_url}/web/workspace.html#team")
        page.wait_for_selector("h1:has-text('Team')")

        actual_ids = set(
            page.eval_on_selector_all(
                "form[data-member-form]",
                "els => els.map(el => el.dataset.memberForm)",
            )
        )
        assert actual_ids == expected_manageable
        assert page.locator("#member-add").count() == (1 if can_add else 0)
        if can_add:
            options = page.eval_on_selector_all(
                "#member-add select[name='role'] option",
                "els => els.map(el => el.value)",
            )
            assert options == expected_assignable

        # Read-only rows must display role and active status exactly once (no duplication)
        readonly_rows = page.locator(".panel .row:not(:has(form[data-member-form]))")
        for idx in range(readonly_rows.count()):
            row = readonly_rows.nth(idx)
            assert row.locator("strong").count() == 1
            assert row.locator("small").count() == 0
            assert row.locator("span").count() == 1
            text = row.inner_text()
            assert text.count("Active") + text.count("Inactive") == 1
        browser.close()


def test_team_add_update_and_remove_with_csrf_on_desktop(live_server_url: str) -> None:
    with sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        recorded = _install_team_mocks(page, ws_role="owner")
        page.goto(f"{live_server_url}/web/workspace.html#team")
        page.wait_for_selector("#member-add")

        # Add member
        page.fill("#member-add input[name='user_id']", NEW_USER_ID)
        page.select_option("#member-add select[name='role']", "viewer")
        page.click("#member-add button:has-text('Add member')")
        page.wait_for_selector(f"form[data-member-form='{NEW_USER_ID}']")
        assert page.locator("#notice:has-text('Workspace member added.')").is_visible()

        # Update member role and deactivate
        form = page.locator(f"form[data-member-form='{NEW_USER_ID}']")
        form.locator("select[name='role']").select_option("interviewer")
        form.locator("input[name='is_active']").uncheck()
        form.locator("button:has-text('Update')").click()
        page.wait_for_selector("#notice:has-text('Workspace member updated.')")
        assert page.locator("#notice:has-text('Workspace member updated.')").is_visible()

        # Remove member
        page.click(f"button[data-remove-member='{NEW_USER_ID}']")
        page.locator("dialog.live-modal [data-confirm-ok]").click()
        page.wait_for_selector(f"form[data-member-form='{NEW_USER_ID}']", state="detached")
        assert page.locator("#notice:has-text('Workspace member removed.')").is_visible()

        post_reqs = [r for r in recorded["requests"] if r["method"] == "POST" and r["path"] == f"/api/v1/workspaces/{WS_ID}/memberships"]
        patch_reqs = [r for r in recorded["requests"] if r["method"] == "PATCH" and r["path"] == f"/api/v1/workspaces/{WS_ID}/memberships/{NEW_USER_ID}"]
        del_reqs = [r for r in recorded["requests"] if r["method"] == "DELETE" and r["path"] == f"/api/v1/workspaces/{WS_ID}/memberships/{NEW_USER_ID}"]

        assert len(post_reqs) == 1
        assert post_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        assert json.loads(post_reqs[0]["body"]) == {"user_id": NEW_USER_ID, "role": "viewer"}

        assert len(patch_reqs) == 1
        assert patch_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        assert json.loads(patch_reqs[0]["body"]) == {"role": "interviewer", "is_active": False}

        assert len(del_reqs) == 1
        assert del_reqs[0]["headers"].get("x-csrf-token") == CSRF_TOKEN
        browser.close()
