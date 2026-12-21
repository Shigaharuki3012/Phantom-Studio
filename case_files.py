"""Browse, edit and archive files in the active simulation directory."""
import codecs
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import unicodedata
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PySide6.QtCore import QDir, QModelIndex, Qt
from PySide6.QtWidgets import QFileSystemModel, QHeaderView, QMessageBox, QPlainTextEdit, QSplitter, QTreeView, QWidget

from model import save_checked
from widgets import button, column, label, panel, row


class CaseFiles(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.directory = self.path = None
        self.original = None
        split = QSplitter(Qt.Horizontal)
        column(self).addWidget(split)
        listing, left = panel("算例文件")
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setOption(QFileSystemModel.DontResolveSymlinks)
        self.model.setFilter(QDir.AllEntries | QDir.NoDotAndDotDot | QDir.Hidden | QDir.System)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setColumnHidden(2, True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for column_index in (1, 3):
            self.tree.header().setSectionResizeMode(column_index, QHeaderView.ResizeToContents)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.selectionModel().currentChanged.connect(self.select)
        left.addWidget(self.tree, 1)
        left.addWidget(button("重新读取当前文件", self.reload))
        split.addWidget(listing)
        content, right = panel()
        self.heading = label("选择一个文件", "title", True)
        self.detail = label("", "muted", True)
        right.addWidget(self.heading)
        right.addWidget(self.detail)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("editor")
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.editor.setReadOnly(True)
        right.addWidget(self.editor, 1)
        self.save = button("保存", self.save_file, "primary")
        self.save.setEnabled(False)
        right.addLayout(row(None, self.save))
        self.editor.document().modificationChanged.connect(self.modified)
        split.addWidget(content)
        split.setSizes([375, 730])

    def load(self, directory, _headers):
        if directory != self.directory:
            self.directory = directory
            self.tree.setRootIndex(self.model.setRootPath(str(directory)))
            self.tree.setCurrentIndex(QModelIndex())
            self.show_file(None)

    def modified(self, dirty):
        self.save.setEnabled(dirty and not self.editor.isReadOnly())

    def discard_ok(self):
        return not self.editor.document().isModified() or QMessageBox.question(
            self, "文件尚未保存", "放弃文件查看中的修改？") == QMessageBox.Yes

    def select(self, current, previous):
        if self.discard_ok():
            self.show_file(Path(self.model.filePath(current)) if current.isValid() else None)
        else:
            self.tree.selectionModel().blockSignals(True)
            self.tree.setCurrentIndex(previous)
            self.tree.selectionModel().blockSignals(False)

    def reload(self):
        if self.discard_ok():
            self.show_file(self.path)

    def show_file(self, path):
        if path:
            path = path.parent.resolve() / path.name
            if not path.is_relative_to(self.directory):
                path = None
        self.path = path
        self.original = None
        self.editor.setReadOnly(True)
        self.editor.clear()
        self.heading.setText(str(path.relative_to(self.directory)) if path else "选择一个文件")
        self.detail.clear()
        if not path or path.is_dir():
            return
        try:
            if path.is_symlink() or not path.is_file():
                self.detail.setText("链接或特殊文件 · 可在 Finder 中查看。")
                return
            with path.open("rb") as stream:
                sample = stream.read(8192)
                if sample.startswith(codecs.BOM_UTF8):
                    encoding, bom = "utf-8", codecs.BOM_UTF8
                elif sample.startswith(codecs.BOM_UTF16_LE):
                    encoding, bom = "utf-16-le", codecs.BOM_UTF16_LE
                elif sample.startswith(codecs.BOM_UTF16_BE):
                    encoding, bom = "utf-16-be", codecs.BOM_UTF16_BE
                elif b"\x00" in sample:
                    self.detail.setText(f"二进制文件 · {path.stat().st_size:,} B")
                    return
                else:
                    encoding, bom = "utf-8", b""
                raw = sample + stream.read()
            text = raw[len(bom):].decode(encoding)
            if any(unicodedata.category(char) == "Cc" and char not in "\n\r\t\f\x1b" for char in text):
                self.detail.setText(f"二进制文件 · {len(raw):,} B")
                return
        except UnicodeDecodeError:
            self.detail.setText("此文件无法以 UTF-8 或带 BOM 的 UTF-16 打开。")
            return
        except OSError as exc:
            self.detail.setText(str(exc))
            return
        self.original = raw
        self.encoding = encoding
        self.bom = bom
        self.crlf = "\r\n" in text
        self.editor.setPlainText(text)
        self.editor.setReadOnly(False)
        self.detail.setText(f"{encoding.upper()} 文本 · {len(raw):,} B")

    def save_file(self):
        if self.original is None or not self.editor.document().isModified():
            return
        try:
            text = self.editor.toPlainText()
            if self.crlf:
                text = text.replace("\n", "\r\n")
            save_checked(self.path, self.original, self.bom + text.encode(self.encoding), make_backup=False)
            self.window.log(f"已保存 {self.path}")
            self.show_file(self.path)
            self.window.workflow.reload_if_clean(self.path)
            planner = self.window.planner
            if planner.path == self.path and not planner.editing:
                planner.read_input(self.path.name)
        except (OSError, ValueError) as exc:
            self.window.error(str(exc))

    def reload_if_clean(self, path):
        if path == self.path and not self.editor.document().isModified():
            self.show_file(path)


def archive_case(source, destination):
    """Create a ZIP with relative paths and publish it only after it closes."""
    source, destination = Path(source).resolve(), Path(destination)
    destination = destination.parent.resolve() / destination.name
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".phantom-zip-", delete=False) as file:
        temporary = Path(file.name)
    try:
        def fail(error):
            raise error

        if not source.is_dir() or destination.is_dir():
            raise ValueError("请检查算例目录和 ZIP 目标")
        with ZipFile(temporary, "w", ZIP_DEFLATED, compresslevel=4) as archive:
            for directory, subdirs, names in os.walk(source, onerror=fail):
                folder = Path(directory)
                arcpath = Path(source.name or "case") / folder.relative_to(source)
                archive.write(folder, arcpath)
                for name in subdirs + names:
                    path = folder / name
                    if path in (temporary, destination):
                        continue
                    status = path.lstat()
                    if stat.S_ISLNK(status.st_mode):
                        entry = ZipInfo((arcpath / name).as_posix())
                        entry.create_system = 3
                        entry.external_attr = status.st_mode << 16
                        archive.writestr(entry, os.readlink(path))
                    elif stat.S_ISREG(status.st_mode):
                        archive.write(path, arcpath / name)
                    elif not stat.S_ISDIR(status.st_mode):
                        raise ValueError(f"ZIP 无法归档特殊文件 {path}")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *args: sys.exit(1))
    archive_case(*sys.argv[1:])
