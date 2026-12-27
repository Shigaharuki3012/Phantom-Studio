"""Phantom Studio desktop application."""
import codecs
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import tempfile
import traceback

from PySide6.QtCore import Qt, QProcess, QProcessEnvironment, QSettings, QSize, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox,
    QFileDialog, QFrame, QHeaderView, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabBar, QWidget,
)
import numpy as np

from case_files import CaseFiles
from model import DAY, MSUN, RSUN, YEAR, Units, load_options, number, positive, scan, time_scale
from planner import Planner
from plots import Plot
from reference import DOCS_URL, PHANTOM_URL, STUDIO_URL, open_reference
from splash_page import SplashPage
from widgets import apply_style, button, column, combo, edit, form, label, panel, row, scroll, spin
from workflow import Workflow

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA = ROOT.parent / "wd_test"
FRAME_TIME_UNITS = {"code": 1., "t_dyn": None, "s": 1., "min": 60., "h": 3600., "d": DAY, "yr": YEAR}
SHELL_STARTUP = """\
studio_args=("$@")
if [ -r "$1" ]; then
    source "$1" </dev/null
fi
set -- "${studio_args[@]}"
cd -- "$2" || exit
PHANTOM_DIR="$3"
shift 3
SYSTEM="${SYSTEM:-gfortran}"
export SYSTEM PHANTOM_DIR
"""


def orbit_icon():
    pixmap = QPixmap(76, 76)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(38, 38)
    painter.rotate(-32)
    painter.setPen(QPen(QColor("#5cdfca"), 4))
    painter.drawEllipse(-34, -15, 68, 30)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#f1fbff"))
    painter.drawEllipse(-10, -10, 20, 20)
    painter.setBrush(QColor("#63e9d9"))
    painter.drawEllipse(23, -12, 11, 11)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


class ScanJob(QThread):
    complete = Signal(object, object)

    def __init__(self, directory):
        super().__init__()
        self.directory = directory

    def run(self):
        try:
            self.complete.emit(*scan(self.directory))
        except Exception:
            self.complete.emit([], [traceback.format_exc()])


