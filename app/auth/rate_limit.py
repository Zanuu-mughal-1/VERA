"""Trusted-proxy client IP resolution and keyed HMAC rate-limit bucket helpers."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
from typing import List, Optional, Union

from app.config import Settings

IPAddr = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
IPNet = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


def _parse_ip(raw: Optional[str]) -> Optional[IPAddr]:
    if not raw or not isinstance(raw, str):
        return None
    candidate = raw.strip()
    if not candidate:
        return None
    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _parse_trusted_cidrs(settings: Settings) -> List[IPNet]:
    networks: List[IPNet] = []
    for entry in settings.trusted_proxy_cidr_list():
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            return []
    return networks


def _is_trusted_ip(ip_obj: IPAddr, trusted_nets: List[IPNet]) -> bool:
    return any(ip_obj in net for net in trusted_nets)


def resolve_client_ip(
    remote_addr: Optional[str],
    x_forwarded_for: Optional[str],
    settings: Settings,
) -> str:
    """Resolve client IP failing closed to `remote_addr` unless proxy chain is trusted.

    - Ignores `X-Forwarded-For` when `trusted_proxy_count <= 0`, `trusted_proxy_cidrs`
      is empty/invalid, or `remote_addr` itself is outside `trusted_proxy_cidrs`.
    - Parses `X-Forwarded-For` right-to-left, stripping up to `trusted_proxy_count`
      trusted hops.
    - Fails closed to normalized `remote_addr` on any malformed entry in the chain.
    - Normalizes IPv4-mapped IPv6 addresses (e.g. `::ffff:192.0.2.1` -> `192.0.2.1`).
    """
    peer_ip = _parse_ip(remote_addr)
    if peer_ip is None:
        return "0.0.0.0"

    if settings.trusted_proxy_count <= 0 or not x_forwarded_for:
        return str(peer_ip)

    trusted_nets = _parse_trusted_cidrs(settings)
    if not trusted_nets or not _is_trusted_ip(peer_ip, trusted_nets):
        return str(peer_ip)

    raw_parts = [part.strip() for part in x_forwarded_for.split(",")]
    if not raw_parts or any(not part for part in raw_parts):
        return str(peer_ip)

    parsed_chain: List[IPAddr] = []
    for part in raw_parts:
        addr = _parse_ip(part)
        if addr is None:
            return str(peer_ip)
        parsed_chain.append(addr)

    hops_stripped = 0
    for addr in reversed(parsed_chain):
        if _is_trusted_ip(addr, trusted_nets) and hops_stripped < settings.trusted_proxy_count:
            hops_stripped += 1
            continue
        return str(addr)

    return str(parsed_chain[0])


def derive_rate_limit_hmac(bucket_value: str, settings: Settings) -> str:
    """Compute keyed 64-hex HMAC-SHA256 digest using `RATE_LIMIT_HMAC_KEY`.

    Rotating `RATE_LIMIT_HMAC_KEY` resets rate-limit buckets cleanly without
    invalidating active `vera_session` sessions (`SESSION_SECRET_KEY`).
    """
    if not settings.rate_limit_hmac_key:
        raise ValueError("RATE_LIMIT_HMAC_KEY must be set to derive rate-limit digests.")
    return hmac.new(
        settings.rate_limit_hmac_key.encode("utf-8"),
        bucket_value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def derive_ip_bucket_hmac(client_ip: str, settings: Settings) -> str:
    return derive_rate_limit_hmac(f"ip:{client_ip}", settings)


def derive_account_bucket_hmac(email: str, settings: Settings) -> str:
    normalized_email = (email or "").strip().lower()
    return derive_rate_limit_hmac(f"acct:{normalized_email}", settings)
