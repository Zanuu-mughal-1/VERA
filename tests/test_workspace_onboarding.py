"""Run only against the dedicated disposable onboarding database."""
import os
import secrets
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from app.api.v1 import _paid_access
from app.config import Settings, get_settings
from scripts.run_workspace_requests import process_one


def test_new_workspace_requires_individual_payment_approval():
    workspace = uuid4()
    settings = Settings(paid_workspace_ids=str(uuid4()))
    assert not _paid_access(settings, workspace, "self-example")
    settings.paid_workspace_ids = str(workspace)
    assert _paid_access(settings, workspace, "self-example")
    assert not _paid_access(settings, uuid4(), "self-another")


@pytest.mark.pg
def test_first_workspace_and_manual_pipeline(web_app, monkeypatch):
    operator_url = os.getenv("TEST_OPERATOR_URL")
    if not operator_url:
        pytest.skip("Dedicated onboarding test database not configured")
    database = os.environ["TEST_DATABASE_URL"]
    for url, role in [(operator_url, "vera_operator"), (database, "vera_app")]:
        parsed = urlsplit(url)
        assert parsed.hostname == "127.0.0.1" and parsed.port == 5432
        assert parsed.username == role and parsed.path == "/vera_signup_test" and not parsed.query
    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", database)
    monkeypatch.setattr(settings, "session_secret_key", secrets.token_urlsafe(40))
    monkeypatch.setattr(settings, "rate_limit_hmac_key", secrets.token_urlsafe(40))
    monkeypatch.setattr(settings, "workspace_requests_enabled", True)
    client = web_app.app.test_client()
    response = client.post("/api/v1/auth/register", json={
        "email": f"{uuid4()}@example.org", "password": secrets.token_urlsafe(32),
    })
    assert response.status_code == 201
    headers = {"X-CSRF-Token": response.json["csrf_token"]}

    def post(path, **data):
        return client.post("/api/v1/" + path, json=data, headers=headers)

    assert client.post("/api/v1/workspaces", json={"name": "Team"}).status_code == 403
    assert post("workspaces", name=" ", role="admin").status_code == 422
    assert post("workspaces", name="First team").status_code == 202
    assert post("workspaces", name="Duplicate").json["pending_workspace"] == "First team"
    operator = create_engine(operator_url)
    try:
        assert process_one(operator)
        assert not process_one(operator)
    finally:
        operator.dispose()
    workspace, = client.get("/api/v1/workspaces").json["workspaces"]
    assert workspace["role"] == "owner" and not workspace["paid_access"]
    assert client.get("/api/v1/auth/me").json["active_workspace_id"] == workspace["workspace_id"]
    assert post("workspaces", name="Another").status_code == 403
    assert post("auth/workspace", workspace_id=workspace["workspace_id"]).status_code == 200
    created = post("jobs", title="Engineer", responsibilities=["Build websites"],
                   requirements=[dict(id="req_1", skill="Python", kind="must_have", weight=10, aliases=[])])
    path = "jobs/" + created.json["job_id"] + "/applications"
    assert post(path, reference="person@example.org").status_code == 422
    first = post(path, reference="CAND-103").json
    assert first["application_id"] == post(path, reference="cand-103").json["application_id"]
    item, = client.get("/api/v1/" + path).json["applications"]
    assert item["stage"] == "submitted"
    url = "/api/v1/" + path + "/" + first["application_id"]
    patch = dict(stage="screened", updated_at=item["updated_at"])
    assert client.patch(url, json=patch, headers=headers).status_code == 200
    assert client.patch(url, json=patch, headers=headers).status_code == 409
    assert client.get("/api/v1/" + path).json["applications"][0]["stage"] == "screened"

    search = "/api/v1/applications?reference=cand-103"
    assert client.get(search).json["applications"] == [
        {"job_id": created.json["job_id"], "title": "Engineer", "stage": "screened"}
    ]
    assert client.get(search + "x").json["applications"] == []
    assert client.get("/api/v1/applications?reference=*").status_code == 422

    lookup = "/api/v1/dashboard/candidates?reference="
    candidate, = client.get(lookup + "cand-103").json["candidates"]
    assert candidate["application_id"] == first["application_id"]
    assert candidate["job_title"] == "Engineer" and candidate["stage"] == "screened"
    assert candidate["source_count"] == 0 and candidate["latest_score"] is None
    assert client.get(lookup + "cand-10").json["candidates"] == []
    assert client.get(lookup + "*").status_code == 422
    sources = client.get("/api/v1/applications/" + first["application_id"] + "/sources").json
    assert sources["display_label"] == "CAND-103" and sources["job_title"] == "Engineer"
    assert sources["stage"] == "screened" and sources["sources"] == []

    def signup():
        account = web_app.app.test_client()
        result = account.post("/api/v1/auth/register", json={
            "email": f"{uuid4()}@example.org", "password": secrets.token_urlsafe(32),
        })
        assert result.status_code == 201
        return account, result.json["user"]["id"], {"X-CSRF-Token": result.json["csrf_token"]}

    guest, uid, guest_headers = signup()
    outsider, outsider_id, outsider_headers = signup()
    ws = "workspaces/" + workspace["workspace_id"]
    invite = ws + "/invitations"
    assert post(invite, user_id=uid, role="owner").status_code == 403
    withdrawn = post(invite, user_id=uid, role="viewer").json["id"]
    outgoing = client.get("/api/v1/" + ws + "/memberships").json["sent_invitations"]
    assert [item["id"] for item in outgoing] == [withdrawn]
    remove = "/api/v1/" + invite + "/" + withdrawn
    assert outsider.delete(remove, headers=outsider_headers).status_code == 404
    assert client.delete(remove, headers=headers).status_code == 200
    assert guest.post("/api/v1/invitations/" + withdrawn + "/accept", json={}, headers=guest_headers).status_code == 404
    sent = post(invite, user_id=uid, role="viewer")
    assert sent.status_code == 201, sent.json
    assert post(invite, user_id=uid, role="viewer").status_code == 409
    inbox = guest.get("/api/v1/workspaces").json
    assert not inbox["workspaces"]
    pending, = inbox["invitations"]
    assert pending["name"] == "First team" and pending["role"] == "viewer"
    assert outsider.get("/api/v1/workspaces").json["invitations"] == []
    accept = "/api/v1/invitations/" + pending["id"] + "/accept"
    assert outsider.post(accept, json={}, headers=outsider_headers).status_code == 404
    assert guest.post(accept, json={}).status_code == 403
    assert guest.post(accept, json={}, headers=guest_headers).status_code == 200
    assert guest.get("/api/v1/auth/me").json["active_workspace_id"] == workspace["workspace_id"]
    assert guest.post(accept, json={}, headers=guest_headers).status_code == 404
    members = "/api/v1/" + ws + "/memberships"
    assert outsider.get(members).status_code == 404
    assert guest.get(members).status_code == 200
    if os.getenv("VERA_TEST_RECRUITING") == "1":
        from tests.test_recruiting_flows import check_operations
        check_operations(client, post, created.json, first["application_id"], headers, guest, guest_headers)
    assert guest.post("/api/v1/" + invite, json={"user_id": outsider_id,
                                                  "role": "admin"}, headers=guest_headers).status_code == 403
    member = members + "/" + uid
    stale = {**headers, "X-Expected-Permission-Revision": str(workspace["permission_revision"])}
    assert client.patch(member, json={"role": "recruiter"}, headers=stale).status_code == 403
    assert client.patch(member, json={"role": "recruiter"}, headers=headers).status_code == 200
    assert guest.get("/api/v1/workspaces").json["workspaces"][0]["role"] == "recruiter"
    offered = guest.post("/api/v1/" + invite, json={"user_id": outsider_id, "role": "viewer"},
                         headers=guest_headers)
    assert offered.status_code == 201
    assert client.delete(member, headers=headers).status_code == 200
    assert outsider.get("/api/v1/workspaces").json["invitations"] == []
    assert outsider.post("/api/v1/invitations/" + offered.json["id"] + "/accept",
                         json={}, headers=outsider_headers).status_code == 404
    assert guest.get(members).status_code == 404
    assert guest.post(accept, json={}, headers=guest_headers).status_code == 404
    assert outsider.post("/api/v1/workspaces", json={"name": "Separate"}, headers=outsider_headers).status_code == 202
    operator = create_engine(operator_url)
    try:
        assert process_one(operator)
    finally:
        operator.dispose()
    other, = outsider.get("/api/v1/workspaces").json["workspaces"]
    assert outsider.post("/api/v1/auth/workspace", json={"workspace_id": other["workspace_id"]},
                         headers=outsider_headers).status_code == 200
    assert outsider.get(search).json["applications"] == []
    # The same exact reference matched in the first workspace, but must be private here.
    hidden = outsider.get(lookup + "cand-103")
    assert hidden.status_code == 200 and hidden.json["candidates"] == []


