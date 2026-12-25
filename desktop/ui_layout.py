"""P420 Qt layout helpers. Imported only by the optional desktop GUI."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QFrame, QHeaderView, QLabel, QLayout, QScrollArea,
    QSizePolicy, QTableWidget, QWidget,
)
from desktop.window_placement import fit_window_bounds


class FlowLayout(QLayout):
    """A width-dependent toolbar that keeps original controls and signals intact."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addWidget(self, widget):
        if isinstance(widget, QLabel):
            widget.setWordWrap(True)
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        super().addWidget(widget)

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, max(1, width), 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, False)

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def sizeHint(self):
        # Don't let a deliberately long toolbar request an enormous main window.
        return self.minimumSize().expandedTo(QSize(360, self.heightForWidth(360)))

    def _arrange(self, rect, measure):
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        left, top = area.x(), area.y()
        x, y, row_height = left, top, 0
        gap = max(0, self.spacing())
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint().expandedTo(item.minimumSize())
            width = min(hint.width(), max(item.minimumSize().width(), area.width()))
            if row_height and x + width > left + area.width():
                x, y, row_height = left, y + row_height + gap, 0
            height = item.heightForWidth(width) if item.hasHeightForWidth() else hint.height()
            height = max(height, item.minimumSize().height(), 1)
            if not measure:
                item.setGeometry(QRect(QPoint(x, y), QSize(width, height)))
            x += width + gap
            row_height = max(row_height, height)
        return y + row_height - rect.y() + margins.bottom()


def scroll_page(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area


def prepare_table(table: QTableWidget) -> None:
    """Readable headers/rows at the active font size, without scanning all data."""
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setMinimumSectionSize(44)
    header.setStretchLastSection(False)
    metrics = header.fontMetrics()
    for index in range(table.columnCount()):
        item = table.horizontalHeaderItem(index)
        text = item.text() if item is not None else ""
        header.resizeSection(index, min(280, max(92, metrics.horizontalAdvance(text) + 36)))
    header.setStretchLastSection(True)
    table.verticalHeader().setDefaultSectionSize(max(28, table.fontMetrics().height() + 12))


def place_window(window: QWidget, saved=None, preferred=(1140, 740)) -> None:
    screens = QApplication.screens()
    primary = QApplication.primaryScreen()
    if primary in screens:
        screens.remove(primary)
        screens.insert(0, primary)
    rects = []
    for screen in screens:
        geometry = screen.availableGeometry()
        rects.append((geometry.x(), geometry.y(), geometry.width(), geometry.height()))
    window.setGeometry(*fit_window_bounds(rects, saved, preferred))
