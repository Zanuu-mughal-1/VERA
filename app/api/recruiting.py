"""Authenticated recruiting and workspace operations on job-scoped PostgreSQL rows."""
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID

from flask import Blueprint, Response, request, render_template_string
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api import v1 as api
from app.auth.rbac import (AuthorizationError, RbacError, ResourceNotFoundError,
                           ValidationRbacError, record_audit_event, verify_and_bind_workspace_context)
from app.auth.sessions import get_auth_engine
from app.config import get_settings
from app.db.session import bind_rls_context
from app.services import delivery

work = Blueprint("recruiting", __name__, url_prefix="/api/v1")
public = Blueprint("recruiting_public", __name__)

FIELDS = {
    "review": ("assessment",), "list": ("list_name",), "referral": ("referrer",),
    "offer": ("recipient", "terms"), "outreach": ("recipient", "subject", "message"),
    "interview": ("recipient", "topic", "start", "minutes"),
    "call": ("phone", "topic", "start", "minutes", "consent", "recording"),
    "note": ("note",), "career": ("description", "apply_url"),
    "report": ("name",), "search": ("query",),
    "preferences": ("notifications",), "retention": ("days",),
    "subscription": ("plan",), "reward": ("referral", "amount", "currency"),
}
WORKSPACE = {"preferences", "retention", "subscription"}
ADMIN = {"retention", "subscription", "reward"}
JOB = {"report", "search", "career"}
PRIVATE = {"offer", "outreach", "interview", "call", "note", "review", "referral", "list", "reward"}
SCHEDULED = {"call", "interview"}
APPROVAL = {"outreach", "offer", "reward", "subscription"}
CONFLICT = "This record changed or the action is no longer available. Refresh the page."


def conflict(message=CONFLICT):
    raise RbacError("CONFLICT", message, 409)


def fields(kind, body):
    if not isinstance(kind, str) or kind not in FIELDS or set(body) != set(FIELDS[kind]):
        raise ValidationRbacError("Unexpected record fields.")
    result = {}
    for key, value in body.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 4000 or "\x00" in value:
            raise ValidationRbacError("Complete every field using at most 4000 characters.")
        result[key] = value.strip()
    if "recipient" in result and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", result["recipient"]):
        raise ValidationRbacError("Enter a single recipient email address.")
    if kind == "call" and (result["consent"] != "confirmed" or
                           not re.fullmatch(r"\+[1-9][0-9]{6,14}", result["phone"])):
        raise ValidationRbacError("Provide an international number and confirm consent.")
    if kind == "call" and result["recording"] not in {"off", "consented"}:
        raise ValidationRbacError("Select a recording consent option.")
    if kind == "career":
        try:
            url = urlsplit(result["apply_url"])
            if url.scheme != "https" or not url.hostname or url.username or "\\" in result["apply_url"]:
                raise ValueError
        except ValueError:
            raise ValidationRbacError("Use a public HTTPS application link.")
    if kind == "preferences" and result["notifications"] not in {"on", "off"}:
        raise ValidationRbacError("Select on or off.")
    if kind == "retention" and not re.fullmatch(r"[1-9][0-9]{0,3}", result["days"]):
        raise ValidationRbacError("Enter a positive retention period in days.")
    if kind == "reward" and (not re.fullmatch(r"[A-Z]{3}", result["currency"]) or
                             not re.fullmatch(r"(?:0|[1-9]\d{0,6})\.\d\d", result["amount"])
                             or result["amount"] == "0.00"):
        raise ValidationRbacError("Enter a positive amount with two decimals and a currency code.")
    return result


def schedule(values):
    try:
        start = datetime.fromisoformat(values.pop("start"))
        minutes = int(values.pop("minutes"))
        if not start.tzinfo or start <= datetime.now(timezone.utc) or not 5 <= minutes <= 480:
            raise ValueError
        return start, start + timedelta(minutes=minutes)
    except (ValueError, OverflowError):
        raise ValidationRbacError("Choose a future start with time zone and 5–480 minutes.")


