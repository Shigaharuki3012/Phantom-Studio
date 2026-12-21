"""Publication figure canvas and per-plot styling."""
import csv
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QDoubleSpinBox, QFileDialog, QTabBar, QWidget, QSizePolicy,
    QAbstractItemView, QHeaderView, QStackedWidget, QTableWidget, QTableWidgetItem,
)
from PySide6.QtGui import QColor
import numpy as np
import matplotlib as mpl
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT

from model import number
from widgets import button, column, combo, edit, form, label, panel, row, scroll, spin

mpl.rcParams.update({"font.family": ["DejaVu Sans", "STHeiti"], "pdf.fonttype": 42,
                     "svg.fonttype": "none", "mathtext.fontset": "stix", "axes.unicode_minus": True})
PLOTS = {
    "energy": ("能量分布", r"Specific orbital energy $\epsilon$  [erg g$^{-1}$]",
               r"$\mathrm{d}M/\mathrm{d}\epsilon$  [$M_\odot$ / (erg g$^{-1}$)]"),
    "fallback": ("回落率", r"Return time  [days]", r"Fallback rate  [$M_\odot$ yr$^{-1}$]"),
    "density": ("密度剖面", r"Radius  [$R_\odot$]", r"Density  [g cm$^{-3}$]"),
    "image": ("粒子投影", "", ""),
    "sinks": ("Sink 快照", "", ""),
    "sink_mass": ("Sink 总质量", "Time [days]", r"Sink mass [$M_\odot$]"),
    "sink_accreted": ("Sink 吸积", "Time [days]", r"Cumulative accreted mass [$M_\odot$]"),
    "sink_count": ("Sink 数量", "Time [days]", "Sink count"),
}
LOCATIONS = {"自动": "best", "右上": "upper right", "左上": "upper left", "左下": "lower left",
             "右下": "lower right", "居中": "center", "隐藏": None}
COLORS = ["#007f83", "#d46639"]
STROKES = {"实线": "-", "虚线": "--", "点划线": "-.", "点线": ":"}


