"""P235: Windows 开机自启、原子配置持久化、独立子进程启动、PowerShell CI 验包与鸿蒙离线缓存回归"""
from __future__ import annotations

import os
import tempfile

import pytest

from app_version import APP_VERSION
from desktop.app_config import ConfigStore, WorkbenchConfig
from desktop.win_autostart import AutoStartManager, MemoryRegistryBackend
from scripts.verify_headless_launch import verify_subprocess_launch


def test_p231_subprocess_headless_launch_and_ps1_script():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    ps1_path = os.path.join(root, "scripts", "verify_windows_exe.ps1")
    assert os.path.exists(ps1_path)
    with open(ps1_path, "r", encoding="utf-8") as f:
        ps1_text = f.read()
    assert "/api/v1/readyz" in ps1_text and "Mcp-Session-Id" in ps1_text and "Stop-Process" in ps1_text

    res = verify_subprocess_launch(root, timeout_sec=10.0)
    assert res["passed"] is True
    assert res["version"] == APP_VERSION
    assert res["sqlite_check"] == "ok"
    assert res["db_created"] is True


def test_p232_win_autostart_manager_toggle_and_command():
    backend = MemoryRegistryBackend()
    mgr = AutoStartManager(backend=backend)
    assert mgr.is_enabled() is False

    cmd = mgr.enable(executable_path=r"C:\Program Files\Momontum\MomontumOpsWorkbench.exe", host="0.0.0.0", port=8765)
    assert mgr.is_enabled() is True
    assert "--start-minimized" in cmd and "--host 0.0.0.0 --port 8765" in cmd

    assert mgr.disable() is True
    assert mgr.is_enabled() is False


def test_p233_harmonyos_host_store_and_offline_fallback_contract():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    store_path = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "storage", "OpsHostStore.ets")
    page_path = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "CamLedgerDashboardPage.ets")
    with open(store_path, "r", encoding="utf-8") as f:
        store_src = f.read()
    with open(page_path, "r", encoding="utf-8") as f:
        page_src = f.read()

    assert "@kit.ArkData" in store_src and "saveOfflineSnapshot" in store_src and "loadOfflineSnapshot" in store_src
    assert "OpsHostStore" in page_src and "offlineFallbackBanner" in page_src and "switchNextHost" in page_src


def test_p234_config_store_atomic_write_and_validation():
    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = os.path.join(tmp, "ops_cfg.json")
        store = ConfigStore(cfg_file)
        assert store.load().port == 8765

        cfg = WorkbenchConfig(host="192.168.10.5", port=9090, custom_ledger_fields=["供电方式", "备注", "供电方式", "安装高度"])
        store.save(cfg)
        loaded = store.load()
        assert loaded.host == "192.168.10.5"
        assert loaded.port == 9090
        assert loaded.custom_ledger_fields == ["供电方式", "安装高度"]

        with pytest.raises(ValueError):
            store.save(WorkbenchConfig(host="8.8.8.8", port=8765))


def test_p235_20_check_rc2_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] >= 20
