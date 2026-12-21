"""P201: 安全加固响应头、局域网白名单与请求防线中间件（纯标准库，适配 Windows 打包）"""
from __future__ import annotations

import hmac
import ipaddress
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import urlparse


DEFAULT_LAN_CIDRS = (
    "127.0.0.0/8",
    "::1/128",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
)


@dataclass(frozen=True)
class SecurityPolicy:
    allowed_cidrs: Tuple[str, ...] = DEFAULT_LAN_CIDRS
    allowed_origins: Tuple[str, ...] = ("http://127.0.0.1", "http://localhost")
    max_body_bytes: int = 1 * 1024 * 1024  # 1 MiB
    read_only_mode: bool = True
    admin_token: Optional[str] = None
    csp_policy: str = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    _networks: Tuple[ipaddress._BaseNetwork, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        nets = tuple(ipaddress.ip_network(cidr, strict=False) for cidr in self.allowed_cidrs)
        object.__setattr__(self, "_networks", nets)

    def is_ip_allowed(self, client_ip: str) -> bool:
        try:
            addr = ipaddress.ip_address(client_ip.strip())
        except ValueError:
            return False
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return any(addr in net for net in self._networks)

    def is_origin_allowed(self, origin: Optional[str]) -> bool:
        if not origin:
            return True
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        base = f"{parsed.scheme}://{parsed.hostname}"
        if base in self.allowed_origins:
            return True
        return self.is_ip_allowed(parsed.hostname)

    def verify_bearer(self, auth_header: Optional[str]) -> bool:
        if not self.admin_token:
            return False
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        supplied = auth_header[7:].strip()
        return hmac.compare_digest(supplied, self.admin_token)


def build_security_headers(
    policy: SecurityPolicy,
    request_id: Optional[str] = None,
    extra: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    rid = request_id or uuid.uuid4().hex
    headers = {
        "X-Request-Id": rid,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": policy.csp_policy,
        "Cache-Control": "no-store, max-age=0",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    if extra:
        headers.update(extra)
    return headers


def evaluate_request_guard(
    *,
    policy: SecurityPolicy,
    client_ip: str,
    method: str,
    path: str,
    headers: Dict[str, str],
    content_length: int,
    allow_post_paths: Iterable[str] = ("/mcp",),
    authenticated_admin: bool = False,
) -> Tuple[bool, int, str]:
    norm_headers = {k.lower(): v for k, v in headers.items()}

    if not policy.is_ip_allowed(client_ip):
        return False, 403, f"FORBIDDEN_IP:{client_ip}"

    if not policy.is_origin_allowed(norm_headers.get("origin")):
        return False, 403, "FORBIDDEN_ORIGIN"

    if content_length > policy.max_body_bytes:
        return False, 413, "PAYLOAD_TOO_LARGE"

    upper_method = method.upper()
    if policy.read_only_mode:
        if upper_method in ("GET", "HEAD", "OPTIONS"):
            return True, 200, "OK"
        if upper_method == "POST" and path in allow_post_paths:
            return True, 200, "OK"
        if upper_method == "DELETE" and path == "/mcp":
            return True, 200, "OK"
        if authenticated_admin or policy.verify_bearer(norm_headers.get("authorization")):
            return True, 200, "OK"
        return False, 405, "READ_ONLY_MODE_MUTATION_DENIED"

    return True, 200, "OK"
