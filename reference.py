"""Searchable command examples and input options from the selected Phantom checkout."""
from collections import defaultdict
from dataclasses import dataclass
import re

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QListWidget, QPlainTextEdit, QSplitter, QTabWidget, QWidget

from widgets import button, column, edit, form, label, row


PHANTOM_URL = "https://github.com/danieljprice/phantom"
DOCS_URL = "https://phantomsph.readthedocs.io/en/latest/"
STUDIO_URL = "https://github.com/Shigaharuki3012/Phantom-Studio"
QUOTED = r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\""
FORTRAN_TOKEN = re.compile(rf"{QUOTED}|!.*$|[^!'\"]+|.", re.MULTILINE)
CALL = re.compile(r"\bcall\s+(read_inopt|write_inopt)\s*\(", re.IGNORECASE)
ARG_TOKEN = re.compile(rf"{QUOTED}|[(),]|\[[^\]]*\]|[^(),]", re.DOTALL)
COMMAND = re.compile(
    r"(?:(?:\S+=\S+\s+)*(?:(?:\S*/)?(?:make|gmake|mpirun|mpiexec|srun|qsub|sbatch|qstat|squeue|"
    r"gfortran|curl|wget|pip|pip3|python|python3|git|ssh|scp|rsync|cd|mkdir|cp|mv|chmod|"
    r"export|source|module|spack|splash|ssplash|asplash|ev2dot|ev2gif|phantom[\w-]*)\b)"
    r"|(?:\S*/)?[\w.-]+\.sh\b|~/\S*phantom\S*)"
)


@dataclass(frozen=True)
class Entry:
    name: str
    detail: str
    source: str = ""
    url: str = ""

    def matches(self, query):
        haystack = f"{self.name} {self.detail} {self.source}".casefold()
        return all(word in haystack or "{编号}" in self.name and
                   re.sub(r"\d+$", "{编号}", word) in self.name.casefold()
                   for word in query.casefold().split())


def documentation_commands(root):
    entries = {}
    for path in sorted((root / "docs").rglob("*.rst")):
        relative = path.relative_to(root / "docs")
        url = DOCS_URL + relative.with_suffix(".html").as_posix()
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        title = next((a.strip() for a, b in zip(lines, lines[1:])
                      if a.strip() and re.fullmatch(r"[=\-~]{4,}", b.strip())), relative.stem)
        i = 0
        while i < len(lines):
            line = lines[i]
            start = i + 1
            prompt = re.match(r"\s*(?:\d+(?:\.\d+)*\s+)?[\$%]\s+(.*)", line)
            code = prompt[1].strip() if prompt else line.strip()
            if code and (prompt or (line.startswith((" ", "\t")) and COMMAND.match(code))):
                while code.endswith("\\") and i + 1 < len(lines):
                    i += 1
                    code += "\n" + lines[i].strip()
                entries.setdefault(code, Entry(code, f"{title}\n\n{code}",
                                               f"docs/{relative}:{start}", url))
            i += 1
    return list(entries.values())


def split_arguments(text, start):
    depth = 0
    fields = []
    offset = start
    for token in ARG_TOKEN.finditer(text, start):
        part = token.group()
        if part == "(":
            depth += 1
        elif part == ")":
            if depth == 0:
                fields.append(text[offset:token.start()].strip())
                return fields
            depth -= 1
        elif part == "," and depth == 0:
            fields.append(text[offset:token.start()].strip())
            offset = token.end()
        elif part == "\n" and depth == 0:
            return []
    return []


def fortran_statements(path, text=None):
    """Yield logical statements, preserving string literals and source lines."""
    pending = []
    start = 0
    if text is None:
        text = path.read_text(encoding="utf-8", errors="replace")
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith(("!", "#")):
            continue
        if not pending:
            start = n
        uncommented = "".join(token.group() for token in FORTRAN_TOKEN.finditer(line)
                              if not token.group().startswith("!")).strip()
        continued = uncommented.endswith("&")
        pending.append(uncommented.lstrip("&").removesuffix("&").strip())
        if not continued:
            yield start, " ".join(pending)
            pending.clear()


def option_name(expression):
    match = re.match(QUOTED, expression)
    if match:
        key = match.group()[1:-1]
        if key:
            return key + ("{编号}" if expression[match.end():].strip() else "")
    return expression


def unit_groups(root):
    path = root / "src/main/units.f90"
    groups = defaultdict(list)
    if path.is_file():
        inside = False
        aliases = []
        for _, statement in fortran_statements(path):
            if re.match(r"subroutine select_unit\b", statement, re.IGNORECASE):
                inside = True
            if inside and re.match(r"end subroutine select_unit\b", statement, re.IGNORECASE):
                break
            if inside and re.match(r"case\s*\(", statement, re.IGNORECASE):
                aliases = [item[1:-1] for item in re.findall(QUOTED, statement)]
            if inside and (kind := re.fullmatch(r"utype\s*=\s*'(\w+)'", statement)):
                groups[kind[1]].extend(aliases)
                aliases = []
    return groups