def authorized(conn, job):
    session, raw = api._get_session_and_token()
    ws = api._resolve_target_workspace_id(session)
    return verify_and_bind_workspace_context(
        conn, raw_token=raw, method=request.method, provided_csrf=request.headers.get("X-CSRF-Token"),
        target_workspace_id=ws, job_id=job, settings=get_settings(),
        expected_permission_revision=api._resolve_expected_permission_revision(),
    )


def rights(conn, gate, job):
    admin = gate.workspace.role in {"admin", "owner"}
    writer = manager = False
    if job:
        restricted = api._load_job_flags(conn, gate.workspace.workspace_id, job)
        try:
            api._assert_can_write_job(gate.workspace, gate.job_grant, is_restricted=restricted)
            writer = True
        except AuthorizationError:
            pass
        manager = writer and (admin or bool(gate.job_grant and gate.job_grant.job_role == "hiring_manager"))
    return admin, writer, manager


def report(conn, scope):
    rows = conn.execute(text("""
        SELECT stage,count(*) AS total FROM public.applications
        WHERE workspace_id=:ws AND job_id=:job GROUP BY stage ORDER BY stage
    """), scope)
    counts = {r.stage: r.total for r in rows}
    changes = conn.execute(text("""
        SELECT count(*) FROM public.audit_logs l JOIN public.applications a
        ON a.workspace_id=l.workspace_id AND a.id::text=l.resource_id
        WHERE a.workspace_id=:ws AND a.job_id=:job AND l.action='application.stage_changed'
    """), scope).scalar_one()
    return {"stages": counts, "transitions": changes}


def lookup(conn, scope, query):
    return [dict(id=str(r.id), excerpt=r.excerpt, application=str(r.application_id))
            for r in conn.execute(text("""
        SELECT p.id, p.application_id, substring(p.redacted_text FROM
            greatest(1,strpos(lower(p.redacted_text),lower(:query))-80) FOR 320) AS excerpt
        FROM public.source_passages p JOIN public.sources s ON s.id=p.source_id
        JOIN public.source_versions v ON v.id=p.source_version_id AND v.source_id=s.id
        WHERE p.workspace_id=:ws AND p.job_id=:job AND s.status='active' AND NOT s.is_withdrawn
          AND v.version=s.current_version AND strpos(lower(p.redacted_text),lower(:query))>0
        ORDER BY p.id LIMIT 20
    """), {**scope, "query": query})]


