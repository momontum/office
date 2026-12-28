"""Windows point lifecycle: bounded read-only event views and CSV export."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import queue
import tempfile
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout,
)
from desktop.ui_layout import FlowLayout, prepare_table, place_window


EVENT_LABELS = {
    "ir_sample": "红外采样", "alert_ticket": "告警工单",
    "sla_escalation": "SLA 升级", "ledger_revision": "台账修订",
    "maintenance_window": "计划检修",
}
COLUMNS = ("事件时间", "类型", "级别", "关联编号", "摘要")


def event_values(event):
    return (event["ts"], EVENT_LABELS[event["event_type"]], event["severity"],
            str(event["ref_id"]), event["summary"])


def _csv_text(value):
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def export_timeline_csv(path: Path, data: dict) -> None:
    camera = data["camera"]
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            writer = csv.writer(stream)
            writer.writerow(("点位 ID", "汇集屏柜", "通道号", "摄像头名称", *COLUMNS))
            device = tuple(_csv_text(camera[key]) for key in ("id", "cabinet", "channel_no", "camera_name"))
            for event in data["timeline"]:
                writer.writerow((*device, *map(_csv_text, event_values(event))))
        os.replace(pending, path)
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class CameraTimelineDialog(QDialog):
    def __init__(self, fetch, camera_id, parent=None):
        super().__init__(parent)
        self._fetch, self._camera_id = fetch, camera_id
        self._data = None
        self._pending = None
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)
        self.finished.connect(self._timer.stop)
        self.setWindowTitle("点位生命周期")
        layout = QVBoxLayout(self)
        bar = FlowLayout()
        self.kind = QComboBox()
        self.kind.addItem("全部事件", None)
        for kind, label in EVENT_LABELS.items():
            self.kind.addItem(label, kind)
        self.limit = QComboBox()
        self.limit.addItems(["30", "100", "200"])
        self.refresh = QPushButton("刷新")
        self.export_button = QPushButton("导出 CSV")
        for w in (QLabel("事件类型"), self.kind, QLabel("最多条数"), self.limit, self.refresh, self.export_button):
            bar.addWidget(w)
        layout.addLayout(bar)
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        prepare_table(self.table)
        self.table.setColumnWidth(0, 180)
        layout.addWidget(self.table, 3)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("选中事件可查看详细信息")
        layout.addWidget(self.detail, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.kind.currentIndexChanged.connect(self._load)
        self.limit.currentIndexChanged.connect(self._load)
        self.refresh.clicked.connect(self._load)
        self.export_button.clicked.connect(self._export)
        self.table.itemSelectionChanged.connect(self._show_detail)
        place_window(self, preferred=(820, 600))
        self._load()

    def _load(self):
        if self._pending is not None:
            return
        self._data = None
        self.table.setRowCount(0)
        self.detail.clear()
        for w in (self.kind, self.limit, self.refresh, self.export_button):
            w.setEnabled(False)
        self.notice.setText("正在读取点位生命周期…")
        result = queue.Queue(maxsize=1)
        self._pending = result
        fetch, cid, limit, kind = self._fetch, self._camera_id, int(self.limit.currentText()), self.kind.currentData()
        def read():
            try:
                result.put((fetch(cid, limit, kind), ""))
            except (RuntimeError, LookupError, ValueError) as exc:
                result.put((None, str(exc)))
            except Exception:
                result.put((None, "读取失败，请检查服务状态后重试。"))
        try:
            threading.Thread(target=read, name="office-camera-timeline", daemon=True).start()
        except RuntimeError:
            result.put((None, "无法启动查询，请重试。"))
        self._timer.start()

    def _poll(self):
        if self._pending is None:
            return
        try:
            data, error = self._pending.get_nowait()
        except queue.Empty:
            return
        self._timer.stop()
        self._pending = None
        for w in (self.kind, self.limit, self.refresh):
            w.setEnabled(True)
        if data is None:
            self.notice.setText(error)
            return
        self._data = data
        camera, events = data["camera"], data["timeline"]
        name = f"{camera['cabinet']} / {camera['channel_no']} / {camera['camera_name']}"
        self.notice.setText(f"{name} · 返回 {len(events)} 条事件" if events else f"{name} · 暂无匹配事件")
        self.notice.setToolTip("按屏柜和相机名称归集采样与工单；包含同屏柜级工单、检修。修订按点位 ID 归集。结果为有限条数，不是完整历史。")
        self.table.setRowCount(len(events))
        for row, event in enumerate(events):
            for col, value in enumerate(event_values(event)):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.export_button.setEnabled(bool(events))

    def _show_detail(self):
        row = self.table.currentRow()
        if self._data is None or not 0 <= row < len(self._data["timeline"]) or not self.table.selectedItems():
            self.detail.clear()
            return
        self.detail.setPlainText(json.dumps(self._data["timeline"][row]["detail"], ensure_ascii=False, indent=2))

    def _export(self):
        if not self._data or not self._data["timeline"]:
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存生命周期记录", "点位生命周期.csv", "CSV (*.csv)")
        if path:
            try:
                destination = Path(path)
                export_timeline_csv(destination if destination.suffix else destination.with_suffix(".csv"), self._data)
            except (OSError, UnicodeError) as exc:
                QMessageBox.warning(self, "导出失败", str(exc))
