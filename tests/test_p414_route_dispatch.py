"""P414: ensure modular dispatch still reaches every catalog route exactly once."""
from __future__ import annotations

import ast
from collections import Counter
import inspect
import json
import re
import threading
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error

from governance_catalog import GOVERNANCE_ENDPOINTS
from mcp_http_server import OpsRepository
from routes import common, dispatch_route, federation, ledger, operations, reporting, system, telemetry
from tests.accounts import create_test_server, fixture_secret

MODULES = (ledger, telemetry, federation, reporting, system, operations)


def sample_path(path: str) -> str:
    return path.replace("{id}", "123").replace("{tag}", "test-tag")


class RouteDispatchTest(unittest.TestCase):
    def test_catalog_has_one_branch_and_correct_domain_per_endpoint(self):
        catalog = {(ep.method, ep.path): sample_path(ep.path) for ep in GOVERNANCE_ENDPOINTS}
        inventory = Counter({("POST", "/mcp"): 1, ("DELETE", "/mcp"): 1})
        for module in MODULES:
            for method in ("GET", "POST", "PUT", "DELETE"):
                fn = getattr(module, "handle_" + method.lower(), None)
                if fn is None:
                    continue
                pattern_vars = {}
                function = ast.parse(inspect.getsource(fn)).body[0]
                # Only top-level conditions are route selectors, not business conditions.
                for node in function.body:
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                        receiver = getattr(node.value.func, "value", None)
                        if isinstance(receiver, ast.Name) and receiver.id.startswith("_RE_"):
                            pattern_vars[node.targets[0].id] = getattr(common, receiver.id)
                    if not isinstance(node, ast.If):
                        continue
                    test = node.test
                    matched = []
                    if isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "path":
                        value = ast.literal_eval(test.comparators[0])
                        values = (value,) if isinstance(value, str) else value
                        matched = [(method, path) for path in values]
                    elif isinstance(test, ast.Name) and test.id in pattern_vars:
                        pattern = pattern_vars[test.id]
                        matched = [key for key, sample in catalog.items()
                                   if key[0] == method and pattern.match(sample)]
                        self.assertEqual(len(matched), 1, pattern.pattern)
                    else:
                        self.fail(f"Unrecognized route selector: {module.__name__}: {ast.unparse(test)}")
                    for key in matched:
                        self.assertIn(key, catalog)
                        inventory[key] += 1
                        with patch.object(module, fn.__name__, return_value=True) as route:
                            self.assertTrue(dispatch_route(None, method, "test-id", catalog[key], {}, None))
                            route.assert_called_once()
        self.assertEqual(inventory, Counter({key: 1 for key in catalog}))
        self.assertEqual(len(inventory), 200)
        for method in ("GET", "POST", "PUT", "DELETE"):
            self.assertFalse(dispatch_route(None, method, "test", "/api/v1/camerasx", {}, None))
            self.assertFalse(dispatch_route(None, method, "test", "/api/v1/cameras/unknown/path", {}, None))

    def test_http_guard_and_fallback(self):
        repo = OpsRepository()
        server = create_test_server(("127.0.0.1", 0), repo=repo)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def request(path, method="GET", token=None, origin=None, body=None):
            headers = {"X-Request-Id": "p414-regression"}
            if token: headers["Authorization"] = f"Bearer {token}"
            if origin: headers["Origin"] = origin
            if body is not None: headers["Content-Type"] = "application/json"
            req = urllib.request.Request(base + path, method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
            try:
                response = urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                return response.code, json.load(response), response.headers

        try:
            status, data, headers = request("/api/v1/cameras/unknown/path")
            self.assertEqual(status, 404)
            self.assertEqual(data["path"], "/api/v1/cameras/unknown/path")
            self.assertEqual(data["request_id"], "p414-regression")
            self.assertEqual(headers["X-Request-Id"], "p414-regression")
            self.assertEqual(request("/api/v1/cameras", origin="https://evil.example")[0], 403)
            self.assertIn(request("/api/v1/system/schedulers/apply-profile", "POST",
                                  body={"profile": "all_paused"})[0], (401, 403, 405))
            def login(role):
                status, data, _ = request("/api/v1/auth/login", "POST", body={
                    "username": role, "password": fixture_secret(role)})
                self.assertEqual(status, 200)
                return data["access_token"]
            viewer = login("viewer")
            operator = login("operator")
            admin = login("admin")
            self.assertEqual(request("/api/v1/cameras/1", "PUT", viewer, body={})[0], 403)
            self.assertEqual(request("/api/v1/alerts/silences/999999", "DELETE", operator)[0], 404)
            self.assertEqual(request("/api/v1/cameras/999999", "DELETE", operator)[0], 403)
            self.assertEqual(request("/api/v1/cameras/unknown/path", "DELETE", admin)[0], 404)
            self.assertEqual(request("/api/v1/cameras/unknown/path", "POST", admin, body={})[0], 404)
            self.assertEqual(request("/api/v1/system/schedulers/apply-profile", "POST", viewer,
                                     body={"profile": "all_paused", "dry_run": True})[0], 403)
        finally:
            server.shutdown()
            worker.join(5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    unittest.main()
