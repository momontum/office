from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sqlite3
import threading
import time

from PySide6.QtCore import Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QVBoxLayout, QWidget,
)

from .camera import Device, DeviceError, JPEG, RTSP_MAIN, StopUnconfirmed, probe
from .exchange import read_ledger, write_ledger
from .forms import CameraForm, ConnectDialog, History, LinkDialog, button, label
from .relay import RemoteDevice
from .secrets_win import reveal
from .sites import Sites
from .ledger import Camera, Ledger, FIXED, PTZ, UNKNOWN, OFFLINE, ONLINE, UNTESTED, stamp
from .theme import COLORS, STYLE, Monitor, RowPainter, logo
from .video import Preview, jpeg_bytes


def layout(widget, margins=0, gap=8, horizontal=False):
    box = QHBoxLayout(widget) if horizontal else QVBoxLayout(widget)
    box.setContentsMargins(*((margins,)*4 if isinstance(margins, int) else margins))
    box.setSpacing(gap)
    return box


def card(role="panel"):
    item = QFrame()
    item.setObjectName(role)
    return item


class Window(QMainWindow):
    def __init__(self, store: Ledger, sites=None):
        super().__init__()
        self.store = store
        self.sites = sites or Sites(store.root)
        self.setWindowTitle("Office · 摄像机检修")
        self.setWindowIcon(logo())
        self.setStyleSheet(STYLE)
        screen = self.screen().availableGeometry()
        self.resize(min(1240, screen.width()-24), min(800, screen.height()-54))
        self.setMinimumSize(990, 646)
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="ledger")
        self.control = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ptz")
        self.pending = {}
        self.batch_total = 0
        self.cam = self.preview = self.enlarged = self.motion = None
        self.user = self.password = ""
        self.last_direction = None
        self.unconfirmed = False
        self.cancel = threading.Event()
        self.moved = False
        self.shot = None
        self.last_frame = self.last_status = 0.0
        self.mode = RTSP_MAIN
        self.active_filter = "全部"
        self.cameras = {}
        self._build()
        self.refresh_sites()
        self.reload()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(55)
        self.age_timer = QTimer(self)
        self.age_timer.timeout.connect(self.expire)
        self.age_timer.start(5000)

    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        stack = layout(root, gap=0)
        top = card("header")
        top.setFixedHeight(62)
        bar = layout(top, (16, 0, 16, 0), 8, True)
        icon = label("")
        icon.setPixmap(self.windowIcon().pixmap(34, 34))
        bar.addWidget(icon)
        bar.addWidget(label("Office", "brand"))
        bar.addWidget(label("摄像机检修", "brandSub"))
        bar.addStretch()
        bar.addWidget(label("厂区台账", "brandSub"))
        self.site_box = QComboBox()
        self.site_box.setFixedWidth(160)
        self.site_box.currentIndexChanged.connect(self.switch_site)
        bar.addWidget(self.site_box)
        self.new_site = button("＋ 厂区", "dark", lambda: self.name_site(False))
        self.rename_site = button("改名", "dark", lambda: self.name_site(True))
        self.link_btn = button("连接设置", "dark", self.configure_link)
        for item in (self.new_site, self.rename_site, self.link_btn):
            bar.addWidget(item)
        bar.addStretch()
        self.history_btn = button("检修记录与抓图", "dark", self.history)
        bar.addWidget(self.history_btn)
        bar.addWidget(button("打开数据目录", "dark", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.store.root)))))
        stack.addWidget(top)

        body = QHBoxLayout()
        body.setContentsMargins(14, 14, 14, 14)
        body.setSpacing(14)
        stack.addLayout(body, 1)
        side = card("side")
        side.setMinimumWidth(304)
        side.setMaximumWidth(420)
        body.addWidget(side, 3)
        rail = layout(side, (14, 14, 14, 12), 10)
        row = QHBoxLayout()
        row.addWidget(label("设备台账", "heading"))
        row.addStretch()
        self.add_btn = button("＋ 新增设备", "soft", lambda: self.modify(None))
        row.addWidget(self.add_btn)
        rail.addLayout(row)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索点位、IP、安装位置或通道")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_list)
        rail.addWidget(self.search)
        self.group = QComboBox()
        self.group.setMinimumContentsLength(10)
        self.group.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.group.currentIndexChanged.connect(self.refresh_list)
        rail.addWidget(self.group)
        filters = QHBoxLayout()
        filters.setSpacing(4)
        self.filters = {}
        for key in ("全部", ONLINE, OFFLINE, UNTESTED):
            b = button(key, "filter", lambda k=key: self.filter_by(k))
            b.setCheckable(True)
            self.filters[key] = b
            filters.addWidget(b, 1)
        rail.addLayout(filters)
        self.items = QListWidget()
        self.items.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setMouseTracking(True)
        self.items.setItemDelegate(RowPainter(self.items))
        self.items.currentItemChanged.connect(self.select_item)
        self.items.itemDoubleClicked.connect(lambda *_: self.connect_camera() if not self.preview else None)
        rail.addWidget(self.items, 1)
        self.empty = label("暂无设备\n\n可新增点位，或导入旧版台账", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        rail.addWidget(self.empty, 1)
        self.probe_label = label("仅检测当前列表 · 状态有效期 5 分钟", "help")
        self.probe_label.setWordWrap(True)
        rail.addWidget(self.probe_label)
        self.batch = button("检测当前列表", "soft", self.probe_group)
        rail.addWidget(self.batch)
        bottom = QHBoxLayout()
        self.import_btn = button("导入", "", self.import_file)
        self.export_btn = button("导出", "", lambda: self.export(False))
        bottom.addWidget(self.import_btn)
        bottom.addWidget(self.export_btn)
        bottom.addWidget(button("空白模板", "", lambda: self.export(True)))
        rail.addLayout(bottom)

        detail = card()
        self.detail = detail
        body.addWidget(detail, 7)
        work = layout(detail, (18, 14, 18, 14), 10)
        title = QHBoxLayout()
        self.name = label("维修验收", "heading")
        self.name.setMinimumWidth(50)
        self.name.setSizePolicy(self.name.sizePolicy().Policy.Ignored, self.name.sizePolicy().Policy.Preferred)
        title.addWidget(self.name, 1)
        self.status = label("")
        title.addWidget(self.status)
        self.edit_btn = button("编辑台账", "", lambda: self.modify(self.cam))
        self.remove_btn = button("移出", "", self.remove)
        title.addWidget(self.edit_btn)
        title.addWidget(self.remove_btn)
        work.addLayout(title)
        self.meta = label("", "muted")
        self.meta.setMinimumWidth(20)
        self.meta.setSizePolicy(self.name.sizePolicy())
        work.addWidget(self.meta)
        self.monitor = Monitor()
        self.monitor.doubleClicked.connect(self.enlarge)
        work.addWidget(self.monitor, 1)
        actions = QHBoxLayout()
        self.connect_btn = button("连接预览", "primary", self.connect_camera)
        self.login_btn = button("预览选项", "", lambda: self.connect_camera(manual=True))
        self.login_btn.setToolTip("切换主码流、子码流或连续抓图，或临时换用其他账号")
        self.test_one = button("测试连接", "", self.probe_one)
        self.capture_btn = button("抓图留证", "soft", self.capture)
        self.zoom_btn = button("放大", "", self.enlarge)
        self.hint = label("", "hint")
        self.hint.setSizePolicy(self.name.sizePolicy())
        for b in (self.connect_btn, self.login_btn, self.test_one, self.capture_btn, self.zoom_btn):
            actions.addWidget(b)
        actions.addSpacing(4)
        actions.addWidget(self.hint, 1)
        work.addLayout(actions)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#e3eaee")
        work.addWidget(divider)
        bottom = QHBoxLayout()
        bottom.setSpacing(22)
        work.addLayout(bottom)
        ptz = QVBoxLayout()
        ptz.setSpacing(5)
        ptz.addWidget(label("云台点动", "subhead"))
        self.ptz_label = label("连接后点击方向键短动", "help")
        ptz.addWidget(self.ptz_label)
        pad = QGridLayout()
        pad.setSpacing(4)
        self.arrows = {}
        for key, glyph, i, j in (("Up","↑",0,1),("Left","←",1,0),("Right","→",1,2),("Down","↓",2,1)):
            b = button(glyph, "arrow", lambda d=key: self.nudge(d))
            b.setFixedSize(45, 33)
            pad.addWidget(b, i, j)
            self.arrows[key] = b
        self.stop_btn = button("停止", "halt", self.stop_ptz)
        self.stop_btn.setFixedSize(45, 33)
        pad.addWidget(self.stop_btn, 1, 1)
        ptz.addLayout(pad)
        ptz.addStretch()
        bottom.addLayout(ptz)

        acceptance = QVBoxLayout()
        acceptance.setSpacing(8)
        state = QHBoxLayout()
        state.addWidget(label("维修验收", "subhead"))
        state.addStretch()
        self.evidence = label("尚未抓图", "muted")
        state.addWidget(self.evidence)
        acceptance.addLayout(state)
        decisions = QHBoxLayout()
        self.picture = QCheckBox("画面正常")
        self.turn = QCheckBox("云台转动正常")
        self.picture.toggled.connect(self.actions)
        self.turn.toggled.connect(self.actions)
        decisions.addWidget(self.picture)
        decisions.addWidget(self.turn)
        decisions.addStretch()
        acceptance.addLayout(decisions)
        self.note = QLineEdit()
        self.note.setMaxLength(512)
        self.note.setPlaceholderText("维修说明或遗留问题（标记待返修时必填）")
        self.note.textChanged.connect(self.actions)
        acceptance.addWidget(self.note)
        save = QHBoxLayout()
        self.next_step = label("", "help")
        self.next_step.setWordWrap(True)
        self.next_step.setMinimumWidth(64)
        save.addWidget(self.next_step, 1)
        self.fail_btn = button("待返修", "danger", lambda: self.record(False))
        self.pass_btn = button("验收通过", "primary", lambda: self.record(True))
        save.addWidget(self.fail_btn)
        save.addWidget(self.pass_btn)
        acceptance.addLayout(save)
        bottom.addLayout(acceptance, 1)

    def refresh_sites(self):
        self.site_box.blockSignals(True)
        self.site_box.clear()
        for key, name in self.sites.names().items():
            self.site_box.addItem(name, key)
        self.site_box.setCurrentIndex(self.site_box.findData(self.sites.current))
        self.site_box.setToolTip(self.sites.name)
        self.site_box.blockSignals(False)
        self.link_error = ""
        try:
            self.link = self.sites.link()
        except ValueError as e:
            self.link, self.link_error = None, str(e)
        self.link_btn.setText("重新配对" if self.link_error else "服务器中转 · 设置" if self.link else "本地直连 · 设置")
        self.link_btn.setToolTip(self.link_error or "设置当前厂区的连接方式")
        self.setWindowTitle("Office · 摄像机检修  /  " + self.sites.name)

    def name_site(self, rename):
        name, ok = QInputDialog.getText(self, "厂区改名" if rename else "新建厂区", "厂区名称",
                                        text=self.sites.name if rename else "")
        if not ok:
            return
        try:
            key = self.sites.save(name, rename=rename)
            self.refresh_sites()
            if not rename:
                self.site_box.setCurrentIndex(self.site_box.findData(key))
        except (ValueError, sqlite3.Error) as e:
            QMessageBox.warning(self, "未保存", str(e))

    def switch_site(self, *_):
        key = self.site_box.currentData()
        if self.pending or self.motion or self.unconfirmed or key == self.sites.current:
            self.refresh_sites()
            return
        try:
            new = self.sites.open(key)
        except (ValueError, OSError, sqlite3.Error):
            self.refresh_sites()
            QMessageBox.warning(self, "切换失败", "请检查厂区数据目录和文件权限")
            return
        self.disconnect()
        self.store.db.close()
        self.store, self.cam = new, None
        self.refresh_sites()
        for box in (self.search, self.group):
            box.blockSignals(True)
            box.clear()
            box.blockSignals(False)
        self.active_filter = "全部"
        self.probe_label.setText("仅检测当前列表 · 状态有效期 5 分钟")
        self.reload()

    def configure_link(self):
        dialog = LinkDialog(self)
        try:
            if dialog.exec() == QDialog.Accepted:
                if self.link_error or dialog.link != self.link:
                    self.sites.save_link(dialog.link)
                    self.refresh_sites()
                    self.store.reset_status()
                    self.reload()
                    self.show_idle()
                    self.actions()
        except (ValueError, sqlite3.Error) as e:
            QMessageBox.warning(self, "保存失败", str(e))
        finally:
            dialog.deleteLater()

    def hint_text(self, msg, error=False):
        self.hint.setStyleSheet("color:#b8392c" if error else "color:#006e65")
        self.hint.setText(QFontMetrics(self.hint.font()).elidedText(msg, Qt.ElideRight, max(self.hint.width(), 180)))
        self.hint.setToolTip(msg)

    def reload(self, select_id=None):
        self.cameras = {c.id: c for c in self.store.cameras()}
        old = self.group.currentData()
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem("全部汇集屏柜", None)
        for key in sorted({c.cabinet for c in self.cameras.values()}):
            self.group.addItem(key or "未分组", key)
        if old is not None and not select_id:
            self.group.setCurrentIndex(max(0, self.group.findData(old)))
        self.group.blockSignals(False)
        if select_id:
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self.active_filter = "全部"
        self.refresh_list(select_id=select_id)

    def filter_by(self, name):
        self.active_filter = name
        self.refresh_list()

    def refresh_list(self, *_, select_id=None):
        current = select_id or (self.cam.id if self.cam else None)
        group = self.group.currentData()
        matches = [c for c in self.cameras.values() if (group is None or c.cabinet == group)
                   and c.matches(self.search.text())]
        counts = Counter(c.current for c in matches)
        for key, b in self.filters.items():
            b.setText(f"{key} {len(matches) if key=='全部' else counts[key]}")
            b.setChecked(key == self.active_filter)
        groups = defaultdict(list)
        self.items.blockSignals(True)
        self.items.clear()
        self.visible = [c for c in matches if self.active_filter in ("全部", c.current)]
        for cam in self.visible:
            groups[cam.cabinet].append(cam)
        chosen = first = None
        for key, cams in sorted(groups.items()):
            header = QListWidgetItem(f"{key or '未分组'}    /    {len(cams)}")
            header.setFlags(Qt.NoItemFlags)
            header.setSizeHint(QSize(10, 29))
            self.items.addItem(header)
            for cam in cams:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, cam)
                item.setSizeHint(QSize(10, 62))
                item.setToolTip("  ·  ".join(filter(None, (cam.name, cam.location, cam.ip, cam.memo,
                                                            stamp(cam.checked), cam.detail))))
                self.items.addItem(item)
                if first is None:
                    first = item
                if cam.id == current:
                    chosen = item
        chosen = chosen or first
        if chosen:
            self.items.setCurrentItem(chosen)
        self.items.blockSignals(False)
        self.items.setVisible(bool(self.visible))
        self.empty.setVisible(not self.visible)
        self.empty.setText("没有匹配的设备" if self.cameras else "暂无设备\n\n可新增点位，或导入旧版台账")
        self.select_item(chosen)
        self.actions()

    def select_item(self, item, *_):
        incoming = item.data(Qt.UserRole) if item else None
        if self.cam and incoming and incoming.id == self.cam.id:
            self.cam = incoming
            self.show_profile()
            return
        self.disconnect()
        self.cam = incoming
        self.mode = RTSP_MAIN
        self.note.clear()
        self.show_profile()
        self.show_idle()
        self.actions()

    def show_profile(self):
        c = self.cam
        self.name.setText(c.name if c else "维修验收")
        self.name.setToolTip(c.name if c else "")
        self.status.setVisible(bool(c))
        if c:
            fg, bg = COLORS[c.current]
            self.status.setText(c.current)
            self.status.setStyleSheet(f"background:{bg};color:{fg};padding:4px 10px;border-radius:10px;font-size:13px;")
            self.status.setToolTip(stamp(c.checked) + "  " + c.detail)
            parts = (c.brand, c.kind, c.ip or "未填 IP", f"视频通道 {c.channel}",
                     "密码已保存" if c.protected else "", c.location or c.cabinet, c.memo)
            info = "   ·   ".join(p for p in parts if p)
        else:
            info = "设备台账与维修记录保存在本机"
        self.meta.setText(info)
        self.meta.setToolTip(info)

    def show_idle(self):
        if self.link_error:
            self.monitor.message("需要重新配对", self.link_error)
            self.hint_text("请检查厂区连接设置", True)
        elif not self.cam:
            self.monitor.message("选择一台摄像机", "从左侧新增设备或导入 Excel 台账，开始维修验收")
            self.hint_text("")
        elif not self.cam.ip or self.cam.brand == UNKNOWN:
            self.monitor.message("请补全设备信息", "点击编辑台账，填写 IP 地址并确认海康威视或大华")
            self.hint_text(self.cam.detail)
        else:
            self.monitor.message("等待连接摄像机", "点击「连接预览」查看实时画面，双击画面可放大")
            self.hint_text(self.cam.detail or "设备尚未检测", self.cam.current == OFFLINE)

    def modify(self, cam):
        if self.motion or self.unconfirmed:
            return
        form = CameraForm(self, cam)
        if form.exec() != QDialog.Accepted:
            return
        try:
            if cam:
                self.store.edit(form.cam)
                ident = cam.id
            else:
                ident = self.store.add([form.cam])
            self.disconnect()
            self.cam = None
            self.reload(ident)
        except (ValueError, sqlite3.Error) as e:
            QMessageBox.warning(self, "未保存", str(e))

    def remove(self):
        if self.cam and QMessageBox.question(self, "移出台账", "移出当前点位？原有验收记录和抓图仍会保留。") == QMessageBox.Yes:
            self.store.archive(self.cam)
            self.disconnect()
            self.reload()

    def import_file(self):
        source, _ = QFileDialog.getOpenFileName(self, "导入台账", "", "台账 (*.xlsx *.csv *.sqlite3 *.sqlite *.db)")
        if not source:
            return
        try:
            cams = read_ledger(Path(source))
            additions, updates = self.store.import_plan(cams)
            missing = {c.identity for c in additions + updates if c.protected and not c.username}
            if missing:
                user, ok = QInputDialog.getText(self, "补充设备账号",
                                                f"{len(missing)} 台已填密码但缺少账号，请填写共用账号")
                if not ok:
                    return
                if not user.strip():
                    raise ValueError("请填写设备账号后重试")
                cams = [replace(c, username=user.strip()) if c.identity in missing else c for c in cams]
            count = sum(bool(c.protected) for c in additions + updates)
            prompt = (f"导入「{self.sites.name}」\n新增 {len(additions)} 台，更新 {len(updates)} 台已有设备的账号密码，"
                      f"跳过 {len(cams)-len(additions)-len(updates)} 台。\n"
                      f"共 {count} 份密码将由当前 Windows 用户加密保存。请妥善保管原始表格。")
            if QMessageBox.question(self, "确认导入", prompt) == QMessageBox.Yes:
                last = self.store.import_rows(cams)
                self.reload(last)
                self.hint_text("已导入当前厂区" + ("，请更新服务器清单" if self.link and additions else ""))
        except (ValueError, sqlite3.Error) as e:
            QMessageBox.warning(self, "未导入", str(e))
        except Exception:
            QMessageBox.warning(self, "未导入", "无法读取文件，请检查格式、权限或文件是否加密。")

    def export(self, empty):
        name = "摄像机台账模板.xlsx" if empty else "设备台账（不含密码）.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "导出全部设备" if not empty else "保存模板", name, "Excel (*.xlsx)")
        if path:
            try:
                write_ledger(Path(path), [] if empty else list(self.cameras.values()))
                self.hint_text("模板已保存" if empty else "已导出全部设备")
            except Exception:
                QMessageBox.warning(self, "保存失败", "请确认文件未被占用，且目标文件夹可写。")

    def history(self):
        History(self, self.store, self.cam).exec()

    def set_status(self, c, status, message, event=""):
        if c.id not in self.cameras:
            return
        c = self.store.update_status(c, status, message, event)
        self.cameras[c.id] = c
        if self.cam and c.id == self.cam.id:
            self.cam = c
            self.show_profile()
            if not self.preview:
                self.hint_text(message, status != ONLINE)
        self.items.viewport().update()

    def expire(self):
        if self.motion or self.unconfirmed or self.pending:
            return
        if self.preview and self.fresh() and time.time()-self.cam.checked > 30:
            self.set_status(self.cam, ONLINE, "预览正常")
        if any(c.status != c.current for c in self.cameras.values()):
            self.cameras = {k: replace(c, status=c.current) for k, c in self.cameras.items()}
            self.refresh_list()

    def probe_one(self):
        if self.cam:
            self.start_probes([self.cam])

    def probe_group(self):
        if self.visible:
            self.start_probes(self.visible)

    def start_probes(self, cams):
        if self.preview or self.pending or self.motion or self.link_error:
            return
        self.batch_total = len(cams)
        self.pending = {self.pool.submit(self.link.probe if self.link else probe, c): c for c in cams}
        self.probe_label.setText(f"正在检测 0 / {self.batch_total}")
        self.actions()

    def poll_probes(self):
        ready = [job for job in self.pending if job.done()]
        for job in ready:
            camera = self.pending.pop(job)
            try:
                status, note = job.result()
            except Exception:
                status, note = UNTESTED, "检测失败，请检查设备设置"
            self.set_status(camera, status, note, "连接测试")
        if ready:
            n = self.batch_total - len(self.pending)
            if self.pending:
                self.probe_label.setText(f"正在检测 {n} / {self.batch_total}")
            else:
                self.probe_label.setText(f"{time.strftime('%H:%M:%S')} 已检测 {n} 台 · 状态有效期 5 分钟")
                self.refresh_list()

    def connect_camera(self, manual=False):
        if self.motion or self.unconfirmed or self.pending or not self.cam or self.link_error:
            return
        if self.preview:
            self.disconnect()
            self.show_idle()
            self.actions()
            return
        try:
            self.cam.target()
        except ValueError as e:
            QMessageBox.information(self, "补全台账", str(e))
            self.modify(self.cam)
            return
        try:
            if self.cam.protected and self.cam.username and not manual:
                self.start_preview(self.cam.username, reveal(self.cam.protected), self.mode)
                return
            dlg = ConnectDialog(self, self.cam, self.mode)
            try:
                if dlg.exec() == QDialog.Accepted:
                    user, password = dlg.user.text().strip(), dlg.password.text()
                    if self.cam.protected and not password and user == self.cam.username:
                        password = reveal(self.cam.protected)
                    self.start_preview(user, password, dlg.source.currentText())
            finally:
                dlg.password.clear()
                dlg.deleteLater()
        except ValueError as e:
            QMessageBox.warning(self, "无法使用保存的密码", str(e))

    def start_preview(self, user, password, mode):
        self.cam.target()
        self.disconnect()
        self.user, self.password, self.mode = user, password, mode
        self.monitor.message("正在连接…", f"{self.cam.ip}   ·   {mode}")
        self.hint_text("")
        self.preview = Preview(self.cam, user, password, mode, self.link)
        self.actions()

    def reset_check(self):
        self.shot = None
        self.moved = False
        self.evidence.setText("尚未抓图")
        self.evidence.setToolTip("")
        self.picture.setChecked(False)
        self.turn.setChecked(False)

    def disconnect(self):
        if self.preview:
            self.preview.close()
        self.preview = None
        self.user = self.password = ""
        self.last_direction = None
        self.last_frame = 0
        self.monitor.image = None
        self.reset_check()
        if self.enlarged:
            self.enlarged.reject()

    def fresh(self):
        return bool(self.preview and not self.preview.error and self.last_frame and
                    time.monotonic()-self.last_frame < 3.0 and self.monitor.image is not None)

    def poll_video(self):
        session = self.preview
        packet = session.frame
        now = time.monotonic()
        if session.error or now-(packet[0] if packet else session.started) > (4 if packet else 12):
            err = session.error or DeviceError("未收到新画面，请检查网络或切换预览模式")
            if self.motion or self.unconfirmed:
                self.cancel.set()
                self.monitor.message("画面中断", "请确认云台已停止")
                if self.enlarged:
                    self.enlarged.reject()
                return
            self.disconnect()
            self.set_status(self.cam, err.status, str(err), "预览失败")
            self.monitor.message("无法继续预览", str(err))
            self.refresh_list()
            self.actions()
            return
        if packet and packet[0] != self.last_frame and now-packet[0] < 3.0:
            first = not self.last_frame
            self.last_frame, image = packet
            self.monitor.image = image
            self.monitor.tag = ("HTTP 抓图" if self.mode == JPEG else "实时视频") + f"   {image.width()} × {image.height()}"
            self.monitor.update()
            if self.enlarged:
                self.enlarged.screen.image = image
                self.enlarged.screen.tag = self.monitor.tag
                self.enlarged.screen.update()
            if first:
                self.set_status(self.cam, ONLINE, "已收到画面 · " + self.mode, "连接预览")
                if self.active_filter not in ("全部", ONLINE):
                    self.active_filter = "全部"
                self.refresh_list()
                self.hint_text("请检查清晰度、颜色和画面流畅度")
            self.actions()
        elif self.last_frame and now-self.last_frame >= 3.0:
            self.monitor.message("等待新画面…", "画面过期，暂时无法抓图")
            if self.enlarged:
                self.enlarged.reject()
            self.actions()

    def enlarge(self):
        if not self.fresh() or self.enlarged:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(self.cam.name)
        dlg.screen = Monitor()
        dlg.screen.image = self.monitor.image
        dlg.screen.tag = self.monitor.tag
        dlg.screen.doubleClicked.connect(dlg.accept)
        box = layout(dlg, 8)
        box.addWidget(dlg.screen, 1)
        box.addWidget(button("返回检修    Esc", "", dlg.accept))
        self.enlarged = dlg
        dlg.setWindowState(Qt.WindowFullScreen)
        dlg.exec()
        self.enlarged = None
        dlg.deleteLater()

    def capture(self):
        if not self.fresh() or self.motion or self.unconfirmed:
            return
        try:
            self.shot, file = self.store.capture(self.cam, jpeg_bytes(self.monitor.image), self.mode)
        except (ValueError, OSError, sqlite3.Error):
            QMessageBox.warning(self, "未保存", "无法写入图片，请检查磁盘空间或权限。")
            return
        self.evidence.setText("已抓图  " + time.strftime("%H:%M:%S"))
        self.evidence.setToolTip(str(file))
        self.hint_text("已保存，可在记录中查看原图")
        self.actions()

    def drive(self, direction, stop):
        device = (RemoteDevice(self.link, self.cam, self.user, self.password) if self.link
                  else Device(self.cam, self.user, self.password))
        cancel = self.cancel

        def execute():
            try:
                if stop:
                    device.stop(direction)
                else:
                    device.nudge(direction, cancel)
            finally:
                device.close()

        self.motion = self.control.submit(execute)
        self.stopping = stop
        self.actions()

    def nudge(self, direction):
        if not self.fresh() or self.motion or self.unconfirmed or self.cam.kind != PTZ:
            return
        self.last_direction = direction
        self.moved = False
        self.turn.setChecked(False)
        self.cancel.clear()
        self.hint_text("云台点动中，请观察画面")
        self.drive(direction, False)

    def stop_ptz(self):
        if self.motion:
            self.cancel.set()
        elif self.last_direction:
            self.drive(self.last_direction, True)

    def poll_motion(self):
        job, self.motion = self.motion, None
        try:
            job.result()
            self.unconfirmed = False
            self.moved = not self.stopping and not self.cancel.is_set()
            self.turn.setChecked(False)
            self.hint_text("请目视确认实际转动" if self.moved else "已请求停止")
        except StopUnconfirmed as e:
            self.unconfirmed = True
            self.moved = False
            self.hint_text(str(e), True)
            QMessageBox.warning(self, "未确认停止", str(e))
        except Exception as exc:
            self.moved = False
            msg = str(exc) if isinstance(exc, DeviceError) else "云台控制失败，请核对权限与通道"
            self.hint_text(msg, True)
        self.actions()

    def record(self, passed):
        if not self.cam or self.motion or self.unconfirmed or (passed and not self.fresh()):
            return
        try:
            self.store.record(self.cam, picture=self.picture.isChecked(), moved=self.moved,
                              motion_ok=self.turn.isChecked(), shot=self.shot, note=self.note.text(), passed=passed)
        except (ValueError, sqlite3.Error) as e:
            QMessageBox.warning(self, "未保存", str(e))
            return
        self.reset_check()
        self.note.clear()
        self.hint_text("验收通过，记录已保存" if passed else "已标记为待返修")
        self.actions()

    def actions(self, *_):
        c = self.cam
        busy = bool(self.motion or self.unconfirmed)
        idle = not busy and not self.pending
        live = self.fresh() and not busy
        can_ptz = bool(live and c and c.kind == PTZ)
        for b in (self.items, self.group, self.search, *self.filters.values(), self.history_btn):
            b.setEnabled(not busy)
        self.connect_btn.setText("断开预览" if self.preview else "连接预览")
        for widget in (self.site_box, self.new_site, self.rename_site):
            widget.setEnabled(idle)
        self.link_btn.setEnabled(bool(idle and not self.preview))
        self.connect_btn.setEnabled(bool(c and idle and not self.link_error))
        self.test_one.setEnabled(bool(c and idle and not self.preview and not self.link_error))
        self.login_btn.setEnabled(self.test_one.isEnabled())
        self.batch.setEnabled(bool(idle and self.visible and not self.preview and not self.link_error))
        self.add_btn.setEnabled(bool(idle and not self.preview))
        self.edit_btn.setEnabled(bool(c and idle and not self.preview))
        self.remove_btn.setEnabled(self.edit_btn.isEnabled())
        self.import_btn.setEnabled(self.add_btn.isEnabled())
        self.export_btn.setEnabled(bool(self.cameras and not busy))
        self.capture_btn.setEnabled(live)
        self.zoom_btn.setEnabled(live)
        for b in self.arrows.values():
            b.setEnabled(can_ptz)
        self.stop_btn.setEnabled(bool(self.last_direction))
        fixed = bool(c and c.kind == FIXED)
        unknown = bool(c and c.kind == UNKNOWN)
        self.ptz_label.setText("固定机无需点动" if fixed else "请先选择设备类型" if unknown else "单击方向键短动一次")
        self.picture.setEnabled(live)
        self.turn.setEnabled(can_ptz and self.moved)
        self.turn.setText("固定机，免测" if fixed else "云台转动正常")
        self.note.setEnabled(bool(c and not busy))
        self.fail_btn.setEnabled(bool(c and idle and self.note.text().strip()))
        step = ("请先选择点位" if not c else "请再次停止并现场核对" if self.unconfirmed else
                "请先确认设备类型" if unknown else "请先连接预览" if not live else
                "请确认画面" if not self.picture.isChecked() else
                "请点动并确认转动" if not fixed and not (self.turn.isChecked() and self.moved) else
                "请抓图留证" if not self.shot else "")
        self.next_step.setText(step or "验收条件已满足")
        self.pass_btn.setEnabled(not step)

    def tick(self):
        if self.pending:
            self.poll_probes()
        if self.motion and self.motion.done():
            self.poll_motion()
        if self.preview:
            self.poll_video()

    def closeEvent(self, event):
        if self.motion:
            self.stop_ptz()
            self.hint_text("正在停止云台，请稍后再关闭", True)
            event.ignore()
            return
        if self.unconfirmed and QMessageBox.question(
                self, "停止未确认", "请在现场确认云台已停止。仍要退出？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            event.ignore()
            return
        self.timer.stop()
        self.age_timer.stop()
        self.disconnect()
        self.control.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)
