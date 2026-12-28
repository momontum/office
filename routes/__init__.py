"""Route dispatch by exact API domain; the HTTP handler retains security and transport."""
from . import federation, ledger, operations, reporting, system, telemetry

_DOMAINS = {
    "cameras": ledger,
    "kb": ledger,
    "ir": telemetry,
    "observability": telemetry,
    "events": telemetry,
    "federation": federation,
    "sync": federation,
    "reports": reporting,
    "patrol": reporting,
    "healthz": system,
    "livez": system,
    "readyz": system,
    "version": system,
    "governance": system,
    "auth": system,
    "security": system,
    "diagnostics": system,
    "system": system,
    "storage": system,
    "backup": system,
    "mcp": system,
    "alerts": operations,
    "webhooks": operations,
    "runbooks": operations,
    "notifications": operations,
    "maintenance": operations,
    "handovers": operations,
    "oncall": operations,
}


def dispatch_route(handler, method, rid, path, qs, actor, *, raw_body=b"", body=None) -> bool:
    """Return True only if a domain handler sent (or streamed) the response.

    No authorization or request parsing is bypassed here. Unknown methods/paths
    return False so the HTTP entrypoint sends its original 404 response.
    """
    if path == "/metrics":
        module = telemetry
    elif path == "/dashboard":
        module = system
    elif path.startswith("/api/v1/"):
        module = _DOMAINS.get(path.split("/", 4)[3])
    else:
        return False
    if module is None:
        return False
    route = getattr(module, "handle_" + method.lower(), None)
    if route is None:
        return False
    if method == "POST":
        return route(handler, rid, path, qs, actor, raw_body)
    if method == "PUT":
        return route(handler, rid, path, qs, actor, body)
    return route(handler, rid, path, qs, actor)