class AnalysisPane(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.directory = None
        self.headers = []
        self.current = None
        self.split = QSplitter(Qt.Horizontal)
        self.split.setHandleWidth(10)
        self.split.setChildrenCollapsible(False)
        column(self).addWidget(self.split)
        left, files = panel("", 10)
        left.setMinimumWidth(224)
        self.count = label("", "kicker")
        files.addLayout(row(label("数据帧", "title"), None, self.count))
        self.filter = combo(["全部类型", "Full", "Small"])
        self.filter.setFixedWidth(102)
        self.find = edit("", "搜索文件名")
        files.addLayout(row(self.find, self.filter))
        self.jump = edit("", "目标时间")
        self.jump.returnPressed.connect(self.nearest)
        self.jump_unit = combo(list(FRAME_TIME_UNITS))
        self.jump_unit.setFixedWidth(68)
        self.jump_unit.setToolTip("目标时间的单位。t_dyn 使用「输出计划」中的恒星质量和半径。")
        files.addLayout(row(self.jump, self.jump_unit, button("定位", self.nearest)))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["文件名", "t  (code)", "类型"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(31)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 75)
        self.table.setColumnWidth(2, 50)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.select)
        self.table.cellDoubleClicked.connect(lambda *_: self.analyze())
        self.find.textChanged.connect(self.populate)
        self.filter.currentTextChanged.connect(self.populate)
        files.addWidget(self.table, 1)
        self.units = label("", "note", True)
        files.addWidget(self.units)
        self.split.addWidget(left)

        center, display = panel("", 14)
        self.plot = Plot(window)
        display.addWidget(self.plot, 1)
        self.split.addWidget(center)

        right, tools = panel("", 13)
        right.setMinimumWidth(282)
        tabs = QTabBar()
        tabs.addTab("分析参数")
        tabs.addTab("SPH 渲染")
        tabs.addTab("图形设置")
        tabs.setDrawBase(False)
        self.controls = QStackedWidget()
        tabs.currentChanged.connect(self.controls.setCurrentIndex)
        self.tabs = tabs
        tools.addWidget(tabs)
        settings, options = panel("", 2)
        self.physics = combo(["潮汐瓦解  ·  TDE", "恒星结构  ·  Star", "Sink 粒子"])
        self.physics_auto = True
        self.physics.activated.connect(self.choose_physics)
        self.method = combo(["Bernoulli + Hill", "Bernoulli", "Hill", "全部气体"])
        self.source = combo(["固定外势", "最大质量 sink", "指定 sink 行号"])
        self.sink_index = spin(1)
        self.bh = edit("", "code 质量")
        self.bh.setToolTip("固定黑洞质量，单位为当前 dump 的 code mass")
        self.bandwidth = edit("0.40")
        options.addWidget(label("物理场景", "muted"))
        options.addWidget(self.physics)
        self.tde_form = QWidget()
        fields = form()
        fields.addRow("黑洞来源", self.source)
        fields.addRow("M_BH", self.bh)
        fields.addRow("Sink 行号", self.sink_index)
        self.sink_index_label = fields.labelForField(self.sink_index)
        fields.addRow("残核判据", self.method)
        fields.addRow("KDE 带宽", self.bandwidth)
        column(self.tde_form).addLayout(fields)
        options.addWidget(self.tde_form)
        self.history = QCheckBox("统计同前缀 Full dump 的 Sink 总量")
        options.addWidget(self.history)
        self.about = label("", "muted", True)
        options.addWidget(self.about)
        self.button = button("运行分析", self.analyze, "primary")
        options.addWidget(self.button)
        self.details = label("", "note", True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        options.addWidget(self.details)
        options.addStretch()
        self.controls.addWidget(scroll(settings))
        self.controls.addWidget(self.build_render_controls())
        self.controls.addWidget(self.plot.inspector)
        tools.addWidget(self.controls, 1)
        self.split.addWidget(right)
        self.split.setSizes([272, 735, 282])
        self.physics.currentIndexChanged.connect(self.update_options)
        self.source.currentIndexChanged.connect(self.update_options)
        self.method.currentIndexChanged.connect(self.update_options)
        self.temp = None

    def build_render_controls(self):
        outer = QWidget()
        outer_layout = column(outer)
        settings, layout = panel("", 2)
        self.plane = combo(["XY", "YX", "XZ", "ZX", "YZ", "ZY"])
        self.target = combo(["rho"])
        self.render_mode = combo(["沿视线积分", "截面"])
        self.xsec = edit("0")
        self.color_scale = combo(["对数", "线性", "对称对数"])
        self.xpixels = spin(500, 16, 4096)
        self.ypixels = spin(500, 16, 4096)
        for pixels in (self.xpixels, self.ypixels):
            pixels.setMinimumWidth(55)
        self.xbounds = (edit("", "下限"), edit("", "上限"))
        self.ybounds = (edit("", "下限"), edit("", "上限"))
        self.kernel = combo(["Cubic spline", "Quartic spline", "Quintic spline"])
        self.integral_samples = spin(1000, 32, 4096)
        self.rotation = edit("", "z, y, x")
        self.origin = combo(["几何中心", "质心", "原点"])
        fields = form()
        fields.addRow("渲染字段", self.target)
        fields.addRow("视角顺序", self.plane)
        fields.addRow("视图", self.render_mode)
        fields.addRow("截面 [R☉]", self.xsec)
        fields.addRow("X / Y 像素", row(self.xpixels, self.ypixels))
        fields.addRow("X 范围 [R☉]", row(*self.xbounds))
        fields.addRow("Y 范围 [R☉]", row(*self.ybounds))
        fields.addRow("SPH 核", self.kernel)
        fields.addRow("积分采样数", self.integral_samples)
        fields.addRow("旋转角 [°]", self.rotation)
        fields.addRow("旋转中心", self.origin)
        fields.addRow("颜色刻度", self.color_scale)
        self.rotation.setToolTip("按视图坐标系的 z, y, x 顺序旋转粒子位置。速度分量仍使用原模拟坐标轴。")
        self.xsec.setToolTip("沿视线方向的截面坐标。视角顺序之外的第三轴作为视线。")
        layout.addLayout(fields)
        self.normalize = QCheckBox("归一化")
        self.dens_weight = QCheckBox("密度加权")
        self.hmin = QCheckBox("最小核长度")
        self.hmin.setChecked(True)
        self.hmin.setToolTip("Sarracen hmin · 最小平滑长度为半个像素")
        self.exact = QCheckBox("精确积分")
        self.exact.setToolTip("Sarracen exact · 仅适用于三次样条沿视线积分")
        layout.addLayout(row(self.normalize, self.dens_weight))
        layout.addLayout(row(self.hmin, self.exact))
        self.render_button = button("重新渲染当前帧", lambda: self.analyze(mode="render"), "primary")
        layout.addStretch()
        self.target.currentTextChanged.connect(self.set_render_defaults)
        self.render_mode.currentIndexChanged.connect(self.set_render_defaults)
        self.kernel.currentIndexChanged.connect(self.update_render_options)
        self.update_render_options()
        viewport = scroll(settings)
        viewport.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer_layout.addWidget(viewport, 1)
        outer_layout.addWidget(self.render_button)
        return outer

    def set_render_defaults(self):
        is_density = self.target.currentText() in ("rho", "number")
        cross = bool(self.render_mode.currentIndex())
        self.normalize.setChecked(not is_density)
        self.dens_weight.setChecked(not is_density and not cross)
        self.update_render_options()

    def update_render_options(self):
        cross = bool(self.render_mode.currentIndex())
        self.xsec.setEnabled(cross)
        self.exact.setEnabled(not cross and self.kernel.currentIndex() == 0)
        self.integral_samples.setEnabled(not cross)

    def render_config(self):
        rotation = self.rotation.text().strip()
        rotation = [number(value) for value in rotation.split(",")] if rotation else None
        if rotation is not None and len(rotation) != 3:
            raise ValueError("旋转角须填写 3 个数值，以逗号分隔")

        def bounds(edits):
            return [number(box.text()) if box.text().strip() else None for box in edits]

        return {
            "target": self.target.currentText(),
            "xsec": number(self.xsec.text()) if self.render_mode.currentIndex() else None,
            "xpixels": self.xpixels.value(), "ypixels": self.ypixels.value(),
            "xlim": bounds(self.xbounds), "ylim": bounds(self.ybounds),
            "kernel": ["cubic", "quartic", "quintic"][self.kernel.currentIndex()],
            "samples": self.integral_samples.value(), "rotation": rotation,
            "origin": ["midpoint", "com", "origin"][self.origin.currentIndex()],
            "scale": ["log", "linear", "symlog"][self.color_scale.currentIndex()],
            "normalize": self.normalize.isChecked(), "dens_weight": self.dens_weight.isChecked(),
            "exact": self.exact.isEnabled() and self.exact.isChecked(), "hmin": self.hmin.isChecked(),
        }

    def load(self, directory, headers):
        changed = self.directory != directory
        self.directory = directory
        self.headers = headers
        self.orbit = load_options(directory / "tde.tdeparams")
        if changed:
            self.physics_auto = True
            self.current = None
            self.details.clear()
            self.jump.clear()
            self.find.blockSignals(True)
            self.filter.blockSignals(True)
            self.find.clear()
            self.filter.setCurrentIndex(0)
            self.find.blockSignals(False)
            self.filter.blockSignals(False)
            self.tabs.setCurrentIndex(0)
            self.plot.clear("选择数据帧后，点击「运行分析」。")
        self.populate()
        if not headers:
            self.plot.clear("此目录还没有可读取的 Phantom dump。")

    def nearest(self):
        if not self.visible:
            return
        unit = self.jump_unit.currentText()
        try:
            t = number(self.jump.text())
            factor = FRAME_TIME_UNITS[unit]
            if unit == "t_dyn":
                planner = self.window.planner
                factor = time_scale("恒星动力学时间  t_dyn",
                                    positive(planner.star_mass.text()), positive(planner.radius.text()))
        except (ValueError, ArithmeticError) as exc:
            self.window.log(f"无法定位目标时间 · {exc}")
            return
        series = self.current["name"].rsplit("_", 1)[0] if self.current else ""
        candidates = []
        for index, frame in enumerate(self.visible):
            try:
                time = frame["time"] if unit == "code" else frame["time"] * positive(frame["utime"]) / factor
            except (KeyError, ValueError):
                continue
            same_series = frame["name"].rsplit("_", 1)[0] == series
            candidates.append((abs(time - t), not same_series, index, time))
        if not candidates:
            self.window.log("可见帧缺少有效的时间单位。")
            return
        _, _, index, time = min(candidates)
        self.table.selectRow(index)
        self.table.scrollToItem(self.table.item(index, 0), QAbstractItemView.PositionAtCenter)
        self.window.log(f"目标 {t:.8g} {unit} · {self.visible[index]['name']} · 实际 {time:.8g} {unit}")

    def populate(self):
        if self.directory is None:
            return
        search = self.find.text().strip().casefold()
        selected = self.current["name"] if self.current else None
        self.visible = [r for r in self.headers if search in r["name"].casefold() and
                        (not self.filter.currentIndex() or self.filter.currentText() == r["kind"])]
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(self.visible))
        self.count.setText(f"{len(self.visible)} / {len(self.headers)}")
        choice = -1
        for i, header in enumerate(self.visible):
            if header["name"] == selected:
                choice = i
            for j, value in enumerate((header["name"], f"{header['time']:.6g}", header["kind"])):
                item = QTableWidgetItem(value)
                item.setToolTip(f"{header['name']}\nt = {header['time']:.12g}\n{header['identifier']}")
                if j == 2:
                    item.setForeground(QColor("#087f74" if value == "Full" else "#b47730"))
                if j:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, item)
        if choice < 0:
            # Relaxation checkpoints have a separate clock from the science run.
            def priority(i):
                item = self.visible[i]
                return (not item["name"].startswith("relax"), item["kind"] == "Full",
                        item["name"].startswith("tde_"), item["time"])
            choice = max(range(len(self.visible)), key=priority, default=-1)
        if choice >= 0:
            self.table.selectRow(choice)
            self.table.scrollToItem(self.table.item(choice, 0), QAbstractItemView.PositionAtCenter)
        self.table.blockSignals(False)
        self.select()

    def reveal_selection(self):
        item = self.table.currentItem()
        if item and item.isSelected():
            self.table.scrollToItem(item, QAbstractItemView.PositionAtCenter)

    def select(self):
        ids = self.table.selectionModel().selectedRows()
        self.current = self.visible[ids[0].row()] if ids else None
        if not self.current:
            self.units.setText("没有匹配的数据帧")
            self.update_options()
            return
        meta = self.current
        path = self.directory / (meta["name"].rsplit("_", 1)[0] + ".in")
        opts = load_options(path)
        has_sink = bool(meta.get("nptmass")) and meta.get("iexternalforce") != 1
        tde = meta.get("iexternalforce") == 1 or (has_sink and self.orbit) or path.stem.startswith("tde")
        if self.physics_auto:
            self.physics.setCurrentIndex(0 if tde else 1)
        try:
            units = Units.from_header(meta)
            self.units.setText(f"{int(meta.get('nparttot', 0)):,} 粒子   ·   {meta.get('nptmass', 0)} sink\n"
                               f"1 code = {units.time:.7g} s\n"
                               f"{units.mass / MSUN:.5g} M☉   ·   {units.length / RSUN:.5g} R☉")
        except (KeyError, ValueError):
            self.units.setText("文件头缺少可用单位")
        self.source.setCurrentIndex(int(has_sink))
        self.sink_index.setMaximum(max(int(meta.get("nptmass", 0)), 1))
        self.bh.setText(opts.get("mass1", self.orbit.get("mh", "")))
        previous = self.target.currentText()
        fields = sorted(set(meta.get("fields", [])) - {"rho", "number", "itype", "iorig"})
        defaults = ["rho", "number"] if meta["kind"] == "Full" else ["number"]
        targets = defaults + fields
        selected = previous if previous in targets else targets[0]
        self.target.blockSignals(True)
        self.target.clear()
        self.target.addItems(targets)
        self.target.setCurrentText(selected)
        self.target.blockSignals(False)
        if selected != previous:
            self.set_render_defaults()
        self.update_options()
        if self.plot.info and self.plot.info["name"] != meta["name"]:
            self.plot.heading.setText(f"上次结果  {self.plot.info['name']}    /    待分析  {meta['name']}")
        elif self.plot.info:
            self.plot.heading.setText(f"{meta['name']}   /   t = {meta['time']:.7g} code")

    def update_options(self):
        full = self.current and self.current["kind"] == "Full"
        tde = bool(full and self.physics.currentIndex() == 0)
        self.button.setEnabled(bool(self.current) and not self.window.busy())
        self.render_button.setEnabled(bool(self.current) and not self.window.busy())
        self.tde_form.setVisible(tde)
        self.bh.setEnabled(self.source.currentIndex() == 0)
        by_index = self.source.currentIndex() == 2
        self.sink_index.setVisible(by_index)
        self.sink_index_label.setVisible(by_index)
        sink_mode = self.physics.currentIndex() == 2
        self.history.setVisible(sink_mode)
        if not self.current:
            self.about.setText("打开算例目录以读取数据。")
        elif sink_mode:
            self.about.setText("查看该帧的 sink 质量、位置、速度和吸积参数。跨帧统计按同一文件前缀计算总量。")
        elif not full:
            self.about.setText("Small dump 默认绘制 SPH 粒子数投影。能量和回落率需要 Full dump。")
        elif tde:
            self.about.setText("牛顿点质量，M_BH 用 code 单位。KDE 带宽以质量加权的能量标准差为单位。")
        else:
            self.about.setText("计算高密度中心周围的球壳平均密度和气体面密度投影。")
        self.details.setVisible(bool(self.details.text()))

    def choose_physics(self):
        self.physics_auto = False

    def analyze(self, checked=False, *, mode="analysis"):
        if not self.current or self.window.busy():
            return
        tde = mode != "render" and self.physics.currentIndex() == 0 and self.current["kind"] == "Full"
        try:
            bandwidth = positive(self.bandwidth.text()) if tde else 0.4
            if not .001 <= bandwidth <= 5:
                raise ValueError("请将 KDE 带宽设在 0.001 至 5 之间")
            mass = positive(self.bh.text()) if tde and not self.source.currentIndex() else None
            render = self.render_config()
        except ValueError as exc:
            self.window.error(f"请核对分析参数。{exc}")
            return
        physics = "tde" if tde else ("sink" if self.physics.currentIndex() == 2 else "star")
        history = []
        if mode != "render" and physics == "sink" and self.history.isChecked():
            prefix = re.sub(r"_\d{5}(?:\.tmp)?$", "", self.current["name"])
            history = [str(self.directory / item["name"]) for item in self.headers
                       if item["kind"] == "Full"
                       and re.sub(r"_\d{5}(?:\.tmp)?$", "", item["name"]) == prefix]
        config = {"file": str(self.directory / self.current["name"]),
                  "sarracen": self.window.sarracen, "plane": self.plane.currentText().lower(),
                  "physics": physics, "bandwidth": bandwidth, "render": render, "mode": mode,
                  "history": history,
                  "sink_index": self.sink_index.value() - 1 if self.source.currentIndex() == 2 else None,
                  "source": "sink" if self.source.currentIndex() else "fixed", "bh_mass": mass,
                  "method": ["both", "bernoulli", "hill", "all"][self.method.currentIndex()]}
        self.temp = tempfile.TemporaryDirectory(prefix="phantom-analysis-")
        work = Path(self.temp.name)
        (work / "input.json").write_text(json.dumps(config))
        self.details.setText(f"正在分析 {self.current['name']} …")
        self.details.show()
        self.window.launch([sys.executable, "-u", str(ROOT / "analysis.py"), str(work)],
                           work, self.finished, 1)

    def finished(self, success):
        try:
            if not success:
                self.details.setText("分析未完成，详细信息见控制台。")
                return
            root = Path(self.temp.name)
            info = json.loads((root / "result.json").read_text())
            with np.load(root / "data.npz", allow_pickle=False) as output:
                arrays = dict(output)
            self.plot.load(info, arrays)
            summary = f"{info['name']}   ·   {info['count']:,} 粒子"
            if info["mass"] is not None:
                summary += f"\n气体总质量  {info['mass']:.6g} M☉"
            if info.get("sinks"):
                summary += f"\nSink  {len(info['sinks']['rows'])}"
            for name, _, mass, count in info["summary"]:
                summary += f"\n{name}  负能 {count:,} 粒"
            if info["summary"] and "fallback" not in info["series"]:
                summary += "\n有效负能样本不足，未生成回落曲线。"
            self.details.setText(summary)
            if info["config"].get("mode") == "render":
                self.tabs.setCurrentIndex(1)
            self.window.log(f"分析完成 · {info['name']}")
        finally:
            self.temp.cleanup()
            self.temp = None
            self.update_options()
            QTimer.singleShot(0, self.reveal_selection)



