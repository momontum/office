"""P219 + P227 + P234: momontum/office Windows 10 x64 全功能桌面工作台（含系统托盘、开机自启与配置持久化）"""
from __future__ import annotations

import argparse
import errno
import json
import os
import sqlite3
import sys
import threading
import webbrowser
from typing import Optional
from pathlib import Path

from app_version import APP_VERSION
from admin_auth import AdminAuthManager
from desktop.app_config import ConfigStore, WorkbenchConfig, resolve_config_location, resolve_database_location
from desktop.win_autostart import AutoStartManager
from desktop.install_guard import hold_install_guard
from mcp_http_server import OpsGovernanceHttpServer, OpsRepository
from security_headers import SecurityPolicy


def start_embedded_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: str = "ops_ledger.sqlite3",
    seed_demo: bool = True,
    tls_cert_path: Optional[str] = None,
    tls_key_path: Optional[str] = None,
    snapshot_dir: Optional[str] = None,
) -> tuple[OpsGovernanceHttpServer, OpsRepository, threading.Thread]:
    # Persistent installations keep captured JPEGs beside the ledger, while
    # in-memory tests remain diskless unless they explicitly provide a folder.
    if snapshot_dir is None and db_path != ":memory:":
        db_abs = os.path.abspath(db_path)
        snapshot_dir = os.path.join(os.path.dirname(db_abs), "snapshots", os.path.basename(db_abs))
    repo = OpsRepository(db_path)
    try:
        if seed_demo:
            repo.seed_demo_data()
        server = OpsGovernanceHttpServer(
            (host, port), repo=repo, policy=SecurityPolicy(), tls_cert_path=tls_cert_path,
            tls_key_path=tls_key_path, snapshot_dir=snapshot_dir,
        )
        try:
            thread = threading.Thread(target=server.serve_forever, name="ops-governance-http", daemon=True)
            thread.start()
        except BaseException:
            server.server_close()
            raise
    except BaseException:
        repo.close()
        raise
    return server, repo, thread


