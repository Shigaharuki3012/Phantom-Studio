"""Output scheduling in the units of the actual restart dump."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QHBoxLayout, QCheckBox, QMessageBox, QPlainTextEdit

from model import (
    CODE_TIME, DESIGN_TIME, MSUN, RSUN, Units, dump_info, load_options, number,
    options, patch_options, physical_value, plan_for_count, positive, save_checked,
    schedule, time_scale, time_scales,
)
from widgets import button, column, combo, edit, form, label, panel, row, scroll, spin

TIME_CHOICES = [CODE_TIME, *time_scales(1, 1, 1e6), DESIGN_TIME]
STANDALONE = "独立估算（无 .in）"


class Planner(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.path = None
        self.original = None
        self.dump_units = None
        self.settings = {}
        self.ready = False
        self.editing = False
        self.generated = None
        container = QHBoxLayout(self)
        container.setContentsMargins(0, 0, 0, 0)
        container.setSpacing(10)

        self.input_panel, left = panel("", 16)
        unit_help = button("？", self.unit_help)
        unit_help.setFixedWidth(34)
        unit_help.setToolTip("查看 Phantom 的质量和距离单位")
        left.addLayout(row(label("输入与单位", "title"), None, unit_help))
        self.files = combo([])
        self.files.currentTextChanged.connect(self.read_input)
        self.reload = button("重读", lambda: self.read_input(self.files.currentText()))
        left.addLayout(row(self.files, self.reload))
        self.source = label("", "note", True)
        left.addWidget(self.source)
        self.units_text = label("", "muted", True)
        left.addWidget(self.units_text)
        self.mass_unit = edit("", "例如 1e6*solarm")
        self.dist_unit = edit("", "例如 solarr")
        fields = form()
        fields.addRow("mass_unit", self.mass_unit)
        fields.addRow("dist_unit", self.dist_unit)
        left.addLayout(fields)
        self.design_summary = label("", "kicker", True)
        left.addWidget(self.design_summary)
        left.addWidget(label("这两个字段用于自定时间单位。续跑始终按 dump 头部的单位写入 .in。", "muted", True))
        self.star_mass = edit("1")
        self.radius = edit("1")
        self.black_hole = edit("1e6")
        fields = form()
        fields.addRow("恒星质量  M☉", self.star_mass)
        fields.addRow("恒星半径  R☉", self.radius)
        fields.addRow("黑洞质量  M☉", self.black_hole)
        left.addLayout(fields)
        left.addStretch()

        self.schedule_panel, middle = panel("输出节奏", 16)
        self.mode = combo(["按新增时长与文件数计算", "手动设置 tmax 和 dtmax"])
        middle.addWidget(self.mode)
        self.auto = QWidget()
        auto_layout = column(self.auto)
        self.scale = combo(TIME_CHOICES)
        self.scale.setCurrentText("恒星动力学时间  t_dyn")
        self.duration = edit("20")
        self.total = spin(100)
        self.target = spin(100)
        auto_form = form()
        auto_form.addRow("时间单位", self.scale)
        auto_form.addRow("新增时长", self.duration)
        auto_form.addRow("新增文件数", self.total)
        auto_form.addRow("目标 Full 数", self.target)
        auto_layout.addLayout(auto_form)
        self.all_full = QCheckBox("每个文件都保存为 Full dump")
        self.all_full.setChecked(True)
        auto_layout.addWidget(self.all_full)
        middle.addWidget(self.auto)
        self.manual = QWidget()
        manual_form = form()
        self.end = edit()
        self.interval = edit()
        self.end_unit = combo(TIME_CHOICES)
        self.interval_unit = combo(TIME_CHOICES)
        self.every = spin(1, 1, 10000)
        manual_form.addRow("tmax", row(self.end, self.end_unit))
        manual_form.addRow("dtmax", row(self.interval, self.interval_unit))
        manual_form.addRow("nfulldump", self.every)
        manual_layout = column(self.manual)
        manual_layout.addLayout(manual_form)
        manual_layout.addWidget(label("tmax 是从模拟零点算起的终止时间。dtmax 是输出时间间隔。", "muted", True))
        middle.addWidget(self.manual)
        self.manual.hide()
        self.start = edit("0")
        start_row = form()
        start_row.addRow("起始 t  (code)", self.start)
        middle.addLayout(start_row)
        self.cap = QCheckBox("同步 nmaxdumps 为预计 Full 数")
        middle.addWidget(self.cap)
        self.notes = label("", "note", True)
        middle.addWidget(self.notes)
        middle.addStretch()

        output, right = panel("写入预览", 16)
        self.changes = label("", "", True)
        self.changes.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.changes)
        self.counts = label("", "stat", True)
        right.addWidget(self.counts)
        self.detail = label("", "muted", True)
        right.addWidget(self.detail)
        self.preview = QPlainTextEdit()
        self.preview.setObjectName("editor")
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.preview.setMinimumHeight(140)
        self.preview.setPlaceholderText("选择 .in 文件后显示完整内容")
        self.preview.setReadOnly(True)
        self.preview.textChanged.connect(self.preview_changed)
        right.addWidget(self.preview, 1)
        self.preview_info = label("预览中的时间参数使用 code units。", "muted", True)
        right.addWidget(self.preview_info)
        self.confirm_preview_button = button("确认写入预览", self.confirm_preview)
        self.apply_button = button("备份并写入 .in", self.apply, "primary")
        right.addLayout(row(self.confirm_preview_button, self.apply_button))
        for widget, width in ((self.input_panel, 9), (self.schedule_panel, 10), (output, 12)):
            container.addWidget(scroll(widget), width)
        for widget in (self.duration, self.start, self.end, self.interval, self.mass_unit,
                       self.dist_unit, self.star_mass, self.radius, self.black_hole):
            widget.textChanged.connect(self.refresh)
        for widget in (self.total, self.target, self.every):
            widget.valueChanged.connect(self.refresh)
        for widget in (self.scale, self.mode, self.end_unit, self.interval_unit):
            widget.currentIndexChanged.connect(self.refresh)
        self.all_full.toggled.connect(self.refresh)
        self.cap.toggled.connect(self.refresh)

    def load(self, directory, headers):
        same_directory = getattr(self, "directory", None) == directory
        self.directory = directory
        self.headers = {item["name"]: item for item in headers}
        if same_directory and self.editing:
            return
        keep_estimate = same_directory and self.path is None and self.ready
        self.ready = False
        old_name = self.files.currentText() if same_directory else ""
        names = sorted(path.name for path in directory.glob("*.in") if path.is_file())
        self.files.blockSignals(True)
        self.files.clear()
        self.files.addItems([STANDALONE, *names])
        if old_name in names or old_name == STANDALONE:
            self.files.setCurrentText(old_name)
        elif "tde.in" in names:
            self.files.setCurrentText("tde.in")
        elif names:
            self.files.setCurrentText(names[0])
        self.files.blockSignals(False)
        if keep_estimate:
            self.ready = True
        else:
            self.read_input(self.files.currentText(), force=True)

    def metadata(self, dump):
        if not dump:
            return None
        if dump in self.headers:
            return self.headers[dump]
        path = self.directory / dump
        return dump_info(path) if path.is_file() else None

    def read_input(self, name, force=False):
        if self.editing and not force:
            # The workflow may request a file selection while a preview is open.
            self.files.blockSignals(True)
            self.files.setCurrentText(self.path.name)
            self.files.blockSignals(False)
            return
        self.ready = False
        self.generated = None
        self.set_editing(False)
        self.path = self.directory / name if name and name != STANDALONE else None
        self.original = None
        self.dump_units = None
        self.settings = {}
        self.source.setText("独立估算 · 用下方质量和距离单位定义 code time。")
        for widget in (self.units_text, self.changes, self.counts, self.notes, self.detail,
                       self.design_summary, self.preview, self.mass_unit, self.dist_unit):
            widget.clear()
        self.star_mass.setText("1")
        self.radius.setText("1")
        self.black_hole.setText("1e6")
        if not self.path:
            try:
                setup = load_options(self.directory / "star.setup")
                self.mass_unit.setText(setup.get("mass_unit", "solarm"))
                self.dist_unit.setText(setup.get("dist_unit", "solarr"))
                self.read_physical_inputs(self.design_units(), {}, setup, {})
            except (ValueError, OSError, ArithmeticError):
                pass
            self.start.setText("0")
            self.start.setReadOnly(False)
            self.start.setClearButtonEnabled(True)
            self.end_unit.setCurrentText(CODE_TIME)
            self.interval_unit.setCurrentText(CODE_TIME)
            self.end.setText("20")
            self.interval.setText("1")
            self.every.setValue(1)
            self.cap.setChecked(False)
            self.ready = True
            self.refresh()
            return
        try:
            self.original = self.path.read_bytes()
            source_text = self.original.decode("utf-8")
            self.preview.setPlainText(source_text)
            self.settings = opts = options(source_text)
            dump = opts.get("dumpfile", "")
            meta = self.metadata(dump)
            own_setup = load_options(self.path.with_suffix(".setup"))
            setup = own_setup or load_options(self.directory / "star.setup")
            orbit = load_options(self.directory / "tde.tdeparams")
            if meta:
                if meta["kind"] != "Full":
                    raise ValueError("起始文件为 Small，续跑需要 Full dump")
                self.dump_units = Units.from_header(meta)
                self.source.setText(f"起始帧  {dump}  ·  Full\n写入单位来自 dump 文件头")
                self.mass_unit.setText(f"{self.dump_units.mass / MSUN:.15g}*solarm")
                self.dist_unit.setText(f"{self.dump_units.length / RSUN:.15g}*solarr")
            else:
                self.source.setText(f"未读取起始帧 {dump or 'dumpfile'}。请核对起始时间及实际算例单位。")
                self.mass_unit.setText(setup.get("mass_unit", ""))
                self.dist_unit.setText(setup.get("dist_unit", ""))
            self.start.setText(f"{meta['time']:.17g}" if meta else "0")
            self.start.setReadOnly(meta is not None)
            self.start.setClearButtonEnabled(meta is None)
            original_units = self.dump_units
            if original_units is None:
                try:
                    original_units = self.design_units()
                except (ValueError, ArithmeticError):
                    # Leave unrecognized setup units available for correction below.
                    pass
            is_orbit = (self.path.stem.startswith("tde") or opts.get("iexternalforce") == "1"
                        or (orbit and not own_setup and meta and meta.get("nptmass")))
            if original_units:
                self.read_physical_inputs(original_units, opts, setup, orbit if is_orbit else {})
            elif self.scale.currentText() not in (CODE_TIME, DESIGN_TIME):
                self.scale.setCurrentText(CODE_TIME)
            self.end_unit.setCurrentText(CODE_TIME)
            self.interval_unit.setCurrentText(CODE_TIME)
            self.end.setText(opts.get("tmax", ""))
            self.interval.setText(opts.get("dtmax", ""))
            self.every.setValue(abs(int(opts.get("nfulldump", "10"))))
            self.cap.setChecked(int(opts.get("nmaxdumps", "-1")) > 0)
            self.ready = True
            self.refresh()
        except (OSError, ValueError, KeyError, ArithmeticError) as exc:
            self.source.setText(f"读取失败 · {exc}")
            self.window.log(f"{name} · {exc}")

    def unit_help(self):
        from reference import unit_summary

        message = QMessageBox(self)
        message.setWindowTitle("Phantom 单位")
        message.setTextFormat(Qt.PlainText)
        message.setText("mass_unit\n\n" + unit_summary(self.window.phantom, "mass")
                        + "\n\ndist_unit\n\n" + unit_summary(self.window.phantom, "length"))
        message.exec()

    def read_physical_inputs(self, units, opts, setup, orbit):
        mass = orbit.get("ms", setup.get("mstar1", "1 msun"))
        radius = orbit.get("rs", setup.get("rstar1", "1 rsun"))
        black_hole = opts.get("mass1", orbit.get("mh", "1e6*solarm"))
        for field, raw, factor, solar, dimension in (
            (self.star_mass, mass, units.mass, MSUN, "mass"),
            (self.radius, radius, units.length, RSUN, "length"),
            (self.black_hole, black_hole, units.mass, MSUN, "mass"),
        ):
            try:
                field.setText(f"{physical_value(raw, factor, dimension) / solar:.12g}")
            except ValueError:
                field.clear()
                self.window.log(f"无法读取物理量 {raw}，可在输出计划中补填。")

    def design_units(self):
        mass_unit, dist_unit = self.mass_unit.text().strip(), self.dist_unit.text().strip()
        if not mass_unit or not dist_unit:
            return None
        return Units.newtonian(mass_unit, dist_unit)

    def code_factor(self, unit, actual_units, design_units):
        if unit == CODE_TIME:
            return 1.
        if actual_units is None:
            raise ValueError("请填写 mass_unit 和 dist_unit 以换算物理时间")
        inputs = [1., 1., 1e6]
        if unit == "恒星动力学时间  t_dyn":
            inputs[0] = positive(self.star_mass.text())
            inputs[1] = positive(self.radius.text())
        elif unit in ("黑洞质量制  M_BH · R☉", "几何单位  GM_BH / c³"):
            inputs[2] = positive(self.black_hole.text())
        return time_scale(unit, *inputs, code_time=actual_units.time,
                          design_time=design_units.time if design_units else None) / actual_units.time

    def refresh(self):
        if not self.ready or self.editing:
            return
        auto = self.mode.currentIndex() == 0
        self.auto.setVisible(auto)
        self.manual.setVisible(not auto)
        self.target.setEnabled(not self.all_full.isChecked())
        self.target.blockSignals(True)
        self.target.setMaximum(self.total.value())
        if self.all_full.isChecked():
            self.target.setValue(self.total.value())
        self.target.blockSignals(False)
        self.generated = None
        self.confirm_preview_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.counts.clear()
        self.changes.clear()
        self.detail.clear()
        self.notes.clear()
        self.design_summary.clear()
        try:
            design = self.design_units()
            actual = self.dump_units or design
            if design:
                self.design_summary.setText(f"自定时间单位  {design.time:.9g} s")
            if actual:
                self.units_text.setText(
                    f"算例单位  {actual.mass / MSUN:.9g} M☉ · {actual.length / RSUN:.9g} R☉"
                    f"\n1 code time = {actual.time:.9g} s")
            else:
                self.units_text.setText("可直接输入 code 时间，或设置质量、距离以换算物理单位。")
            start = number(self.start.text())
            if start < 0:
                raise ValueError("起始时间应为非负值")
            nout = int(self.settings.get("nout", -1))
            limit = int(self.settings.get("nmaxdumps", -1))
            warnings = []
            if auto:
                factor = self.code_factor(self.scale.currentText(), actual, design)
                plan = plan_for_count(start, positive(self.duration.text()) * factor,
                                      self.total.value(), self.target.value(), nout)
                if plan.full != self.target.value():
                    warnings.append(f"当前整数间隔预计生成 {plan.full} 个 Full。")
            else:
                end = positive(self.end.text()) * self.code_factor(self.end_unit.currentText(), actual, design)
                interval = positive(self.interval.text()) * self.code_factor(self.interval_unit.currentText(), actual, design)
                plan = schedule(start, end, interval, self.every.value(), nout)
            if not plan.total:
                raise ValueError("当前 nout 使本次运行没有输出")
            updates = {"tmax": f"{plan.end:.16g}", "dtmax": f"{plan.interval:.16g}",
                       "nfulldump": str(plan.every)}
            if self.cap.isChecked():
                updates["nmaxdumps"] = str(plan.full)
            elif 0 < limit < plan.full:
                warnings.append(f"现有 nmaxdumps={limit} 会提前停止。")
                plan = schedule(start, plan.end, plan.interval, plan.every, nout, limit)
            if nout > 1:
                warnings.append(f"已计入 nout={nout}，每 {nout} 个 dtmax 写一帧。")
            self.notes.setText("\n".join(warnings) or "估算基于固定 dtmax，初始帧单独计数。")
            original = self.original.decode("utf-8") if self.original is not None else ""
            self.generated = patch_options(original, updates)
            self.show_plan(plan, updates)
            self.preview.setPlainText(self.generated)
            self.preview_info.setText("选择 .in 文件即可确认预览并写入。" if self.path is None
                                      else "确认后可手动编辑。按固定 dtmax 估算文件数。")
            self.confirm_preview_button.setEnabled(self.path is not None)
        except (ValueError, ArithmeticError) as exc:
            self.notes.setText(f"请检查参数 · {exc}")
            self.preview.setPlainText(self.original.decode("utf-8") if self.original is not None else "")

    def show_plan(self, plan, updates):
        self.changes.setText("\n".join(
            f"{key}   {self.settings.get(key, '默认')} → {value}"
            for key, value in updates.items()))
        self.counts.setText(f"预计新增 {plan.total:,} 个文件")
        self.detail.setText(f"Full  {plan.full:,}      Small  {plan.total - plan.full:,}"
                            f"      每 {plan.every} 帧写一次 Full")

    def set_editing(self, editing):
        self.editing = editing
        self.preview.setReadOnly(not editing)
        self.input_panel.setEnabled(not editing)
        self.schedule_panel.setEnabled(not editing)
        self.confirm_preview_button.setText("返回参数计算" if editing else "确认写入预览")
        self.confirm_preview_button.setEnabled(editing or self.path is not None and self.generated is not None)
        self.apply_button.setEnabled(False)
        self.preview_info.setText(
            "可以修改整份 .in。请用纯数值填写 tmax 和 dtmax，单位为 code time。"
            if editing else "确认后可手动编辑。按固定 dtmax 估算文件数。")

    def discard_ok(self):
        if not self.editing or not self.preview.document().isModified():
            return True
        return QMessageBox.question(self, "预览尚未写入", "放弃对 .in 预览的手动编辑？") == QMessageBox.Yes

    def confirm_preview(self):
        if self.editing:
            if self.discard_ok():
                self.set_editing(False)
                self.refresh()
        elif self.path is not None and self.generated is not None:
            self.set_editing(True)
            self.preview_changed()
            self.preview.setFocus()

    def preview_changed(self):
        if not self.editing:
            return
        self.apply_button.setEnabled(False)
        text = self.preview.toPlainText()
        try:
            opts = options(text)
            times = {key: opts[key] for key in ("tmax", "dtmax")}
            every = abs(int(opts.get("nfulldump", "10")))
            nout = int(opts.get("nout", "-1"))
            cap = int(opts.get("nmaxdumps", "-1"))
            updates = {**times, "nfulldump": opts.get("nfulldump", "10")}
            if "nmaxdumps" in opts:
                updates["nmaxdumps"] = opts["nmaxdumps"]
            dump = opts.get("dumpfile", "")
            start = number(self.start.text())
            if dump != self.settings.get("dumpfile", ""):
                meta = self.metadata(dump)
                if not meta or meta["kind"] != "Full":
                    raise ValueError("新的 dumpfile 需要指向可读取的 Full dump")
                start = meta["time"]
            # patch_options also checks duplicate keys in the edited buffer.
            patch_options(text, {key: opts[key] for key in (*updates, "dumpfile", "nout") if key in opts})
            plan = schedule(start, positive(times["tmax"]), positive(times["dtmax"]), every, nout, cap)
            self.show_plan(plan, updates)
            self.preview_info.setText(
                f"当前预览从 t = {start:.9g} code 计算。时间参数以 code 数值写入。")
            if b"\r\n" in self.original:
                text = text.replace("\n", "\r\n")
            self.pending = text
            self.apply_button.setEnabled(text.encode("utf-8") != self.original)
        except (OSError, ValueError, ArithmeticError, KeyError) as exc:
            self.preview_info.setText(f"请检查 .in 预览 · {exc}")
            self.changes.clear()
            self.counts.clear()
            self.detail.clear()

    def apply(self):
        if self.window.busy():
            self.window.log("请等待当前任务结束后再写入。")
            return
        if not self.editing or not self.apply_button.isEnabled():
            return
        if QMessageBox.question(self, "更新运行参数", f"备份并更新 {self.path}？\n\n{self.changes.text()}") != QMessageBox.Yes:
            return
        try:
            backup = save_checked(self.path, self.original, self.pending)
            self.window.log(f"已更新 {self.path} · 备份 {backup}")
            self.read_input(self.path.name, force=True)
            self.window.workflow.reload_if_clean(self.path)
            self.window.case_files.reload_if_clean(self.path)
        except (OSError, ValueError) as exc:
            self.window.error(str(exc))
