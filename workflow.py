"""Phantom's writemake, setup, moddump and run stages."""
from pathlib import Path
import re
import shlex
import subprocess
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QDialog, QDialogButtonBox, QInputDialog, QMenu, QMessageBox, QPlainTextEdit, QSplitter, QWidget,
)
from PySide6.QtCore import Qt

from model import save_checked, load_options
from widgets import button, column, combo, edit, form, label, panel, row, scroll

STAR = """# Solar polytrope

# units
mass_unit = 1e6*solarm      ! mass unit (e.g. solarm,jupiterm,1e6*solarm)
dist_unit = solarr         ! distance unit (e.g. au,pc,kpc,0.1pc)

# options for body 1
iprofile1 = 2              ! 0=Sink,1=Unif,2=Poly,3=Dens,4=KEPL,5=MESA,6=Piec,7=Evra
Rstar1 = 1.0 rsun          ! radius of body 1 (code units or e.g. 1 rsun)
Mstar1 = 1.0 msun          ! mass of body 1 (code units or e.g. 1 msun)
isoftcore1 = 0             ! 0=no core softening, 1=cubic
isinkcore1 = F             ! Add a sink particle stellar core
lcore1 = 0 lsun            ! Luminosity of sink core particle
np1 = 50000               ! number of particles

# equation of state used to set the thermal energy profile
ieos = 2                  ! 1=isothermal,2=adiabatic,10=MESA,12=idealplusrad,23=Tillotson
gamma = 1.666666666666667  ! Adiabatic index
mu = 0.5988               ! mean molecular weight

# relaxation options
relax = T                 ! relax bodies into equilibrium
tol_ekin = 1e-7           ! tolerance on ekin/epot to stop relaxation
maxits = 1000             ! maximum number of relaxation iterations
write_rho_to_file = T     ! write density profile(s) to file
"""
SPLIT = """
# fixed multiresolution options
multires_scheme = 2      ! 0=uniform, 1=2^n split, 2=two-zone
r_split_frac = 0.2       ! split radius as fraction of Rstar
n_split_levels = 0       ! scheme 1: binary split levels
np_core = 10000          ! scheme 2: particles inside r_split
np_envelope = 40000      ! scheme 2: particles outside r_split
r_transition_frac = 0.   ! scheme 2: transition half-width/Rstar (0=auto, <0=hard)
placement_method = 1     ! scheme 2: 1=direct random, 2=phantom set_sphere
"""
ORBIT = """# parameters file for a TDE phantommodump
# Example uses mass unit = 1e6 Msun and length unit = 1 Rsun.
beta = 0.85              ! penetration factor
mh = 1.0                 ! mass of black hole (code units)
ms = 1e-6                ! mass of star (code units)
rs = 1.0                 ! radius of star (code units)
theta = 0.               ! stellar rotation with respect to y-axis (in degrees)
r0 = 500.                ! starting distance (code units)
ecc = 1.                 ! eccentricity of stellar orbit (1 for parabolic)
incline = 0.             ! inclination (in x-z plane)
use binary = F           ! true/false
use sink = F             ! true/false

# Optional parameters for use binary = T
# iorigin = 0                  ! 0 = COM of BBH, 1 = Sink 1, 2 = Sink 2
# Mh2 = 1.0                    ! mass of second black hole (code units)
# ecc_binary = 1.              ! eccenticity of black hole binary (1 for parabolic)
# semimajoraxis_binary = 1000. ! sepration between the two black holes (code units)

# Optional parameter when compiled with GR
# a = 1.                       ! spin of SMBH
"""
PREFIX = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,19}")
SETUP_NAME = re.compile(r"[A-Za-z0-9_.+-]+")
BUILD_TARGETS = {"phantom": "make", "setup": "make setup", "moddump": "make moddump"}
DEFAULT_MODFILE = "moddump_tidal.f90"


def option_catalog(root):
    setups = set()
    modfiles = set()
    for name in ("Makefile", "Makefile_setups"):
        path = root / "build" / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            code = line.split("#", 1)[0].strip()
            requirement = re.fullmatch(r"ifn?eq\s*\(\s*\$\([ \t]*SETUP[ \t]*\)\s*,\s*([^,)]+)\s*\)", code)
            if requirement:
                candidate = requirement[1].strip(" \t\"'")
                if SETUP_NAME.fullmatch(candidate):
                    setups.add(candidate)
            module = re.fullmatch(r"MODFILE\s*[:+?]?=\s*(.+)", code)
            if module and not any(ch in module[1] for ch in ("$", "\\")):
                modfiles.add(module[1])
    modfiles.update(path.name for path in (root / "src").rglob("moddump_*")
                    if path.suffix.lower() in (".f90", ".f"))
    return sorted(setups, key=str.casefold), sorted(modfiles, key=str.casefold)