def launch_desktop_gui(
    base_url: str,
    cfg_store: ConfigStore,
    cfg: WorkbenchConfig,
    *,
    auth: AdminAuthManager,
    start_minimized: bool = False,
    active_db_path: Optional[str] = None,
) -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QAction
    from desktop.ui_layout import FlowLayout, place_window, scroll_page
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QDialog,
        QFileDialog,
        QInputDialog,
        QLineEdit,
        QLabel,
        QMainWindow,
        QMenu,
        QMessageBox,
        QPushButton,
        QStyle,
        QSystemTrayIcon,
        QTabWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    from desktop.ops_dashboard_widgets import (
        AdminLoginDialog,
        CameraLedgerWidget,
        FederationAndAlertsWidget,
        NotificationAndBackupWidget,
        OpsKnowledgeBaseWidget,
        PatrolAndTicketsWidget,
        ComplianceAndRulesWidget,
        OncallAndFirmwareWidget,
        ShiftHandoverWidget,
        OpsWorkbenchController,
        open_real_capture_dialog,
        Top5InfraredHotspotCard,
    )

    app = QApplication.instance() or QApplication(sys.argv)
    while not auth.list_users():
        password, ok = QInputDialog.getText(
            None, "首次启动", "请设置本机 admin 密码（至少 12 个字符）", QLineEdit.Password
        )
        if not ok:
            return 0
        repeat, ok = QInputDialog.getText(None, "首次启动", "请再次输入密码", QLineEdit.Password)
        if not ok:
            return 0
        try:
            if password != repeat:
                raise ValueError("两次输入不一致")
            auth.initialize_admin(password)
        except ValueError as exc:
            QMessageBox.warning(None, "无法初始化", str(exc))
        finally:
            del password, repeat
    app.setQuitOnLastWindowClosed(False)
    controller = OpsWorkbenchController(base_url)
    autostart = AutoStartManager()

    class OpsMainWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self._force_quit = False

        def save_placement(self) -> None:
            if self.isMinimized():
                return
            geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
            from desktop.window_placement import valid_bounds
            bounds = [geometry.x(), geometry.y(), geometry.width(), geometry.height()]
            if valid_bounds(bounds):
                cfg.window_bounds = bounds
                cfg.window_maximized = self.isMaximized()
                try:
                    cfg_store.save(cfg)
                except (OSError, ValueError):
                    # Read-only configuration must not prevent safe shutdown.
                    pass

        def force_quit(self) -> None:
            self._force_quit = True
            self.close()
            app.quit()

        def closeEvent(self, event) -> None:  # type: ignore[override]
            self.save_placement()
            if not self._force_quit and cfg.minimize_to_tray_on_close and QSystemTrayIcon.isSystemTrayAvailable():
                event.ignore()
                self.hide()
                tray.showMessage(
                    "momontum/office 运维工作台",
                    f"已最小化至系统托盘，局域网只读治理与 MCP 服务仍在 {base_url} 运行。",
                    QSystemTrayIcon.Information,
                    2500,
                )
            else:
                event.accept()
                app.quit()

    window = OpsMainWindow()
    window.setWindowTitle(f"momontum/office 运维辅助工作台 (v{APP_VERSION})")

    root = QWidget()
    root_layout = QVBoxLayout(root)

    # 顶部工具条：服务地址 + 开机自启勾选 + 管理员登录态 + 一键脱敏热备
    top_bar = FlowLayout()
    lbl_srv = QLabel(f"治理/MCP 服务: {base_url}")
    chk_autostart = QCheckBox("开机自启(最小化到托盘)")
    chk_autostart.setChecked(autostart.owns_executable())
    lbl_auth = QLabel("当前身份: 只读访客")
    lbl_auth.setStyleSheet("color: #455A64; font-weight: bold;")
    btn_auth = QPushButton("管理员登录")
    btn_web = QPushButton("打开 Web 只读大盘")
    btn_backup = QPushButton("导出脱敏热备 ZIP")
    btn_support = QPushButton("一键诊断支持包")
    top_bar.addWidget(lbl_srv)
    top_bar.addWidget(chk_autostart)
    top_bar.addWidget(lbl_auth)
    top_bar.addWidget(btn_auth)
    top_bar.addWidget(btn_web)
    top_bar.addWidget(btn_backup)
    top_bar.addWidget(btn_support)
    root_layout.addLayout(top_bar)

    def _toggle_autostart(checked: bool) -> None:
        try:
            if checked:
                if autostart.is_enabled() and not autostart.owns_executable():
                    if QMessageBox.question(window, "确认", "已存在其他 Office 路径的自启设置。是否改为当前程序？") != QMessageBox.Yes:
                        return
                autostart.enable(minimized_to_tray=True, host=cfg.host, port=cfg.port,
                                 config_path=os.path.abspath(cfg_store.config_path), db_path=active_db_path)
            else:
                autostart.disable_owned()
            cfg.autostart_enabled = autostart.owns_executable()
            cfg_store.save(cfg)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(window, "自启设置失败", str(exc))
        finally:
            chk_autostart.blockSignals(True)
            try:
                chk_autostart.setChecked(autostart.owns_executable())
            finally:
                chk_autostart.blockSignals(False)

    def _refresh_auth_label() -> None:
        if controller.is_admin_authenticated:
            lbl_auth.setText(f"当前身份: 管理员 ({controller.logged_in_user})")
            lbl_auth.setStyleSheet("color: #2E7D32; font-weight: bold;")
            btn_auth.setText("退出管理员")
        else:
            lbl_auth.setText("当前身份: 只读访客")
            lbl_auth.setStyleSheet("color: #455A64; font-weight: bold;")
            btn_auth.setText("管理员登录")

    def _toggle_auth() -> None:
        if controller.is_admin_authenticated:
            controller.admin_logout()
            _refresh_auth_label()
        else:
            if AdminLoginDialog(controller, window).exec() == QDialog.Accepted:
                _refresh_auth_label()

    def _export_backup() -> None:
        if not controller.is_admin_authenticated:
            if AdminLoginDialog(controller, window).exec() != QDialog.Accepted:
                return
            _refresh_auth_label()
        out_path, _ = QFileDialog.getSaveFileName(window, "保存 SQLite 脱敏备份包", "ops_sanitized_backup.zip", "ZIP (*.zip)")
        if not out_path:
            return
        res = controller.export_sanitized_backup(out_path, mask_ips=True)
        if res.get("ok"):
            QMessageBox.information(window, "热备完成", f"文件: {out_path}\nSHA-256: {res.get('sha256', '')}")
        else:
            QMessageBox.warning(window, "导出失败", json.dumps(res, ensure_ascii=False))

    chk_autostart.toggled.connect(_toggle_autostart)
    btn_auth.clicked.connect(_toggle_auth)
    btn_web.clicked.connect(lambda: webbrowser.open(f"{base_url}/dashboard"))
    def _export_support() -> None:
        if not controller.is_admin_authenticated:
            if AdminLoginDialog(controller, window).exec() != QDialog.Accepted:
                return
            _refresh_auth_label()
        out_p, _ = QFileDialog.getSaveFileName(window, "保存诊断支持包", "ops_support_bundle.zip", "ZIP (*.zip)")
        if not out_p:
            return
        res = controller.export_support_bundle(out_p)
        if res.get("ok"):
            QMessageBox.information(window, "支持包已生成", f"路径: {out_p}\nSHA-256: {res.get('sha256', '')}")
        else:
            QMessageBox.warning(window, "生成失败", json.dumps(res, ensure_ascii=False))

    btn_backup.clicked.connect(_export_backup)
    btn_support.clicked.connect(_export_support)

    tabs = QTabWidget()
    tabs.setObjectName("officeMainTabs")
    tabs.setUsesScrollButtons(True)
    tabs.tabBar().setExpanding(False)
    tabs.setElideMode(Qt.TextElideMode.ElideRight)
    ir_card = Top5InfraredHotspotCard(controller)
    ir_card.refresh_data()
    tabs.addTab(scroll_page(ir_card), "红外测温 Top-5 热点")

    cam_tab = CameraLedgerWidget(controller)
    cam_tab.refresh_table()
    tabs.addTab(scroll_page(cam_tab), "摄像头台账管理")

    kb_tab = OpsKnowledgeBaseWidget(controller)
    kb_tab.refresh_table()
    tabs.addTab(scroll_page(kb_tab), "运维知识库")

    diag_tab = QWidget()
    diag_layout = QVBoxLayout(diag_tab)
    diag_bar = FlowLayout()
    btn_diag_passive = QPushButton("快速抓图诊断（被动）")
    btn_diag_active = QPushButton("全量抓图诊断（主动 TCP 探口）")
    diag_bar.addWidget(btn_diag_passive)
    diag_bar.addWidget(btn_diag_active)
    btn_real_capture = QPushButton("真实相机抓图与测温")
    btn_real_capture.clicked.connect(lambda: open_real_capture_dialog(controller, window))
    diag_bar.addWidget(btn_real_capture)
    diag_output = QTextEdit()
    diag_output.setReadOnly(True)
    diag_layout.addLayout(diag_bar)
    diag_layout.addWidget(diag_output)

    def _run_diag(active: bool) -> None:
        try:
            data = controller.run_capture_diagnostics(active_probe=active)
            diag_output.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))
        except Exception as exc:
            QMessageBox.warning(window, "诊断失败", str(exc))

    btn_diag_passive.clicked.connect(lambda: _run_diag(False))
    btn_diag_active.clicked.connect(lambda: _run_diag(True))
    tabs.addTab(scroll_page(diag_tab), "抓图故障诊断")

    fed_tab = FederationAndAlertsWidget(controller)
    fed_tab.refresh_all()
    tabs.addTab(scroll_page(fed_tab), "实时告警与多节点联邦")

    patrol_tab = PatrolAndTicketsWidget(controller)
    patrol_tab.refresh_all()
    patrol_page = scroll_page(patrol_tab)
    tabs.addTab(patrol_page, "定时巡检与告警工单")
    def show_related_tickets(camera_id: int) -> None:
        tabs.setCurrentWidget(patrol_page)
        patrol_tab.open_camera_tickets(camera_id)
    cam_tab.ticket_scope_requested.connect(show_related_tickets)

    ntf_bak_tab = NotificationAndBackupWidget(controller)
    ntf_bak_tab.refresh_all()
    tabs.addTab(scroll_page(ntf_bak_tab), "外发通道与自动热备")

    handover_tab = ShiftHandoverWidget(controller)
    handover_tab.refresh_all()
    tabs.addTab(scroll_page(handover_tab), "交接班与联邦同步")

    compliance_tab = ComplianceAndRulesWidget(controller)
    compliance_tab.refresh_all()
    tabs.addTab(scroll_page(compliance_tab), "合规与字段规则")

    oncall_fw_tab = OncallAndFirmwareWidget(controller)
    oncall_fw_tab.refresh_all()
    tabs.addTab(scroll_page(oncall_fw_tab), "值班排班与固件基线")

    for index in range(tabs.count()):
        tabs.setTabToolTip(index, tabs.tabText(index))
    root_layout.addWidget(tabs)
    window.setCentralWidget(root)
    place_window(window, cfg.window_bounds)

    # 系统托盘图标与右键菜单
    tray = QSystemTrayIcon(app.style().standardIcon(QStyle.SP_ComputerIcon), window)
    tray_menu = QMenu()
    act_show = QAction("显示主界面", window)
    def _show_window():
        if window.isVisible() and not window.isMinimized():
            window.activateWindow()
            return
        if cfg.window_maximized:
            window.showMaximized()
        else:
            window.showNormal()
        window.activateWindow()

    act_show.triggered.connect(_show_window)
    act_quit = QAction("彻底退出服务", window)
    act_quit.triggered.connect(window.force_quit)
    tray_menu.addAction(act_show)
    tray_menu.addSeparator()
    tray_menu.addAction(act_quit)
    tray.setContextMenu(tray_menu)
    tray.setToolTip(f"momontum/office ({base_url})")
    tray.activated.connect(lambda reason: _show_window() if reason == QSystemTrayIcon.DoubleClick else None)
    tray.show()

    if not start_minimized or not QSystemTrayIcon.isSystemTrayAvailable():
        _show_window()
    return app.exec()


