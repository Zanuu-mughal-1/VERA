"""Focused checks using the same isolated PostgreSQL onboarding harness."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import time

from app.services.delivery import verified


def test_callback_requires_current_signed_body():
    stamp = str(int(time.time()))
    key = b"test-key"
    signature = hmac.new(key, stamp.encode() + b".{}", hashlib.sha256).hexdigest()
    headers = {"X-Vera-Time":stamp,"X-Vera-Signature":signature}
    assert verified(b"{}",headers,key)
    assert not verified(b"[]",headers,key)


def check_operations(client, post, created, app_id, headers, guest, guest_headers):
    job = created["job_id"]
    path = f"jobs/{job}/operations"
    url = "/api/v1/" + path

    def save(kind, **details):
        result = post(path, kind=kind, application_id=app_id, details=details)
        assert result.status_code == 201, result.json
        return result.json["id"]

    assert guest.get(url).status_code == 404
    assert client.patch("/api/v1/jobs/"+job,json={"is_restricted":False},headers=headers).status_code == 200
    assert guest.post(url,json={"kind":"review","application_id":app_id,
                      "details":{"assessment":"test"}},headers=guest_headers).status_code == 403
    save("review", assessment="Follow up")
    offer = save("offer", recipient="review@example.org", terms="Discuss terms")
    assert post(path,id=offer,action="approve",revision=1).status_code == 200
    assert post(path,id=offer,action="approve",revision=1).status_code == 409
    from unittest.mock import patch
    with patch("app.services.delivery.config",return_value=None):
        assert post(path,id=offer,action="send",revision=2,confirm=True).status_code == 503
    meeting = dict(start=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),minutes="30",
                   recipient="test@example.org",topic="Screen")
    first = save("interview", **meeting)
    assert post(path, kind="interview",application_id=app_id,details=meeting).status_code == 409
    assert post(path,id=first,action="cancel",revision=1).status_code == 200
    save("interview", **meeting)
    save("report",name="Pipeline")
    save("search",query="postgres")
    assert post("operations",kind="preferences",details={"notifications":"on"}).status_code == 201
    assert client.get("/api/v1/operations").status_code == 200
    result = client.get(url).json
    assert result["report"]["stages"]["screened"] == 1
    assert any(e["after"]=="screened" for e in result["history"])
    assert all(r["kind"] != "offer" for r in guest.get(url).json["records"])
    assert post("jobs/"+job+"/approve",job_version_id=created["job_version_id"],expected_version=1).status_code == 200
    page = save("career",description="Build tools",apply_url="https://example.org/apply")
    assert b"Build tools" in client.get("/careers/"+page).data
    assert post(path,id=page,action="cancel",revision=1).status_code == 200
    assert client.get("/careers/"+page).status_code == 404
    check_queue(client, post, created)
    check_callback(client, post, path, offer)


def check_queue(client, post, created):
    from uuid import UUID
    from app.auth.sessions import get_auth_engine
    from app.config import get_settings
    from app.db.session import bind_rls_context
    from app.services.persistence import create_idempotent_evaluation_run
    from app.services.run_uploads import run_next_queued_task

    session = client.get("/api/v1/auth/me").json
    ws, uid = UUID(session["active_workspace_id"]), UUID(session["user"]["id"])
    engine = get_auth_engine(get_settings())
    assert run_next_queued_task(engine, actor_user_id=uid, workspace_id=ws, worker_id="test") is None
    assert client.get("/api/v1/operations").json["worker"]
    with engine.begin() as conn:
        bind_rls_context(conn, workspace_id=ws,user_id=uid)
        run = create_idempotent_evaluation_run(conn, workspace_id=ws,job_id=UUID(created["job_id"]),
            job_version_id=UUID(created["job_version_id"]),triggered_by=uid,idempotency_key="queue-check",
            provider="test",model="offline",enrich=False,top_n=None,file_hashes=["a"*64],trace_id="test")
    path = f"jobs/{created['job_id']}/runs/{run.run_id}/cancel"
    assert post(path).status_code == 200
    assert post(path).status_code == 409
    assert client.get(f"/api/v1/runs/{run.run_id}").json["task"]["last_error_code"] == "cancelled_by_user"


def check_callback(client, post, path, offer):
    from unittest.mock import patch
    from app.services import delivery

    session = client.get("/api/v1/auth/me").json
    key = b"isolated-test-key"
    with patch.object(delivery,"config",return_value=("https://example.invalid",key)), \
         patch.object(delivery.httpx,"post") as send:
        send.return_value.status_code = 202
        assert post(path,id=offer,action="send",revision=2,confirm=True).status_code == 200
        assert send.call_count == 1
        event = dict(workspace_id=session["active_workspace_id"],actor=session["user"]["id"],record_id=offer,
                     kind="offer",receipt="test-event",outcome="delivered",operation="send",revision=2)
        data = json.dumps(event).encode()
        stamp = str(int(time.time()))
        headers = {"X-Vera-Time":stamp,"X-Vera-Signature":delivery.signature(key,stamp,data)}
        for _ in range(2):
            assert client.post("/integrations/events",data=data,content_type="application/json",headers=headers).status_code == 204
