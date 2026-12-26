"""Authenticated browser journeys against the disposable local registration database."""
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


@pytest.fixture
def workspace_owner(web_app, monkeypatch):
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

    def signup(page):
        email = f"{uuid4()}@example.org"
        page.goto(origin+"/web/sign-up.html")
        page.fill("#email", email)
        page.fill("#password", secrets.token_urlsafe(24))
        page.click("#account button")
        page.wait_for_selector("#first-workspace")
        return email, page.locator("input[readonly]").input_value()

    try:
        with browser_api.sync_playwright() as pw, closing(pw.chromium.launch()) as browser:
            owner = browser.new_page(viewport={"width": 1366, "height": 850})
            owner.set_default_timeout(8000)
            signup(owner)
            owner.fill("#first-workspace input", "Willow Studio")
            with owner.expect_response(lambda r: r.url.endswith("/api/v1/workspaces") and r.request.method == "POST") as result:
                owner.click("#first-workspace button")
            assert result.value.status == 202
            assert process_one(operator)
            owner.reload()
            owner.wait_for_selector('a[href="#new"]')
            yield owner, origin, pw, operator, signup
    finally:
        operator.dispose()
        server.shutdown()
        server.server_close()


@pytest.mark.pg
def test_authenticated_job_document_import(workspace_owner, monkeypatch):
    from playwright.sync_api import expect

    settings = get_settings()
    monkeypatch.setattr(settings, 'openai_api_key', '')
    monkeypatch.setattr(settings, 'anthropic_api_key', '')
    owner, origin, *_ = workspace_owner
    # Observe real requests without routing them. Import must never submit a run.
    posts = []
    owner.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    owner.goto(origin + "/web/evaluate.html")
    expect(owner.locator("#session.connected")).to_be_visible()
    document = owner.locator("#document")
    expect(document).to_be_enabled()
    endpoint = origin + "/api/v1/job-document"

    def upload(name, mime, content):
        with owner.expect_response(
            lambda r: r.url == endpoint and r.request.method == "POST"
        ) as result:
            document.set_input_files({"name": name, "mimeType": mime, "buffer": content})
        response = result.value
        assert response.request.headers["content-type"].startswith("multipart/form-data;")
        return response

    text = "# Job title: Data Engineer\nBuild pipelines.\nRequired skills:\n- Python\n- SQL"
    response = upload("role.md", "text/markdown", text.encode())
    assert response.status == 200
    assert response.json()["text"] == text
    expect(owner.locator("#details")).to_be_visible()
    expect(owner.locator("#filename")).to_have_text("role.md")
    expect(owner.locator("#title")).to_have_value("Data Engineer")
    expect(owner.locator("#description")).to_have_value(text)
    expect(owner.locator("#skills")).to_have_value("Python\nSQL")

    expect(document).to_be_enabled()
    invalid = upload("blank.txt", "text/plain", b"  \n")
    assert invalid.status == 422
    error = invalid.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["message"] == "No readable text found. Paste the job description instead."
    expect(owner.locator("#jobError")).to_have_text(error["message"])
    expect(owner.locator("#description")).to_have_value(text)
    expect(owner.locator("#start")).to_be_disabled()
    assert posts == [endpoint, endpoint]


@pytest.fixture
def resume_store(web_app, monkeypatch, tmp_path):
    from tempfile import TemporaryDirectory

    settings = get_settings()
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "retrieval_enabled", False)
    with TemporaryDirectory(dir=tmp_path) as root:
        monkeypatch.setitem(web_app.app.config, "VERA_SOURCE_STORAGE_ROOT", root)
        monkeypatch.setattr(settings, "source_storage_root", root)
        yield Path(root)


def _synthetic_resume_pdf():
    import pymupdf

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), (
            "Synthetic Data Engineer\nSkills: Python, SQL, PostgreSQL\nExperience\n"
            "Built ingestion pipelines with automated validation and reporting.\n"
            "Maintained database indexes and monitored daily batch processing.\n"
            "Designed data quality checks and documented recovery procedures.\n"
            "Tested schema compatibility and deployed services using containers."
        ))
        return pdf.tobytes()