def searchable_combo():
    field = combo([])
    field.setEditable(True)
    field.setInsertPolicy(QComboBox.NoInsert)
    field.lineEdit().setClearButtonEnabled(True)
    completer = field.completer()
    completer.setCompletionMode(QCompleter.PopupCompletion)
    completer.setCaseSensitivity(Qt.CaseInsensitive)
    completer.setFilterMode(Qt.MatchContains)
    return field


def command_editor(text):
    editor = QPlainTextEdit(text)
    editor.setObjectName("editor")
    editor.setFixedHeight(82)
    return editor


class Workflow(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.path = self.original = self.directory = None
        self.queue = []
        self.next_input = None
        self.full_initials = []
        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(10)
        column(self).addWidget(split)
        process, left = panel("编译", 16)
        self.setup = searchable_combo()
        self.modfile = searchable_combo()
        self.reload_catalog()
        fields = form()
        fields.addRow("SETUP", self.setup)
        fields.addRow("MODFILE", self.modfile)
        left.addLayout(fields)
        left.addWidget(button("生成 Makefile", self.write_make))
        left.addWidget(label("每行可追加 DEBUG=yes、SETUP=star 等参数。MODFILE 预设用于 make moddump。", "muted", True))
        self.extra_args = {}
        for target, caption in BUILD_TARGETS.items():
            action = button(caption, lambda checked=False, key=target: self.build(key))
            action.setFixedWidth(124)
            extra = edit(hint="额外参数，可覆盖预设")
            self.extra_args[target] = extra
            preset = button("预设", lambda checked=False, key=target: self.edit_presets(key))
            preset.setToolTip(f"为 {caption} 搜索并设置专用的 SETUP 或 MODFILE")
            left.addLayout(row(action, extra, preset))
        left.addWidget(button("编译三个程序", lambda: self.build(), "primary"))
        self.build_info = label("", "note", True)
        self.build_info.hide()
        left.addWidget(self.build_info)
        left.addWidget(label("自定命令", "title"))
        self.prepare_script = command_editor(self.setup_command())
        left.addWidget(self.prepare_script)
        compile_preset = button("添加命令")
        menu = QMenu(compile_preset)
        for target, caption in BUILD_TARGETS.items():
            menu.addAction(caption, lambda checked=False, key=target: self.append_build(key))
        menu.addAction("演化命令", self.append_evolution)
        compile_preset.setMenu(menu)
        left.addLayout(row(compile_preset, button("运行setup", self.append_setup), button("修改dump", self.append_orbit)))
        left.addLayout(row(button("添加日志指令", self.append_log), None,
                           button("执行命令", lambda: self.run(self.prepare_script), "primary")))
        left.addStretch()
        split.addWidget(scroll(process))

        editor, right = panel("", 18)
        self.files = combo([])
        self.files.activated.connect(self.choose_file)
        right.addLayout(row(label("参数文件", "title"), self.files, button("重新读取目录", self.reload_file)))
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("editor")
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.subtitle = label("", "muted", True)
        right.addWidget(self.subtitle)
        right.addWidget(self.editor, 1)
        self.save = button("备份并保存", self.save_file, "primary")
        self.save_only = button("仅保存（不备份）", lambda: self.save_file(make_backup=False))
        self.editor.document().modificationChanged.connect(self.modified)
        right.addLayout(row(button("新建恒星模板", lambda: self.create("star")),
                            button("新建轨道模板", lambda: self.create("orbit")), button("清空", self.clear_editor)))
        right.addLayout(row(None, self.save, self.save_only))
        split.addWidget(editor)
        split.setSizes([470, 700])
        split.setChildrenCollapsible(False)

    def reload_catalog(self):
        setups, modfiles = option_catalog(self.window.phantom)
        for widget, values, preferred in ((self.setup, setups, "splitstar"),
                                           (self.modfile, ["", *modfiles], DEFAULT_MODFILE)):
            current = widget.currentText() if widget.count() else preferred
            widget.blockSignals(True)
            widget.clear()
            widget.addItems(values)
            fallback = preferred if preferred in values else next(iter(values), "")
            widget.setCurrentText(current if current in values else fallback)
            widget.blockSignals(False)
        self.setup.lineEdit().setPlaceholderText("搜索物理设置")
        self.modfile.lineEdit().setPlaceholderText("从 SETUP 取默认值")

    def modified(self, dirty):
        editable = dirty and self.path is not None
        self.save.setEnabled(editable)
        self.save_only.setEnabled(editable)
        if self.path:
            self.subtitle.setText(self.path.name + ("  ·  尚未保存" if dirty else ""))
        else:
            self.subtitle.setText("可以新建模板，或选择包含参数文件的目录。")

    def discard_ok(self):
        return (not self.editor.document().isModified() or
                QMessageBox.question(self, "尚未保存", "放弃编辑器中的修改？") == QMessageBox.Yes)

    def load(self, directory, headers):
        different = self.directory != directory
        self.directory = directory
        if different:
            self.path = None
            self.editor.clear()
            makefile = directory / "Makefile"
            configured = (re.search(r"(?m)^[ \t]*SETUP\s*[:?]?=\s*(\S+)", makefile.read_text(errors="replace"))
                          if makefile.is_file() else None)
            if configured and SETUP_NAME.fullmatch(configured[1]):
                self.setup.setCurrentText(configured[1])
            else:
                star = directory / "star.setup"
                if star.is_file():
                    self.setup.setCurrentText("splitstar" if "multires_scheme" in load_options(star) else "star")
        self.load_file_list()
        if different:
            self.prepare_script.setPlainText(self.setup_command())
        self.next_input = None
        self.full_initials = [header["name"] for header in headers if header["kind"] == "Full"]
        version = directory / "phantom_version"
        flags = ""
        if version.is_file():
            flags = next((line.split(":", 1)[1].strip() for line in version.read_text(errors="replace").splitlines()
                          if "Pre-processor flags used:" in line), "")
        self.build_info.setText(f"当前编译  {flags}")
        self.build_info.setVisible(bool(flags))

    def load_file_list(self, *, reload=False):
        names = sorted(p.name for p in self.directory.iterdir() if p.is_file()
                       and p.suffix.lower() in (".setup", ".in", ".tdeparams"))
        dirty = self.editor.document().isModified() and not reload
        if dirty and self.path.name not in names:
            names.append(self.path.name)
        self.files.clear()
        self.files.addItems(names)
        if self.next_input in names and not dirty:
            self.files.setCurrentText(self.next_input)
            self.window.planner.files.setCurrentText(self.next_input)
        elif self.path and self.path.name in names:
            self.files.setCurrentText(self.path.name)
        elif "star.setup" in names:
            self.files.setCurrentText("star.setup")
        if not dirty:
            self.open_file(self.files.currentText())

    def open_file(self, name):
        try:
            path = self.directory / name if name else None
            raw = path.read_bytes() if path and path.exists() else None
            text = raw.decode("utf-8") if raw is not None else ""
            self.path, self.original = path, raw
            self.editor.setReadOnly(not name)
            self.editor.setPlainText(text)
            self.editor.document().setModified(False)
            self.modified(False)
        except (OSError, UnicodeError) as exc:
            self.window.error(str(exc))

    def choose_file(self, index):
        if self.discard_ok():
            self.open_file(self.files.itemText(index))
        elif self.path:
            self.files.setCurrentText(self.path.name)

    def reload_file(self):
        if self.discard_ok():
            self.load_file_list(reload=True)

    def clear_editor(self):
        if self.path and self.editor.toPlainText() and QMessageBox.question(
                self, "清空参数文本", "清空当前编辑器中的全部内容？") == QMessageBox.Yes:
            cursor = self.editor.textCursor()
            cursor.select(QTextCursor.Document)
            cursor.removeSelectedText()

    def reload_if_clean(self, path):
        if path == self.path and not self.editor.document().isModified():
            self.open_file(path.name)

    def save_file(self, *, make_backup=True):
        if self.window.busy():
            self.window.log("有任务正在运行，请等待结束后保存。")
            return
        try:
            text = self.editor.toPlainText()
            if self.original and b"\r\n" in self.original:
                text = text.replace("\n", "\r\n")
            backup = save_checked(self.path, self.original, text, make_backup=make_backup)
            self.window.log(f"已保存 {self.path.name}" + (f" · 备份 {backup.name}" if backup else ""))
            self.open_file(self.path.name)
            self.window.case_files.reload_if_clean(self.path)
            self.window.refresh()
        except (OSError, ValueError) as exc:
            self.window.error(str(exc))

    def create(self, kind):
        if not self.discard_ok():
            return
        if kind == "orbit":
            name, template = "tde.tdeparams", ORBIT
        else:
            prefix = self.choose_prefix("恒星模板")
            if prefix is None:
                return
            name = prefix + ".setup"
            try:
                args = self.build_args("setup")
            except ValueError as exc:
                self.window.error(str(exc))
                return
            selected = next((token[6:] for token in reversed(args) if token.startswith("SETUP=")), "")
            template = STAR + (SPLIT if selected in ("splitstar", "testsplitstar") else "")
        if (self.directory / name).exists():
            self.window.log(f"{name} 已存在，已打开原文件。")
        if self.files.findText(name) < 0:
            self.files.addItem(name)
        self.files.setCurrentText(name)
        self.open_file(name)
        if self.original is None:
            self.editor.setPlainText(template)
            self.editor.document().setModified(True)

    def write_make(self):
        script = self.window.phantom / "scripts" / "writemake.sh"
        target = self.directory / "Makefile"
        if target.exists():
            self.window.error("该目录已有 Makefile。可直接编译，界面所选 SETUP 优先。")
            return False
        if not script.is_file() or not re.fullmatch(r"[\w./+-]+", str(self.window.phantom)):
            self.window.error("请检查 Phantom 源码路径，writemake 要求路径不含空格和 shell 特殊字符。")
            return False
        try:
            setup = self.selected_setup()
            result = subprocess.run(["bash", str(script), setup],
                                    capture_output=True, text=True, timeout=10, check=True)
            save_checked(target, None, result.stdout)
            self.window.log(f"已生成 {target} · SETUP={setup}")
            return True
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            self.window.error(str(exc))
            return False

    def selected_setup(self):
        setup = self.setup.currentText().strip()
        if not SETUP_NAME.fullmatch(setup):
            raise ValueError("请填写有效的 SETUP")
        return setup

    def build_args(self, target):
        try:
            extra = shlex.split(self.extra_args[target].text())
        except ValueError as exc:
            raise ValueError(f"{BUILD_TARGETS[target]} 的附加参数引号不匹配") from exc
        args = ["make"]
        if target != "phantom":
            args.append(target)
        if not any(arg.startswith("SETUP=") for arg in extra):
            args.append("SETUP=" + self.selected_setup())
        modfile = self.modfile.currentText().strip()
        if target == "moddump" and modfile and not any(arg.startswith("MODFILE=") for arg in extra):
            args.append("MODFILE=" + modfile)
        return args + extra

    def edit_presets(self, target):
        extra = self.extra_args[target]
        try:
            current = shlex.split(extra.text())
        except ValueError:
            self.window.error("请先修正附加参数中的引号。")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{BUILD_TARGETS[target]} 参数预设")
        dialog.resize(470, 150)
        body = column(dialog, 18)
        fields = form()
        overrides = {}
        for key, catalog in (("SETUP", self.setup), ("MODFILE", self.modfile)):
            field = searchable_combo()
            values = [catalog.itemText(i) for i in range(catalog.count()) if catalog.itemText(i)]
            field.addItems(["", *values])
            field.lineEdit().setPlaceholderText("留空沿用上方预设")
            value = next((token.split("=", 1)[1] for token in reversed(current) if token.startswith(key + "=")), "")
            field.setCurrentText(value)
            fields.addRow(key, field)
            overrides[key] = field
        body.addLayout(fields)
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        body.addWidget(actions)
        if dialog.exec() == QDialog.Accepted:
            prefixes = tuple(key + "=" for key in overrides)
            args = [arg for arg in current if not arg.startswith(prefixes)]
            args.extend(f"{key}={value}" for key, field in overrides.items() if (value := field.currentText().strip()))
            extra.setText(shlex.join(args))

    def build(self, target=None):
        if self.window.busy():
            return
        makefile = self.directory / "Makefile"
        try:
            commands = [self.build_args(key) for key in ((target,) if target else BUILD_TARGETS)]
            if makefile.is_file():
                match = re.search(r"(?m)^PHANTOMDIR=(.*)$", makefile.read_text(errors="replace"))
                if not match or Path(match[1].strip()).resolve() != self.window.phantom:
                    raise ValueError("Makefile 的 PHANTOMDIR 与当前源码目录不符，请检查路径设置或选用新目录。")
        except (OSError, ValueError) as exc:
            self.window.error(str(exc))
            return
        if not self.confirm("\n".join(shlex.join(args) for args in commands)):
            return
        if not makefile.is_file() and not self.write_make():
            return
        self.queue = commands
        self.advance(True)

    def choose_prefix(self, title):
        default = self.path.stem if self.path and self.path.suffix == ".setup" else "star"
        prefix, accepted = QInputDialog.getText(self, title, "建星前缀", text=default)
        if accepted:
            if PREFIX.fullmatch(prefix.strip()):
                return prefix.strip()
            self.window.error("建星前缀应为 1 至 20 个字母、数字、短横线或下划线，并以字母或数字开头。")
        return None

    @staticmethod
    def setup_command(prefix="star"):
        return shlex.join(["./phantomsetup", prefix])

    @staticmethod
    def evolution_command(name):
        return shlex.join(["./phantom", name])

    @staticmethod
    def append_command(editor, command):
        previous = editor.toPlainText()
        if not previous.strip():
            editor.setPlainText(command)
            editor.document().setModified(True)
        elif previous.strip() != command:
            editor.moveCursor(QTextCursor.End)
            editor.insertPlainText(("" if previous.endswith("\n") else "\n") + command)
        editor.setFocus()

    def append_build(self, target):
        try:
            command = shlex.join(self.build_args(target))
        except ValueError as exc:
            self.window.error(str(exc))
            return
        self.append_command(self.prepare_script, command)

    def append_setup(self):
        prefix = self.choose_prefix("运行setup")
        if prefix is not None:
            self.append_command(self.prepare_script, self.setup_command(prefix))

    def append_orbit(self):
        preferred = "star_00000.tmp"
        choices = list(dict.fromkeys([preferred, *self.full_initials]))
        initial, accepted = QInputDialog.getItem(self, "修改dump", "Full 初态", choices, editable=True)
        if accepted and initial.strip():
            output = "tde_00000" if initial != "tde_00000" else "orbit_00000"
            command = shlex.join(["./phantommoddump", initial.strip(), output, "0.0"])
            self.append_command(self.prepare_script, command)

    def append_evolution(self):
        names = sorted(p.name for p in self.directory.glob("*.in") if p.is_file()) or ["default.in"]
        preferred = self.path.name if self.path and self.path.suffix == ".in" else "tde.in"
        index = names.index(preferred) if preferred in names else 0
        name, accepted = QInputDialog.getItem(self, "添加演化命令", "输入文件", names, index, editable=True)
        if accepted and name.strip():
            self.append_command(self.prepare_script, self.evolution_command(name.strip()))

    def append_log(self):
        cursor = self.prepare_script.textCursor()
        if not cursor.block().text().strip():
            cursor.movePosition(QTextCursor.End)
            while not cursor.block().text().strip() and cursor.movePosition(QTextCursor.PreviousBlock):
                pass
        command = cursor.block().text().strip()
        if command and not command.startswith("#") and not command.endswith("2>&1 | tee simu.log"):
            cursor.movePosition(QTextCursor.EndOfBlock)
            cursor.insertText(" 2>&1 | tee simu.log")
            self.prepare_script.setTextCursor(cursor)
            self.prepare_script.setFocus()

    def input_timestamps(self):
        stamps = {}
        for path in self.directory.glob("*.in"):
            try:
                stamps[path.name] = path.stat().st_mtime_ns
            except FileNotFoundError:
                pass
        return stamps

    def run(self, editor):
        if self.window.busy():
            return
        if self.editor.document().isModified():
            self.window.error("参数文件有未保存的编辑，请先保存或重新读取。")
            return
        script = editor.toPlainText().strip()
        if not script:
            self.window.error("请输入要执行的命令。")
            return
        if not self.confirm(script):
            return
        before = self.input_timestamps()

        def finished(success):
            after = self.input_timestamps()
            changed = [name for name, stamp in after.items() if stamp != before.get(name)]
            self.next_input = max(changed, key=after.get, default=None) if success else None
            self.window.refresh()

        self.window.launch(script, self.directory, finished, shell=True, interactive=True)

    def confirm(self, preview):
        dialog = QMessageBox(QMessageBox.Question, "执行本地任务",
                             f"工作目录\n{self.directory}", QMessageBox.Yes | QMessageBox.Cancel, self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setInformativeText(preview if len(preview) < 500 else "展开详细信息查看命令。")
        dialog.setDetailedText(preview)
        dialog.setDefaultButton(QMessageBox.Cancel)
        return dialog.exec() == QMessageBox.Yes

    def advance(self, success):
        if success and self.queue:
            args = self.queue.pop(0)
            self.window.launch(args, self.directory, self.advance)
        else:
            if not success:
                self.next_input = None
            self.queue.clear()
            self.window.refresh()
