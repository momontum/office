"""Read-only infrared history and threshold chart for a selected ledger entry."""
from __future__ import annotations

import csv
import os
from pathlib import Path
import queue
import tempfile
import threading
from typing import Callable

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from desktop.ui_layout import FlowLayout, place_window, prepare_table


HISTORY_COLUMNS = ("采样时间", "最高温（°C）", "采样阈值（°C）", "越限状态")
TEMPERATURE_COLOR = "#267bbf"
THRESHOLD_COLOR = "#c36716"


def _table_values(point: dict) -> tuple[str, str, str, str]:
    return (
        point["sampled_at"], str(point["max_temp_c"]), str(point["threshold_c"]),
        "越限" if point["is_alert"] else "正常",
    )


def _csv_text(value: str) -> str:
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def export_history_csv(path: Path, history: dict) -> None:
    device = (history["camera_id"], *(_csv_text(history[key]) for key in ("cabinet", "channel_no", "camera_name")))
    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False,
        ) as stream:
            pending = Path(stream.name)
            writer = csv.writer(stream)
            writer.writerow(("点位 ID", "汇集屏柜", "通道号", "摄像头名称", *HISTORY_COLUMNS))
            for point in history["points"]:
                sampled_at, temperature, threshold, state = _table_values(point)
                writer.writerow((*device, _csv_text(sampled_at), temperature, threshold, state))
        os.replace(pending, path)
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class IrHistoryChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._points: list[dict] = []
        self.setMinimumHeight(145)
        self.setAccessibleName("最近温度与采样阈值曲线")

    def set_points(self, newest_first: list[dict]) -> None:
        self._points = newest_first[::-1]
        self.update()

    def paintEvent(self, event) -> None:
        if not self._points:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        left, top = 64, 14
        bottom, right = self.height() - 24, self.width() - 12
        if right <= left or bottom <= top:
            return
        temperatures = [point["max_temp_c"] for point in self._points]
        thresholds = [point["threshold_c"] for point in self._points]
        values_in_view = temperatures + thresholds
        low, high = min(values_in_view), max(values_in_view)
        painter.setPen(self.palette().text().color())
        painter.drawText(2, top + 4, f"{high:.5g}°")
        if low != high:
            painter.drawText(2, bottom, f"{low:.5g}°")
        painter.drawLine(left, top, left, bottom)
        painter.drawLine(left, bottom, right, bottom)
        painter.drawText(left, self.height() - 6, "采样顺序（旧 → 新）")

        denominator = high / 2 - low / 2
        for values, color, style in (
            (temperatures, TEMPERATURE_COLOR, Qt.SolidLine),
            (thresholds, THRESHOLD_COLOR, Qt.DashLine),
        ):
            spots = QPolygonF()
            for index, value in enumerate(values):
                x = left + (right - left) * (index / (len(values) - 1) if len(values) > 1 else 0.5)
                fraction = (value / 2 - low / 2) / denominator if denominator else 0.5
                spots.append(QPointF(x, bottom - (bottom - top) * fraction))
            painter.setPen(QPen(QColor(color), 2, style))
            if len(spots) > 1:
                painter.drawPolyline(spots)
            else:
                painter.drawEllipse(spots[0], 3, 3)


class CameraIrHistoryDialog(QDialog):
    def __init__(self, fetch: Callable[[int, int], dict], camera_id: int, parent: QWidget) -> None:
        super().__init__(parent)
        self._fetch = fetch
        self._camera_id = camera_id
        self._history: dict | None = None
        self._pending: queue.Queue | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)
        self.finished.connect(self._timer.stop)
        self.setWindowTitle("点位测温历史")
        layout = QVBoxLayout(self)
        bar = FlowLayout()
        self.limit = QComboBox()
        self.limit.addItems(["30", "100", "200"])
        self.refresh = QPushButton("刷新")
        self.export_button = QPushButton("导出 CSV")
        self.export_button.setEnabled(False)
        for widget in (QLabel("最近采样条数"), self.limit, self.refresh, self.export_button):
            bar.addWidget(widget)
        layout.addLayout(bar)
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        legend = QLabel(
            f'<span style="color:{TEMPERATURE_COLOR}">实线 最高温</span>　'
            f'<span style="color:{THRESHOLD_COLOR}">虚线 采样阈值</span>'
        )
        layout.addWidget(legend)
        self.chart = IrHistoryChart(self)
        layout.addWidget(self.chart)
        self.table = QTableWidget(0, len(HISTORY_COLUMNS))
        self.table.setHorizontalHeaderLabels(HISTORY_COLUMNS)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        prepare_table(self.table)
        self.table.setColumnWidth(0, 180)
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh.clicked.connect(self._load)
        self.limit.currentIndexChanged.connect(self._load)
        self.export_button.clicked.connect(self._export)
        place_window(self, preferred=(690, 550))
        self._load()

    def _load(self) -> None:
        if self._pending is not None:
            return
        self._history = None
        self.table.setRowCount(0)
        self.chart.set_points([])
        self.limit.setEnabled(False)
        self.refresh.setEnabled(False)
        self.export_button.setEnabled(False)
        self.notice.setText("正在读取测温历史…")
        fetch, camera_id, limit = self._fetch, self._camera_id, int(self.limit.currentText())
        result: queue.Queue = queue.Queue(maxsize=1)
        self._pending = result

        def read() -> None:
            try:
                result.put((fetch(camera_id, limit), ""))
            except (RuntimeError, LookupError, ValueError) as exc:
                result.put((None, str(exc)))
            except Exception:
                result.put((None, "无法读取测温历史，请检查服务状态后重试。"))

        try:
            threading.Thread(target=read, name="office-ir-history", daemon=True).start()
        except RuntimeError:
            result.put((None, "无法启动查询，请重试。"))
        self._timer.start()

    def _poll(self) -> None:
        if self._pending is None:
            return
        try:
            data, error = self._pending.get_nowait()
        except queue.Empty:
            return
        self._timer.stop()
        self._pending = None
        self.limit.setEnabled(True)
        self.refresh.setEnabled(True)
        if data is None:
            self.notice.setText(error)
            return
        self._history = data
        points = data["points"]
        device = f"{data['cabinet']} / {data['channel_no']} / {data['camera_name']}"
        summary = f"共 {len(points)} 条，越限 {sum(bool(p['is_alert']) for p in points)} 条"
        self.notice.setText(f"{device}\n{summary}" if points else f"{device}\n暂无测温记录。")
        self.notice.setToolTip("样本按屏柜和相机名称归集，同屏柜同名点位共享历史。")
        self.chart.set_points(points)
        self.table.setRowCount(len(points))
        for row, point in enumerate(points):
            for column, value in enumerate(_table_values(point)):
                item = QTableWidgetItem(value)
                if column == 3 and point["is_alert"]:
                    item.setForeground(QColor(THRESHOLD_COLOR))
                self.table.setItem(row, column, item)
        self.export_button.setEnabled(bool(points))

    def _export(self) -> None:
        if self._history is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存测温记录", "测温历史.csv", "CSV (*.csv)")
        if path:
            try:
                destination = Path(path)
                export_history_csv(destination if destination.suffix else destination.with_suffix(".csv"), self._history)
            except (OSError, UnicodeError) as exc:
                QMessageBox.warning(self, "导出失败", str(exc))