@pytest.mark.pg
def test_authenticated_resume_upload_to_storage(resume_store, workspace_owner):
    from hashlib import sha256
    from uuid import UUID

    from playwright.sync_api import expect
    from app.storage.object_store import build_source_object_key, read_verified_source_object

    owner, origin, *_ = workspace_owner
    api = origin + "/api/v1"
    session = owner.request.get(api + "/auth/me")
    assert session.status == 200
    me = session.json()
    workspace_id = me["active_workspace_id"]
    assert workspace_id and me["workspace_role"] == "owner"

    # Use the browser's authenticated session for setup, then reload the workspace
    # from a fresh document so the UI picks up the post-creation permission revision.
    job = owner.request.post(api + "/jobs", headers={"X-CSRF-Token": me["csrf_token"]}, data={
        "title": "Synthetic Data Engineer", "responsibilities": ["Build pipelines"],
        "requirements": [{"id": "req_1", "skill": "Python", "kind": "must_have",
                          "weight": 10, "aliases": []}],
    })
    assert job.status == 201
    job_id = job.json()["job_id"]
    owner.goto(origin + "/web/")
    owner.goto(origin + "/web/workspace.html#intake/" + job_id)
    owner.fill("#intake [name=reference]", "SYNTHETIC-001")
    applications = f"{api}/jobs/{job_id}/applications"
    with owner.expect_response(lambda r: r.url == applications and r.request.method == "POST") as intake:
        owner.click("#intake button")
    assert intake.value.status == 200
    app_id = intake.value.json()["application_id"]
    endpoint = f"{api}/applications/{app_id}/sources"

    def upload(content):
        owner.fill("#source [name=source_key]", "synthetic-resume")
        owner.set_input_files("#source [name=file]", {
            "name": "synthetic.pdf", "mimeType": "application/pdf", "buffer": content,
        })
        with owner.expect_response(lambda r: r.url == endpoint and r.request.method == "POST") as result:
            owner.click("#source button")
        return result.value

    invalid = upload(b"not a PDF")
    assert invalid.status == 422
    error = invalid.json()["error"]
    assert error["code"] == "VALIDATION_ERROR" and "%PDF-" in error["message"]
    expect(owner.locator("#live-alert")).to_have_text(error["message"])
    assert owner.request.get(endpoint).json()["sources"] == []
    assert not any(p.is_file() for p in resume_store.rglob("*"))

    pdf = _synthetic_resume_pdf()
    digest = sha256(pdf).hexdigest()
    response = upload(pdf)
    assert response.status == 201
    source = response.json()
    assert source["created"] is True and source["version"] == 1
    assert source["workspace_id"] == workspace_id
    assert source["job_id"] == job_id and source["application_id"] == app_id
    assert source["kind"] == "resume" and source["source_key"] == "synthetic-resume"
    assert source["content_sha256"] == digest
    assert source["processing_state"] == "chunked" and source["passage_count"] > 0
    source_id = source["source_id"]
    expect(owner.locator(f'#sources-list [data-source-id="{source_id}"] strong')).to_have_text("synthetic-resume")

    # Confirm committed registration via a separate authorized read and verify
    # the original bytes under the session's workspace, independently of the POST.
    listing = owner.request.get(endpoint)
    assert listing.status == 200
    registered, = listing.json()["sources"]
    assert registered["source_id"] == source_id and registered["current_version"] == 1
    key = build_source_object_key(
        workspace_id=UUID(workspace_id), source_id=UUID(source_id), version=1,
        content_sha256=digest, suffix=".pdf",
    )
    assert read_verified_source_object(
        object_key=key, expected_sha256=digest, storage_root=resume_store,
    ) == pdf

    # An attachment is visible on the dashboard before any evaluation exists.
    with owner.expect_response(
        lambda r: urlsplit(r.url).path == "/api/v1/dashboard/candidates" and r.request.method == "GET"
    ) as dashboard:
        owner.goto(origin + "/web/workspace.html#candidates")
    assert dashboard.value.status == 200
    candidate, = dashboard.value.json()["candidates"]
    assert candidate["application_id"] == app_id and candidate["job_id"] == job_id
    assert candidate["display_label"] == "SYNTHETIC-001" and candidate["source_count"] == 1
    assert candidate["latest_run_id"] is None and candidate["latest_score"] is None
    assert candidate["verdict"] is None
    row = owner.locator("tr").filter(has=owner.locator(f'[data-cand-pick="{app_id}"]'))
    expect(row.locator("strong")).to_have_text(candidate["display_label"])
    expect(row.locator(f'a[href="#job/{job_id}"]')).to_have_text(candidate["job_title"])
    expect(row.get_by_text("Unscored", exact=True)).to_be_visible()
    expect(row).to_contain_text("1 src")
    expect(row.locator('a[href^="#run/"]')).to_have_count(0)


@pytest.mark.pg
def test_two_browser_access_and_recovery(workspace_owner, tmp_path):
    owner, origin, pw, operator, signup = workspace_owner
    artifacts = Path(os.getenv("VERA_ACCESS_ARTIFACTS", tmp_path))
    artifacts.mkdir(exist_ok=True, parents=True)

    with closing(pw.chromium.launch()) as browser:
        with closing(browser.new_context(viewport={"width": 390, "height": 844})) as member_context:
            member = member_context.new_page()
            member.set_default_timeout(8000)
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
