"""Credentials for isolated test databases only. Never used by a deployed workbench."""

from functools import lru_cache
import secrets

from mcp_http_server import OpsGovernanceHttpServer


@lru_cache(maxsize=None)
def fixture_secret(label: str) -> str:
    return secrets.token_urlsafe(24)


def create_test_server(address, **kwargs):
    if address != ("127.0.0.1", 0):
        raise ValueError("Test accounts require a loopback server on an ephemeral port")
    server = OpsGovernanceHttpServer(address, **kwargs)
    users = {row["username"] for row in server.auth.list_users()}
    for role in ("admin", "operator", "viewer"):
        if role not in users:
            server.auth.set_user_password(role, fixture_secret(role), role=role)
    return server
