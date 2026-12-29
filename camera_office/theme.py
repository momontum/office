from PySide6.QtCore import Qt, QPointF, QRect, QRectF, QSize, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QWidget

from .ledger import ONLINE, OFFLINE, UNTESTED


INK = "#162d3e"
ACCENT = "#007b70"
COLORS = {ONLINE: ("#007862", "#daf6eb"), OFFLINE: ("#bf4335", "#ffebe8"), UNTESTED: ("#607484", "#ecf0f5")}
STYLE = """
QWidget {color:#182f40; font-family:"Microsoft YaHei UI"; font-size:14px;}
QMainWindow,#root {background:#f1f5f8;}
QDialog,QScrollArea,QScrollArea>QWidget>QWidget {background:white;}
QFrame#panel,QFrame#side {background:white; border:1px solid #dce5eb; border-radius:13px;}
QFrame#header {background:#102a3a;}
QLabel {background:transparent;}
QLabel#brand {color:white; font-size:21px; font-weight:700;}
QLabel#brandSub {color:#d8e6ee; font-size:16px;}
QLabel#heading {font-size:19px; font-weight:700; color:#102b3b;}
QLabel#subhead {font-size:15px; font-weight:700;}
QLabel#muted {color:#607584; font-size:13px;}
QLabel#help {color:#607584;font-size:12px;}
QLabel#hint {font-size:13px; color:#0b695e;}
QLabel#alert {font-size:13px; color:#b84636;}
QLabel#thumb {background:#142732; color:#bbd2da; border-radius:8px;}
QPushButton,QComboBox,QLineEdit,QSpinBox {border:1px solid #cfdae2;background:white;border-radius:7px;
 padding:6px 10px;min-height:20px;selection-background-color:#007b70;}
QPushButton {font-weight:500;}
QPushButton:hover {background:#f1f9f8; border-color:#57a59f;}
QPushButton:pressed {background:#ceeae6;}
QPushButton#primary {background:#007b70; border-color:#007b70;color:white;font-weight:600;}
QPushButton#primary:hover {background:#00665d;}
QPushButton#soft {background:#e6f5f2; color:#006e63; border-color:#c4e8e1;font-weight:600;}
QPushButton#dark {background:#203e50;color:#f0f7fb; border-color:#3b5869;}
QPushButton#dark:hover {background:#325669;}
QPushButton#danger {color:#b03d30;background:#fff5f2;border-color:#efcfc9;}
QPushButton#plain {color:#00786c;border:none;background:transparent;padding:3px 5px;}
QPushButton#plain:hover {background:#e5f7f4;}
QPushButton#filter {border:none; padding:5px 3px; background:#f0f4f7; color:#49606e; font-size:13px;}
QPushButton#filter:checked {background:#d6f4eb;color:#006558;font-weight:700;}
QPushButton#arrow,QPushButton#halt {font-size:19px; padding:0; background:#edf3f6; border:0;border-radius:9px;}
QPushButton#arrow:hover {background:#ccece7;}
QPushButton#halt {color:#ba4335;background:#ffe6e2;font-size:12px;font-weight:bold;}
QPushButton:disabled,QPushButton#primary:disabled,QPushButton#soft:disabled,QPushButton#arrow:disabled,
QPushButton#halt:disabled,QPushButton#plain:disabled,QPushButton#danger:disabled
{background:#eef2f5;color:#93a4b1;border-color:#e5ebef;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus {border:1px solid #00887c;}
QLineEdit:disabled {background:#f5f7fa;color:#91a2ae;}
QCheckBox {spacing:7px; padding:2px 0;}
QCheckBox:disabled {color:#8395a3;}
QCheckBox::indicator {width:17px;height:17px;}
QListWidget,QTableWidget {background:white;outline:none;border:none;}
QTableWidget::item {padding:6px;}
QTableWidget::item:selected {background:#dbf2ed;color:#00695e;}
QHeaderView::section {background:#f2f6f8;color:#536878;border:0;padding:7px;}
QScrollBar:vertical {width:7px;background:transparent;}
QScrollBar::handle:vertical {background:#c9d6dd;border-radius:3px;min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QToolTip {background:#112f40;color:#fff;border:none;padding:5px;}
"""