class Window(QMainWindow):
    def __init__(self, initial=None, remember=True):
        super().__init__()
        self.setWindowTitle("Phantom Studio")
        self.settings = QSettings("Phantom", "PhantomStudio") if remember else None
        self.directory = None
        local_phantom = ROOT.parent
        if not (local_phantom / "scripts/writemake.sh").is_file():
            local_phantom = Path(os.environ.get("PHANTOM_DIR") or local_phantom)
        self.phantom = Path(self.pref("phantom", local_phantom))
        self.sarracen = self.pref("sarracen", "")
        self.bashrc = Path.home() / ".bashrc"
        self.job = self.process = None
        self.cancelled = False
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1380, screen.width() - 32), min(900, screen.height() - 48))
        self.setMinimumSize(1000, 680)
        base = QWidget()
        self.setCentralWidget(base)
        surface = column(base, 0, 0)
        header = QFrame()
        header.setObjectName("header")
        logo = button("Phantom Studio", role="brand")
        logo.setIcon(QIcon(orbit_icon()))
        logo.setIconSize(QSize(38, 38))
        links = QMenu(logo)
        for title, url in (("Phantom GitHub", PHANTOM_URL), ("Phantom 文档", DOCS_URL),
                           ("Phantom Studio GitHub", STUDIO_URL)):
            links.addAction(title, lambda checked=False, link=url: QDesktopServices.openUrl(QUrl(link)))
        logo.setMenu(links)
        self.paths = button("路径设置", self.preferences, "dark")
        self.environment_button = button("环境变量", self.environment, "dark")
        self.help_button = button("命令帮助", lambda: open_reference(self), "dark")
        bar = row(logo, None)
        bar.setContentsMargins(18, 9, 18, 9)
        self.nav = QButtonGroup(self)
        for index, name in enumerate(["模拟流程", "输出计划", "分析工作台", "文件查看", "SPLASH"]):
            tab = button(name, role="nav")
            tab.setCheckable(True)
            self.nav.addButton(tab, index)
            bar.addWidget(tab)
        self.nav.button(0).setChecked(True)
        bar.addStretch()
        bar.addWidget(self.help_button)
        bar.addWidget(self.environment_button)
        bar.addWidget(self.paths)
        header.setLayout(bar)
        surface.addWidget(header)
        body = QWidget()
        surface.addWidget(body, 1)
        layout = column(body, 12, 9)
        self.location = edit("", "选择或粘贴算例目录路径")
        self.location.returnPressed.connect(self.change_path)
        self.refresh_button = button("刷新", self.change_path)
        self.pick = button("选择目录", self.browse)
        self.archive_button = button("打包算例", self.package_case)
        layout.addLayout(row(label("算例目录", "kicker"), self.location, self.archive_button,
                             self.pick, self.refresh_button))
        self.split = QSplitter(Qt.Vertical)
        self.split.setHandleWidth(9)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        self.analysis = AnalysisPane(self)
        self.planner = Planner(self)
        self.workflow = Workflow(self)
        self.case_files = CaseFiles(self)
        self.splash_page = SplashPage(self)
        for pane in (self.workflow, self.planner, self.analysis, self.case_files, self.splash_page):
            self.pages.addWidget(pane)
        self.nav.idClicked.connect(self.pages.setCurrentIndex)
        self.split.addWidget(self.pages)
        console = QFrame()
        console.setObjectName("console")
        bottom = column(console, 9, 1)
        self.state = label("就绪")
        self.stop = button("停止任务", self.cancel, "dark")
        self.stop.hide()
        self.terminal = QPlainTextEdit()
        self.terminal.setObjectName("terminal")
        self.terminal.setReadOnly(True)
        self.terminal.setMaximumBlockCount(3000)
        self.stdin = edit("", "输入 Phantom 交互提示的回答，回车发送")
        self.stdin.setObjectName("stdin")
        self.stdin.returnPressed.connect(self.send)
        self.stdin.hide()
        self.collapse = button("收起", self.toggle_console, "dark")
        bottom.addLayout(row(label("  控制台"), label("  /  "), self.state, None, self.stop,
                             button("清空", self.terminal.clear, "dark"), self.collapse))
        bottom.addWidget(self.terminal, 1)
        bottom.addWidget(self.stdin)
        self.split.addWidget(console)
        self.split.setSizes([650, 145])
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.previous_size = [650, 145]
        self.location.textEdited.connect(self.editing_location)
        first = Path(initial or self.pref("directory", DEFAULT_DATA))
        if not first.is_dir():
            first = ROOT.parent / "wd_test"
        if not first.is_dir():
            first = Path.home()
        self.refresh(first)

    def pref(self, name, default):
        return self.settings.value(name, str(default)) if self.settings else str(default)

    def log(self, text):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.terminal.appendPlainText(f"{timestamp}   {text}")
        self.terminal.moveCursor(QTextCursor.End)

    def error(self, message):
        self.log("错误 · " + message)
        QMessageBox.warning(self, "Phantom Studio", message)

    def toggle_console(self):
        if self.terminal.isHidden():
            self.terminal.show()
            self.split.setSizes(self.previous_size)
            self.collapse.setText("收起")
        else:
            self.previous_size = self.split.sizes()
            self.terminal.hide()
            self.split.setSizes([self.height(), 45])
            self.collapse.setText("展开")

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "选择模拟目录", str(self.directory or Path.home()))
        if path:
            self.refresh(Path(path))

    def environment(self):
        try:
            if not self.bashrc.exists():
                self.bashrc.touch(mode=0o600, exist_ok=True)
            started, _ = QProcess.startDetached("/usr/bin/open", ["-t", str(self.bashrc)])
            if not started:
                self.error(f"无法打开 {self.bashrc}")
        except OSError as exc:
            self.error(str(exc))

    def open_directory(self, path):
        if not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.error(f"无法打开目录 {path}")

    def favourite_commands(self, *, items=None):
        if items is not None:
            self.saved_commands = items
            if self.settings:
                self.settings.setValue("commands", json.dumps(items, ensure_ascii=False))
        if not hasattr(self, "saved_commands"):
            try:
                self.saved_commands = json.loads(self.pref("commands", "[]"))
            except (TypeError, ValueError):
                self.saved_commands = []
        return self.saved_commands

    def package_case(self):
        if self.busy() or self.directory is None:
            return
        suggested = self.directory.with_name(self.directory.name + ".zip")
        name, _ = QFileDialog.getSaveFileName(
            self, "保存算例 ZIP", str(suggested), "ZIP (*.zip)",
            options=QFileDialog.DontConfirmOverwrite)
        if not name:
            return
        output = Path(name)
        if output.suffix.lower() != ".zip":
            output = output.with_name(output.name + ".zip")
        if output.exists() and QMessageBox.question(
                self, "覆盖 ZIP", f"覆盖已有文件 {output}？") != QMessageBox.Yes:
            return

        def completed(success):
            if success:
                self.log(f"算例 ZIP 已保存 · {output}")

        self.launch([sys.executable, str(ROOT / "case_files.py"), str(self.directory), str(output)],
                    self.directory, completed, title="正在打包算例")

    def preferences(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("路径设置")
        dialog.resize(660, 240)
        content = column(dialog, 20, 12)
        fields = form()
        source = edit(self.phantom)
        library = edit(self.sarracen, "自动使用当前 Python 的 Sarracen")
        for title, target in [("Phantom 源码", source), ("Sarracen 包", library)]:
            def choose(checked=False, widget=target):
                path = QFileDialog.getExistingDirectory(dialog, "选择目录", widget.text() or str(Path.home()))
                if path:
                    widget.setText(path)
            def reveal(checked=False, widget=target):
                entered = widget.text().strip()
                if entered:
                    self.open_directory(Path(entered).expanduser().resolve())
                else:
                    installed = importlib.util.find_spec("sarracen")
                    if installed and installed.origin:
                        self.open_directory(Path(installed.origin).parent)
                    else:
                        self.error("没有可打开的 Sarracen 目录")
            fields.addRow(title, row(target, button("浏览", choose), button("打开目录", reveal)))
        content.addLayout(fields)
        spec = importlib.util.find_spec("sarracen")
        content.addWidget(label(f"Python  {sys.executable}\n默认 Sarracen  {spec.origin if spec else '未安装'}\n"
                                "包路径可选 sarracen 目录或它的上级目录。留空使用默认安装。", "note", True))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        content.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            root = Path(source.text()).expanduser().resolve()
            lib = Path(library.text()).expanduser().resolve() if library.text().strip() else None
            if not (root / "scripts/writemake.sh").is_file():
                self.error("选定目录没有 scripts/writemake.sh")
                return
            if lib and not ((lib / "sarracen/__init__.py").is_file() or
                            (lib.name == "sarracen" and (lib / "__init__.py").is_file())):
                self.error("未找到 sarracen/__init__.py")
                return
            self.phantom = root
            self.sarracen = str(lib) if lib else ""
            if self.settings:
                self.settings.setValue("phantom", str(root))
                self.settings.setValue("sarracen", self.sarracen)
            self.workflow.reload_catalog()
            self.log(f"已更新程序路径 · {root} · Sarracen {self.sarracen or '自动'}")

    def busy(self):
        return self.process is not None or self.job is not None

    def editing_location(self):
        self.pages.setEnabled(self.directory is not None and self.location.text() == str(self.directory))

    def set_busy(self, message=""):
        active = bool(message)
        for widget in (self.location, self.pick, self.refresh_button, self.paths, self.environment_button,
                       self.archive_button):
            widget.setEnabled(not active)
        self.pages.setEnabled(not active)
        self.state.setText(message or "就绪")
        self.stop.setVisible(self.process is not None)
        if active and self.terminal.isHidden():
            self.toggle_console()

    def change_path(self):
        value = self.location.text().strip()
        if value:
            self.refresh(Path(value).expanduser())

    def refresh(self, directory=None):
        if self.busy():
            return
        directory = (directory or self.directory).resolve()
        if not directory.is_dir() or (directory != self.directory and
                                      not (self.workflow.discard_ok() and self.planner.discard_ok()
                                           and self.case_files.discard_ok())):
            if not directory.is_dir():
                self.error(f"目录不存在 · {directory}")
            self.location.setText(str(self.directory or ""))
            self.editing_location()
            return
        self.location.setText(str(directory))
        self.directory = directory
        self.job = ScanJob(directory)
        self.job.complete.connect(self.scanned)
        self.job.finished.connect(self.finish_scan)
        self.set_busy("扫描文件头…")
        self.job.start()

    def scanned(self, headers, errors):
        self.log(f"{self.directory.name} · {len(headers)} 个 dump，"
                 f"{sum(r['kind'] == 'Full' for r in headers)} 个 Full")
        for message in errors[:10]:
            self.log(message)
        if self.settings:
            self.settings.setValue("directory", str(self.directory))
        for pane in (self.analysis, self.planner, self.workflow, self.case_files, self.splash_page):
            pane.setEnabled(True)
            try:
                pane.load(self.directory, headers)
            except (OSError, ValueError, KeyError) as exc:
                self.log(f"读取 {self.directory} 失败 · {exc}")
                pane.setEnabled(False)

    def finish_scan(self):
        self.job.deleteLater()
        self.job = None
        self.set_busy()
        self.analysis.update_options()
        QTimer.singleShot(0, self.analysis.reveal_selection)

    def launch(self, args, cwd, callback, threads=None, *, shell=False, interactive=None, title=None):
        if self.busy():
            return
        self.callback = callback
        self.make_failed = False
        self.is_build = not shell and args[0] == "make"
        analysis = not shell and args[0] == sys.executable
        command = args if shell else shlex.join(args)
        if interactive is None:
            interactive = shell or args[0].startswith("./")
        self.pending_line = ""
        self.cancelled = False
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.process = proc = QProcess(self)
        proc.setWorkingDirectory(str(cwd))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PHANTOM_DIR", str(self.phantom))
        if threads is not None:
            env.insert("OMP_NUM_THREADS", str(threads))
        env.insert("GFORTRAN_UNBUFFERED_ALL", "1")
        proc.setProcessEnvironment(env)
        proc.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        proc.readyReadStandardOutput.connect(self.output)
        proc.finished.connect(self.finished)
        proc.errorOccurred.connect(self.failed)
        self.set_busy(title or ("分析中…" if analysis else "正在运行"))
        self.stdin.setVisible(interactive)
        self.log((title or ("开始分析" if analysis else "$ " + command)) + "\n")
        if analysis:
            proc.start(args[0], args[1:])
        else:
            bash_args = ["--noprofile", "--norc", "-c",
                         SHELL_STARTUP + ("set -eo pipefail\n" + args if shell else 'exec "$@"'),
                         "phantom-studio", str(self.bashrc), str(cwd), str(self.phantom)]
            if not shell:
                bash_args.extend(args)
            proc.start("/bin/bash", bash_args)

    def send(self):
        if self.process:
            self.process.write((self.stdin.text() + "\n").encode())
            self.log("> " + self.stdin.text())
            self.stdin.clear()

    def output(self):
        if not self.process:
            return
        chunk = self.decoder.decode(bytes(self.process.readAllStandardOutput()))
        if self.is_build:
            # writemake.sh copies the binary after make, so a stale file can mask failure.
            lines = (self.pending_line + chunk).split("\n")
            self.pending_line = lines[-1][-4096:]
            if any("***" in line and line.startswith(("make:", "make[", "gmake:", "gmake[")) for line in lines):
                self.make_failed = True
        self.terminal.moveCursor(QTextCursor.End)
        self.terminal.insertPlainText(chunk)
        self.terminal.ensureCursorVisible()

    def cancel(self):
        proc = self.process
        if proc and proc.processId() > 0:
            self.cancelled = True
            pid = proc.processId()
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                proc.terminate()
            QTimer.singleShot(2500, lambda: self.force_stop(proc, pid))

    def force_stop(self, proc, pid):
        if self.process is proc and proc.processId() == pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                proc.kill()

    def failed(self, code):
        if self.process and code == QProcess.FailedToStart:
            self.log("启动失败 · " + self.process.errorString())
            self.finished(-1, QProcess.CrashExit)

    def finished(self, code, status):
        self.output()
        self.process.deleteLater()
        self.process = None
        self.stdin.hide()
        self.stdin.clear()
        self.set_busy()
        ok = status == QProcess.NormalExit and code == 0 and not self.cancelled and not self.make_failed
        self.log("已停止" if self.cancelled else f"进程退出 · {code}")
        if self.make_failed:
            self.log("编译子任务失败，请检查上方 make 输出。")
        self.callback(ok)

    def closeEvent(self, event):
        if self.busy():
            self.log("请先停止任务或等待结束后关闭窗口。")
            event.ignore()
        elif not (self.workflow.discard_ok() and self.planner.discard_ok() and self.case_files.discard_ok()):
            event.ignore()
        else:
            self.splash_page.close_probe()
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("PingFang SC", 13))
    apply_style(app)
    window = Window(sys.argv[1] if len(sys.argv) > 1 else None)

    def show_error(exc_type, exc, tb):
        window.log("".join(traceback.format_exception(exc_type, exc, tb)))
        if window.terminal.isHidden():
            window.toggle_console()

    sys.excepthook = show_error
    window.show()
    sys.exit(app.exec())
