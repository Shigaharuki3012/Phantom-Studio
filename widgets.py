"""Shared desktop controls."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QProxyStyle, QPushButton, QSpinBox,
    QStyle, QVBoxLayout, QWidget, QScrollArea, QSizePolicy, QFormLayout,
)

STYLE = """
QWidget { font-size: 13px; color: #24374a; }
QMainWindow, QStackedWidget#pages, QDialog { background: #eef2f6; }
QFrame#panel, QWidget#paper { background: white; border-radius: 10px; }
QToolButton#splashSection { text-align: left; font-size: 13px; font-weight: 600;
    padding: 7px 5px; border: none; border-radius: 5px; background: #f0f5f8; color: #25455b; }
QToolButton#splashSection:checked, QToolButton#splashSection:hover { background: #e0f2f0; color: #006761; }
QWidget#splash QScrollArea > QWidget > QWidget { background: white; }
QWidget#splash QListWidget { border: 1px solid #d6dfe6; border-radius: 5px; }
QWidget#splash QListWidget::item { padding: 4px 6px; }
QPushButton#splashColumn { padding: 2px; color: #00746e; border: none; }
QPushButton#splashColumn:hover { background: #e7f6f4; }
QLabel#splashPreview { background: #f8fafc; color: #446378; border-radius: 6px; }
QFrame#header { background: #152839; }
QPushButton#brand { color: #f5fbff; font-size: 18px; font-weight: 700;
    background: transparent; border: none; padding: 0 12px 0 0; }