class Plot(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.info = None
        self.key = ""
        self.styles = {}
        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        for title, _, _ in PLOTS.values():
            self.tabs.addTab(title)
        self.tabs.currentChanged.connect(self.switch)
        self.fig = Figure(figsize=(7.5, 4.8), layout="constrained", facecolor="white")
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view = QStackedWidget()
        self.view.addWidget(self.canvas)
        self.sink_table = QTableWidget()
        self.sink_table.setSortingEnabled(True)
        self.sink_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.sink_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.sink_table.verticalHeader().hide()
        self.sink_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.view.addWidget(self.sink_table)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        self.toolbar.hide()
        self.zoom = button("框选放大", self.toggle_zoom)
        self.zoom.setCheckable(True)
        self.export = button("导出图形", self.export_plot, "primary")
        self.csv = button("CSV", self.export_data)
        self.heading = label("", "kicker")
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status = label("", "muted", True)
        self.home = button("还原", self.render)
        self.zoom.setFixedWidth(92)
        self.home.setFixedWidth(60)
        self.inspector = self.build_inspector()
        layout = column(self, 0, 6)
        layout.addLayout(row(self.tabs, None, self.csv, self.export))
        tools = row(self.heading, self.zoom, self.home)
        tools.setStretch(0, 1)
        layout.addLayout(tools)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.status)
        self.clear("选择一个 dump，运行分析后在这里查看结果。")

    def toggle_zoom(self):
        self.toolbar.zoom()

    def build_inspector(self):
        area, layout = panel("", 1)
        layout.setSpacing(7)
        self.title = edit("", "可选标题")
        self.xlabel, self.ylabel = edit(), edit()
        self.xmin, self.xmax, self.ymin, self.ymax = [edit("", hint) for hint in ["下限", "上限"] * 2]
        self.xlog = QCheckBox("X 对数")
        self.ylog = QCheckBox("Y 对数")
        self.grid = QCheckBox("网格")
        settings = form()
        settings.addRow("标题", self.title)
        settings.addRow("X 轴", self.xlabel)
        settings.addRow("Y 轴", self.ylabel)
        settings.addRow("X 范围", row(self.xmin, self.xmax))
        settings.addRow("Y 范围", row(self.ymin, self.ymax))
        layout.addLayout(settings)
        layout.addLayout(row(self.xlog, self.ylog, self.grid))
        self.line_widgets = QWidget()
        line_layout = column(self.line_widgets)
        line_layout.setSpacing(6)
        self.legend = combo(list(LOCATIONS))
        self.lines = []
        for index in range(2):
            color = button(" ")
            color.setFixedWidth(30)
            color.clicked.connect(lambda checked=False, i=index: self.pick_color(i))
            name = edit()
            style = combo(list(STROKES))
            style.setFixedWidth(78)
            group = QWidget()
            group.setLayout(row(color, name, style))
            self.lines.append((group, color, name, style))
            line_layout.addWidget(group)
        line_layout.addLayout(row(label("图例位置"), self.legend))
        self.refs = QCheckBox("参考斜率   −5/3  和  −9/4")
        line_layout.addWidget(self.refs)
        layout.addWidget(self.line_widgets)
        self.cmap = combo(["magma", "viridis", "inferno", "cividis", "plasma", "turbo"])
        self.image_widgets = QWidget()
        image_options = column(self.image_widgets)
        self.equal = QCheckBox("等比例坐标")
        self.image_scale = combo(["对数", "线性", "对称对数"])
        self.image_interp = combo(["双线性", "最近邻", "双立方"])
        self.show_colorbar = QCheckBox("显示色标")
        self.show_sinks = QCheckBox("标记 Sink")
        self.vmin, self.vmax = edit("", "颜色下限"), edit("", "颜色上限")
        image_options.addLayout(row(self.cmap, self.equal))
        image_options.addLayout(row(self.image_scale, self.image_interp))
        image_options.addLayout(row(self.vmin, self.vmax))
        image_options.addLayout(row(self.show_colorbar, self.show_sinks))
        layout.addWidget(self.image_widgets)
        self.size = spin(11, 6, 28)
        self.weight = QDoubleSpinBox()
        self.weight.setRange(0.1, 8)
        self.weight.setSingleStep(0.1)
        self.weight.setDecimals(1)
        self.dpi = spin(300, 72, 1200)
        self.transparent = QCheckBox("透明背景")
        layout.addLayout(row(label("字号"), self.size, label("线宽"), self.weight))
        layout.addLayout(row(label("DPI"), self.dpi, self.transparent))
        layout.addLayout(row(button("恢复默认", self.reset), button("应用样式", self.render, "primary")))
        layout.addStretch()
        self.fields = [self.title, self.xlabel, self.ylabel, self.xmin, self.xmax, self.ymin, self.ymax]
        for widget in self.fields:
            widget.returnPressed.connect(self.render)
        return scroll(area)

    def pick_color(self, index):
        selected = QColorDialog.getColor(QColor(self.colors[index]), self, "曲线颜色")
        if selected.isValid():
            self.colors[index] = selected.name()
            self.show_colors()
            self.render()

    def show_colors(self):
        for color, (_, btn, _, _) in zip(self.colors, self.lines):
            btn.setStyleSheet(f"background: {color}; border: 0;")

    def clear(self, message):
        self.info = None
        self.arrays = {}
        self.key = ""
        self.heading.setText("分析结果")
        self.status.clear()
        self.fig.clear()
        self.view.setCurrentWidget(self.canvas)
        self.fig.text(.5, .5, message, va="center", ha="center", fontsize=12, color="#597487")
        for widget in (self.inspector, self.tabs, self.csv, self.export, self.zoom, self.home):
            widget.setEnabled(False)
        self.canvas.draw_idle()

    def load(self, info, arrays):
        previous = self.key
        render_only = info["config"].get("mode") == "render"
        same_frame = (self.info and info["config"]["file"] == self.info["config"]["file"]
                      and info.get("mtime") == self.info.get("mtime"))
        if render_only and same_frame:
            info = {**self.info, "image": info["image"],
                    "config": {**self.info["config"], "plane": info["config"]["plane"]}}
            arrays = {**self.arrays, **arrays}
            self.styles.pop("image", None)
        else:
            self.styles.clear()
        self.info, self.arrays = info, arrays
        self.key = ""
        available = list(info["series"])
        if "image" in arrays:
            available.append("image")
        if info.get("sinks"):
            available.append("sinks")
        if not available:
            self.clear("没有可以显示的结果，请查看控制台。")
            return
        self.tabs.blockSignals(True)
        for index, key in enumerate(PLOTS):
            self.tabs.setTabVisible(index, key in available)
        preferred = None
        if render_only:
            preferred = "image"
        elif info["config"]["physics"] == "sink":
            preferred = "sinks"
        selected = preferred if preferred in available else previous
        if selected not in available:
            selected = next(k for k in PLOTS if k in available)
        self.tabs.setCurrentIndex(list(PLOTS).index(selected))
        self.tabs.blockSignals(False)
        for widget in (self.inspector, self.tabs, self.csv, self.export, self.zoom, self.home):
            widget.setEnabled(True)
        self.heading.setText(f"{info['name']}   /   t = {info['time']:.7g} code")
        self.heading.setToolTip(info["config"]["file"])
        self.switch(self.tabs.currentIndex())

    def switch(self, index):
        if self.info is None or index < 0:
            return
        if self.key and self.key != "sinks":
            self.styles[self.key] = self.get_style()
        self.key = list(PLOTS)[index]
        table = self.key == "sinks"
        for widget in (self.inspector, self.export, self.zoom, self.home):
            widget.setEnabled(not table)
        self.view.setCurrentWidget(self.sink_table if table else self.canvas)
        if table:
            self.populate_sinks()
            return
        self.reset(self.styles.get(self.key))

    def populate_sinks(self):
        data = self.info["sinks"]
        table = self.sink_table
        table.setSortingEnabled(False)
        table.clear()
        table.setColumnCount(len(data["headers"]))
        table.setHorizontalHeaderLabels(data["headers"])
        table.setRowCount(len(data["rows"]))
        for i, values in enumerate(data["rows"]):
            for j, value in enumerate(values):
                item = QTableWidgetItem()
                item.setData(Qt.DisplayRole, value if value is not None else "—")
                table.setItem(i, j, item)
        table.setSortingEnabled(True)
        self.status.setText(f"{len(data['rows'])} 个 sink · 行号对应当前 dump。")

    def get_style(self):
        return dict(text=[w.text() for w in self.fields], colors=self.colors.copy(),
                    equal=self.equal.isChecked(), vmin=self.vmin.text(), vmax=self.vmax.text(),
                    image_scale=self.image_scale.currentIndex(), image_interp=self.image_interp.currentIndex(),
                    colorbar=self.show_colorbar.isChecked(), sinks=self.show_sinks.isChecked(),
                    names=[w.text() for _, _, w, _ in self.lines],
                    strokes=[w.currentIndex() for _, _, _, w in self.lines],
                    legend=self.legend.currentIndex(), refs=self.refs.isChecked(),
                    xlog=self.xlog.isChecked(), ylog=self.ylog.isChecked(), grid=self.grid.isChecked(),
                    size=self.size.value(), weight=self.weight.value(), cmap=self.cmap.currentIndex())

    def reset(self, style=None):
        if self.info is None or self.key == "sinks":
            return
        style = style or {}
        image = self.key == "image"
        _, xlabel, ylabel = PLOTS[self.key]
        if image:
            xlabel, ylabel = [s + r"  [$R_\odot$]" for s in self.info["config"]["plane"]]
        for field, value in zip(self.fields, style.get("text", ["", xlabel, ylabel, "", "", "", ""])):
            field.setText(value)
            field.setCursorPosition(0)
        self.colors = style.get("colors", COLORS.copy())
        self.show_colors()
        names = self.info["series"].get(self.key, [])
        for i, (group, _, name, stroke) in enumerate(self.lines):
            group.setVisible(i < len(names))
            name.setText(style.get("names", names)[i] if i < len(names) else "")
            stroke.setCurrentIndex(style.get("strokes", [0, 0])[i])
        self.legend.setCurrentIndex(style.get("legend", 0))
        self.refs.setVisible(self.key == "fallback")
        self.refs.setChecked(style.get("refs", True))
        self.size.setValue(style.get("size", 11))
        self.weight.setValue(style.get("weight", 2.0))
        self.image_widgets.setVisible(image)
        self.equal.setChecked(style.get("equal", True))
        self.vmin.setText(style.get("vmin", ""))
        self.vmax.setText(style.get("vmax", ""))
        self.cmap.setCurrentIndex(style.get("cmap", 0))
        if image:
            preset = {"log": 0, "linear": 1, "symlog": 2}[self.info.get("image", {}).get("scale", "log")]
            self.image_scale.setCurrentIndex(style.get("image_scale", preset))
            self.image_interp.setCurrentIndex(style.get("image_interp", 0))
            self.show_colorbar.setChecked(style.get("colorbar", True))
            self.show_sinks.setEnabled("projected_sinks" in self.arrays)
            self.show_sinks.setChecked(style.get("sinks", True))
        self.line_widgets.setVisible(not image)
        self.grid.setChecked(style.get("grid", not image))
        self.xlog.setChecked(style.get("xlog", self.key == "fallback"))
        self.ylog.setChecked(style.get("ylog", self.key in ("density", "fallback")))
        for widget in (self.xlog, self.ylog, self.weight):
            widget.setEnabled(not image)
        self.render()

    def annotate(self):
        if self.key == "image":
            image = self.info.get("image", {})
            text = "Sarracen SPH · " + ("沿视线投影" if image.get("column", True) else "截面")
        elif self.key.startswith("sink_"):
            text = "同一文件前缀的 Full dump · 统计各帧的 sink 总量"
        elif self.key == "density":
            text = "球壳质量 / 体积 · 以高密度气体为中心"
        else:
            data = self.info["summary"]
            text = "  ·  ".join(f"{name}  {mass:.4g} / {ret:.4g} M☉" for name, mass, ret, _ in data)
            text = "选中 / 负能质量    " + text
            if self.key == "fallback":
                text += "\n开普勒周期预测，时间从近心点算起。"
        self.status.setText(text)

    def render(self):
        if self.info is None or self.key == "sinks":
            return False
        try:
            self.draw()
            return True
        except (ValueError, OverflowError, RuntimeError) as exc:
            self.window.log(f"绘图失败 · {exc}")
            self.status.setText(f"请检查图形参数 · {exc}")
            return False

    def draw(self):
        limits = []
        for axis, low, high, log in (("X", self.xmin, self.xmax, self.xlog),
                                     ("Y", self.ymin, self.ymax, self.ylog)):
            lo, hi = [number(w.text()) if w.text().strip() else None for w in (low, high)]
            if lo is not None and hi is not None and lo >= hi:
                raise ValueError(f"{axis} 轴上限应大于下限")
            if log.isChecked() and any(v is not None and v <= 0 for v in (lo, hi)):
                raise ValueError(f"{axis} 对数轴应为正值")
            limits.append((lo, hi))
        if self.zoom.isChecked():
            self.zoom.click()
        self.toolbar.update()
        self.fig.clear()
        ax = self.fig.subplots()
        self.axes = ax
        size = self.size.value()
        if self.key == "image":
            self.draw_image(ax, size)
        else:
            if self.xlog.isChecked():
                ax.set_xscale("log")
            if self.ylog.isChecked():
                ax.set_yscale("log")
            for i, _ in enumerate(self.info["series"][self.key]):
                _, _, name, stroke = self.lines[i]
                x, y = self.arrays[f"{self.key}_{i}"].T
                if self.xlog.isChecked() and np.any(x <= 0):
                    self.window.log("X 对数轴只显示正值。")
                ax.plot(x, y, label=name.text(), color=self.colors[i],
                        marker="o" if self.key.startswith("sink_") else None,
                        lw=self.weight.value(), ls=STROKES[stroke.currentText()])
            if self.key == "fallback" and self.refs.isChecked():
                t, rate = self.arrays["fallback_0"].T
                indices = np.flatnonzero(rate > 0)
                if len(indices):
                    mid = indices[len(indices) // 2]
                    for exponent, ls, title in [(5 / 3, "--", r"$t^{-5/3}$"), (9 / 4, ":", r"$t^{-9/4}$")]:
                        ax.plot(t, rate[mid] * (t / t[mid])**(-exponent), ls=ls,
                                color="#667589", lw=1.2, label=title)
            if self.key == "energy" and not self.xlog.isChecked() and ax.get_xlim()[0] < 0 < ax.get_xlim()[1]:
                ax.axvline(0, color="#788b99", lw=.85, ls="--", zorder=0)
            loc = LOCATIONS[self.legend.currentText()]
            if loc and ax.get_legend_handles_labels()[0]:
                legend = ax.legend(loc=loc, frameon=False, fontsize=size)
                legend.set_draggable(True)
        ax.set_axisbelow(True)
        if self.grid.isChecked():
            ax.grid(color="#95a9bd", alpha=.22, lw=.75)
        for spine in ax.spines.values():
            spine.set_color("#5d7282")
        ax.tick_params(axis="both", which="both", direction="in", top=True, right=True,
                       colors="#24374a", labelsize=size - 1, pad=6)
        ax.set_xlabel(self.xlabel.text(), fontsize=size + 1, labelpad=7)
        ax.set_ylabel(self.ylabel.text(), fontsize=size + 1, labelpad=7)
        ax.set_title(self.title.text(), fontsize=size + 2, pad=10)
        for (lo, hi), setter, getter in zip(limits, (ax.set_xlim, ax.set_ylim), (ax.get_xlim, ax.get_ylim)):
            if (lo if lo is not None else getter()[0]) >= (hi if hi is not None else getter()[1]):
                raise ValueError("请检查坐标范围")
            setter(lo, hi)
        self.canvas.draw()
        self.last_drawn = self.get_style()
        self.annotate()

    def draw_image(self, ax, size):
        image = self.arrays["image"]
        scale = self.image_scale.currentText()
        low = number(self.vmin.text()) if self.vmin.text().strip() else None
        high = number(self.vmax.text()) if self.vmax.text().strip() else None
        valid = image[np.isfinite(image)]
        if scale == "对数":
            valid = valid[valid > 0]
            if not valid.size:
                self.window.log("渲染结果没有正值，当前使用线性色标。")
                self.image_scale.setCurrentIndex(1)
                scale = "线性"
                valid = image[np.isfinite(image)]
        if not valid.size:
            raise ValueError("没有可绘制的值，请检查渲染边界或截面位置")
        high = float(valid.max()) if high is None else high
        if low is None:
            low = float(valid.min())
            if scale == "对数":
                low = max(low, high * 1e-5)
        if low > high or (scale == "对数" and min(low, high) <= 0):
            raise ValueError("请核对颜色范围，对数色标上下限应为正值")
        if low == high:
            margin = abs(high) * .01 or 1.
            low -= margin
            high += margin
        if scale == "线性":
            norm = mpl.colors.Normalize(vmin=low, vmax=high)
        elif scale == "对称对数":
            threshold = max(abs(low), abs(high)) * 1e-3 or 1.
            norm = mpl.colors.SymLogNorm(threshold, vmin=low, vmax=high)
        else:
            norm = mpl.colors.LogNorm(vmin=low, vmax=high)
            image = np.ma.masked_less_equal(image, 0)
        cmap = mpl.colormaps[self.cmap.currentText()]
        extent = self.arrays["extent"]
        interpolation = ["bilinear", "nearest", "bicubic"][self.image_interp.currentIndex()]
        surface = ax.imshow(np.ma.masked_invalid(image), extent=extent,
                            origin="lower", norm=norm, cmap=cmap, interpolation=interpolation,
                            aspect="equal" if self.equal.isChecked() else "auto")
        ax.set_facecolor(cmap(0.0))
        if self.show_colorbar.isChecked():
            bar = self.fig.colorbar(surface, ax=ax, pad=.02, fraction=.05, panchor=False)
            bar.ax.tick_params(labelsize=size - 1)
            bar.set_label(self.info.get("image", {}).get("label", ""), fontsize=size)
        if self.show_sinks.isChecked() and "projected_sinks" in self.arrays:
            for i, (x, y) in enumerate(self.arrays["projected_sinks"], 1):
                if extent[0] <= x <= extent[1] and extent[2] <= y <= extent[3]:
                    ax.scatter(x, y, marker="o", s=33, facecolors="none", edgecolors="white", zorder=4)
                    ax.annotate(f"S{i}", (x, y), xytext=(5, 5), textcoords="offset points",
                                color="white", fontsize=size)

    def export_plot(self):
        if self.get_style() != getattr(self, "last_drawn", None) and not self.render():
            return
        base = self.window.directory / f"{self.info['name']}_{self.key}"
        filename, selected = QFileDialog.getSaveFileName(
            self, "导出科研图", str(base), "PDF (*.pdf);;PNG (*.png);;SVG (*.svg)")
        if not filename:
            return
        ext = selected.split("*.")[-1].rstrip(")")
        if Path(filename).suffix.lower() not in (".pdf", ".png", ".svg"):
            filename += "." + ext
            if Path(filename).exists():
                self.window.error("目标文件已存在，请重新选择文件名。")
                return
        try:
            self.fig.savefig(filename, dpi=self.dpi.value(), bbox_inches="tight",
                             transparent=self.transparent.isChecked())
            self.window.log(f"已保存 {filename}")
        except (OSError, ValueError, RuntimeError) as exc:
            self.window.error(str(exc))

    def export_data(self):
        base = self.window.directory / f"{self.info['name']}_{self.key}.csv"
        filename, _ = QFileDialog.getSaveFileName(self, "导出当前数据", str(base), "CSV (*.csv)")
        if not filename:
            return
        try:
            with open(filename, "w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                if self.key == "image":
                    a, b = self.info["config"]["plane"]
                    writer.writerow([a + "_Rsun", b + "_Rsun", self.info["image"]["label"]])
                    x0, x1, y0, y1 = self.arrays["extent"]
                    image = self.arrays["image"]
                    height, width = image.shape
                    for j, i in zip(*np.nonzero(np.isfinite(image))):
                        writer.writerow([x0 + (i + .5) * (x1 - x0) / width,
                                         y0 + (j + .5) * (y1 - y0) / height, image[j, i]])
                elif self.key == "sinks":
                    writer.writerow(self.info["sinks"]["headers"])
                    writer.writerows(self.info["sinks"]["rows"])
                elif self.key.startswith("sink_"):
                    writer.writerow(["time_days", "sink_count", "sink_mass_Msun", "accreted_Msun"])
                    writer.writerows(self.arrays["sink_history"])
                else:
                    keys = {"energy": ("epsilon_erg_g-1", "dMde_Msun_per_erg_g-1"),
                            "fallback": ("return_day", "Mdot_Msun_yr-1"),
                            "density": ("r_Rsun", "rho_g_cm-3")}
                    writer.writerow(["series", *keys[self.key]])
                    for i, name in enumerate(self.info["series"][self.key]):
                        writer.writerows((name, x, y) for x, y in self.arrays[f"{self.key}_{i}"])
            self.window.log(f"已导出 {filename}")
        except OSError as exc:
            self.window.error(str(exc))
