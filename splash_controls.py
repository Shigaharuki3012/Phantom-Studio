"""Form controls for SPLASH plots, statistics and format conversions."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QLinearGradient, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QListWidget, QListWidgetItem,
    QSizePolicy, QToolButton, QWidget,
)

from model import number, positive
from widgets import button, column, combo, edit, form, label, row, spin


PLOTS = {"SPH 投影": "projection", "SPH 截面": "slice", "曲线": "line",
         "粒子散点": "scatter", "多帧动画 · MP4": "movie", "三视图 · XY / XZ / YZ": "multi",
         "360° 全景投影": "panorama"}
STATS = {
    "能量随时间": ("energies", "计算动能、热能、磁能、总能量和动量。势能取决于输入文件和 SPLASH 对势能列的支持。"),
    "密度阈值以上的质量": ("massaboverho", "按阈值统计气体质量。SPLASH 会把 sink 质量计入所有阈值。"),
    "到 sink 的柱密度": ("extinction", "计算各个 sink 沿视线方向的柱密度，需要含 sink 的 dump。"),
    "跟踪粒子": ("tracks", "按 SPLASH 数据行号跟踪粒子。每个编号生成一份时间序列表。"),
    "最大值": ("max", "逐帧取各列最大值。"),
    "最小值": ("min", "逐帧取各列最小值。"),
    "平均值": ("mean", "逐帧取各列算术平均值。"),
    "均方根": ("rms", "逐帧计算质量加权均方根。"),
    "体积加权均方根": ("vrms", "逐帧计算体积加权均方根。"),
    "密度方差与速度": ("rhovar", "计算密度波动、速度均方根和对数密度统计。"),
    "极差": ("diff", "每帧各列的最大值减最小值。"),
    "振幅": ("amp", "每帧各列极差的一半。"),
    "相对振幅": ("delta", "振幅除以均值。非正均值时 SPLASH 返回振幅。"),
    "逐粒子时间平均": ("timeaverage", "对多帧的对应粒子行求平均。请选同组、行顺序一致的帧。"),
    "两帧比值": ("ratio", "第二帧除以第一帧。请按列表顺序选两帧，确保粒子行对应。"),
    "两帧相减": ("minus", "第一帧减第二帧。请按列表顺序选两帧，确保粒子行对应。"),
    "两帧相加": ("plus", "通过 SPLASH 导出 CSV，再相加两帧的对应数值列。请确认粒子行顺序相同。"),
}
TABLE_FORMATS = {"CSV · 电子表格": "csv", "ASCII · 空格分隔": "ascii",
                 "Fortran 二进制": "binary", "字节流": "stream", "Phantom": "phantom", "Gadget": "gadget"}
GRID_FORMATS = {"ASCII · 每列一份": "grid", "ASCII · 含 XYZ 坐标": "gridascii2",
                "Fortran 二进制": "gridbinary", "字节流 · Python": "gridstream"}
PALETTES = {
    "Inferno": (35, ["000004", "57106e", "bc3754", "f98e09", "fcffa4"]),
    "Viridis": (36, ["440154", "3b528b", "21918c", "5ec962", "fde725"]),
    "Heat": (4, ["000000", "cb0000", "ff9c00", "ffff80", "ffffff"]),
    "灰度": (1, ["000000", "ffffff"]),
    "蓝红": (18, ["0016e6", "ffffff", "db0000"]),
    "Ocean": (37, ["006600", "000080", "00aaff", "ffffff"]),
    "Ice": (21, ["000000", "153dc2", "16ecff", "ffffff"]),
    "Fire": (22, ["000000", "951800", "ffff00", "ffffff"]),
    "PuOr": (41, ["b35806", "fdb863", "f7f7f7", "b2abd2", "542788"]),
    "PRGn": (42, ["762a83", "c2a5cf", "f7f7f7", "a6dba0", "1b7837"]),
}
ORIGINS = {
    "原始坐标": "", "最高密度粒子": "maxdens", "质心": "cm", "最密团块中心": "dense",
    "指定 sink": "sink", "指定粒子": "particle", "指定 X、Y、Z": "xyz",
    "双 sink 共转": "corotate", "跟随最高密度粒子": "track_peak", "跟随指定粒子": "track",
}
QUANTITIES = {
    "x": "X 坐标", "y": "Y 坐标", "z": "Z 坐标", "h": "平滑长度", "density": "密度",
    "rho": "密度", "u": "比内能", "poten": "引力势", "particle mass": "粒子质量",
    "vx": "X 速度", "vy": "Y 速度", "vz": "Z 速度", "div v": "速度散度",
    "bx": "X 磁场", "by": "Y 磁场", "bz": "Z 磁场", "pressure": "压强",
    "time": "时间", "ekin": "动能", "etot": "总能量", "etherm": "热能", "emag": "磁能",
    "epot": "势能", "rho max": "最高密度", "rho ave": "平均密度", "rmsmach": "均方根马赫数",
    "totmom": "总动量", "angtot": "总角动量", "dt": "时间步长",
}


def column_key(name):
    return name.partition(" [")[0].lower().replace("_", "").replace("\\", "").strip()


def column_text(index, name):
    translated = QUANTITIES.get(column_key(name))
    name = name.replace("R_{Sun}", "R☉").replace("M_{Sun}", "M☉").replace("[M_{Su", "[M☉]")
    name = name.replace("^3", "³").replace("^2", "²").replace("\\alpha", "α")
    return f"{index} · {translated}  {name}" if translated else f"{index} · {name}"


def section(layout, name, opened=False):
    """Compact collapsible settings, with the run action outside the scroll area."""
    toggle = QToolButton()
    toggle.setText(name)
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    toggle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    toggle.setObjectName("splashSection")
    frame = QWidget()
    layout.addWidget(toggle)
    layout.addWidget(frame)

    def show(expanded):
        frame.setVisible(expanded)
        toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)

    toggle.toggled.connect(show)
    toggle.setChecked(opened)
    show(opened)
    return toggle, column(frame, gap=7)


def row_fields(*items):
    group = QWidget()
    group.setLayout(row(*items, gap=5))
    return group


def numeric_tuple(n, hints):
    result = [edit("", hint) for hint in hints[:n]]
    for field in result:
        field.setMinimumWidth(32)
        field.setClearButtonEnabled(False)
    return result


def spin_tuple(n, default, maximum):
    group = [spin(default, 1, maximum) for _ in range(n)]
    for widget in group:
        widget.setMinimumWidth(52)
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return group


def checked_choices(items):
    box = combo([])
    for text, data in items.items():
        box.addItem(text, data)
    return box


def option_form(layout):
    fields = form()
    fields.setVerticalSpacing(7)
    fields.setHorizontalSpacing(7)
    layout.addLayout(fields)
    return fields


def read_numeric(widget, title, *, minimum=None, strict=False):
    try:
        value = positive(widget.text()) if strict else number(widget.text())
        if minimum is not None and value < minimum:
            raise ValueError
        return value
    except ValueError as exc:
        raise ValueError(f"请检查{title}的数值。") from exc


class PlotOptions(QWidget):
    """Only show settings that apply to the current plot and chosen input."""

    def __init__(self):
        super().__init__()
        self.fields = {}
        self.table = False
        self.sinks = 0
        self.particles = 0
        self.body = column(self, 3, 8)
        self.mode = checked_choices(PLOTS)
        self.plane = combo(["XY", "YX", "XZ", "ZX", "YZ", "ZY"])
        self.x, self.y, self.field, self.vector, self.contour = [combo([]) for _ in range(5)]
        self.slice = edit("0")
        self.basics = option_form(self.body)
        for title, widget in (
            ("图型", self.mode), ("视角", self.plane), ("X 轴  -x", self.x),
            ("Y 轴  -y", self.y), ("渲染量  -r", self.field), ("切片  --xsec", self.slice),
        ):
            self.basics.addRow(title, widget)
        self.slice.setToolTip("沿视线方向的截面位置，单位与坐标轴相同。")
        self.palette = combo([])
        for title, (identifier, colors) in PALETTES.items():
            ramp = QLinearGradient(0, 0, 48, 0)
            for i, color in enumerate(colors):
                ramp.setColorAt(i / (len(colors) - 1), QColor("#" + color))
            pixmap = QPixmap(48, 13)
            painter = QPainter(pixmap)
            painter.fillRect(pixmap.rect(), ramp)
            painter.end()
            self.palette.addItem(QIcon(pixmap), title, identifier)
        self.palette.setIconSize(pixmap.size())
        self.log_axes = {name: QCheckBox("对数") for name in ("x", "y", "field")}
        self.reverse = QCheckBox("反转")
        self.palette_row = row_fields(self.palette, self.reverse)
        self.basics.addRow("色表", self.palette_row)
        self.extension = combo(["PNG", "PDF", "SVG", "EPS"])
        self.basics.addRow("格式  -dev", self.extension)
        self.help_text = label("", "muted", True)
        self.body.addWidget(self.help_text)

        self.range_toggle, ranges = section(self.body, "坐标和颜色范围")
        self.limits = {}
        self.range_groups = {}
        self.range_form = option_form(ranges)
        for key, title in (("x", "X"), ("y", "Y"), ("field", "颜色")):
            values = numeric_tuple(2, ["下限", "上限"])
            self.limits[key] = values
            group = row_fields(*values, self.log_axes[key])
            self.range_groups[key] = group
            self.range_form.addRow(title, group)
        ranges.addWidget(label("留空自动取值。对数轴也填写取对数前的数值。", "muted", True))
        ranges.addWidget(button("恢复自动范围", self.clear_ranges))

        self.camera_toggle, camera = section(self.body, "居中、跟踪与旋转")
        self.camera = option_form(camera)
        self.origin = checked_choices(ORIGINS)
        self.camera.addRow("参考中心", self.origin)
        self.identifier = spin(1, 1, 2_147_483_647)
        self.camera.addRow("编号", self.identifier)
        self.coords = numeric_tuple(3, ["X", "Y", "Z"])
        self.coords_row = row_fields(*self.coords)
        self.camera.addRow("坐标", self.coords_row)
        self.pair = spin_tuple(2, 1, 999999)
        self.pair[1].setValue(2)
        self.pair_row = row_fields(*self.pair)
        self.camera.addRow("两个 sink", self.pair_row)
        self.keep_vel = QCheckBox("保留原速度  --dontcentrevel")
        self.camera.addRow(self.keep_vel)
        self.origin_hint = label("", "muted", True)
        camera.addWidget(self.origin_hint)
        self.angles = []
        for axis in "XYZ":
            angle = QDoubleSpinBox()
            angle.setRange(-360, 360)
            angle.setSingleStep(5)
            angle.setSuffix("°")
            self.angles.append(angle)
        camera.addWidget(label("绕 X、Y、Z 轴旋转  --anglex / y / z", "muted"))
        camera.addWidget(row_fields(*self.angles))
        camera.addWidget(button("重置视角", self.reset_camera))

        self.overlay_toggle, overlay = section(self.body, "等值线、速度场与 SPH")
        self.overlay = option_form(overlay)
        self.vector_style = combo(["箭头", "流线"])
        self.arrows = spin(32, 2, 512)
        self.contour_count = spin(10, 1, 500)
        self.opacity = edit("", "自动")
        self.weight = checked_choices({"自动": "auto", "密度加权": "on", "不加权": "off"})
        self.normalise = QCheckBox("SPH 归一化")
        self.draw_sinks = QCheckBox("包含 sink 并显示其位置")
        self.draw_sinks.setToolTip("远处的 sink 会扩大自动绘图范围。关闭后，静态图默认聚焦气体。")
        for title, widget in (("等值线  -cont", self.contour), ("等值线条数", self.contour_count),
                              ("矢量  -vec", self.vector), ("矢量样式", self.vector_style),
                              ("横向采样数", self.arrows), ("不透明度 κ", self.opacity), ("插值权重", self.weight)):
            self.overlay.addRow(title, widget)
        self.opacity.setToolTip("--kappa · 输入正数启用不透明度渲染，留空使用普通投影。")
        self.overlay.addRow(self.normalise)
        self.overlay.addRow(self.draw_sinks)
        self.appearance_toggle, appearance = section(self.body, "画布、标注与线型")
        self.size_preset = checked_choices({"自定尺寸": None, "标准 1200 × 900": (1200, 900),
                                            "宽屏 1920 × 1080": (1920, 1080), "正方形 1600 × 1600": (1600, 1600),
                                            "高分辨率 3200 × 2400": (3200, 2400)})
        self.width, self.height = spin(1200, 480, 6000), spin(900, 360, 6000)
        self.size_preset.setCurrentIndex(1)
        self.size_preset.activated.connect(self.set_size)
        for item in (self.width, self.height):
            item.valueChanged.connect(lambda: self.size_preset.setCurrentIndex(0))
        self.font = QDoubleSpinBox()
        self.font.setRange(0.5, 3)
        self.font.setSingleStep(0.1)
        self.font.setValue(1.1)
        self.linewidth = spin(2, 1, 10)
        self.title, self.legend = edit(), edit()
        self.line_style = combo(["实线", "虚线", "点划线", "点线", "双点划线"])
        self.line_colour = combo(["黑色", "红色", "绿色", "蓝色", "深灰", "紫色", "青色"])
        self.bar = checked_choices({"右侧": 1, "下方": 2, "左侧": 9, "上方": 10, "隐藏": 0})
        self.time_legend = QCheckBox("显示模拟时间")
        self.time_legend.setChecked(True)
        self.appearance = option_form(appearance)
        for title, widget in (("尺寸预设", self.size_preset), ("宽 × 高", row_fields(self.width, self.height)),
                              ("图标题", self.title), ("帧图例", self.legend), ("字号倍率", self.font),
                              ("线宽", self.linewidth), ("线型", self.line_style), ("线色", self.line_colour),
                              ("颜色条", self.bar)):
            self.appearance.addRow(title, widget)
        self.appearance.addRow(self.time_legend)

        self.extras_toggle, extras = section(self.body, "附加输出与参考曲线")
        self.pixels = checked_choices({"关闭": "", "ASCII · .pix": "ascii", "浮点图 · .pfm": "pfm",
                                       "彩色图 · .ppm": "ppm"})
        self.exact = edit("", "可选 ASCII 文件")
        self.exact_row = row_fields(self.exact, button("浏览", self.choose_exact))
        self.extra_form = option_form(extras)
        self.extra_form.addRow("像素表  -o", self.pixels)
        self.extra_form.addRow("参考线  -exact", self.exact_row)
        self.body.addStretch()
        self.mode.currentIndexChanged.connect(self.update_mode)
        self.vector_style.currentIndexChanged.connect(self.update_overlays)
        self.origin.currentIndexChanged.connect(self.update_origin)
        self.field.currentIndexChanged.connect(self.update_field)
        self.vector.currentIndexChanged.connect(self.update_overlays)
        self.contour.currentIndexChanged.connect(self.update_overlays)
        self.update_mode()

    def choose_exact(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择参考曲线（ASCII）")
        if path:
            self.exact.setText(path)

    def clear_ranges(self):
        for pair in self.limits.values():
            for field in pair:
                field.clear()

    def reset_camera(self):
        self.origin.setCurrentIndex(0)
        for angle in self.angles:
            angle.setValue(0)

    def set_size(self, index):
        sizes = self.size_preset.itemData(index)
        if sizes:
            self.width.setValue(sizes[0])
            self.height.setValue(sizes[1])
            self.size_preset.setCurrentIndex(index)

    def update_origin(self):
        key = self.origin.currentData()
        self.camera.setRowVisible(self.identifier, key in ("sink", "particle", "track"))
        self.camera.setRowVisible(self.coords_row, key == "xyz")
        self.camera.setRowVisible(self.pair_row, key == "corotate")
        self.camera.setRowVisible(self.keep_vel, key in ("sink", "particle", "maxdens"))
        self.identifier.setMaximum(max(1, self.sinks if key == "sink" else self.particles or 2_147_483_647))
        self.origin_hint.setText({
            "sink": "以所选 sink 为原点  --sink", "particle": "按粒子行号居中  --origin",
            "maxdens": "最高密度粒子为原点（可能为 sink）  --origin=maxdens", "track_peak": "跟随密度峰值  --track=maxdens",
            "track": "按行号跟随  --track", "xyz": "固定原点，坐标用 code units  --origin",
            "corotate": "按两个 sink 的编号共转  --corotate", "cm": "--cm", "dense": "--dense",
        }.get(key, ""))
        self.origin_hint.setVisible(bool(key))

    def update_overlays(self):
        available = self.mode.currentData() not in ("multi", "panorama")
        vector = available and bool(self.vector.currentData())
        streams = vector and self.vector_style.currentIndex() == 1
        self.overlay.setRowVisible(self.contour_count, streams or (available and bool(self.contour.currentData())))
        self.overlay.setRowVisible(self.vector_style, vector)
        self.overlay.setRowVisible(self.arrows, vector and not streams)

    def update_field(self):
        key = column_key(self.fields.get(self.field.currentData(), ""))
        self.log_axes["field"].setChecked(key in ("rho", "density", "pressure", "h", "u", "particle mass"))

    def set_input(self, table, metadata):
        if table != self.table:
            self.table = table
            self.mode.setCurrentIndex(self.mode.findData("line" if table else "projection"))
            self.clear_ranges()
            self.reset_camera()
        for i in range(self.mode.count()):
            self.mode.model().item(i).setEnabled(not table or self.mode.itemData(i) in ("line", "scatter"))
        self.sinks = min((int(h.get("nptmass", 0)) for h in metadata), default=0)
        self.particles = min((int(h.get("nparttot", 0)) for h in metadata), default=0)
        for key, required in (("sink", 1), ("corotate", 2)):
            i = self.origin.findData(key)
            valid = self.sinks >= required
            self.origin.model().item(i).setEnabled(valid)
            if not valid and self.origin.currentIndex() == i:
                self.origin.setCurrentIndex(0)
        self.overlay.setRowVisible(self.draw_sinks, self.sinks > 0)
        self.update_origin()
        self.update_mode()

    def set_columns(self, fields):
        previous = self.fields
        old_field = column_key(previous.get(self.field.currentData(), ""))
        self.fields = fields
        for widget in (self.x, self.y, self.field, self.contour, self.vector):
            prior = column_key(previous.get(widget.currentData(), ""))
            widget.blockSignals(True)
            widget.clear()
            if widget in (self.contour, self.vector):
                widget.addItem("关闭", None)
            preferred = None
            for index, name in fields.items():
                key = column_key(name)
                if widget in (self.field, self.contour) and key in ("x", "y", "z"):
                    continue
                if widget is self.vector:
                    if not key.endswith("x") or key == "x" or not all(
                            column_key(fields.get(index + offset, "")) == key[:-1] + axis
                            for offset, axis in ((1, "y"), (2, "z"))):
                        continue
                    name = {"vx": "速度场", "bx": "磁场"}.get(key, key[:-1]) + "  ·  " + str(index)
                    widget.addItem(name, index)
                else:
                    widget.addItem(column_text(index, name), index)
                if key == prior:
                    preferred = widget.count() - 1
                elif preferred is None and ((widget is self.field and key in ("density", "rho")) or
                                            (widget is self.y and index == 2)):
                    preferred = widget.count() - 1
            widget.setCurrentIndex(preferred if preferred is not None else 0)
            widget.blockSignals(False)
        if not previous or old_field != column_key(self.fields.get(self.field.currentData(), "")):
            self.update_field()
        self.update_overlays()

    def update_mode(self):
        mode = self.mode.currentData()
        spatial = mode not in ("line", "scatter")
        for field in (self.x, self.y):
            self.basics.setRowVisible(field, not spatial)
        self.basics.setRowVisible(self.plane, mode in ("projection", "slice", "movie"))
        self.basics.setRowVisible(self.field, spatial)
        self.basics.setRowVisible(self.slice, mode == "slice")
        self.basics.setRowVisible(self.extension, mode != "movie")
        self.basics.setRowVisible(self.palette_row, spatial)
        self.camera_toggle.setVisible(not self.table)
        self.overlay_toggle.setVisible(spatial)
        for toggle in (self.camera_toggle, self.overlay_toggle):
            if toggle.isHidden():
                toggle.setChecked(False)
        for field in (self.contour, self.vector):
            self.overlay.setRowVisible(field, mode not in ("multi", "panorama"))
        self.overlay.setRowVisible(self.opacity, mode in ("projection", "movie"))
        self.appearance.setRowVisible(self.bar, spatial)
        self.appearance.setRowVisible(self.time_legend, not self.table)
        for field in (self.line_style, self.line_colour):
            self.appearance.setRowVisible(field, mode == "line")
        self.extra_form.setRowVisible(self.pixels, mode in ("projection", "slice"))
        self.extra_form.setRowVisible(self.exact_row, not spatial)
        self.extras_toggle.setVisible(mode in ("projection", "slice", "line", "scatter"))
        if self.extras_toggle.isHidden():
            self.extras_toggle.setChecked(False)
        for key, group in self.range_groups.items():
            self.range_form.setRowVisible(group, spatial if key == "field" else mode not in ("multi", "panorama"))
        self.help_text.setText({
            "projection": "沿视线积分。选择密度可绘制柱密度图。",
            "slice": "截面位置沿视线轴取值，例如 XY 视角填写 Z 坐标。",
            "line": "按数据行顺序连接各点，可直接绘制 .ev 或统计表。",
            "scatter": "每行一个点，适合查看粒子分布或物理量关系。",
            "movie": "按列表顺序合成 MP4，至少选择两帧。可用左侧「同组」批量选择。",
            "multi": "用 -multi 并排绘制 XY、XZ、YZ。宽高按单个子图设置。",
            "panorama": "用 -360 生成全天球经纬度投影。建议选择宽屏画布。",
        }[mode])
        self.update_overlays()

    def camera_config(self):
        key = self.origin.currentData()
        origin = None
        if key in ("maxdens", "track_peak"):
            origin = ["origin" if key == "maxdens" else "track", "maxdens"]
        elif key in ("cm", "dense"):
            origin = [key, ""]
        elif key == "xyz":
            origin = ["origin", ",".join(str(read_numeric(x, "原点")) for x in self.coords)]
        elif key == "corotate":
            values = [box.value() for box in self.pair]
            if max(values) > self.sinks or values[0] == values[1]:
                raise ValueError(f"请选择两个不同的 sink，编号范围为 1 至 {self.sinks}。")
            origin = ["corotate", ",".join(map(str, values))]
        elif key:
            origin = ["origin" if key == "particle" else key, str(self.identifier.value())]
        return dict(centre=origin, rotation=[box.value() for box in self.angles],
                    keep_velocity=self.keep_vel.isChecked() and key in ("sink", "particle", "maxdens"))

    def config(self, files):
        mode = self.mode.currentData()
        spatial = mode not in ("line", "scatter")
        simple = mode not in ("multi", "panorama")
        if self.table and spatial:
            raise ValueError("请选择曲线或散点图。")
        if mode == "movie" and len(files) < 2:
            raise ValueError("请选择同一组的两帧或更多数据。")
        if mode == "movie" and (self.width.value() % 2 or self.height.value() % 2):
            raise ValueError("MP4 的画布宽度和高度需为偶数。")
        values = {"x": self.x.currentData(), "y": self.y.currentData()}
        if spatial:
            axes = {column_key(v): k for k, v in self.fields.items()}
            plane = self.plane.currentText().lower() if simple else "xy"
            if not set(plane) <= axes.keys():
                raise ValueError("此视角所需的坐标列缺失，请切换视角。")
            values = {"x": axes[plane[0]], "y": axes[plane[1]], "field": self.field.currentData()}
            if simple:
                values.update(contour=self.contour.currentData(), vector=self.vector.currentData())
        if not (values["x"] and values["y"]) or values["x"] == values["y"]:
            raise ValueError("请为 X 和 Y 选择不同的数据列。")
        if spatial and not values.get("field"):
            raise ValueError("此帧缺少可渲染的物理量。")
        selected = {k: str(v) for k, v in values.items() if v is not None}
        names = {k: self.fields[v] for k, v in values.items() if v is not None}
        ranges, logs = {}, {}
        for key, title in (("x", "X 轴"), ("y", "Y 轴"), ("field", "色值")):
            if key not in selected or (not simple and key != "field"):
                continue
            logs[key] = self.log_axes[key].isChecked()
            bounds = self.limits[key]
            if any(e.text().strip() for e in bounds):
                pair = [read_numeric(e, title + "范围", strict=logs[key]) for e in bounds]
                if pair[0] >= pair[1]:
                    raise ValueError(f"{title}上限必须大于下限。")
                ranges[key] = pair
        style = {
            "log": logs, "palette": self.palette.currentData() * (-1 if self.reverse.isChecked() else 1),
            "contours": self.contour_count.value(), "arrows": self.arrows.value(),
            "streamlines": bool(self.vector_style.currentIndex()),
            "width": self.width.value(), "height": self.height.value(), "font": self.font.value(),
            "linewidth": self.linewidth.value(), "title": self.title.text().strip(),
            "legend": self.legend.text().strip(), "bar": self.bar.currentData(),
            "time": self.time_legend.isChecked() and not self.table,
            "normalise": self.normalise.isChecked(), "weight": self.weight.currentData(),
            "show_sinks": bool(self.sinks and spatial and self.draw_sinks.isChecked()),
            "line_style": self.line_style.currentIndex()+1, "line_colour": self.line_colour.currentIndex()+1,
        }
        if mode == "multi":
            style["width"] *= 3
            style["font"] *= 0.8
        exact = self.exact.text().strip() if not spatial else ""
        if exact and not Path(exact).expanduser().is_file():
            raise ValueError("请选择有效的参考曲线文件。")
        opacity = None
        if mode in ("projection", "movie") and self.opacity.text().strip():
            opacity = read_numeric(self.opacity, "不透明度", strict=True)
        return dict(mode=mode, **selected, labels=names, ranges=ranges, style=style, opacity=opacity,
                    **(self.camera_config() if not self.table else {}),
                    slice=read_numeric(self.slice, "截面坐标") if mode == "slice" else None,
                    three_views=mode == "multi", panorama=mode == "panorama",
                    exact=str(Path(exact).expanduser().resolve()) if exact else "",
                    pixels=self.pixels.currentData() if mode in ("projection", "slice") else "",
                    extension="mp4" if mode == "movie" else self.extension.currentText().lower(), extra=[])


class ValueList(QWidget):
    """Number picker for tracked rows and density levels."""

    def __init__(self, integer=False):
        super().__init__()
        self.integer = integer
        self.value = spin(1, 1, 2_147_483_647) if integer else edit("1e-10")
        self.items = QListWidget()
        self.items.setFixedHeight(105)
        self.note = label("", "muted", True)
        layout = column(self, gap=5)
        layout.addLayout(row(self.value, button("添加", self.add_value)))
        layout.addWidget(self.items)
        layout.addLayout(row(button("移除选中", self.remove), button("清空", self.items.clear)))
        layout.addWidget(self.note)
        self.add_value()

    def add_value(self):
        try:
            value = self.value.value() if self.integer else read_numeric(self.value, "阈值", minimum=0)
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        if value in self.values():
            self.note.setText("此数值已添加。")
            return
        if self.items.count() >= (32 if self.integer else 20):
            self.note.setText("已达到本次计算的数量上限。")
            return
        self.note.clear()
        item = QListWidgetItem(str(value))
        item.setData(Qt.UserRole, value)
        self.items.addItem(item)
        self.items.setCurrentItem(item)
        if self.integer:
            self.value.stepUp()
        else:
            self.value.clear()

    def remove(self):
        if self.items.currentRow() >= 0:
            self.items.takeItem(self.items.currentRow())
        self.note.clear()

    def values(self):
        return [self.items.item(i).data(Qt.UserRole) for i in range(self.items.count())]


class Statistics(QWidget):
    def __init__(self):
        super().__init__()
        layout = column(self, 4)
        self.task = checked_choices({name: mode for name, (mode, _) in STATS.items()})
        self.info = label("", "note", True)
        self.syntax = label("", "kicker")
        layout.addWidget(self.task)
        layout.addWidget(self.syntax)
        layout.addWidget(self.info)
        self.tracks = ValueList(integer=True)
        self.levels = ValueList()
        self.prompt = label("", "muted", True)
        for widget in (self.prompt, self.tracks, self.levels):
            layout.addWidget(widget)
        layout.addStretch()
        self.task.currentIndexChanged.connect(self.update_task)
        self.code = False
        self.update_task()

    def update_task(self):
        mode, hint = STATS[self.task.currentText()]
        self.syntax.setText("to csv · 逐行相加" if mode == "plus" else "calc " + mode)
        self.info.setText(hint)
        self.tracks.setVisible(mode == "tracks")
        self.levels.setVisible(mode == "massaboverho")
        self.prompt.setVisible(mode in ("tracks", "massaboverho"))
        if mode == "tracks":
            self.prompt.setText("跟踪列表  --track · 最多 32 个编号")
        else:
            self.prompt.setText("密度阈值  ·  " + ("code units" if self.code else "g/cm³") + "  ·  最多 20 个")

    def config(self, metadata):
        mode = self.task.currentData()
        if mode in ("ratio", "plus", "minus") and len(metadata) != 2:
            raise ValueError("请选两帧比较，按左侧列表顺序计算。")
        if mode == "timeaverage" and len(metadata) < 2:
            raise ValueError("时间平均需要至少两帧。")
        if mode == "extinction" and not all(h.get("nptmass", 0) for h in metadata):
            raise ValueError("所选帧需含 sink 粒子。")
        if mode in ("energies", "rhovar") and not all("vx" in h.get("fields", []) for h in metadata):
            raise ValueError("该统计需要速度列，请选择 Full dump。")
        config = dict(mode="calc " + mode, extra=[])
        if mode == "plus":
            config.update(mode="to csv", add_pair=True)
        if mode == "tracks":
            values = self.tracks.values()
            available = min(h.get("nparttot", 0) for h in metadata)
            if not values or max(values) > available:
                raise ValueError(f"请添加有效的粒子编号，范围 1 到 {available}。")
            config["tracks"] = values
        if mode == "massaboverho":
            values = self.levels.values()
            if not values:
                raise ValueError("请添加至少一个密度阈值。")
            config["levels"] = sorted(values)
        return config


class Conversion(QWidget):
    def __init__(self):
        super().__init__()
        layout = column(self, 4)
        self.kind = combo(["粒子数据转换", "SPH 插值到网格"])
        self.output = checked_choices(TABLE_FORMATS)
        self.grid_format = checked_choices(GRID_FORMATS)
        self.format_form = option_form(layout)
        self.format_form.addRow("操作", self.kind)
        self.format_form.addRow("导出格式", self.output)
        self.format_form.addRow("网格格式", self.grid_format)
        self.grid = QWidget()
        grid_layout = column(self.grid)
        self.preset = combo(["64³", "128³", "256³", "64 × 64 × 1", "自定"])
        self.resolution = spin_tuple(3, 64, 4096)
        self.periodic = [QCheckBox(axis) for axis in "XYZ"]
        self.floor = edit("", "自动")
        dimensions = option_form(grid_layout)
        dimensions.addRow("网格预设", self.preset)
        grid_layout.addWidget(label("X / Y / Z 网格数  --npix", "muted"))
        grid_layout.addWidget(row_fields(*self.resolution))
        boundary = option_form(grid_layout)
        boundary.addRow("周期边界", row_fields(*self.periodic))
        boundary.addRow("密度下限", self.floor)
        self.floor.setToolTip("对应 --rhomin，空白使用 SPLASH 默认值。")
        self.preset.activated.connect(self.apply_size)
        for box in self.resolution:
            box.valueChanged.connect(lambda: self.preset.setCurrentIndex(4))
        layout.addWidget(self.grid)
        self.choice = combo(["全部字段", "勾选字段"])
        self.grid_choice = combo(["默认密度与速度", "只输出密度", "勾选字段", "全部字段"])
        self.field_form = option_form(layout)
        self.field_form.addRow("输出字段", self.choice)
        self.field_form.addRow("网格字段", self.grid_choice)
        self.checklist = QListWidget()
        self.checklist.setMinimumHeight(175)
        layout.addWidget(self.checklist, 1)
        self.description = label("", "note", True)
        layout.addWidget(self.description)
        layout.addStretch()
        for widget in (self.choice, self.grid_choice, self.grid_format, self.kind, self.output):
            widget.currentIndexChanged.connect(self.update_task)
        self.update_task()

    def set_columns(self, fields):
        self.fields = fields
        previous = {self.checklist.item(i).text() for i in range(self.checklist.count())
                    if self.checklist.item(i).checkState() == Qt.Checked}
        self.checklist.clear()
        for index, name in fields.items():
            item = QListWidgetItem(column_text(index, name))
            item.setData(Qt.UserRole, index)
            item.setCheckState(Qt.Checked if item.text() in previous else Qt.Unchecked)
            self.checklist.addItem(item)

    def apply_size(self, index):
        if index < 4:
            size = [64, 128, 256, 64][index]
            for box, value in zip(self.resolution, [size, size, 1 if index == 3 else size]):
                box.setValue(value)
            self.preset.setCurrentIndex(index)

    def update_task(self):
        grid = bool(self.kind.currentIndex())
        columns = self.output.currentData() in ("ascii", "csv")
        self.format_form.setRowVisible(self.grid_format, grid)
        self.format_form.setRowVisible(self.output, not grid)
        self.field_form.setRowVisible(self.choice, not grid and columns)
        self.field_form.setRowVisible(self.grid_choice, grid)
        self.grid.setVisible(grid)
        self.checklist.setVisible(self.grid_choice.currentIndex() == 2 if grid else columns and self.choice.currentIndex() == 1)
        if grid:
            text = "网格数对应 --npix，周期边界对应 --periodic。勾选 --grid 可指定最多 12 个字段，密度随网格导出。"
        elif columns:
            text = "勾选要保留的列，自动生成 --convert。每个输入帧生成一份数据表。"
        else:
            text = "按所选格式导出粒子数据。"
        self.description.setText(text)

    def config(self):
        grid = bool(self.kind.currentIndex())
        config = {"mode": "to " + self.output.currentData(), "extra": []}
        if grid:
            prefix = "allto " if self.grid_choice.currentIndex() == 3 else "to "
            config["mode"] = prefix + self.grid_format.currentData()
            config["grid_size"] = [box.value() for box in self.resolution]
            if config["grid_size"][0] * config["grid_size"][1] * config["grid_size"][2] > 2**31 - 1:
                raise ValueError("网格单元数超出 SPLASH 的 32 位整数范围。")
            config["periodic"] = [box.isChecked() for box in self.periodic]
            if self.floor.text().strip():
                config["floor"] = read_numeric(self.floor, "密度下限", minimum=0)
            if self.grid_choice.currentIndex() == 1:
                config["selected"] = [i for i, name in self.fields.items() if column_key(name) in ("density", "rho")]
                if not config["selected"]:
                    raise ValueError("当前数据没有密度列。")
        if not self.checklist.isHidden():
            columns = [self.checklist.item(i).data(Qt.UserRole) for i in range(self.checklist.count())
                       if self.checklist.item(i).checkState() == Qt.Checked]
            if not columns:
                raise ValueError("请勾选至少一个字段。")
            if grid:
                # convert_grid always writes density, even if --grid omits it.
                # Include it in the list so the binary header has the right size.
                density = [i for i, name in self.fields.items() if column_key(name) in ("density", "rho")]
                columns = sorted(set(density + columns))
            if grid and len(columns) > 12:
                raise ValueError("SPLASH 的 --grid 最多支持 12 个指定字段。")
            if len(",".join(map(str, columns))) > 70:
                raise ValueError("所选列超出 SPLASH 参数长度。可减少列数或切换为全部字段。")
            config["selected"] = columns
        return config
