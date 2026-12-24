"""Server-side integration gateway. A request is never evidence of delivery."""
import hashlib
import hmac
import json
import os
import time
from urllib.parse import urlsplit

import httpx

from app.auth.rbac import RbacError

CHANNELS = {"outreach": "email", "offer": "email", "interview": "calendar",
            "call": "telephony", "subscription": "billing", "reward": "payout"}
FINAL = {"outreach": "delivered", "offer": "delivered", "interview": "booked",
         "call": "completed", "subscription": "active", "reward": "paid"}


def config(workspace, kind):
    channel = CHANNELS.get(kind)
    if not channel:
        return None
    prefix = "VERA_" + channel.upper()
    url = os.getenv(prefix + "_GATEWAY", "").rstrip("/")
    key = os.getenv(prefix + "_SECRET", "")
    allowed = os.getenv(prefix + "_WORKSPACES", "").split(",")
    try:
        parsed = urlsplit(url)
        if (str(workspace) in allowed and parsed.scheme == "https" and parsed.hostname
                and not parsed.username and not parsed.query and not parsed.fragment and len(key) >= 32):
            return url, key.encode()
    except ValueError:
        pass
    return None


def signature(key, stamp, data):
    return hmac.new(key, stamp.encode() + b"." + data, hashlib.sha256).hexdigest()


def verified(data, headers, key):
    stamp = headers.get("X-Vera-Time", "")
    return (stamp.isascii() and stamp.isdigit() and len(stamp) <= 12
            and abs(time.time() - int(stamp)) <= 300
            and hmac.compare_digest(signature(key, stamp, data).encode(),
                                    headers.get("X-Vera-Signature", "").encode()))


def dispatch(workspace, record, operation, actor):
    connection = config(workspace, record.kind)
    if not connection:
        raise RbacError("NOT_CONFIGURED", "This workspace has no approved integration.", 503)
    url, key = connection
    identity = str(record.id) + ":" + operation
    payload = json.dumps(dict(workspace_id=str(workspace), record_id=str(record.id),
                              actor=str(actor), operation=operation, kind=record.kind, revision=record.revision,
                              starts_at=record.starts_at, ends_at=record.ends_at,
                              details={k:v for k,v in record.details.items() if not k.startswith("_")}), default=str).encode()
    stamp = str(int(time.time()))
    try:
        response = httpx.post(url, content=payload, timeout=8, follow_redirects=False,
                              headers={"Idempotency-Key": identity, "Content-Type": "application/json",
                                       "X-Vera-Time": stamp, "X-Vera-Signature": signature(key, stamp, payload)})
    except httpx.HTTPError:
        return "unknown"
    if response.status_code in (200, 201, 202):
        return "pending"
    return "unknown"


def request_resource(connection, resource, data, *, media=False):
    """Read a provider receipt or a consented recording from a fixed server destination."""
    url, key = connection
    stamp = str(int(time.time()))
    payload = json.dumps(data, sort_keys=True).encode()
    try:
        with httpx.stream("POST", url + "/" + resource, content=payload, timeout=10,
                          follow_redirects=False, headers={
                              "Content-Type": "application/json",
                              "X-Vera-Time": stamp, "X-Vera-Signature": signature(key, stamp, payload)
                          }) as response:
            response.raise_for_status()
            mime = response.headers.get("Content-Type", "").split(";")[0]
            limit = 32 * 1024 * 1024 if media else 16384
            content = bytearray()
            for part in response.iter_bytes(65536):
                content.extend(part)
                if len(content) > limit:
                    raise ValueError
            if media and mime in ("audio/mpeg", "audio/ogg", "audio/wav") and content:
                return bytes(content), mime
            if not media and mime == "application/json" and verified(bytes(content), response.headers, key):
                result = json.loads(content)
                if isinstance(result, dict):
                    return result
    except (httpx.HTTPError, ValueError):
        pass
    raise RbacError("PROVIDER_UNAVAILABLE", "Could not verify the provider record.", 503)