def create(conn, scope, body, admin, writer, manager):
    kind = body.get("kind")
    data = body.get("details")
    if not isinstance(data, dict):
        raise ValidationRbacError("Provide record details.")
    data = fields(kind, data)
    if (kind in WORKSPACE) != (scope["job"] is None):
        raise ValidationRbacError("Incorrect workspace or job scope.")
    if (kind in ADMIN and not admin) or (scope["job"] and not writer) or (kind == "career" and not manager):
        raise AuthorizationError("Insufficient permissions.")
    app = None
    if kind in PRIVATE:
        app = api._parse_uuid(body.get("application_id"), "application_id")
        if not conn.execute(text("""SELECT id FROM public.applications
                WHERE workspace_id=:ws AND job_id=:job AND id=:app FOR SHARE"""),
                {**scope, "app": app}).first():
            raise ResourceNotFoundError("Application not found.")
    state = "draft" if kind in APPROVAL else "saved"
    start = end = None
    if kind in SCHEDULED:
        start, end = schedule(data)
        state = "scheduled"
    elif kind == "reward":
        ref = api._parse_uuid(data["referral"], "referral")
        if not conn.execute(text("""SELECT id FROM public.recruiting_records WHERE id=:id
                AND workspace_id=:ws AND job_id=:job AND application_id=:app AND kind='referral'
                FOR UPDATE"""), {**scope, "app": app, "id": ref}).first():
            raise ResourceNotFoundError("Select a referral for this application.")
        data["referral"] = str(ref)
        if conn.execute(text("""SELECT id FROM public.recruiting_records WHERE workspace_id=:ws
                AND kind='reward' AND details->>'referral'=:ref AND state!='cancelled'"""),
                {**scope, "ref": str(ref)}).first():
            conflict("This referral already has a reward.")
    elif kind == "career":
        current = conn.execute(text("""
            SELECT j.title, j.current_version FROM public.jobs j JOIN public.job_versions v
            ON v.workspace_id=j.workspace_id AND v.job_id=j.id AND v.version=j.current_version
            WHERE j.id=:job AND j.workspace_id=:ws AND j.status='open' AND NOT j.is_restricted
              AND v.status='approved' FOR SHARE
        """), scope).first()
        if not current:
            conflict("Approve the current open, unrestricted job before publishing.")
        data.update(title=current.title, version=current.current_version)
        state = "published"
    elif kind == "report":
        data.update(report(conn, scope))
    elif kind == "retention":
        conn.execute(text("""UPDATE public.recruiting_records SET state='superseded'
            WHERE workspace_id=:ws AND kind='retention' AND state='saved'"""), scope)
    params = dict(scope, kind=kind, app=app, state=state, start=start, end=end, details=json.dumps(data))
    row = conn.execute(text("""
        INSERT INTO public.recruiting_records
          (workspace_id,job_id,application_id,author,kind,state,details,starts_at,ends_at)
        VALUES (:ws,:job,:app,:uid,:kind,:state,CAST(:details AS jsonb),:start,:end)
        ON CONFLICT (workspace_id, author) WHERE kind='preferences' DO UPDATE
          SET details=excluded.details,updated_at=now(),revision=recruiting_records.revision+1
        RETURNING id
    """), params).scalar_one()
    return row, kind


def transition(conn, scope, body, admin, writer, manager):
    rid = api._parse_uuid(body.get("id"), "id")
    op = body.get("action")
    record = conn.execute(text("""
        SELECT * FROM public.recruiting_records WHERE workspace_id=:ws AND id=:id
        AND job_id IS NOT DISTINCT FROM CAST(:job AS uuid) FOR UPDATE
    """), {**scope, "id": rid}).first()
    if not record:
        raise ResourceNotFoundError("Record not found.")
    kind = record.kind
    if (kind in ADMIN and not admin) or (scope["job"] and not writer):
        raise AuthorizationError("Insufficient permissions.")
    if str(record.revision) != str(body.get("revision")):
        conflict()
    state, status = record.state, record.delivery
    dispatcher = record.dispatched_by
    if op == "revoke" and kind == "call" and record.details.get("recording") == "consented":
        if not manager:
            raise AuthorizationError("A hiring manager is required.")
        conn.execute(text("""
            UPDATE public.recruiting_records SET details=details || '{"recording":"revoked"}'::jsonb
            WHERE id=:id
        """), {"id":rid})
    elif op == "approve" and kind in APPROVAL and state == "draft":
        if not (manager if scope["job"] else admin):
            raise AuthorizationError("Manager approval required.")
        state = "approved"
    elif op == "cancel" and state in {"draft", "approved", "scheduled", "published"}:
        if status not in (None, "failed") or (kind == "career" and not manager):
            conflict("Resolve external delivery or obtain publication rights first.")
        state = "cancelled"
    elif op in ("send", "withdraw") and kind in delivery.CHANNELS:
        if not (manager if scope["job"] else admin) or body.get("confirm") is not True:
            raise AuthorizationError("Manager confirmation required.")
        if op == "send" and (state not in {"approved", "scheduled"} or status not in (None, "failed")):
            conflict()
        if op == "withdraw" and not ((kind == "interview" and status == "booked")
                                      or (kind == "subscription" and status == "active")):
            conflict()
        if record.starts_at and op == "send" and record.starts_at <= datetime.now(timezone.utc):
            conflict("That time has passed.")
        if op == "send" and scope["job"] and not conn.execute(text("""
            SELECT id FROM public.jobs WHERE id=:job AND workspace_id=:ws AND status='open' FOR SHARE
        """),scope).first():
            conflict("Reopen the job before submitting external requests.")
        dispatcher = scope["uid"]
        status = delivery.dispatch(scope["ws"], record, op, dispatcher)
        conn.execute(text("""UPDATE public.recruiting_records
            SET details=details || jsonb_build_object('_dispatch_revision', revision)
            WHERE id=:id"""), {"id":rid})
        if op == "withdraw":
            status = "withdraw_" + status
    else:
        conflict()
    conn.execute(text("""UPDATE public.recruiting_records SET state=:state,delivery=:delivery,
        dispatched_by=:dispatcher,revision=revision+1,updated_at=now() WHERE id=:id"""),
        dict(id=rid, state=state, delivery=status, dispatcher=dispatcher))
    return rid, kind


