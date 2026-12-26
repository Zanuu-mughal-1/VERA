"""Two isolated browser processes against the disposable local registration database."""
import os
import secrets
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from werkzeug.serving import make_server

from app.auth.recovery import issue_code
from app.config import get_settings
from scripts.run_workspace_requests import process_one


@pytest.mark.pg
def test_two_browser_access_and_recovery(web_app, monkeypatch, tmp_path):
    if not os.getenv("TEST_OPERATOR_URL"):
        pytest.skip("Run with the dedicated onboarding database and Playwright")
    browser_api = pytest.importorskip("playwright.sync_api")
    settings = get_settings()
    for key, user in (("TEST_DATABASE_URL", "vera_app"), ("TEST_OPERATOR_URL", "vera_operator")):
        parsed = urlsplit(os.environ[key])
        assert parsed.hostname == "127.0.0.1" and parsed.port == 5432
        assert parsed.username == user and parsed.path == "/vera_signup_test" and not parsed.query
    monkeypatch.setattr(settings, "database_url", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setattr(settings, "workspace_requests_enabled", True)
    monkeypatch.setattr(settings, "session_cookie_secure", False)
    for field in ("session_secret_key", "rate_limit_hmac_key"):
        monkeypatch.setattr(settings, field, secrets.token_urlsafe(40))
    operator = create_engine(os.environ["TEST_OPERATOR_URL"])
    server = make_server("127.0.0.1", 0, web_app.app, threaded=True)
    origin = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    artifacts = Path(os.getenv("VERA_ACCESS_ARTIFACTS", tmp_path))
    artifacts.mkdir(exist_ok=True, parents=True)

    def signup(page):
        email = f"{uuid4()}@example.org"
        page.goto(origin+"/web/sign-up.html")
        page.fill("#email", email)
        page.fill("#password", secrets.token_urlsafe(24))
        page.click("#account button")
        page.wait_for_selector("#first-workspace")
        return email, page.locator("input[readonly]").input_value()

    try:
        with (
            browser_api.sync_playwright() as pw,
            closing(pw.chromium.launch()) as a,
            closing(pw.chromium.launch()) as b,
            closing(b.new_context(viewport={"width": 390, "height": 844})) as member_context,
        ):
            owner = a.new_page(viewport={"width":1366,"height":850})
            member = member_context.new_page()
            for page in (owner,member):
                page.set_default_timeout(8000)
            signup(owner)
            owner.fill("#first-workspace input", "Willow Studio")
            with owner.expect_response(lambda r: r.url.endswith("/api/v1/workspaces") and r.request.method == "POST") as result:
                owner.click("#first-workspace button")
            assert result.value.status == 202
            assert process_one(operator)
            owner.reload()
            owner.wait_for_selector('a[href="#new"]')
            email, uid = signup(member)
            owner.click('a[href="#team"]:visible')
            owner.fill("#member-add input",uid)
            owner.select_option("#member-add select[name=role]","viewer")
            owner.click("#member-add button")
            owner.wait_for_selector("[data-revoke-invitation]")
            member.click("#refresh-access")
            member.click("form[data-invitation] button")
            member.wait_for_selector("#workspace")
            assert "viewer" in member.locator("#workspace option:checked").inner_text()
            assert member.evaluate("document.documentElement.scrollWidth <= innerWidth")
            owner.click("#refresh-access")
            owner.wait_for_selector(f'[data-member-form="{uid}"]')
            owner.goto(origin+"/web/workspace.html?demo=1#new")
            for key, value in dict(title="Engineer", skills="Python", responsibilities="Build tools").items():
                owner.fill(f"#new [name={key}]",value)
            with owner.expect_response(
                lambda r: r.url.endswith("/api/v1/jobs") and r.request.method == "POST"
            ) as create_job:
                owner.click("#new button")
            assert create_job.value.status == 201
            owner.wait_for_url(
                lambda url: urlsplit(url).path.endswith("/workspace.html")
                and urlsplit(url).fragment.startswith("job/")
            )
            revision_alert = owner.locator("#live-alert")

            def retry_revision_change():
                revision_alert.wait_for(state="visible")
                assert revision_alert.inner_text() == "Workspace permission revision changed; refresh authorization."
                owner.click("#live-retry")

            retry_revision_change()
            owner.wait_for_selector("#grants-panel summary")
            owner.click("#grants-panel summary")
            job_url = owner.url
            member.goto(origin+"/web/workspace.html#jobs")
            member.get_by_text("No matching jobs").wait_for()
            owner.select_option("#grant [name=user_id]",uid)
            owner.select_option("#grant [name=job_role]","interviewer")
            assert owner.locator("#grant [name=can_export]").is_disabled()
            # Grant writes also bump the workspace revision. Retry only the stale
            # read through the UI, never the mutation or an arbitrary denial.
            grants_path = f"/api/v1/jobs/{create_job.value.json()['job_id']}/grants"
            with owner.expect_response(
                lambda r: urlsplit(r.url).path == grants_path and r.request.method == "POST"
            ) as grant:
                owner.click("#grant button")
            assert grant.value.status == 201
            assert grant.value.json()["user_id"] == uid
            remove = f'button[data-remove-grant="{uid}"]'
            owner.wait_for_selector(f'{remove}:visible, #live-alert:not(:empty):visible')
            if revision_alert.is_visible():
                retry_revision_change()
            owner.wait_for_selector(remove)
            member.goto(job_url)
            member.wait_for_selector("#job-access-summary")
            assert "Read-only" in member.locator("#job-access-summary").inner_text()
            assert "Export denied" in member.locator("#job-access-summary").inner_text()
            owner.screenshot(path=artifacts/"job-access.png")
            with owner.expect_response(
                lambda r: urlsplit(r.url).path == f"{grants_path}/{uid}" and r.request.method == "DELETE"
            ) as revoked:
                owner.click(remove)
            assert revoked.value.status == 200
            assert revoked.value.json()["deleted"] is True
            owner.wait_for_selector(remove,state="detached")
            owner.wait_for_selector("#grants-panel summary:visible, #live-alert:not(:empty):visible")
            if revision_alert.is_visible():
                retry_revision_change()
            owner.wait_for_selector("#grants-panel summary")
            assert owner.locator(remove).count() == 0
            member.reload()
            member.wait_for_selector("[role=alert]:not(:empty)")
            assert not member.locator("#job-access-summary").count()
            member.goto(origin+"/web/recover.html")
            member.screenshot(path=artifacts/"mobile-recovery.png")
            with operator.begin() as conn:
                code = issue_code(conn,email)
            new_password = secrets.token_urlsafe(24)
            member.fill("#email",email)
            member.fill("#password",new_password)
            member.fill("#recovery-code",code)
            member.click("#account button")
            member.get_by_text("Password updated").wait_for()
            assert member.request.get(origin+"/api/v1/auth/me").status == 401
            member.click('a[href="sign-in.html"]:visible')
            member.fill("#email",email)
            member.fill("#password",new_password)
            member.click("#account button")
            member.wait_for_selector("#workspace")
            sibling = member_context.new_page()
            sibling.goto(origin+"/web/workspace.html#team")
            sibling.wait_for_selector("#logout")
            member.click("#logout")
            sibling.wait_for_url("**/sign-in.html",timeout=5000)
            assert member.request.get(origin+"/api/v1/auth/me").status == 401
            assert owner.request.get(origin+"/api/v1/auth/me").status == 200
    finally:
        operator.dispose()
        server.shutdown()
        server.server_close()