def unit_summary(root, dimension):
    names = unit_groups(root)[dimension]
    if not names:
        names = ("solarm", "msun", "earthm", "jupiterm", "g") if dimension == "mass" else (
            "solarr", "rsun", "au", "pc", "km", "cm")
    example = "123*solarm 或 123 solarm" if dimension == "mass" else "2*solarr 或 2 rsun"
    return (f"单位和别名\n{', '.join(dict.fromkeys(names))}\n\n"
            f"Phantom 接受单位名，也接受数值在前的倍率，例如 {example}。"
            "倍率可使用科学计数法。解析器读取一个倍率和一个单位，"
            "因此乘法链、除法和括号表达式无法用于组合单位。")


def detailed_options(root):
    from workflow import option_catalog

    length, mass = unit_summary(root, "length"), unit_summary(root, "mass")
    profiles = root / "src/setup/set_star_utils.f90"
    entries = {
        "mass_unit": (mass, "src/main/units.f90，src/setup/set_units.f90"),
        "dist_unit": (length, "src/main/units.f90，src/setup/set_units.f90"),
        "rstar{编号}": ("恒星半径。可输入纯数值（code length），或使用长度单位。\n\n" + length,
                        "src/setup/set_star.f90"),
        "mstar{编号}": ("恒星质量。可输入纯数值（code mass），或使用质量单位。"
                        "均匀密度球还支持输入平均密度，例如 2 g/cm^3。\n\n" + mass,
                        "src/setup/set_star.f90"),
    }
    setups, modfiles = option_catalog(root)
    for name, choices, path in (("setup", setups, "build/Makefile_setups"),
                                ("modfile", modfiles, "src/utils")):
        if choices:
            entries[name] = ("编译选项\n\n" + "\n".join(choices), path)
    eos = root / "docs/physics/eos-list.rst"
    if eos.is_file():
        rows = re.findall(r"^\|\s*(\d+)\s*\|\s*\*\*(.*?)\*\*", eos.read_text(), re.MULTILINE)
        if rows:
            entries["ieos"] = ("\n".join(f"{value}  {meaning}" for value, meaning in rows),
                               "docs/physics/eos-list.rst")
    if profiles.is_file():
        for line, statement in fortran_statements(profiles):
            if re.search(r"\bprofile_opt\s*\(0:nprofile_opts\)\s*=", statement, re.IGNORECASE):
                names = [item[1:-1].strip() for item in re.findall(QUOTED, statement)]
                entries["iprofile{编号}"] = ("\n".join(f"{i}  {name}" for i, name in enumerate(names)),
                                             f"src/setup/set_star_utils.f90:{line}")
                break
    return entries


def compile_options(root):
    path = root / "docs/user-guide/config.rst"
    if not path.is_file():
        return {}
    table = {}
    key = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("|"):
            key = None
            continue
        values = [cell.strip() for cell in line.split("|")[1:-1]]
        if len(values) != 4:
            key = None
        elif re.fullmatch(r"[A-Z][A-Z0-9_]+", values[0]):
            key = values[0]
            table[key] = values[1:]
        elif key and not values[0]:
            table[key] = [" ".join(filter(None, pair)) for pair in zip(table[key], values[1:])]
    return table


