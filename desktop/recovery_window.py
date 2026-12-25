"""Standalone recovery window. It never starts the HTTP service or opens the production database for writes."""
from pathlib import Path
from datetime import datetime
from uuid import uuid4

from desktop.app_config import CONFIG_NAME, DATABASE_NAME
from local_recovery import create_local_backup, verify_local_backup, restore_local_backup


def run_recovery_window() -> int:
    from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QLabel, QPushButton, QFileDialog, QMessageBox

    from desktop.ui_layout import place_window

    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.setWindowTitle("Office · 本地备份与恢复")
    layout = QVBoxLayout(window)
    label = QLabel("操作前请完全退出 Office（含系统托盘）。完整备份未脱敏、未加密，"
                   "含账号和设备数据，请仅保存到受信任的本地目录。恢复只能创建独立副本，不会覆盖原库。")
    label.setWordWrap(True)
    layout.addWidget(label)

    def execute(action):
        try:
            result = action()
            if result is not None:
                details = f"文件数：{result['file_count']}，抓图数：{result['snapshot_count']}，SQLite：{result['sqlite_check']}"
                if "destination" in result:
                    dest = Path(result["destination"])
                    details += f'\n恢复路径：{dest}\n启动副本：--config "{dest / CONFIG_NAME}" --db "{dest / DATABASE_NAME}"'
                QMessageBox.information(window, "操作成功", details)
        except Exception as exc:
            QMessageBox.warning(window, "操作失败", str(exc))

    def backup():
        if QMessageBox.question(window, "确认", "已完全退出 Office，并确认当前 Windows 用户有权备份这些敏感数据？") != QMessageBox.Yes:
            return
        db, _ = QFileDialog.getOpenFileName(window, "选择原始 SQLite 数据库", "", "SQLite (*.sqlite3 *.db);;所有文件 (*)")
        if not db:
            return
        config, _ = QFileDialog.getOpenFileName(window, "选择原始配置（可取消并使用默认设置）",
                                               str(Path(db).parent / CONFIG_NAME), "JSON (*.json)")
        if not config and QMessageBox.question(window, "确认", "未选择配置，使用默认配置创建备份？") != QMessageBox.Yes:
            return
        output, _ = QFileDialog.getSaveFileName(window, "保存到尚不存在的 ZIP", "Office-local-backup.zip", "ZIP (*.zip)")
        if output:
            return create_local_backup(Path(db), Path(config) if config else None, Path(output))

    def choose_bundle(title):
        return QFileDialog.getOpenFileName(window, title, "", "ZIP (*.zip)")[0]

    def verify():
        bundle = choose_bundle("校验本地完整备份")
        if bundle:
            return verify_local_backup(Path(bundle))

    def restore():
        bundle = choose_bundle("选择完整备份（非脱敏诊断 ZIP）")
        if not bundle:
            return
        parent = QFileDialog.getExistingDirectory(window, "选择恢复副本的父目录")
        if parent:
            destination = Path(parent) / ("Office-restored-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8])
            return restore_local_backup(Path(bundle), destination)

    for title, action in (("创建完整备份", backup), ("校验备份", verify), ("恢复到新目录", restore)):
        button = QPushButton(title)
        button.clicked.connect(lambda checked=False, fn=action: execute(fn))
        layout.addWidget(button)
    place_window(window, preferred=(560, 270))
    window.show()
    return app.exec()