@pytest.mark.pg
def test_local_recovery_invalidates_codes_and_sessions(web_app, monkeypatch):
    from app.auth.recovery import issue_code
    from sqlalchemy import text

    operator_url = os.getenv("TEST_OPERATOR_URL")
    if not operator_url:
        pytest.skip("Requires isolated registration database with recovery installed")
    database = os.environ["TEST_DATABASE_URL"]
    for url, role in [(operator_url, "vera_operator"), (database, "vera_app")]:
        parsed = urlsplit(url)
        assert parsed.hostname == "127.0.0.1" and parsed.port == 5432
        assert parsed.username == role and parsed.path == "/vera_signup_test" and not parsed.query
    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", database)
    monkeypatch.setattr(settings, "session_secret_key", secrets.token_urlsafe(40))
    monkeypatch.setattr(settings, "rate_limit_hmac_key", secrets.token_urlsafe(40))
    first, second, reset = [web_app.app.test_client() for _ in range(3)]
    email = f"{uuid4()}@example.org"
    old = dict(email=email, password=secrets.token_urlsafe(24))
    new = dict(email=email, password=secrets.token_urlsafe(24))
    base = "/api/v1/auth/"
    assert first.post(base+"register", json=old).status_code == 201
    assert second.post(base+"login", json=old).status_code == 200
    operator = create_engine(operator_url)
    try:
        with operator.begin() as conn:
            expired = issue_code(conn, email)
            conn.execute(text("""UPDATE vera_security.recovery_codes SET expires_at=now()-interval '1 second'
                              WHERE user_id=(SELECT id FROM public.users WHERE email=:email)"""), {"email":email})
        assert reset.post(base+"recover", json=dict(new, code=expired)).status_code == 422
        with operator.begin() as conn:
            superseded = issue_code(conn, email)
            valid = issue_code(conn, email)
        assert reset.post(base+"recover", json=dict(new, code=superseded)).status_code == 422
        assert reset.post(base+"recover", json=dict(new, code=valid, password="short")).status_code == 422
        assert first.get(base+"me").status_code == 200
        assert reset.post(base+"recover", json=dict(new, code=valid)).status_code == 200
        for client in (first,second):
            assert client.get(base+"me").status_code == 401
        limited = reset.post(base+"recover", json=dict(new, code=valid))
        assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
        # Use a fresh bucket so throttling cannot mask a reusable recovery code.
        monkeypatch.setattr(settings, "rate_limit_hmac_key", secrets.token_urlsafe(40))
        assert reset.post(base+"recover", json=dict(new, code=valid)).status_code == 422
        assert reset.post(base+"login", json=old).status_code == 401
        assert reset.post(base+"login", json=new).status_code == 200
    finally:
        operator.dispose()
