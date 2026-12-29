from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .camera import DeviceError, JPEG, RTSP_MAIN, RTSP_SUB
from .ledger import Camera, DAHUA, FIXED, HIK, PTZ, UNKNOWN, stamp
from .relay import Pairing, allowlist
from .secrets_win import seal


def button(text, role="", callback=None):
    b = QPushButton(text)
    b.setObjectName(role)
    b.setCursor(Qt.PointingHandCursor)
    if callback:
        b.clicked.connect(lambda _checked=False: callback())
    return b


def label(text, role=""):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setObjectName(role)
    return item


def combo(items, current=None):
    box = QComboBox()
    box.addItems(items)
    if current:
        box.setCurrentText(current)
    return box


def footer(dialog, layout, text):
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(button("取消", "", dialog.reject))
    ok = button(text, "primary", dialog.accept)
    ok.setDefault(True)
    row.addWidget(ok)
    layout.addLayout(row)


class CameraForm(QDialog):
    def __init__(self, parent, camera=None):
        super().__init__(parent)
        self.cam = camera or Camera("")
        self.setWindowTitle("编辑台账" if camera else "新增设备")
        self.setMinimumWidth(550)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(label(self.windowTitle(), "heading"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(2, 0, 10, 0)
        grid.setSpacing(10)
        self.edits = {}

        def field(title, key, r, col=0, options=None, maximum=None, hint="", span=1):
            val = getattr(self.cam, key)
            if options:
                edit = combo(options, val)
            elif maximum:
                edit = QSpinBox()
                edit.setRange(1, maximum)
                edit.setValue(val)
            else:
                edit = QLineEdit(val)
                edit.setPlaceholderText(hint)
                edit.setMaxLength(2048)
            grid.addWidget(label(title, "muted"), r, col * 2)
            grid.addWidget(edit, r, col * 2 + 1, 1, span)
            self.edits[key] = edit

        field("点位名称", "name", 0, span=3, hint="必填，例如 东门入口 01")
        field("安装位置", "location", 1, span=3)
        field("汇集屏柜", "cabinet", 2)
        field("通道号", "number", 2, 1, hint="台账编号")
        field("设备品牌", "brand", 3, options=[UNKNOWN, HIK, DAHUA])
        field("设备类型", "kind", 3, 1, options=[UNKNOWN, PTZ, FIXED])
        field("IP 地址", "ip", 4)
        field("视频通道", "channel", 4, 1, maximum=512)
        grid.addWidget(label("直连摄像机通常填 1，通过录像机连接时填写实际视频通道。", "muted"), 5, 0, 1, 4)
        field("HTTP 端口", "http_port", 6, maximum=65535)
        field("RTSP 端口", "rtsp_port", 6, 1, maximum=65535)
        field("设备账号", "username", 7)
        self.secure = QCheckBox("使用 HTTPS")
        self.secure.setChecked(self.cam.https)
        self.secure.toggled.connect(self.switch_port)
        grid.addWidget(self.secure, 7, 2, 1, 2)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("已保存，留空不改" if self.cam.protected else "可选，保存在本机")
        self.erase = QCheckBox("清除已存密码")
        self.erase.setEnabled(bool(self.cam.protected))
        self.erase.toggled.connect(self.password.setDisabled)
        grid.addWidget(label("设备密码", "muted"), 8, 0)
        grid.addWidget(self.password, 8, 1)
        grid.addWidget(self.erase, 8, 2, 1, 2)
        self.extras = {}
        for i, (k, v) in enumerate(self.cam.extra.items(), 9):
            self.extras[k] = QLineEdit(v)
            grid.addWidget(label(k, "muted"), i, 0)
            grid.addWidget(self.extras[k], i, 1, 1, 3)
        field("备注", "memo", 9 + len(self.extras), span=3)
        grid.setRowStretch(10 + len(self.extras), 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        scroll.setWidget(content)
        layout.addWidget(scroll)
        footer(self, layout, "保存设备")
        self.resize(600, 560)
        self.edits["name"].setFocus()

    def switch_port(self, on):
        port = self.edits["http_port"]
        if port.value() in (80, 443):
            port.setValue(443 if on else 80)

    def accept(self):
        data = {}
        for k, edit in self.edits.items():
            if isinstance(edit, QComboBox):
                data[k] = edit.currentText()
            elif isinstance(edit, QSpinBox):
                data[k] = edit.value()
            else:
                data[k] = edit.text().strip()
        data["extra"] = {k: edit.text() for k, edit in self.extras.items()}
        updated = replace(self.cam, **data, https=self.secure.isChecked())
        try:
            updated.validate()
            if self.erase.isChecked():
                updated = replace(updated, protected=b"")
            elif self.password.text():
                updated = replace(updated, protected=seal(self.password.text()))
            elif self.cam.protected and (updated.endpoint != self.cam.endpoint or
                                         updated.username != self.cam.username):
                if QMessageBox.question(self, "清除旧密码", "地址、通道或账号已变化，保存后将清除原密码。继续？",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                updated = replace(updated, protected=b"")
        except ValueError as e:
            QMessageBox.warning(self, "请检查台账", str(e))
            return
        self.cam = updated
        self.password.clear()
        super().accept()


class ConnectDialog(QDialog):
    def __init__(self, parent, cam, source):
        super().__init__(parent)
        self.setWindowTitle("连接摄像机")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(15)
        layout.addWidget(label(cam.name, "heading"))
        layout.addWidget(label(f"{cam.brand}    {cam.ip}    视频通道 {cam.channel}", "muted"))
        form = QFormLayout()
        form.setSpacing(12)
        self.user = QLineEdit(cam.username)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("留空使用已保存密码" if cam.protected else "仅用于此次连接")
        self.source = combo([RTSP_MAIN, RTSP_SUB, JPEG], source)
        form.addRow("预览模式", self.source)
        form.addRow("设备账号", self.user)
        form.addRow("设备密码", self.password)
        layout.addLayout(form)
        note = label("主码流适合检查细节。卡顿时可改用子码流，设备未启用 RTSP 时可选连续抓图。", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        footer(self, layout, "开始预览")
        (self.password if cam.username else self.user).setFocus()


class LinkDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("厂区连接设置")
        self.setFixedWidth(550)
        self.sites = window.sites
        self.pool = window.pool
        self.cameras = list(window.cameras.values())
        self.link = window.link
        box = QVBoxLayout(self)
        box.setSpacing(14)
        box.setContentsMargins(24, 22, 24, 20)
        box.addWidget(label(self.sites.name + "  ·  连接方式", "heading"))
        self.mode = combo(["本地直连", "Linux 双网卡中转"])
        self.mode.setCurrentIndex(int(bool(self.link or window.link_error)))
        box.addWidget(self.mode)
        self.steps = QWidget()
        details = QVBoxLayout(self.steps)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(12)
        details.addWidget(label("维修电脑   →   服务器网卡 1   →   网卡 2   →   摄像机", "subhead"))
        note = label("① 导出本厂区清单，交给服务器管理员配置。清单仅包含厂区和设备连接参数，不含账号密码。\n"
                     "② 导入服务器生成的 office.pair。更改设备地址、品牌或通道后，请更新服务器清单。", "muted")
        note.setWordWrap(True)
        details.addWidget(note)
        actions = QHBoxLayout()
        actions.addWidget(button("导出中转清单", "", self.export))
        self.choose = button("导入配对文件", "soft", self.import_pair)
        actions.addWidget(self.choose)
        self.test = button("测试中转", "", self.check)
        actions.addWidget(self.test)
        details.addLayout(actions)
        self.details = label("", "hint")
        self.details.setWordWrap(True)
        details.addWidget(self.details)
        box.addWidget(self.steps)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.result)
        self.refresh()
        footer(self, box, "保存设置")

    def refresh(self):
        self.steps.setVisible(bool(self.mode.currentIndex()))
        self.test.setEnabled(bool(self.link))
        self.details.setText(f"网卡 1   {self.link.host}:{self.link.port}" if self.link else "尚未配对")

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存中转清单", "allow.json", "JSON (*.json)")
        if path:
            try:
                data = allowlist(self.sites.current, self.sites.name, self.cameras)
                Path(path).write_text(data, encoding="utf8")
                self.details.setText("已导出，请交给服务器管理员核对并部署。")
            except (ValueError, OSError) as e:
                QMessageBox.warning(self, "未导出", str(e))

    def import_pair(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择配对文件", "", "厂区配对文件 (*.pair)")
        if path:
            try:
                self.link = Pairing.load(Path(path).read_text(encoding="utf8"), self.sites.current)
                self.refresh()
            except (ValueError, OSError) as e:
                QMessageBox.warning(self, "未配对", str(e))

    def check(self):
        self.choose.setEnabled(False)
        self.test.setEnabled(False)
        self.mode.setEnabled(False)
        self.details.setText("正在验证中转服务…")
        self.job = self.pool.submit(self.link.rpc, "ping")
        self.timer.start(100)

    def result(self):
        if self.job.done():
            self.timer.stop()
            self.choose.setEnabled(True)
            self.test.setEnabled(True)
            self.mode.setEnabled(True)
            try:
                data = self.job.result()
                self.details.setText(f"已连接 {self.link.host}  ·  网卡 2  {data['source']}  ·  清单 {data['count']} 项")
            except DeviceError as e:
                self.details.setText(str(e))
            except Exception:
                self.details.setText("未收到有效的中转响应")

    def accept(self):
        if self.timer.isActive():
            return
        if not self.mode.currentIndex():
            self.link = None
        elif not self.link:
            QMessageBox.information(self, "尚未配对", "请先导入当前厂区的配对文件")
            return
        super().accept()


class History(QDialog):
    def __init__(self, parent, store, cam):
        super().__init__(parent)
        self.store, self.cam = store, cam
        self.resize(950, 630)
        self.setWindowTitle("检修记录与抓图")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 18, 18, 18)
        top = QHBoxLayout()
        top.addWidget(label("检修记录与抓图", "heading"))
        top.addStretch()
        self.tests = QCheckBox("含连接测试")
        self.tests.toggled.connect(self.fill)
        top.addWidget(self.tests)
        self.only = QCheckBox("仅当前点位")
        self.only.setChecked(bool(cam))
        self.only.setEnabled(bool(cam))
        self.only.toggled.connect(self.fill)
        top.addWidget(self.only)
        box.addLayout(top)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["时间", "点位", "连接", "画面", "云台", "结果", "说明"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.currentCellChanged.connect(self.show_image)
        box.addWidget(self.table, 2)
        self.image = label("", "thumb")
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setMinimumHeight(180)
        box.addWidget(self.image, 3)
        bottom = QHBoxLayout()
        self.description = label("", "muted")
        self.description.setWordWrap(True)
        self.open_image = button("打开原图", "", self.open_file)
        bottom.addWidget(self.description, 1)
        bottom.addWidget(self.open_image)
        bottom.addWidget(button("关闭", "primary", self.accept))
        box.addLayout(bottom)
        self.fill()

    def fill(self):
        self.table.setRowCount(0)
        self.rows = self.store.history(self.cam.id if self.only.isChecked() else None, self.tests.isChecked())
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            profile = json.loads(row["profile"])
            for col, value in enumerate((stamp(row["at"]), profile["name"], row["connection"],
                                         row["picture"], row["motion"], row["result"], row["note"])):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(i, col, item)
        if self.rows:
            self.table.setCurrentCell(0, 0)
        else:
            self.show_image(-1)

    def show_image(self, index, *_):
        self.path = None
        self.image.clear()
        self.description.clear()
        self.image.setText("暂无记录")
        self.open_image.setEnabled(False)
        if index < 0:
            return
        row = self.rows[index]
        cam = json.loads(row["profile"])
        self.description.setText("  ·  ".join(filter(None, (cam["location"], cam["cabinet"], cam["number"], cam["ip"], row["note"]))))
        self.image.setText("未抓图")
        if row["file"]:
            path = (self.store.root / row["file"]).resolve()
            self.image.setText("图片已移动或无法读取")
            if path.is_relative_to(self.store.root.resolve()) and path.suffix.lower() == ".jpg" and path.is_file():
                self.path = path
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    self.image.setPixmap(pixmap.scaled(710, 245, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    self.open_image.setEnabled(True)

    def open_file(self):
        if self.path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path)))
