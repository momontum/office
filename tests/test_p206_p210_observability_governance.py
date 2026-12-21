"""P210: 45 端点治理契约、红外可观测性与 ArkTS 契约一致性回归测试"""
from __future__ import annotations

from tests.accounts import create_test_server

import json
import os
from tests.arkts_routes import client_paths
import threading
import urllib.error
import urllib.request

import pytest

from governance_catalog import GOVERNANCE_ENDPOINTS, export_openapi_spec, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


@pytest.fixture()
def live_server():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    host, port = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()
    repo.close()


def _get(url: str):
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()


def test_p206_catalog_has_45_valid_endpoints_and_openapi(live_server):
    report = validate_catalog()
    assert report["valid"] is True
    assert report["total"] == len(GOVERNANCE_ENDPOINTS) and report["total"] >= 45
    assert report["errors"] == []

    spec = export_openapi_spec()
    assert spec["openapi"] == "3.1.0"
    op_count = sum(len(methods) for methods in spec["paths"].values())
    assert op_count == len(GOVERNANCE_ENDPOINTS)

    code, _, raw = _get(f"{live_server}/api/v1/governance/openapi.json")
    assert code == 200 and json.loads(raw)["openapi"] == "3.1.0"


def test_p207_prometheus_alertmanager_grafana_endpoints(live_server):
    # /metrics
    code, hdrs, raw = _get(f"{live_server}/metrics")
    text = raw.decode("utf-8")
    assert code == 200 and "text/plain" in hdrs["content-type"]
    assert "ops_camera_online{" in text
    assert "ops_ir_max_temperature_celsius{" in text
    assert "82.60" in text

    # Alertmanager YAML
    code, hdrs, raw = _get(f"{live_server}/api/v1/ir/alertmanager-rules")
    yaml_text = raw.decode("utf-8")
    assert code == 200 and "yaml" in hdrs["content-type"]
    assert "InfraredHotspotWarning" in yaml_text and "InfraredHotspotCritical" in yaml_text

    # Grafana Dashboard JSON
    code, _, raw = _get(f"{live_server}/api/v1/ir/grafana-dashboard?datasource_uid=prom-prod")
    dash = json.loads(raw)
    assert code == 200 and dash["uid"] == "ops-ir-camledger-v2"
    assert dash["panels"][0]["datasource"]["uid"] == "prom-prod"
    assert len(dash["panels"]) >= 4


def test_p208_cabinet_stats_and_alerts_endpoint(live_server):
    code, _, raw = _get(f"{live_server}/api/v1/cameras/cabinets")
    cabinets = json.loads(raw)["items"]
    assert code == 200 and any(c["cabinet"] == "A1-汇集屏柜" and c["offline_count"] == 1 for c in cabinets)

    code, _, raw = _get(f"{live_server}/api/v1/ir/hotspots/alerts")
    alerts = json.loads(raw)["items"]
    assert code == 200 and len(alerts) == 2 and all(a["is_alert"] == 1 for a in alerts)


def test_p209_arkts_client_paths_match_governance_catalog():
    arkts_path = os.path.join(os.path.dirname(__file__), "..", "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets")
    with open(arkts_path, "r", encoding="utf-8") as f:
        src = f.read()
    used_paths = client_paths(src)
    registered_paths = {ep.path for ep in GOVERNANCE_ENDPOINTS}
    assert used_paths and used_paths <= registered_paths


def test_p210_full_7_check_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >=  7