def dashboard(conn, scope, admin, writer, manager):
    ws, job = scope["ws"], scope["job"]
    records = []
    for r in conn.execute(text("""
        SELECT * FROM public.recruiting_records WHERE workspace_id=:ws
        AND job_id IS NOT DISTINCT FROM CAST(:job AS uuid) AND kind!='worker'
        AND state!='superseded' ORDER BY created_at DESC LIMIT 500
    """), scope):
        if (r.kind in ADMIN and not admin) or (r.kind in PRIVATE and not writer):
            continue
        records.append(dict(id=str(r.id), kind=r.kind, state=r.state, revision=r.revision,
                            application_id=str(r.application_id) if r.application_id else None,
                            created=r.created_at.isoformat(), details={k:v for k,v in r.details.items() if not k.startswith("_")}, delivery=r.delivery,
                            start=r.starts_at.isoformat() if r.starts_at else None,
                            end=r.ends_at.isoformat() if r.ends_at else None))
    payload = dict(records=records, admin=admin, writer=writer, manager=manager,
                   integrations=[k for k in delivery.CHANNELS if delivery.config(ws, k)],
                   can_export=bool(gate_export(conn, scope)) if job else False)
    if job:
        payload["report"] = report(conn, scope)
        payload["applications"] = [
            dict(id=str(a.id), label=a.display_label, stage=a.stage) for a in conn.execute(text("""
                SELECT id,display_label,stage FROM public.applications WHERE workspace_id=:ws AND job_id=:job
                ORDER BY display_label,id"""), scope)]
        payload["history"] = [dict(id=r.resource_id, action=r.action, at=r.created_at.isoformat(),
                                   before=r.metadata_json.get("operation"), after=r.metadata_json.get("outcome"))
                              for r in conn.execute(text("""
            SELECT l.* FROM public.audit_logs l JOIN public.applications a
              ON l.workspace_id=a.workspace_id AND l.resource_id=a.id::text
            WHERE a.workspace_id=:ws AND a.job_id=:job AND l.resource_type='application'
            ORDER BY l.created_at DESC LIMIT 500
        """), scope)]
    else:
        payload["worker"] = conn.execute(text("""
            SELECT EXISTS(SELECT FROM public.recruiting_records WHERE workspace_id=:ws AND kind='worker'
                AND updated_at > now()-interval '90 seconds')
        """), scope).scalar_one()
        if admin:
            payload["audit"] = [dict(action=r.action, at=r.created_at.isoformat(), actor=str(r.actor_user_id) if r.actor_user_id else "Workspace operator")
                                for r in conn.execute(text("""
                SELECT action,created_at,actor_user_id FROM public.audit_logs
                WHERE workspace_id=:ws AND (action LIKE 'membership.%' OR action LIKE 'invitation.%'
                  OR (action LIKE 'recruiting.%' AND (metadata_json->>'job_id' IS NULL OR EXISTS
                  (SELECT FROM public.jobs WHERE id::text=metadata_json->>'job_id' AND workspace_id=:ws))))
                ORDER BY created_at DESC LIMIT 100
            """), scope)]
        if not any(r["kind"] == "preferences" and r["details"]["notifications"] == "off" for r in records):
            payload["notifications"] = [dict(title=r.title, kind=r.kind, state=r.delivery or r.state,
                                             job=str(r.job_id), at=r.updated_at.isoformat())
                                        for r in conn.execute(text("""
                SELECT j.title,r.kind,r.state,r.delivery,r.job_id,r.updated_at
                FROM public.recruiting_records r JOIN public.jobs j ON r.job_id=j.id
                WHERE r.workspace_id=:ws AND r.author=:uid AND r.kind!='search'
                ORDER BY r.updated_at DESC LIMIT 30
            """), scope)]
    return payload