def font(size, bold=False):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def logo():
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#38d4b0"))
    p.drawRoundedRect(0, 0, 96, 96, 25, 25)
    p.setPen(QPen(QColor("#0e3540"), 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(17, 25, 62, 48, 11, 11)
    p.drawEllipse(QPointF(48, 49), 13, 13)
    p.drawPoint(68, 37)
    p.end()
    return QIcon(pix)


class RowPainter(QStyledItemDelegate):
    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = option.rect.adjusted(0, 2, -4, -2)
        cam = index.data(Qt.UserRole)
        if cam is None:
            p.setPen(QColor("#607685"))
            p.setFont(font(12, True))
            p.drawText(r.adjusted(6, 0, 0, 0), Qt.AlignVCenter,
                       QFontMetrics(p.font()).elidedText(index.data(), Qt.ElideRight, r.width()-8))
        else:
            selected = bool(option.state & QStyle.State_Selected)
            hover = bool(option.state & QStyle.State_MouseOver)
            x, y = r.x(), r.y()
            p.setPen(Qt.NoPen)
            if selected or hover:
                p.setBrush(QColor("#e2f5f0" if selected else "#f1f5f8"))
                p.drawRoundedRect(r, 8, 8)
            if selected:
                p.setBrush(QColor(ACCENT))
                p.drawRoundedRect(x, y+9, 4, r.height()-18, 2, 2)
            fg, bg = COLORS[cam.current]
            p.setBrush(QColor(bg))
            p.drawRoundedRect(r.right()-58, y+10, 51, 22, 10, 10)
            p.setBrush(QColor(fg))
            p.drawEllipse(r.right()-50, y+18, 6, 6)
            p.setFont(font(12))
            p.setPen(QColor(fg))
            p.drawText(r.right()-40, y+26, cam.current)
            p.setFont(font(14, True))
            p.setPen(QColor(ACCENT if selected else INK))
            p.drawText(x+13, y+25, QFontMetrics(p.font()).elidedText(cam.name, Qt.ElideRight, r.width()-82))
            p.setFont(font(12))
            p.setPen(QColor("#547082"))
            sub = "   ·   ".join(filter(None, [cam.ip or "未填 IP", cam.number, cam.location]))
            p.drawText(x+13, y+47, QFontMetrics(p.font()).elidedText(sub, Qt.ElideRight, r.width()-23))
        p.restore()


class Monitor(QWidget):
    doubleClicked = Signal()

    def __init__(self):
        super().__init__()
        self.image = None
        self.title = ""
        self.detail = ""
        self.tag = ""
        self.setMinimumHeight(172)
        self.setToolTip("双击放大画面，按 Esc 退出")

    def message(self, title, detail=""):
        self.title, self.detail = title, detail
        self.image = None
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.image is not None:
            self.doubleClicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(r), 11, 11)
        p.setClipPath(clip)
        if self.image is not None:
            p.fillRect(r, QColor("#070e13"))
            size = self.image.size().scaled(r.size(), Qt.KeepAspectRatio)
            p.drawImage(QRect((w-size.width())//2, (h-size.height())//2, size.width(), size.height()), self.image)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(4, 21, 32, 199))
            p.setFont(font(12, True))
            p.drawRoundedRect(15, 14, QFontMetrics(p.font()).horizontalAdvance(self.tag)+37, 28, 7, 7)
            p.setBrush(QColor("#41e3b5"))
            p.drawEllipse(26, 24, 8, 8)
            p.setPen(Qt.white)
            p.drawText(42, 33, self.tag)
        else:
            g = QLinearGradient(0, 0, w, h)
            g.setColorAt(0, QColor("#112638"))
            g.setColorAt(1, QColor("#102129"))
            p.fillRect(r, g)
            p.setPen(QPen(QColor(164, 219, 218, 11)))
            for x in range(w//2 % 42, w, 42):
                p.drawLine(x, 0, x, h)
            for y in range(h//2 % 42, h, 42):
                p.drawLine(0, y, w, y)
            p.setPen(QPen(QColor("#46717d"), 2))
            for x, y, a, b in ((20,20,1,1),(w-20,20,-1,1),(20,h-20,1,-1),(w-20,h-20,-1,-1)):
                p.drawLine(x, y, x+17*a, y)
                p.drawLine(x, y, x, y+17*b)
            mid = h//2
            p.setPen(QPen(QColor("#72c8ba"), 2))
            p.setBrush(QColor("#183c48"))
            p.drawRoundedRect(w//2-24, mid-53, 48, 34, 7, 7)
            p.drawEllipse(QPointF(w//2, mid-36), 9, 9)
            p.drawPoint(w//2+16, mid-45)
            p.setPen(QColor("#f1f6fa"))
            p.setFont(font(18, True))
            p.drawText(QRect(0, mid-5, w, 28), Qt.AlignCenter, self.title)
            p.setPen(QColor("#a3b8c5"))
            p.setFont(font(13))
            p.drawText(QRect(12, mid+29, w-24, 42), Qt.AlignHCenter|Qt.TextWordWrap, self.detail)
        p.end()