def _show_startup_error(message: str, *, desktop: bool) -> int:
    if desktop:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication([])
        box = QMessageBox(app.activeWindow())
        box.setIcon(QMessageBox.Critical)
        box.setWindowTitle("Office 启动失败")
        box.setTextFormat(Qt.PlainText)
        box.setText(message)
        box.exec()
    else:
        print(f"Office 启动失败：{message}", file=sys.stderr)
    return 2


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="momontum/office Windows Ops Workbench & MCP Governance Server")
    parser.add_argument("--version", action="version", version=APP_VERSION)
    parser.add_argument("--config", default=None, help="配置文件路径（默认自动判定数据目录）")
    parser.add_argument("--demo", action="store_true", help="仅在明确指定且不存在的 --db 中新建演示数据")
    parser.add_argument("--host", default=None, help="监听地址（覆盖配置，局域网共享设 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（覆盖配置）")
    parser.add_argument("--db", default=None, help="SQLite 数据库文件路径（覆盖配置）")
    parser.add_argument("--init-admin", action="store_true", help="在空账号库中交互式设置管理员密码并退出")
    parser.add_argument("--headless", action="store_true", help="仅运行局域网治理与 MCP 服务，不拉起 GUI")
    parser.add_argument("--start-minimized", action="store_true", help="启动后直接隐藏至系统托盘")
    parser.add_argument("--tls-cert", default=None, help="局域网 HTTPS 服务端证书 PEM 路径")
    parser.add_argument("--tls-key", default=None, help="局域网 HTTPS 服务端私钥 PEM 路径")
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument("--recovery", action="store_true", help="启动独立的本地备份与恢复窗口")
    recovery.add_argument("--backup-local", metavar="ZIP", help="完整备份到新 ZIP（退出 Office 后执行）")
    recovery.add_argument("--verify-local-backup", metavar="ZIP", help="离线校验完整备份")
    recovery.add_argument("--restore-local", metavar="ZIP", help="恢复完整备份到新的独立目录")
    parser.add_argument("--restore-dir", help="恢复目标目录，必须尚不存在")
    args = parser.parse_args(argv)
    desktop = bool(getattr(sys, "frozen", False) and not args.headless and not args.init_admin)
    if not hold_install_guard():
        return _show_startup_error("安装程序正在运行，请完成安装并关闭安装窗口后再启动。", desktop=desktop)
    if args.restore_dir and not args.restore_local:
        parser.error("--restore-dir 仅用于 --restore-local")
    if args.recovery or args.backup_local or args.verify_local_backup or args.restore_local:
        if args.demo or args.init_admin or args.headless or args.start_minimized or args.host or args.port is not None or args.tls_cert or args.tls_key:
            parser.error("本地恢复模式不能与正常启动参数同时使用")
        if not args.backup_local and (args.config or args.db):
            parser.error("--db / --config 仅用于 --backup-local 指定源数据")
        try:
            from local_recovery import create_local_backup, verify_local_backup, restore_local_backup
            if args.recovery:
                from desktop.recovery_window import run_recovery_window
                return run_recovery_window()
            if args.backup_local:
                if not args.db or args.db == ":memory:":
                    parser.error("--backup-local 必须明确指定磁盘 --db")
                source = Path(args.db)
                config = Path(args.config) if args.config else source.parent / "ops_workbench_config.json"
                info = create_local_backup(source, config if args.config or config.exists() else None, Path(args.backup_local))
            elif args.verify_local_backup:
                info = verify_local_backup(Path(args.verify_local_backup))
            else:
                if not args.restore_dir:
                    parser.error("--restore-local 必须指定 --restore-dir")
                info = restore_local_backup(Path(args.restore_local), Path(args.restore_dir))
            print(json.dumps(info, ensure_ascii=False))
            return 0
        except Exception as exc:
            parser.error(f"本地备份/恢复失败: {exc}")

    try:
        config_path, data_root = resolve_config_location(
            frozen=bool(getattr(sys, "frozen", False)), executable=sys.executable, cwd=os.getcwd(),
            local_appdata=os.environ.get("LOCALAPPDATA"), explicit_config=args.config, explicit_db=args.db,
        )
        cfg_store = ConfigStore(str(config_path))
        cfg = cfg_store.load()
        db_path = resolve_database_location(cfg, data_root, os.getcwd(), args.db)
        if args.demo and (not args.db or db_path == ":memory:" or os.path.exists(db_path) or args.init_admin):
            parser.error("--demo 只能与不存在的独立 --db 文件一起使用，不得污染已有数据库")
        if db_path != ":memory:":
            os.makedirs(os.path.dirname(db_path), exist_ok=True)
    except (ValueError, OSError, TypeError) as exc:
        return _show_startup_error(f"无法加载配置或访问数据目录。\n{exc}", desktop=desktop)
    host = args.host or cfg.host
    port = args.port if args.port is not None else int(cfg.port)
    if not 0 <= port <= 65535:
        return _show_startup_error(f"监听端口无效：{port}。请输入 0 到 65535。", desktop=desktop)
    if bool(args.tls_cert) != bool(args.tls_key):
        return _show_startup_error("启用 HTTPS 时必须同时指定 --tls-cert 和 --tls-key。", desktop=desktop)

    if args.init_admin:
        from getpass import getpass
        try:
            repo = OpsRepository(db_path)
        except (sqlite3.Error, OSError, ValueError) as exc:
            return _show_startup_error(f"无法打开或升级台账数据库。\n{db_path}\n{exc}", desktop=False)
        try:
            auth = AdminAuthManager(db_conn=repo._conn, db_lock=repo._lock)
            if auth.list_users():
                parser.error("已有账号，无法重复初始化")
            password = getpass("设置 admin 密码（至少 12 个字符）: ")
            if password != getpass("再次输入密码: "):
                parser.error("两次输入不一致")
            auth.initialize_admin(password)
            return 0
        except ValueError as exc:
            parser.error(str(exc))
        finally:
            repo.close()

    try:
        server, repo, worker = start_embedded_server(
            host=host, port=port, db_path=db_path, seed_demo=args.demo,
            tls_cert_path=args.tls_cert, tls_key_path=args.tls_key,
        )
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            message = f"监听端口 {port} 已被占用。请关闭正在运行的实例或使用其他端口。"
        else:
            message = f"无法启动服务（{host}:{port}）。请检查监听地址、权限和证书配置。\n{exc}"
        return _show_startup_error(message, desktop=desktop)
    except (sqlite3.Error, ValueError) as exc:
        return _show_startup_error(f"无法打开或升级台账数据库。\n{db_path}\n{exc}", desktop=desktop)
    actual_host, actual_port = server.server_address
    scheme = "https" if server.tls_enabled else "http"
    client_host = "127.0.0.1" if actual_host == "0.0.0.0" else actual_host
    base_url = f"{scheme}://{client_host}:{actual_port}"
    print(f"[momontum/office] Governance & MCP server listening at {scheme}://{actual_host}:{actual_port} (db={db_path})", flush=True)

    try:
        if args.headless:
            threading.Event().wait()
            return 0
        return launch_desktop_gui(base_url, cfg_store, cfg, auth=server.auth, start_minimized=args.start_minimized, active_db_path=db_path)
    except KeyboardInterrupt:
        return 0
    finally:
        server.shutdown()
        worker.join()
        try:
            server.server_close()
        finally:
            repo.close()


if __name__ == "__main__":
    raise SystemExit(main())
