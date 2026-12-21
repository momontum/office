"""P215: 台账自定义字段导入事务、管理员鉴权、桌面控制器与 10 项门禁回归测试"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

import pytest

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ledger_import_service import build_ordered_headers, generate_csv_template, preview_csv_import
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


@pytest.fixture()
def live_server():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    host, port = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://{host}:{port}", repo
    server.shutdown()
    server.server_close()
    repo.close()


def test_p211_template_custom_fields_and_remark_always_last():
    headers = build_ordered_headers(["安装高度", "备注", "供电方式", "安装高度"])
    assert headers[-1] == "备注"
    assert headers.count("安装高度") == 1
    assert headers.index("供电方式") < headers.index("备注")

    raw = generate_csv_template(custom_fields=["安装高度", "供电方式"])
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Windows Excel
    report = preview_csv_import(raw)
    assert report.valid is True
    assert report.custom_fields == ["安装高度", "供电方式"]


def test_p211_import_rejects_bad_ip_and_remark_not_last():
    bad_csv = (
        "汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注,扩展列\r\n"
        "D1-汇集屏柜,CH-01,测试相机,999.1.1.1,online,说明,额外\r\n"
    ).encode("utf-8")
    report = preview_csv_import(bad_csv)
    assert report.valid is False
    codes = {i.code for i in report.issues}
    assert {"REMARK_NOT_LAST", "INVALID_IP"} <= codes


def test_p212_p213_desktop_controller_end_to_end(live_server):
    base_url, repo = live_server
    ctrl = OpsWorkbenchController(base_url)

    # 1. Top-5 热点卡片分级
    cards = ctrl.fetch_top5_hotspot_cards()
    assert len(cards) == 3
    assert cards[0].severity == "warning" and cards[0].delta_c == 7.6
    assert cards[-1].severity == "normal"

    # 2. 导出监控配置文件 + 下载模板 + 管理员鉴权批量导入
    with tempfile.TemporaryDirectory() as tmp:
        out = ctrl.export_observability_bundle(tmp, datasource_uid="prom-wuhan")
        assert os.path.exists(out["alertmanager_yaml"])
        assert os.path.exists(out["grafana_json"])

        tpl_path = ctrl.download_ledger_template(os.path.join(tmp, "tpl.csv"), custom_fields=["供电方式"])
        assert os.path.exists(tpl_path)

        # 未登录提交应返回 405
        res_unauth = ctrl.import_ledger_csv(tpl_path, commit=True)
        assert res_unauth["http_status"] == 405

        # 管理员登录 + 预校验 + 正式提交
        assert ctrl.admin_login("admin", "wrong") is False
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        res_prev = ctrl.import_ledger_csv(tpl_path, commit=False)
        assert res_prev["http_status"] == 200 and res_prev["valid"] is True

        res_commit = ctrl.import_ledger_csv(tpl_path, commit=True)
        assert res_commit["http_status"] == 200 and res_commit["inserted"] == 1
        assert len(repo.query_cameras()) == 4


def test_p215_10_check_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >=  10