QPushButton#brand:hover { color: #72dfd0; }
QLabel#title { font-size: 16px; font-weight: 650; color: #132e42; }
QLabel#muted { color: #617688; font-size: 12px; }
QLabel#kicker { color: #087e79; font-weight: 600; font-size: 12px; }
QLabel#stat { color: #142c3c; font-size: 20px; font-weight: 600; }
QLabel#note { color: #496479; font-size: 12px; padding: 9px; background: #f0f5f9; border-radius: 6px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
    background: #f8fafc; border: 1px solid #d6dfe6; border-radius: 6px;
    selection-background-color: #136c6d; selection-color: white; padding: 5px 7px; min-height: 19px;
}
QComboBox QAbstractItemView { background: #fff; border: 1px solid #bfcdd7;
    selection-background-color: #d7edeb; selection-color: #173d48; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: #138f90; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: #8597a3; background: #edf1f4; }
QPushButton { border: 1px solid #d4dee6; padding: 6px 11px; min-height: 18px;
    border-radius: 6px; background: #fff; font-weight: 500; }
QPushButton:hover { background: #eaf5f4; color: #00746e; border-color: #90c9c5; }
QPushButton:pressed, QPushButton:checked { background: #d9efed; color: #00746e; }
QPushButton#primary { background: #077f7a; border-color: #077f7a; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #006d68; }
QPushButton#primary:disabled, QPushButton:disabled { color: #92a2b1; background: #edf1f4; border-color: #e5ebef; }
QPushButton#nav, QPushButton#dark { border: none; background: transparent; color: #bdd0dd; padding: 7px 14px; }
QPushButton#nav:checked { color: #efffff; background: #2b495b; font-weight: 600; }
QPushButton#dark:hover, QPushButton#nav:hover { background: #274153; color: #fff; }
QPushButton#danger { color: #b43d35; }
QFrame#console { background: #142534; border-radius: 9px; }
QFrame#console QLabel { color: #abc3d3; }
QPlainTextEdit#terminal, QPlainTextEdit#editor { font-family: Menlo, monospace; font-size: 12px; }
QPlainTextEdit#terminal { background: #142534; color: #e1eef6; border: none; padding: 2px; }
QLineEdit#stdin { background: #f3f8fb; color: #153447; border: 1px solid #678598; }
QTableWidget { background: white; border: none; outline: none; gridline-color: #edf2f5; }
QTableWidget::item { padding: 1px 3px; border: none; font-size: 12px; }
QTableWidget::item:selected { background: #dcf2ee; color: #005f5e; }
QHeaderView::section { background: #f2f6f8; border: none; color: #607588; font-size: 12px; padding: 7px 2px; }
QTabBar::tab { color: #607488; background: transparent; padding: 9px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { font-weight: 600; color: #007b76; border-bottom: 2px solid #05867f; }
QTabBar::tab:disabled { color: #a7b6c0; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 9px; }
QScrollBar::handle:vertical { background: #ccd7de; border-radius: 4px; min-height: 34px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QSplitter::handle { background: transparent; }
QToolTip { background: #13293a; color: white; padding: 5px; border: 0px; }
QCheckBox { color: #24374a; spacing: 7px; }
QCheckBox:disabled { color: #64788a; }
QCheckBox::indicator { width: 16px; height: 16px; }
"""


class StudioStyle(QProxyStyle):
    def drawPrimitive(self, element, option, painter, widget=None):
        if element != QStyle.PE_IndicatorCheckBox:
            super().drawPrimitive(element, option, painter, widget)
            return
        checked = bool(option.state & QStyle.State_On)
        partial = bool(option.state & QStyle.State_NoChange)
        enabled = bool(option.state & QStyle.State_Enabled)
        active = checked or partial
        fill = "#087771" if enabled else "#607b8c"
        edge = fill if active else "#758b9c"
        rect = QRectF(option.rect).adjusted(1, 1, -1, -1)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(edge), 1.4))
        painter.setBrush(QColor(fill if active else "#ffffff" if enabled else "#e8edf1"))
        painter.drawRoundedRect(rect, 3, 3)
        mark = QPen(QColor("#ffffff"))
        mark.setWidthF(1.8)
        mark.setCapStyle(Qt.RoundCap)
        mark.setJoinStyle(Qt.RoundJoin)
        painter.setPen(mark)
        if checked:
            x, y = rect.x(), rect.y()
            painter.drawPolyline(QPolygonF([
                QPointF(x + 3, y + 7), QPointF(x + 6, y + 10), QPointF(x + 11, y + 4),
            ]))
        elif partial:
            painter.drawLine(rect.center() - QPointF(4, 0), rect.center() + QPointF(4, 0))
        painter.restore()


def apply_style(app):
    app.setStyle(StudioStyle("Fusion"))
    palette = QPalette()
    for role, color in {
        QPalette.Window: "#eef2f6", QPalette.WindowText: "#24374a",
        QPalette.Base: "#ffffff", QPalette.AlternateBase: "#f1f6f8",
        QPalette.Text: "#24374a", QPalette.Button: "#f8fafc", QPalette.ButtonText: "#24374a",
        QPalette.PlaceholderText: "#607687", QPalette.Highlight: "#116a6b",
        QPalette.HighlightedText: "#ffffff", QPalette.ToolTipBase: "#13293a",
        QPalette.ToolTipText: "#ffffff", QPalette.Link: "#087771",
    }.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor("#65798a"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def label(text="", role="", wrap=False):
    widget = QLabel(text)
    widget.setObjectName(role)
    widget.setWordWrap(wrap)
    widget.setTextFormat(Qt.PlainText)
    return widget


def button(text, action=None, role=""):
    widget = QPushButton(text)
    widget.setObjectName(role)
    widget.setCursor(Qt.PointingHandCursor)
    if action is not None:
        widget.clicked.connect(action)
    return widget


def combo(items):
    widget = QComboBox()
    widget.addItems(items)
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    widget.setMinimumContentsLength(5)
    widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    return widget


def spin(value, low=1, high=10000000):
    widget = QSpinBox()
    widget.setRange(low, high)
    widget.setValue(value)
    widget.setGroupSeparatorShown(False)
    return widget


def edit(value="", hint=""):
    widget = QLineEdit(str(value))
    widget.setPlaceholderText(hint)
    widget.setClearButtonEnabled(True)
    return widget


def row(*items, gap=7):
    layout = QHBoxLayout()
    layout.setSpacing(gap)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(parent, pad=0, gap=9):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return layout


def panel(title="", pad=14):
    widget = QFrame()
    widget.setObjectName("panel")
    layout = column(widget, pad)
    if title:
        layout.addWidget(label(title, "title"))
    return widget, layout


def form():
    layout = QFormLayout()
    layout.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    layout.setHorizontalSpacing(10)
    layout.setVerticalSpacing(9)
    layout.setLabelAlignment(Qt.AlignVCenter | Qt.AlignLeft)
    return layout


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFrameShape(QFrame.NoFrame)
    return area