def gate_export(conn, scope):
    return conn.execute(text("""SELECT can_export AND job_role!='interviewer' FROM public.job_grants
        WHERE job_id=:job AND workspace_id=:ws AND user_id=:uid"""), scope).scalar()


@work.route("/operations", methods=["GET","POST"])
@work.route("/jobs/<uuid:job>/operations", methods=["GET","POST"])
def operations(job=None):
    try:
        with get_auth_engine(get_settings()).begin() as conn:
            gate = authorized(conn, job)
            scope = dict(ws=gate.workspace.workspace_id, uid=gate.session.user_id, job=job)
            access = rights(conn, gate, job)
            if request.method == "GET":
                return api._json_ok(dashboard(conn, scope, *access))
            body = api._get_json_object()
            op = body.get("action", "create")
            if not isinstance(op, str):
                raise ValidationRbacError("Invalid operation.")
            if op == "repeat" and job and access[1]:
                query = conn.execute(text("""
                    SELECT details->>'query' FROM public.recruiting_records
                    WHERE id=:id AND workspace_id=:ws AND job_id=:job AND author=:uid AND kind='search'
                """), {**scope, "id": api._parse_uuid(body.get("id"),"id")}).scalar()
                if not query:
                    raise ResourceNotFoundError("Question no longer available.")
                if query.casefold() == "/pipeline":
                    return api._json_ok({"pipeline":report(conn, scope)})
                return api._json_ok({"matches": lookup(conn, scope, query)})
            if op == "export":
                if not job or not gate_export(conn, scope):
                    raise AuthorizationError("A job export grant is required.")
                data = report(conn, scope)
                record_audit_event(conn, workspace_id=scope["ws"], actor_user_id=scope["uid"],
                                   action="recruiting.export", resource_type="job", resource_id=str(job),
                                   metadata={"job_id": str(job)})
                return api._json_ok(data)
            if op == "purge":
                if not access[0]:
                    raise AuthorizationError("Only administrators can apply retention.")
                count = conn.execute(text("""
                    DELETE FROM public.recruiting_records WHERE workspace_id=:ws AND kind IN ('note','review','search')
                    AND created_at < now() - (SELECT (details->>'days')::int FROM public.recruiting_records
                    WHERE workspace_id=:ws AND kind='retention' AND state='saved'
                    ORDER BY created_at DESC LIMIT 1) * interval '1 day'
                """), scope).rowcount
                record_audit_event(conn, workspace_id=scope["ws"],actor_user_id=scope["uid"],
                                   action="recruiting.purge",resource_type="workspace",resource_id=str(scope["ws"]))
                return api._json_ok({"count":count})
            method = create if op == "create" else transition
            rid, kind = method(conn, scope, body, *access)
            record_audit_event(conn, workspace_id=scope["ws"],actor_user_id=scope["uid"],
                               action="recruiting." + op,resource_type="recruiting_record",resource_id=str(rid),
                               metadata={"kind":kind, **({"job_id":str(job)} if job else {})})
            response = {"id":str(rid)}
            if kind == "search":
                query = body["details"]["query"].strip()
                if query.casefold() == "/pipeline":
                    response["pipeline"] = report(conn, scope)
                else:
                    response["matches"] = lookup(conn, scope, query)
            return api._json_ok(response, 201 if op == "create" else 200)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"23P01", "23505"}:
            return api.api_error_response("CONFLICT", "Check for overlapping appointments or an existing publication.",409)
        return api._handle_rbac_or_db_error(exc)
    except RbacError as exc:
        return api._handle_rbac_or_db_error(exc)