def source_options(root):
    records = defaultdict(lambda: defaultdict(set))
    names = {}
    for path in sorted((root / "src").rglob("*")):
        if path.suffix.lower() not in (".f90", ".f", ".f08"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "inopt" not in text.lower():
            continue
        relative = path.relative_to(root).as_posix()
        for line, statement in fortran_statements(path, text):
            for match in CALL.finditer(statement):
                args = split_arguments(statement, match.end())
                if len(args) < 3:
                    continue
                name = option_name(args[1])
                key = name.casefold()
                names.setdefault(key, name)
                if match[1].lower() == "write_inopt":
                    description = args[2].strip("'\"")
                else:
                    description = " · ".join(value for value in args[3:]
                                             if re.match(r"(min|max|default)\s*=", value, re.IGNORECASE))
                if description or not records[key][relative]:
                    records[key][relative].add((line, description))
    detailed = detailed_options(root)
    for name, (allowed, default, description) in compile_options(root).items():
        key = name.lower()
        source = "docs/user-guide/config.rst"
        values = f"{description}\n可选值  {allowed}\n默认值  {default}"
        if key in detailed:
            detail, source = detailed[key]
            values = detail + "\n\n" + values
        detailed[key] = values, source
        names.setdefault(key, name)
    entries = []
    for key in sorted(records.keys() | detailed.keys()):
        description, primary = detailed.get(key, ("", ""))
        sources = records.get(key, {})
        sections = [description] if description else []
        for source, values in sources.items():
            details = "\n".join(f"  {line}  {text}".rstrip() for line, text in sorted(values))
            sections.append(f"{source}\n{details}")
        name = names.get(key, key)
        if "{编号}" in name:
            name = f"{name.replace('{编号}', '1')}  ·  {name}"
        entries.append(Entry(name, "\n\n".join(sections), primary or next(iter(sources), "")))
    return entries


class SearchPage(QWidget):
    def __init__(self, entries, custom=None, parent=None):
        super().__init__(parent)
        self.entries = entries
        self.custom = custom
        content = column(self, 12)
        self.search = edit("", "搜索")
        self.search.textChanged.connect(self.refresh)
        tools = row(self.search)
        if custom is not None:
            tools.addWidget(button("添加常用命令", self.add_command))
            tools.addWidget(button("删除常用命令", self.remove_command))
        content.addLayout(tools)
        self.count = label("", "muted")
        content.addWidget(self.count)
        split = QSplitter()
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self.show_entry)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        split.addWidget(self.list)
        split.addWidget(self.detail)
        split.setSizes([350, 510])
        content.addWidget(split, 1)
        self.copy = button("复制命令", self.copy_command)
        self.open_doc = button("打开文档", self.open_documentation)
        if custom is not None:
            content.addLayout(row(None, self.copy, self.open_doc))
        self.visible = []
        self.refresh()

    def refresh(self):
        custom = self.custom_entries()
        self.visible = [e for e in custom + self.entries if e.matches(self.search.text())]
        self.list.blockSignals(True)
        self.list.clear()
        self.list.addItems([("★ " if e.source == "常用命令" else "") + e.name.splitlines()[0] for e in self.visible])
        self.list.blockSignals(False)
        self.count.setText(f"{len(self.visible):,} 条")
        self.list.setCurrentRow(0 if self.visible else -1)
        self.show_entry(self.list.currentRow())

    def custom_entries(self):
        if self.custom is None:
            return []
        return [Entry(item["command"], item["title"] + "\n\n" + item["command"], "常用命令")
                for item in self.custom()]

    def show_entry(self, i):
        entry = self.visible[i] if 0 <= i < len(self.visible) else None
        self.detail.setPlainText("\n\n".join(filter(None, (entry.detail, entry.source))) if entry else "")
        self.copy.setEnabled(entry is not None)
        self.open_doc.setEnabled(bool(entry and entry.url))

    def copy_command(self):
        QApplication.clipboard().setText(self.visible[self.list.currentRow()].name)

    def open_documentation(self):
        QDesktopServices.openUrl(QUrl(self.visible[self.list.currentRow()].url))

    def add_command(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("添加常用命令")
        layout = column(dialog, 14)
        fields = form()
        title = QLineEdit()
        command = QPlainTextEdit()
        fields.addRow("标题", title)
        fields.addRow("命令", command)
        layout.addLayout(fields)
        save = button("添加", dialog.accept, "primary")
        save.setEnabled(False)
        command.textChanged.connect(lambda: save.setEnabled(bool(command.toPlainText().strip())))
        layout.addLayout(row(None, button("取消", dialog.reject), save))
        if dialog.exec() == QDialog.Accepted:
            code = command.toPlainText().strip()
            self.custom(items=[*self.custom(), {"title": title.text().strip(), "command": code}])
            self.search.clear()
            self.refresh()

    def remove_command(self):
        i = self.list.currentRow()
        if i >= 0 and self.visible[i].source == "常用命令":
            code = self.visible[i].name
            self.custom(items=[item for item in self.custom() if item["command"] != code])
            self.refresh()


def open_reference(window, *, parameters=False):
    dialog = QDialog(window)
    dialog.setWindowTitle("命令帮助")
    dialog.resize(970, 620)
    layout = column(dialog)
    tabs = QTabWidget()
    key = window.phantom
    if getattr(window, "reference_root", None) != key:
        try:
            window.reference_commands = documentation_commands(key)
            window.reference_options = source_options(key)
        except OSError as exc:
            window.error(str(exc))
            return
        window.reference_root = key
    tabs.addTab(SearchPage(window.reference_commands, window.favourite_commands), "命令")
    tabs.addTab(SearchPage(window.reference_options), "参数可选项查询")
    layout.addWidget(tabs)
    tabs.setCurrentIndex(int(parameters))
    dialog.exec()
