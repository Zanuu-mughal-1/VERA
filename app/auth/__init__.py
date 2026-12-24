"""Minimal Pilot Auth Flask blueprint, CSRF middleware, and controlled rollback hook."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from flask import Blueprint, Flask, Response, g, jsonify, make_response, request
from sqlalchemy.exc import DBAPIError

from app.auth.rate_limit import (
    derive_account_bucket_hmac,
    derive_ip_bucket_hmac,
    resolve_client_ip,
)
from app.auth.sessions import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    AuthConfigError,
    SessionIdentity,
    authenticate_and_issue_session,
    clear_session_cookie,
    lookup_session,
    revoke_session,
    set_session_cookie,
    switch_active_workspace,
    validate_auth_runtime_config,
    verify_csrf_token,
)
from app.auth.signup import count_invalid_request, register_user
from app.config import get_settings

auth_bp = Blueprint("api_v1_auth", __name__, url_prefix="/api/v1/auth")

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_AUTH_PREFIX = "/api/v1/auth"
_API_V1_PREFIX = "/api/v1"
_PUBLIC_API_V1_ROUTES = frozenset({
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/recover"),
})
_CSRF_EXEMPT_ROUTES = _PUBLIC_API_V1_ROUTES


def _ensure_trace_id() -> str:
    trace_id = getattr(g, "trace_id", None)
    if not trace_id:
        trace_id = f"tr_{uuid.uuid4().hex[:16]}"
        g.trace_id = trace_id
    return trace_id


def api_error_response(
    code: str,
    message: str,
    status: int,
    *,
    retryable: bool = False,
    headers: Optional[dict[str, str]] = None,
) -> Response:
    payload = {
        "error": {
            "code": code,
            "message": message,
            "retryable": retryable,
            "trace_id": _ensure_trace_id(),
        }
    }
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store"
    if headers:
        for k, v in headers.items():
            resp.headers[k] = v
    return resp


def _is_auth_enabled(app: Flask) -> bool:
    return bool(app.config.get("VERA_AUTH_ENABLED", True))


def register_auth_blueprint(app: Flask) -> None:
    """Register Minimal Pilot Auth routes and `/api/v1/` CSRF + runtime guard hooks.

    Supports controlled authentication rollback via `app.config["VERA_AUTH_ENABLED"] = False`
    without disabling non-authentication `/api/v1/` endpoints or touching legacy B01 routes.
    """
    if "api_v1_auth" not in app.blueprints:
        app.register_blueprint(auth_bp)

    if app.extensions.get("vera_auth_hooks_registered"):
        return

    @app.before_request
    def _vera_api_v1_auth_and_csrf_guard() -> Optional[Response]:
        path = request.path
        if path != _API_V1_PREFIX and not path.startswith(f"{_API_V1_PREFIX}/"):
            return None

        _ensure_trace_id()

        if not _is_auth_enabled(app):
            return api_error_response(
                "AUTH_DISABLED",
                "Authentication is currently disabled.",
                503,
                retryable=False,
            )

        settings = get_settings()
        try:
            validate_auth_runtime_config(settings)
        except AuthConfigError:
            return api_error_response(
                "AUTH_UNAVAILABLE",
                "Authentication runtime configuration is incomplete or invalid.",
                503,
                retryable=False,
            )

        method = request.method.upper()
        route_key = (method, path)
        if route_key in _PUBLIC_API_V1_ROUTES:
            g.auth_session = None
            g.raw_session_token = None
            return None

        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
        session_identity: Optional[SessionIdentity] = None
        if raw_token:
            try:
                session_identity = lookup_session(raw_token, settings)
            except DBAPIError:
                return api_error_response(
                    "AUTH_BACKEND_ERROR",
                    "Authentication service is temporarily unavailable.",
                    503,
                    retryable=True,
                )

        if session_identity is None:
            return api_error_response(
                "UNAUTHENTICATED",
                "Authentication required.",
                401,
                retryable=False,
            )

        g.auth_session = session_identity
        g.raw_session_token = raw_token

        if method in _MUTATING_METHODS and route_key not in _CSRF_EXEMPT_ROUTES:
            provided_csrf = request.headers.get("X-CSRF-Token")
            if not verify_csrf_token(session_identity.csrf_token, provided_csrf):
                return api_error_response(
                    "CSRF_INVALID",
                    "Missing or invalid CSRF token.",
                    403,
                    retryable=False,
                )

        return None

    @app.after_request
    def _vera_auth_no_store_headers(response: Response) -> Response:
        if request.path == _AUTH_PREFIX or request.path.startswith(f"{_AUTH_PREFIX}/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.extensions["vera_auth_hooks_registered"] = True


def _json_response(payload: Any, status: int = 200) -> Response:
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@auth_bp.route("/login", methods=["POST"])
def auth_login() -> Response:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error_response(
            "INVALID_REQUEST",
            "Request body must be a JSON object.",
            400,
            retryable=False,
        )

    email = body.get("email")
    password = body.get("password")
    if not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password:
        return api_error_response(
            "INVALID_CREDENTIALS",
            "Invalid email or password.",
            401,
            retryable=False,
        )

    settings = get_settings()
    client_ip = resolve_client_ip(
        request.remote_addr,
        request.headers.get("X-Forwarded-For"),
        settings,
    )
    ip_hmac = derive_ip_bucket_hmac(client_ip, settings)
    acct_hmac = derive_account_bucket_hmac(email, settings)

    try:
        result = authenticate_and_issue_session(
            email=email,
            password=password,
            ip_hmac=ip_hmac,
            acct_hmac=acct_hmac,
            settings=settings,
        )
    except DBAPIError:
        return api_error_response(
            "AUTH_BACKEND_ERROR",
            "Authentication service is temporarily unavailable.",
            503,
            retryable=True,
        )

    if result.outcome == "locked":
        return api_error_response(
            "RATE_LIMITED",
            "Too many failed authentication attempts. Please try again later.",
            429,
            retryable=True,
            headers={"Retry-After": str(result.retry_after_seconds)},
        )

    if result.outcome != "ok" or not result.raw_token or not result.csrf_token or result.user_id is None:
        return api_error_response(
            "INVALID_CREDENTIALS",
            "Invalid email or password.",
            401,
            retryable=False,
        )

    resp = _json_response(
        {
            "user": {
                "id": str(result.user_id),
                "email": result.email,
            },
            "active_workspace_id": (
                str(result.active_workspace_id) if result.active_workspace_id is not None else None
            ),
            "csrf_token": result.csrf_token,
            "expires_in": SESSION_TTL_SECONDS,
        },
        200,
    )
    set_session_cookie(resp, result.raw_token, settings)
    return resp


@auth_bp.route("/logout", methods=["POST"])
def auth_logout() -> Response:
    session_identity: Optional[SessionIdentity] = getattr(g, "auth_session", None)
    raw_token: Optional[str] = getattr(g, "raw_session_token", None)
    if session_identity is None or not raw_token:
        return api_error_response("UNAUTHENTICATED", "Authentication required.", 401)

    settings = get_settings()
    try:
        revoke_session(raw_token, session_identity.csrf_token, settings)
    except DBAPIError:
        return api_error_response(
            "AUTH_BACKEND_ERROR",
            "Authentication service is temporarily unavailable.",
            503,
            retryable=True,
        )

    resp = _json_response({"logged_out": True}, 200)
    clear_session_cookie(resp, settings)
    return resp


@auth_bp.route("/me", methods=["GET"])
def auth_me() -> Response:
    session_identity: Optional[SessionIdentity] = getattr(g, "auth_session", None)
    if session_identity is None:
        return api_error_response("UNAUTHENTICATED", "Authentication required.", 401)

    return _json_response(
        {
            "user": {
                "id": str(session_identity.user_id),
                "email": session_identity.email,
            },
            "active_workspace_id": (
                str(session_identity.active_workspace_id)
                if session_identity.active_workspace_id is not None
                else None
            ),
            "csrf_token": session_identity.csrf_token,
            "permission_revision": session_identity.permission_revision,
            "workspace_role": session_identity.workspace_role,
            "expires_at": session_identity.expires_at.isoformat(),
        },
        200,
    )


@auth_bp.route("/workspace", methods=["POST"])
def auth_workspace() -> Response:
    session_identity: Optional[SessionIdentity] = getattr(g, "auth_session", None)
    raw_token: Optional[str] = getattr(g, "raw_session_token", None)
    if session_identity is None or not raw_token:
        return api_error_response("UNAUTHENTICATED", "Authentication required.", 401)

    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("workspace_id"), str):
        return api_error_response(
            "VALIDATION_ERROR",
            "workspace_id must be a valid UUID string.",
            422,
        )

    try:
        target_ws_id = uuid.UUID(body["workspace_id"].strip())
    except ValueError:
        return api_error_response(
            "VALIDATION_ERROR",
            "workspace_id must be a valid UUID string.",
            422,
        )

    settings = get_settings()
    try:
        meta = switch_active_workspace(raw_token, target_ws_id, settings)
    except DBAPIError:
        return api_error_response(
            "AUTH_BACKEND_ERROR",
            "Authentication service is temporarily unavailable.",
            503,
            retryable=True,
        )

    if meta is None:
        return api_error_response("NOT_FOUND", "Workspace not found.", 404)

    perm_rev, ws_role = meta
    return _json_response(
        {
            "active_workspace_id": str(target_ws_id),
            "permission_revision": perm_rev,
            "workspace_role": ws_role,
        },
        200,
    )


@auth_bp.route("/register", methods=["POST"])
def auth_register() -> Response:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        settings = get_settings()
        ip = resolve_client_ip(request.remote_addr, request.headers.get("X-Forwarded-For"), settings)
        try:
            allowed, retry = count_invalid_request(client_ip=ip, subject="malformed", settings=settings)
        except DBAPIError:
            return api_error_response("AUTH_BACKEND_ERROR", "Registration service is temporarily unavailable.", 503, retryable=True)
        if not allowed:
            return api_error_response("RATE_LIMITED", "Too many registration attempts. Try again later.", 429,
                                      retryable=True, headers={"Retry-After": str(max(1, retry))})
        return api_error_response("INVALID_REQUEST", "Request body must be a JSON object.", 400)
    settings = get_settings()
    client_ip = resolve_client_ip(request.remote_addr, request.headers.get("X-Forwarded-For"), settings)
    try:
        result = register_user(
            email_value=body.get("email"), password_value=body.get("password"),
            client_ip=client_ip, settings=settings,
        )
    except DBAPIError:
        return api_error_response("AUTH_BACKEND_ERROR", "Registration service is temporarily unavailable.", 503, retryable=True)
    if result.outcome == "rate_limited":
        return api_error_response("RATE_LIMITED", "Too many registration attempts. Try again later.", 429, retryable=True,
                                  headers={"Retry-After": str(max(1, result.retry_after_seconds))})
    if result.outcome == "error":
        return api_error_response("AUTH_BACKEND_ERROR", "Registration service is temporarily unavailable.", 503, retryable=True)
    if (result.outcome != "ok" or result.user_id is None
            or not result.raw_session_token or not result.csrf_token):
        return api_error_response("REGISTRATION_UNAVAILABLE", "Registration cannot be completed with these details.", 422)
    response = _json_response({
        "user": {"id": str(result.user_id)},
        "active_workspace_id": None,
        "csrf_token": result.csrf_token,
        "expires_in": SESSION_TTL_SECONDS,
    }, 201)
    set_session_cookie(response, result.raw_session_token, settings)
    return response


@auth_bp.post("/recover")
def auth_recover() -> Response:
    from app.auth.recovery import redeem_code

    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {"email", "code", "password"}:
        return api_error_response("INVALID_REQUEST", "Provide an email, recovery code and new password.", 400)
    settings = get_settings()
    ip = resolve_client_ip(request.remote_addr, request.headers.get("X-Forwarded-For"), settings)
    try:
        ok, retry = redeem_code(settings, ip, body)
    except ValueError:
        return api_error_response("INVALID_REQUEST", "Check your email and password requirements.", 422)
    except DBAPIError:
        return api_error_response("AUTH_BACKEND_ERROR", "Recovery is unavailable. Contact your local operator.", 503)
    if retry:
        return api_error_response("RATE_LIMITED", "Too many attempts. Try again later.", 429,
                                  headers={"Retry-After": str(retry)})
    if not ok:
        return api_error_response("RECOVERY_FAILED", "Invalid or expired recovery details.", 422)
    return _json_response({"recovered": True})