@public.get("/careers/<uuid:page>")
def career(page):
    with get_auth_engine(get_settings()).begin() as conn:
        row = conn.execute(text("SELECT * FROM vera_security.career_page(:page)"), {"page":page}).first()
    if not row:
        return "This opening is unavailable.",404
    return render_template_string("""<!doctype html><meta name="viewport" content="width=device-width">
        <title>{{ job.title }} · VERA Careers</title>
        <main style="max-width:44rem;margin:8vh auto;padding:2rem;font:18px/1.6 system-ui;color:#17382f">
        <strong>VERA / Careers</strong><h1>{{ job.title }}</h1>
        <p style="white-space:pre-wrap;overflow-wrap:anywhere">{{ job.description }}</p>
        <a rel="noreferrer" href="{{ job.apply_url }}">Apply on the employer’s website →</a></main>""",
        job=row),200,{"Cache-Control":"no-store","Referrer-Policy":"no-referrer"}


@public.post("/integrations/events")
def provider_event():
    if not request.content_length or request.content_length > 16384:
        return "",413
    data = request.get_data()
    body = request.get_json(silent=True)
    if not isinstance(body,dict):
        return "",400
    try:
        ws, actor, rid = (UUID(str(body.get(k))) for k in ("workspace_id","actor","record_id"))
    except ValueError:
        return "",400
    kind, receipt, outcome = body.get("kind"),body.get("receipt"),body.get("outcome")
    cfg = delivery.config(ws,kind) if isinstance(kind,str) else None
    if not cfg or not delivery.verified(data,request.headers,cfg[1]):
        return "",403
    if not isinstance(receipt,str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}",receipt):
        return "",422
    with get_auth_engine(get_settings()).begin() as conn:
        bind_rls_context(conn,user_id=actor,workspace_id=ws)
        r = conn.execute(text("""SELECT * FROM public.recruiting_records WHERE id=:id AND workspace_id=:ws
            AND dispatched_by=:actor AND kind=:kind FOR UPDATE"""),
            dict(id=rid,ws=ws,actor=actor,kind=kind)).first()
        if not r:
            return "",404
        if receipt == r.receipt and outcome == r.delivery:
            return "",204
        if body.get("revision") != r.details.get("_dispatch_revision"):
            return "",409
        withdrawal = r.delivery in ("withdraw_pending","withdraw_unknown")
        if r.delivery not in ("pending","unknown") and not withdrawal:
            return "",409
        if body.get("operation") != ("withdraw" if withdrawal else "send"):
            return "",409
        if outcome not in ("cancelled" if withdrawal else delivery.FINAL[kind], "failed"):
            return "",422
        if kind in ("subscription", "reward") and outcome != "failed":
            expected = {k: body[k] for k in ("record_id","workspace_id","receipt","operation","outcome","kind","revision")}
            keys = ("amount","currency","referral") if kind == "reward" else ("plan",)
            expected.update({k:r.details[k] for k in keys})
            try:
                receipt_data = delivery.request_resource(cfg,"receipts",{"receipt":receipt,"workspace_id":str(ws)})
            except RbacError:
                return "",503
            if any(receipt_data.get(k) != value for k,value in expected.items()):
                return "",409
        if withdrawal and outcome == "failed":
            outcome = delivery.FINAL[kind]
        conn.execute(text("""UPDATE public.recruiting_records SET delivery=:result,receipt=:receipt,
            state=CASE WHEN :result='cancelled' THEN 'cancelled' WHEN :result='completed' THEN 'completed'
                       ELSE state END,revision=revision+1,updated_at=now() WHERE id=:id"""),
            dict(id=rid,result=outcome,receipt=receipt))
        record_audit_event(conn,workspace_id=ws,actor_user_id=actor,action="recruiting.receipt",
                           resource_type="recruiting_record",resource_id=str(rid),
                           metadata={"outcome":outcome,**({"job_id":str(r.job_id)} if r.job_id else {})})
    return "",204


