"""Interactive front end for the locally installed SPLASH."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp

from PySide6.QtCore import QEvent, QProcess, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHeaderView, QListWidget,
    QMessageBox, QPlainTextEdit, QSizePolicy, QSplitter, QStackedWidget, QTabBar,
    QTableWidget, QTableWidgetItem, QWidget,
)

from model import dump_info
from splash_controls import (
    Conversion, PlotOptions, Statistics, checked_choices, column_text, option_form, section,
)
from splash_runner import common_flags, processing_commands, render_flags
from widgets import button, column, combo, edit, label, panel, row, scroll

DOCS = "https://splash-viz.readthedocs.io/en/latest/"
TABLES = {".ev", ".csv", ".dat", ".out", ".txt", ".mdot", ".profile", ".ascii"}
RUNNER = str(Path(__file__).with_name("splash_runner.py"))
UNITS = {"自动物理单位": "", "代码单位  --code": "code", "时间 · 秒": "s",
         "时间 · 分钟": "min", "时间 · 小时": "h", "时间 · 天": "days", "时间 · 年": "yrs"}
NATIVE = {"查看选项说明  --help": ["--help"], "查看输入格式  --formats": ["--formats"],
          "查看统计项目  calc": ["calc"], "查看转换格式  to": ["to"], "查看像素格式  -o": ["-o"],
          "打开原生交互菜单": [], "打开 X11 绘图窗口": ["-dev", "/xw"], "自定义 SPLASH 参数": None}


def find_splash(value):
    value = value.strip()
    candidates = [Path(shutil.which(value) or value).expanduser()] if value else [
        Path(shutil.which("splash") or "splash"),
        Path("/opt/homebrew/bin/splash"), Path("/usr/local/bin/splash"),
    ]
    for candidate in candidates:
        files = [candidate / "bin/splash", candidate / "splash"] if candidate.is_dir() else [candidate]
        for path in files:
            if path.is_file() and shutil.which(str(path.absolute())):
                return path.absolute()
    raise ValueError("找不到可执行的 SPLASH。请选择安装目录、bin 目录，或直接填入 splash 可执行文件。")


class SplashPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.directory = None
        self.sources = {}
        self.additional = {}
        self.session = TemporaryDirectory(prefix="phantom-splash-")
        self.image = QPixmap()
        self.columns = {}
        self.column_cache = {}
        self.selected = []
        self.input_format = None
        self.format_override = ""
        self.probe_process = None
        self.probe_key = None
        self.probe_timer = QTimer(self)
        self.probe_timer.setSingleShot(True)
        self.probe_timer.setInterval(160)
        self.probe_timer.timeout.connect(self.start_probe)

        self.setObjectName("splash")
        body = column(self)
        self.splash_path = edit(window.pref("splash", ""), "自动查找 Homebrew SPLASH")
        self.splash_path.returnPressed.connect(self.save_path)
        self.units = checked_choices(UNITS)
        self.units.setFixedWidth(162)
        self.units.currentIndexChanged.connect(self.units_changed)
        self.path_label = label("", "muted")
        self.path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.format_button = button("格式 · 自动", self.choose_format)
        self.format_button.setToolTip("选择 SPLASH 数据读取器  -f")
        toolbar, top = panel(pad=8)
        tools = row(label("SPLASH", "kicker"), self.path_label, button("安装目录", self.choose_installation),
                    self.format_button, label("输出单位"), self.units, button("查找选项", self.option_finder),
                    button("官方文档", lambda: QDesktopServices.openUrl(QUrl(DOCS))))
        tools.setStretch(1, 1)
        top.addLayout(tools)
        body.addWidget(toolbar)
        self.update_path()

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(9)
        split.setChildrenCollapsible(False)
        body.addWidget(split, 1)
        sources, left = panel(pad=11)
        sources.setMinimumWidth(218)
        self.count = label("", "kicker")
        left.addLayout(row(label("输入数据", "title"), None, self.count, button("添加", self.add_files)))
        self.filter = edit("", "搜索文件")
        self.kind = combo(["全部", "Full", "Small", "表格"])
        self.kind.setFixedWidth(84)
        self.filter.textChanged.connect(self.populate_inputs)
        self.kind.currentIndexChanged.connect(self.populate_inputs)
        left.addLayout(row(self.filter, self.kind))
        self.inputs = QTableWidget(0, 2)
        self.inputs.setHorizontalHeaderLabels(["文件", "t  (code)"])
        self.inputs.setEditTriggers(QTableWidget.NoEditTriggers)
        self.inputs.verticalHeader().hide()
        self.inputs.verticalHeader().setDefaultSectionSize(31)
        self.inputs.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.inputs.setColumnWidth(1, 83)
        self.inputs.setSelectionBehavior(QTableWidget.SelectRows)
        self.inputs.setSelectionMode(QTableWidget.ExtendedSelection)
        self.inputs.setShowGrid(False)
        self.inputs.itemSelectionChanged.connect(self.selection_changed)
        left.addWidget(self.inputs, 1)
        same = button("选中同组", self.select_series)
        same.setToolTip("选中同前缀、同类型的可见数据帧，例如 star_00000 到 star_00010。")
        left.addLayout(row(same, button("全选", self.inputs.selectAll), button("取消", self.inputs.clearSelection)))
        self.input_summary = label("", "muted", True)
        left.addWidget(self.input_summary)
        split.addWidget(sources)

        results, middle = panel(pad=12)
        self.result_tabs = QTabBar()
        self.result_tabs.setDrawBase(False)
        self.result_tabs.addTab("数据列")
        self.result_tabs.addTab("结果预览")
        self.result_tabs.setTabEnabled(1, False)
        self.probe_button = button("重读数据列", self.probe)
        middle.addLayout(row(self.result_tabs, None, self.probe_button))
        self.result_area = QStackedWidget()
        self.result_tabs.currentChanged.connect(self.result_area.setCurrentIndex)
        middle.addWidget(self.result_area, 1)
        data = QWidget()
        data_layout = column(data)
        self.column_status = label("请选择文件。", "muted", True)
        self.column_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        data_layout.addWidget(self.column_status)
        self.field_table = QTableWidget(0, 2)
        self.field_table.setHorizontalHeaderLabels(["SPLASH 数据列", "可用操作"])
        self.field_table.verticalHeader().hide()
        self.field_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.field_table.setColumnWidth(1, 136)
        self.field_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.field_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.field_table.setShowGrid(False)
        self.field_table.cellDoubleClicked.connect(self.choose_quantity)
        data_layout.addWidget(self.field_table, 1)
        self.result_area.addWidget(data)
        result = QWidget()
        result_layout = column(result)
        self.outputs = combo([])
        self.outputs.currentIndexChanged.connect(self.show_output)
        self.prev = button("上一个", lambda: self.outputs.setCurrentIndex(self.outputs.currentIndex() - 1))
        self.next = button("下一个", lambda: self.outputs.setCurrentIndex(self.outputs.currentIndex() + 1))
        result_layout.addLayout(row(self.outputs, self.prev, self.next))
        self.preview = QStackedWidget()
        self.canvas = label("", "splashPreview", True)
        self.canvas.setAlignment(Qt.AlignCenter)
        self.canvas.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.canvas.installEventFilter(self)
        self.preview.addWidget(self.canvas)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setObjectName("editor")
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.preview.addWidget(self.text)
        result_layout.addWidget(self.preview, 1)
        self.detail = label("", "muted", True)
        result_layout.addWidget(self.detail)
        self.export_current = button("另存当前", self.save_output, "primary")
        self.export_batch = button("导出全部", self.save_batch)
        self.open_output = button("打开", self.open_file)
        self.plot_output = button("绘制表格", self.add_result)
        result_layout.addLayout(row(self.open_output, self.plot_output, None, self.export_batch, self.export_current))
        self.result_area.addWidget(result)
        split.addWidget(results)

        controls, right = panel(pad=10)
        controls.setMinimumWidth(316)
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.pages = QStackedWidget()
        self.plot = PlotOptions()
        self.stats = Statistics()
        self.convert = Conversion()
        self.expert = self.create_tools()
        for name, widget in (("绘图", self.plot), ("统计", self.stats), ("转换", self.convert), ("工具", self.expert)):
            self.tabs.addTab(name)
            self.pages.addWidget(scroll(widget))
        right.addWidget(self.tabs)
        right.addWidget(self.pages, 1)
        self.tabs.currentChanged.connect(self.pages.setCurrentIndex)
        self.tabs.currentChanged.connect(self.update_action)
        self.hint = label("", "muted", True)
        self.run_button = button("生成图像", self.start, "primary")
        self.review = button("查看参数", self.show_command)
        right.addWidget(self.hint)
        right.addLayout(row(self.review, self.run_button))
        split.addWidget(controls)
        split.setSizes([262, 624, 381])
        self.plot.mode.currentIndexChanged.connect(self.update_action)
        self.tool.currentIndexChanged.connect(self.update_action)
        self.stats.task.currentIndexChanged.connect(self.update_action)
        self.show_output()
        self.update_action()

    def create_tools(self):
        box = QWidget()
        layout = column(box, 4)
        self.tool = combo(NATIVE)
        self.tool_info = label("", "note", True)
        layout.addWidget(self.tool)
        layout.addWidget(self.tool_info)
        self.native_form = option_form(layout)
        self.native_args = edit("", "可选的原生参数")
        self.native_form.addRow("自定义", self.native_args)
        self.settings_file = edit("", "选择 .defaults 文件")
        self.settings_row = QWidget()
        self.settings_row.setLayout(row(self.settings_file, button("选择", self.browse_defaults)))
        self.native_form.addRow("设置  -p", self.settings_row)
        self.memory = QCheckBox("将整组数据载入内存  --buffer")
        self.order = checked_choices({"按列表顺序": "", "按编号交错  --sort": "sort",
                                      "交错并补齐  --sortpad": "sortpad"})
        self.native_form.addRow(self.memory)
        self.native_form.addRow("多帧顺序", self.order)
        self.tool.currentIndexChanged.connect(self.update_tool)
        self.update_tool()
        _, more = section(layout, "高级参数（可选）")
        more.addWidget(label("仅用于本机版本的附加选项，参数按任务分别保存。", "muted", True))
        self.arguments = {}
        for name, mode in (("绘图", "render"), ("统计", "statistics"), ("转换", "conversion")):
            self.arguments[mode] = edit("", name + "附加参数")
            more.addWidget(self.arguments[mode])
        layout.addStretch()
        return box

    def browse_defaults(self):
        name, _ = QFileDialog.getOpenFileName(self, "选择 SPLASH 设置", str(self.directory), "SPLASH (*.defaults)")
        if name:
            self.settings_file.setText(name)

    def update_tool(self):
        index = self.tool.currentIndex()
        raw = NATIVE[self.tool.currentText()] is None
        self.native_form.setRowVisible(self.native_args, raw)
        for widget in (self.settings_row, self.order, self.memory):
            self.native_form.setRowVisible(widget, index >= 5)
        if index < 5:
            text = "查看本机 SPLASH 提供的选项清单。可直接复制或保存。"
        else:
            text = "可导入已有的 .defaults 及配套配置。原生菜单在下方控制台交互，输入 q 退出。"
        self.tool_info.setText(text)

    def choose_format(self):
        formats = {"自动识别": "", "Phantom dump": "phantom", "ASCII / CSV / .ev 表格": "ascii"}
        try:
            executable = find_splash(self.splash_path.text())
            result = subprocess.run([str(executable), "--formats"], capture_output=True,
                                    text=True, errors="replace", timeout=4, check=True)
            for line in result.stdout.splitlines():
                flags, _, text = line.partition(":")
                if text and flags.strip().startswith("-"):
                    for name in re.findall(r"-(\w+)", flags):
                        if name not in ("phantom", "sphng", "ascii", "csv"):
                            formats[f"-{name}  ·  {text.strip()}"] = name
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.window.log(f"读取 SPLASH 格式列表失败 · {exc}")
        dialog = QDialog(self)
        dialog.setWindowTitle("输入格式  -f")
        dialog.resize(510, 445)
        layout = column(dialog, 15)
        layout.addWidget(label("切换算例目录时恢复自动识别。", "muted", True))
        choices = QListWidget()
        choices.addItems(list(formats))
        choices.setCurrentRow(next((i for i, fmt in enumerate(formats.values()) if fmt == self.format_override), 0))
        choices.itemDoubleClicked.connect(dialog.accept)
        layout.addWidget(choices)
        layout.addLayout(row(None, button("取消", dialog.reject), button("应用", dialog.accept, "primary")))
        if dialog.exec() == QDialog.Accepted:
            self.format_override = formats[choices.currentItem().text()]
            self.format_button.setText("格式 · " + (self.format_override or "自动"))
            self.selection_changed()

    def option_finder(self):
        p = self.plot
        c = self.convert
        spatial = p.mode.currentData() not in ("line", "scatter")
        axis_mode = "scatter" if spatial else None
        projection = None if p.mode.currentData() in ("movie", "slice", "projection") else "projection"
        # A shortcut only changes the mode needed to reveal the target control.
        choices = [
            ("输入格式", "-f / -ev / --formats", 0, None, None, self.format_button),
            ("输出单位与时间", "--code / --timeunits", 0, None, None, self.units),
            ("横轴", "-x", 0, axis_mode, None, p.x),
            ("纵轴", "-y", 0, axis_mode, None, p.y),
            ("投影与渲染量", "-r / -render", 0, "projection", None, p.field),
            ("切片坐标", "--xsec", 0, "slice", None, p.slice),
            ("多帧动画", "--movie / -dev mp4", 0, "movie", None, p.plane),
            ("三视图", "-multi", 0, "multi", None, p.field),
            ("全景图", "-360", 0, "panorama", None, p.field),
            ("图像格式", "-dev", 0, "projection" if p.mode.currentData() == "movie" else None, None, p.extension),
            ("坐标与色值范围", "limits / log", 0, None, p.range_toggle, p.range_toggle),
            ("等值线", "-cont", 0, projection, p.overlay_toggle, p.contour),
            ("矢量、速度场与流线", "-vec", 0, projection, p.overlay_toggle, p.vector),
            ("不透明度", "--kappa", 0, "projection", p.overlay_toggle, p.opacity),
            ("原点与粒子居中", "--origin / --cm / --dense", 0, None, p.camera_toggle, p.origin),
            ("围绕 sink 居中", "--sink", 0, None, p.camera_toggle, p.origin),
            ("双 sink 共转", "--corotate", 0, None, p.camera_toggle, p.origin),
            ("粒子跟踪与最高密度", "--track / maxdens", 0, None, p.camera_toggle, p.origin),
            ("旋转视角", "--anglex / --angley / --anglez", 0, None, p.camera_toggle, p.angles[0]),
            ("标题、图例、字号与线型", "titles / legend", 0, None, p.appearance_toggle, p.title),
            ("像素文件", "-o ascii / ppm / pfm", 0, "projection", p.extras_toggle, p.pixels),
            ("参考曲线", "-exact", 0, "line", p.extras_toggle, p.exact),
            ("导出粒子列", "--convert", 2, "csv", None, c.choice),
            ("网格插值和密度下限", "--grid / --npix / --periodic / --rhomin", 2, "grid", None, c.preset),
            ("自定义设置文件", "-p", 3, 5, None, self.settings_file),
            ("多帧读入内存", "--buffer", 3, 5, None, self.memory),
            ("多帧顺序", "--sort / --sortpad", 3, 5, None, self.order),
            ("本机命令帮助", "--help", 3, 0, None, self.tool),
        ]
        for index in range(self.stats.task.count()):
            mode = self.stats.task.itemData(index)
            flags = {"tracks": " --track", "massaboverho": " · levels"}.get(mode, "")
            choices.append((self.stats.task.itemText(index), "calc " + mode + flags,
                            1, index, None, self.stats.task))
        for grid, widget in enumerate((c.output, c.grid_format)):
            for index in range(widget.count()):
                choices.append((widget.itemText(index), "to " + widget.itemData(index),
                                2, (grid, index), None, widget))

        dialog = QDialog(self)
        dialog.setWindowTitle("查找 SPLASH 选项")
        dialog.resize(635, 490)
        layout = column(dialog, 14)
        search = edit("", "搜索中文功能或参数，例如 速度、--sink、grid")
        hits = QListWidget()
        layout.addWidget(search)
        layout.addWidget(hits, 1)
        tip = label("选择功能后跳转到对应控件。灰色项目需要先选择合适的输入数据。", "muted", True)
        layout.addWidget(tip)
        accept = button("前往设置", dialog.accept, "primary")
        layout.addLayout(row(None, button("关闭", dialog.reject), accept))

        def refresh():
            hits.clear()
            first = -1
            for i, (title, flag, tab, mode, toggle, widget) in enumerate(choices):
                text = f"{self.tabs.tabText(tab)}    {title}     {flag}"
                if not all(word in text.casefold() for word in search.text().casefold().split()):
                    continue
                hits.addItem(text)
                item = hits.item(hits.count() - 1)
                item.setData(Qt.UserRole, i)
                valid = self.tabs.isTabEnabled(tab)
                if tab == 0 and p.table:
                    valid = mode in (None, "line", "scatter") and toggle != p.camera_toggle and widget != self.units
                if not valid:
                    item.setFlags(Qt.NoItemFlags)
                elif first < 0:
                    first = hits.count() - 1
            hits.setCurrentRow(first)
            accept.setEnabled(first >= 0)

        search.textChanged.connect(refresh)
        search.returnPressed.connect(accept.click)
        hits.itemDoubleClicked.connect(dialog.accept)
        refresh()
        if dialog.exec() != QDialog.Accepted or hits.currentRow() < 0:
            return
        _, flag, tab, mode, toggle, widget = choices[hits.currentItem().data(Qt.UserRole)]
        if widget == self.format_button:
            self.choose_format()
            return
        self.tabs.setCurrentIndex(tab)
        if tab == 0:
            if mode:
                p.mode.setCurrentIndex(p.mode.findData(mode))
            if widget == p.origin:
                key = {"--sink": "sink", "--corotate": "corotate", "--track / maxdens": "track"}.get(flag)
                if key and p.origin.model().item(p.origin.findData(key)).isEnabled():
                    p.origin.setCurrentIndex(p.origin.findData(key))
        elif tab == 1:
            self.stats.task.setCurrentIndex(mode)
        elif tab == 2:
            if isinstance(mode, tuple):
                c.kind.setCurrentIndex(mode[0])
                widget.setCurrentIndex(mode[1])
            else:
                c.kind.setCurrentIndex(int(mode == "grid"))
                if mode == "csv":
                    c.output.setCurrentIndex(0)
                    c.choice.setCurrentIndex(1)
        else:
            self.tool.setCurrentIndex(mode)
        if toggle:
            toggle.setChecked(True)
        widget.setFocus()
        if widget != self.units:
            QTimer.singleShot(0, lambda: self.pages.widget(tab).ensureWidgetVisible(widget, 10, 65))

    def choose_installation(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("SPLASH 安装目录")
        dialog.resize(640, 170)
        body = column(dialog, 18)
        path = edit(self.splash_path.text(), "留空自动查找 Homebrew 安装")
        def browse():
            name = QFileDialog.getExistingDirectory(dialog, "选择安装目录", path.text() or "/opt/homebrew")
            if name:
                path.setText(name)
        body.addWidget(label("可选安装目录、bin 目录或 splash 程序路径。", "muted"))
        body.addLayout(row(path, button("浏览", browse)))
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("应用", QDialogButtonBox.AcceptRole)
        buttons.rejected.connect(dialog.reject)
        def apply():
            try:
                find_splash(path.text())
            except ValueError as exc:
                self.window.error(str(exc))
                return
            self.splash_path.setText(path.text())
            self.save_path()
            dialog.accept()
        buttons.accepted.connect(apply)
        body.addWidget(buttons)
        dialog.exec()

    def update_path(self):
        try:
            path = str(find_splash(self.splash_path.text()))
        except ValueError:
            path = "未找到可执行文件，请设置安装目录"
        self.path_label.setText(path)
        self.path_label.setToolTip(path)

    def save_path(self):
        self.update_path()
        if self.window.settings:
            self.window.settings.setValue("splash", self.splash_path.text().strip())
        self.probe()

    def units_changed(self):
        self.stats.code = self.units.currentData() == "code"
        self.stats.update_task()
        self.schedule_probe()

    def load(self, directory, headers):
        changed = directory != self.directory
        if changed:
            self.additional.clear()
            self.format_override = ""
            self.format_button.setText("格式 · 自动")
            self.filter.blockSignals(True)
            self.filter.clear()
            self.filter.blockSignals(False)
            self.kind.blockSignals(True)
            self.kind.setCurrentIndex(0)
            self.kind.blockSignals(False)
            self.result_tabs.setCurrentIndex(0)
            self.outputs.clear()
            self.result_tabs.setTabEnabled(1, False)
            self.input_format = None
        self.directory = directory
        self.sources = {directory / h["name"]: h for h in headers}
        for path in sorted(directory.iterdir()):
            if path.is_file() and not path.name.startswith(".") and path.suffix.lower() in TABLES:
                self.sources.setdefault(path, None)
        self.sources.update(self.additional)
        self.populate_inputs()

    def populate_inputs(self):
        filtered = []
        wanted = self.kind.currentText()
        for path, meta in self.sources.items():
            kind = meta["kind"] if meta else "表格"
            if (self.kind.currentIndex() and kind != wanted) or self.filter.text().casefold() not in path.name.casefold():
                continue
            filtered.append(path)
        self.inputs.blockSignals(True)
        self.inputs.clearContents()
        self.inputs.setRowCount(len(filtered))
        preferred = -1
        for i, path in enumerate(filtered):
            meta = self.sources[path]
            item = QTableWidgetItem(path.name)
            item.setToolTip(str(path))
            item.setData(Qt.UserRole, str(path))
            kind = meta["kind"] if meta else "表格"
            self.inputs.setItem(i, 0, item)
            time = QTableWidgetItem(f"{meta['time']:.5g}" if meta else "表格")
            time.setToolTip(kind)
            time.setTextAlignment(Qt.AlignCenter)
            self.inputs.setItem(i, 1, time)
            if meta and kind == "Full" and (not path.name.startswith("relax") or preferred < 0):
                preferred = i
        if filtered:
            self.select_items([i for i, p in enumerate(filtered) if p in self.selected]
                              or [max(0, preferred)])
        self.inputs.blockSignals(False)
        self.selection_changed()

    def select_items(self, indices):
        was_blocked = self.inputs.blockSignals(True)
        self.inputs.clearSelection()
        for i in indices:
            for j in range(self.inputs.columnCount()):
                self.inputs.item(i, j).setSelected(True)
        if indices:
            self.inputs.scrollToItem(self.inputs.item(indices[0], 0))
            QTimer.singleShot(0, self.reveal_selection)
        self.inputs.blockSignals(was_blocked)
        if not was_blocked:
            self.selection_changed()

    @staticmethod
    def prefix(path):
        return re.sub(r"_\d+(?:\.tmp)?$", "", path.name)

    def select_series(self):
        if not self.selected:
            self.input_summary.setText("先单击一帧，再选择同组。")
            return
        anchor = self.selected[0]
        meta = self.sources[anchor]
        indices = []
        for i in range(self.inputs.rowCount()):
            path = Path(self.inputs.item(i, 0).data(Qt.UserRole))
            header = self.sources[path]
            if (meta and header and meta["kind"] == header["kind"] and
                    self.prefix(anchor) == self.prefix(path) and
                    (path.suffix == ".tmp") == (anchor.suffix == ".tmp")):
                indices.append(i)
            elif not meta and not header and path.suffix == anchor.suffix:
                indices.append(i)
        self.select_items(indices)

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "添加 SPLASH 输入", str(self.directory))
        if paths:
            self.add_inputs(paths)

    def add_inputs(self, paths):
        added = []
        for name in paths:
            path = Path(name).resolve()
            try:
                self.additional[path] = dump_info(path)
            except (ValueError, OSError) as exc:
                self.window.log(f"{path.name} · {exc}")
                continue
            added.append(path)
        self.sources.update(self.additional)
        self.selected = added
        self.kind.setCurrentIndex(0)
        self.filter.clear()
        self.selected = added
        self.populate_inputs()

    def selection_changed(self):
        self.selected = [Path(self.inputs.item(i.row(), 0).data(Qt.UserRole))
                         for i in sorted(self.inputs.selectionModel().selectedRows(), key=lambda idx: idx.row())]
        self.count.setText(f"{len(self.selected)} / {self.inputs.rowCount()}")
        self.metadata = [self.sources[p] for p in self.selected if self.sources[p]]
        self.mixed = not self.format_override and 0 < len(self.metadata) < len(self.selected)
        table = self.format_override == "ascii" if self.format_override else not self.metadata
        if not self.mixed and self.selected:
            self.input_format = self.format_override or ("ascii" if table else "phantom")
            self.plot.set_input(table, self.metadata)
            self.units.setEnabled(self.input_format == "phantom")
            can_analyze = not table and len(self.metadata) == len(self.selected)
            if not can_analyze and self.tabs.currentIndex() in (1, 2):
                self.tabs.setCurrentIndex(0)
            self.tabs.setTabEnabled(1, can_analyze)
            self.tabs.setTabEnabled(2, not table)
        if any(h["kind"] == "Small" for h in self.metadata):
            message = "Small 帧缺少逐粒质量。双区定量分析请选 Full。"
        elif self.selected:
            message = "按住 ⌘ 或 Shift 多选。同组会选取同前缀、同类型的可见帧。"
        else:
            message = "请选择数据帧或 .ev 表格。"
        self.input_summary.setText(message)
        self.schedule_probe()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.reveal_selection)
        self.schedule_probe()

    def reveal_selection(self):
        selected = self.inputs.selectionModel().selectedRows()
        if selected:
            self.inputs.scrollTo(selected[0], QTableWidget.PositionAtCenter)

    def probe(self):
        self.column_cache.clear()
        self.probe_key = None
        self.schedule_probe()

    def schedule_probe(self):
        self.probe_timer.stop()
        key = None
        try:
            if not self.selected or self.mixed:
                raise ValueError("请选择同类输入，表格和 dump 可分别处理。")
            first = self.selected[0]
            file_stat = first.stat()
            key = (str(find_splash(self.splash_path.text())), first, file_stat.st_size, file_stat.st_mtime_ns, self.input_format,
                   self.units.currentData() if self.metadata else "")
        except (OSError, ValueError) as exc:
            self.column_status.setText(str(exc))
        if key != self.probe_key or not key:
            self.probe_key = key
            self.columns = {}
            self.plot.setEnabled(False)
            self.convert.setEnabled(False)
            self.field_table.setRowCount(0)
            if key:
                self.column_status.setText(f"正在识别 {first.name} 的数据列…")
        if key and self.isVisible() and not self.columns:
            if key in self.column_cache:
                self.accept_columns(key, self.column_cache[key])
            else:
                self.probe_timer.start()
        self.update_action()

    def start_probe(self):
        if self.probe_process or not self.probe_key or not self.isVisible():
            return
        key = self.probe_key
        try:
            config = self.input_config()
            config.update(operation="columns", paths=config["paths"][:1])
            job = self.prepare_job(config)
        except (OSError, ValueError) as exc:
            self.column_status.setText(str(exc))
            self.update_action()
            return
        process = QProcess(self)
        self.probe_process = process
        process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)

        def done(code, _status):
            self.probe_process = None
            process.deleteLater()
            try:
                if key != self.probe_key:
                    self.schedule_probe()
                    return
                if code:
                    raise ValueError(self.failure_message(job))
                fields = json.loads((job / "manifest.json").read_text())["columns"]
                self.accept_columns(key, {int(i): name for i, name in fields.items()})
            except (OSError, ValueError, KeyError) as exc:
                self.column_status.setText(f"无法读取数据列，请核对输入格式或安装目录。\n{str(exc).splitlines()[0]}")
                self.window.log(f"SPLASH · {exc}")
                self.update_action()
            finally:
                shutil.rmtree(job, ignore_errors=True)

        process.finished.connect(done)
        process.errorOccurred.connect(lambda code: done(1, None) if code == QProcess.FailedToStart else None)
        process.start(sys.executable, [RUNNER, str(job)])

    def close_probe(self):
        self.probe_timer.stop()
        proc = self.probe_process
        if proc and proc.processId():
            try:
                os.killpg(proc.processId(), signal.SIGTERM)
            except ProcessLookupError:
                proc.kill()
            proc.waitForFinished(1000)

    def accept_columns(self, key, fields):
        self.column_cache[key] = fields
        self.columns = fields
        self.plot.setEnabled(True)
        self.convert.setEnabled(True)
        self.reveal_selection()
        self.plot.set_columns(fields)
        self.convert.set_columns(fields)
        self.column_status.setText(f"{key[1].name} · {len(fields)} 列，双击可用于绘图。")
        self.field_table.setRowCount(len(fields))
        for i, (index, name) in enumerate(fields.items()):
            item = QTableWidgetItem(column_text(index, name))
            item.setData(Qt.UserRole, index)
            self.field_table.setItem(i, 0, item)
            quantity = "设为渲染量" if not self.plot.table and self.plot.field.findData(index) >= 0 else "设为 Y 轴"
            action = button(quantity, lambda checked=False, index=i: self.choose_quantity(index, 1))
            action.setObjectName("splashColumn")
            self.field_table.setCellWidget(i, 1, action)
        self.update_action()

    def choose_quantity(self, i, _j):
        index = self.field_table.item(i, 0).data(Qt.UserRole)
        self.tabs.setCurrentIndex(0)
        pos = self.plot.field.findData(index)
        if pos >= 0 and not self.plot.table:
            self.plot.mode.setCurrentIndex(0)
            self.plot.field.setCurrentIndex(pos)
        else:
            self.plot.mode.setCurrentIndex(self.plot.mode.findData("line" if self.plot.table else "scatter"))
            self.plot.y.setCurrentIndex(self.plot.y.findData(index))
            if self.plot.x.currentData() == index:
                self.plot.x.setCurrentIndex(1 if self.plot.y.currentIndex() == 0 else 0)

    def input_config(self):
        unit = self.units.currentData() if self.input_format == "phantom" else ""
        return dict(paths=[str(p) for p in self.selected],
                    executable=str(find_splash(self.splash_path.text())), format=self.input_format or "auto",
                    code=unit == "code", time_unit="" if unit == "code" else unit)

    def update_action(self):
        tab = self.tabs.currentIndex()
        count = len(self.selected)
        help_only = tab == 3 and self.tool.currentIndex() < 5
        enabled = help_only or bool(count and not self.mixed and (tab == 3 or self.columns))
        reason = ""
        if not help_only:
            if not count:
                reason = "请选择输入文件。"
            elif self.mixed:
                reason = "请选择同类文件，可先按类型筛选。"
            elif not self.columns and tab != 3:
                reason = self.column_status.text().splitlines()[0][:68]
            elif tab == 0 and self.plot.mode.currentData() == "movie" and count < 2:
                reason = "动画需要多帧，点「选中同组」即可。"
                enabled = False
            elif tab == 1 and self.stats.task.currentData() in ("ratio", "minus", "plus") and count != 2:
                reason = "请按住 ⌘ 选择两帧。"
                enabled = False
        plot = self.plot.mode.currentData()
        draw = "合成 MP4" if plot == "movie" else (f"批量生成 {count} 张图" if count > 1 else "生成图像")
        self.run_button.setText([draw, "计算统计量", "执行转换", "查看选项" if help_only else "启动 SPLASH"][tab])
        self.hint.setText(reason)
        self.hint.setVisible(bool(reason))
        self.review.setEnabled(enabled)
        self.run_button.setEnabled(enabled)

    def config(self):
        tab = self.tabs.currentIndex()
        config = self.input_config()
        if tab == 3 and self.tool.currentIndex() < 5:
            return dict(config, operation="help", paths=[], extra=NATIVE[self.tool.currentText()])
        if not self.selected or self.mixed:
            raise ValueError("请先选择同一类型的数据。")
        if tab == 3:
            args = NATIVE[self.tool.currentText()]
            args = shlex.split(self.native_args.text()) if args is None else list(args)
            settings = []
            if self.settings_file.text().strip():
                path = Path(self.settings_file.text()).expanduser().resolve()
                if not path.is_file() or path.suffix != ".defaults":
                    raise ValueError("请选择有效的 SPLASH .defaults 文件。")
                settings = [str(path.with_suffix(ext)) for ext in (".defaults", ".limits", ".units", ".legend", ".titles")
                            if path.with_suffix(ext).is_file()]
                args += ["-p", path.stem]
            return dict(config, operation="native", extra=args, settings=settings,
                        buffer=self.memory.isChecked(), order=self.order.currentData())
        if not self.columns:
            raise ValueError("请等待 SPLASH 数据列读取完成。")
        if tab == 0:
            config.update(operation="render", **self.plot.config(self.selected))
        elif tab == 1:
            config.update(operation="process", **self.stats.config(self.metadata))
        else:
            config.update(operation="process", **self.convert.config())
        if len(self.metadata) > 1 and (tab == 1 or config.get("selected") or config["mode"] == "movie"):
            first = self.metadata[0]
            if any(h["kind"] != first["kind"] or h["fields"] != first["fields"] for h in self.metadata):
                raise ValueError("所选数据帧的列结构不同，请按 Full、Small 或文件前缀筛选同组帧。")
        config["extra"] = shlex.split(self.arguments[["render", "statistics", "conversion"][tab]].text())
        return config

    def show_command(self):
        try:
            config = self.config()
        except (ValueError, OSError) as exc:
            self.window.error(str(exc))
            return
        names = [Path(p).name for p in config["paths"]]
        operation = config["operation"]
        lines = []
        if operation == "render":
            if config["mode"] != "movie":
                names = names[:1]
            indices = {k: config[k] for k in ("x", "y", "field", "contour", "vector") if config.get(k)}
            outfile = f"001-{Path(names[0]).stem}.{config['extension']}"
            commands = [[*render_flags(config, indices), "-dev", outfile, *names]]
            lines.append("样式、坐标范围由 Studio 在临时目录写入 SPLASH 配置。批量绘图以下列首帧为例。")
        elif operation == "process":
            commands = processing_commands(config, names)
            if config.get("levels"):
                lines.append("massaboverho.levels  " + "  ".join(map(str, config["levels"])))
        elif operation == "help":
            commands = [config["extra"]]
        else:
            commands = [[*common_flags(config), *config["extra"], *names]]
        preview = "\n".join(shlex.join([config["executable"], *cmd]) for cmd in commands)
        dialog = QDialog(self)
        dialog.setWindowTitle("SPLASH 参数预览")
        dialog.resize(670, 270)
        body = column(dialog, 14)
        if lines:
            body.addWidget(label("\n".join(lines), "muted", True))
        text = QPlainTextEdit(preview)
        text.setReadOnly(True)
        body.addWidget(text)
        body.addLayout(row(None, button("复制", lambda: QApplication.clipboard().setText(preview)),
                           button("关闭", dialog.accept)))
        dialog.exec()

    def prepare_job(self, config):
        job = Path(mkdtemp(prefix="job-", dir=self.session.name))
        (job / "config.json").write_text(json.dumps(config))
        return job

    @staticmethod
    def failure_message(job):
        file = job / "error.txt"
        return file.read_text()[:600] if file.is_file() else "任务已中止，请查看控制台。"

    def start(self):
        if self.window.busy():
            return
        try:
            config = self.config()
            job = self.prepare_job(config)
        except (OSError, ValueError) as exc:
            self.window.error(str(exc))
            return

        def finished(success):
            try:
                if not success:
                    self.hint.setText(self.failure_message(job))
                    self.hint.show()
                    shutil.rmtree(job, ignore_errors=True)
                    return
                manifest = json.loads((job / "manifest.json").read_text())
                if manifest["entries"]:
                    self.load_results(job / "results", manifest["entries"])
                else:
                    shutil.rmtree(job, ignore_errors=True)
            except (OSError, ValueError, KeyError) as exc:
                self.window.error(str(exc))

        self.hint.hide()
        self.window.launch([sys.executable, "-u", RUNNER, str(job)], self.directory,
                           finished, title="SPLASH · " + self.run_button.text(),
                           interactive=config["operation"] == "native")

    def load_results(self, folder, entries):
        self.result_tabs.setTabEnabled(1, True)
        self.result_tabs.setCurrentIndex(1)
        self.outputs.blockSignals(True)
        self.outputs.clear()
        for entry in entries:
            self.outputs.addItem(entry["file"], (folder, entry))
        self.outputs.blockSignals(False)
        self.outputs.setCurrentIndex(0)
        self.show_output()
        self.window.log(f"SPLASH · {len(entries)} 个结果，可在预览区保存")

    def show_output(self):
        item = self.outputs.currentData()
        self.prev.setEnabled(self.outputs.currentIndex() > 0)
        self.next.setEnabled(0 <= self.outputs.currentIndex() < self.outputs.count() - 1)
        for widget in (self.prev, self.next):
            widget.setVisible(self.outputs.count() > 1)
        self.image = QPixmap()
        for widget in (self.export_current, self.export_batch, self.open_output):
            widget.setEnabled(bool(item))
        self.plot_output.setEnabled(False)
        if not item:
            return
        directory, entry = item
        path = directory / entry["file"]
        self.detail.setText(f"{path.name}  ·  {path.stat().st_size:,} B")
        if entry["preview"]:
            self.image = QPixmap.fromImage(QImageReader(str(directory / entry["preview"])).read())
        if not self.image.isNull():
            self.preview.setCurrentWidget(self.canvas)
            self.update_preview_size()
        elif path.suffix.lower() in TABLES:
            with path.open("rb") as stream:
                text = stream.read(48_000).decode("utf-8", errors="replace").replace("\0", "")
            self.text.setPlainText(text)
            self.preview.setCurrentWidget(self.text)
            self.plot_output.setEnabled(path.suffix.lower() != ".txt")
        else:
            self.preview.setCurrentWidget(self.canvas)
            self.canvas.clear()
            self.canvas.setText("点击「打开」查看此文件，或保存到算例目录。")

    def eventFilter(self, obj, event):
        if obj is self.canvas and event.type() == QEvent.Resize:
            self.update_preview_size()
        return super().eventFilter(obj, event)

    def update_preview_size(self):
        size = self.canvas.contentsRect().size()
        if not self.image.isNull() and not size.isEmpty():
            self.canvas.setPixmap(self.image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def current_result(self):
        directory, entry = self.outputs.currentData()
        return directory / entry["file"]

    def add_result(self):
        self.format_override = ""
        self.format_button.setText("格式 · 自动")
        self.add_inputs([str(self.current_result())])
        self.plot.mode.setCurrentText("曲线")
        self.tabs.setCurrentIndex(0)
        self.result_tabs.setCurrentIndex(0)

    def open_file(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_result()))):
            self.window.error("系统没有可打开该输出的应用。")

    def save_output(self):
        path = self.current_result()
        chosen, _ = QFileDialog.getSaveFileName(self, "保存 SPLASH 结果", str(self.directory / path.name),
                                                 options=QFileDialog.DontConfirmOverwrite)
        if not chosen:
            return
        output = Path(chosen)
        if output.suffix.lower() != path.suffix.lower():
            output = output.with_name(output.name + path.suffix)
        if output.exists() and QMessageBox.question(
                self, "替换文件", f"覆盖已有的 {output.name}？") != QMessageBox.Yes:
            return
        try:
            shutil.copy2(path, output)
            self.window.log(f"已保存 {output}")
        except OSError as exc:
            self.window.error(str(exc))

    def save_batch(self):
        target = QFileDialog.getExistingDirectory(self, "选择结果导出目录", str(self.directory))
        if target:
            try:
                folder = Path(mkdtemp(prefix="splash-", dir=target))
                for index in range(self.outputs.count()):
                    source, entry = self.outputs.itemData(index)
                    shutil.copy2(source / entry["file"], folder / entry["file"])
                self.window.log(f"已导出 {self.outputs.count()} 个结果 · {folder}")
            except OSError as exc:
                self.window.error(str(exc))
