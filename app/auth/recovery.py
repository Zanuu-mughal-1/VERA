"""Recovery codes are issued only through the local operator connection."""
import hashlib
import secrets

from sqlalchemy import text

from app.auth.passwords import hash_password_pgcrypto, validate_new_password
from app.auth.rate_limit import derive_rate_limit_hmac
from app.auth.rbac import record_audit_event
from app.auth.sessions import get_auth_engine
from app.auth.signup import _consume_basic_registration_rate_limit, normalize_email


def digest(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def issue_code(conn, email):
    uid = conn.execute(text("""
        SELECT id FROM public.users WHERE lower(email)=:email AND is_active FOR UPDATE
    """), {"email": normalize_email(email)}).scalar_one_or_none()
    if not uid:
        raise ValueError("No active account for that email.")
    code = secrets.token_urlsafe(32)
    conn.execute(text("""
        INSERT INTO vera_security.recovery_codes(user_id,digest,expires_at)
        VALUES (:uid,:digest,clock_timestamp()+interval '15 minutes')
        ON CONFLICT (user_id) DO UPDATE SET digest=excluded.digest,expires_at=excluded.expires_at
    """), {"uid": uid, "digest": digest(code)})
    record_audit_event(conn, workspace_id=None, actor_user_id=None, action="account.recovery_issued",
                       resource_type="user", resource_id=str(uid))
    return code


def redeem_code(settings, ip, body):
    email = normalize_email(body.get("email"))
    code = body.get("code")
    password = validate_new_password(body.get("password"))
    engine = get_auth_engine(settings)
    allowed, retry = _consume_basic_registration_rate_limit(
        engine, ip_hmac=derive_rate_limit_hmac("recovery:ip:" + ip, settings),
        email_hmac=derive_rate_limit_hmac("recovery:account:" + email, settings))
    if not allowed:
        return False, max(1, retry)
    if not isinstance(code, str) or len(code.strip()) != 43:
        return False, 0
    with engine.begin() as conn:
        password_hash = hash_password_pgcrypto(conn, password)
        ok = conn.execute(text("SELECT vera_security.recover_account(:email,:digest,:hash)"),
                          {"email":email, "digest":digest(code.strip()), "hash":password_hash}).scalar_one()
    return ok, 0