@work.post("/jobs/<uuid:job>/runs/<uuid:run>/cancel")
def cancel_run(job, run):
    """Serialize against claim_next_task. Never interrupt a possibly billed request."""
    try:
        with get_auth_engine(get_settings()).begin() as conn:
            gate = authorized(conn, job)
            ws = gate.workspace.workspace_id
            api._assert_can_write_job(gate.workspace,gate.job_grant,is_restricted=api._load_job_flags(conn,ws,job))
            ids = {"ws":ws, "job":job, "run":run}
            row = conn.execute(text("""
                SELECT t.id FROM public.evaluation_tasks t JOIN public.evaluation_runs r ON r.id=t.run_id
                WHERE t.workspace_id=:ws AND r.workspace_id=:ws AND r.job_id=:job AND r.id=:run
                  AND r.status='queued' AND t.state='queued' AND t.attempts=0 FOR UPDATE OF t,r
            """), ids).first()
            if not row:
                conflict("Only unclaimed evaluations can be cancelled.")
            conn.execute(text("""UPDATE public.evaluation_tasks SET state='failed',
                last_error_code='cancelled_by_user',updated_at=now() WHERE id=:id"""), {"id":row.id})
            conn.execute(text("""UPDATE public.evaluation_runs SET status='failed',completed_at=now()
                WHERE workspace_id=:ws AND job_id=:job AND id=:run"""), ids)
            record_audit_event(conn,workspace_id=ws,actor_user_id=gate.session.user_id,
                               action="evaluation.cancelled",resource_type="evaluation_run",
                               resource_id=str(run),metadata={"job_id":str(job)})
        api.cleanup_run_upload_bundle(workspace_id=ws,run_id=run)
        return api._json_ok({"cancelled":True})
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)


@work.get("/jobs/<uuid:job>/calls/<uuid:rid>/recording")
def recording(job, rid):
    try:
        with get_auth_engine(get_settings()).begin() as conn:
            gate = authorized(conn, job)
            if not rights(conn, gate, job)[2]:
                raise AuthorizationError("A hiring manager is required.")
            ws = gate.workspace.workspace_id
            receipt = conn.execute(text("""
                SELECT receipt FROM public.recruiting_records WHERE id=:id AND workspace_id=:ws
                AND job_id=:job AND kind='call' AND delivery='completed'
                AND details->>'recording'='consented' FOR SHARE
            """), dict(id=rid, ws=ws, job=job)).scalar()
            cfg = delivery.config(ws, "call")
            if not receipt or not cfg:
                raise ResourceNotFoundError("Recording unavailable.")
            content, mime = delivery.request_resource(cfg, "recording", {
                "workspace_id":str(ws), "record_id":str(rid), "receipt":receipt
            }, media=True)
            record_audit_event(conn, workspace_id=ws, actor_user_id=gate.session.user_id,
                               action="recruiting.recording_read",resource_type="recruiting_record",
                               resource_id=str(rid),metadata={"job_id":str(job)})
        return Response(content, mimetype=mime, headers={"Cache-Control":"private, no-store",
                                                         "X-Content-Type-Options":"nosniff"})
    except Exception as exc:
        return api._handle_rbac_or_db_error(exc)
