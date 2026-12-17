"""Manual image renaming tab for PaperB&W."""

import os
import logging
import re
import sqlite3
from pathlib import Path
from threading import Event

import pypdfium2 as pdfium

from PySide6.QtCore import QObject, QRunnable, QSize, QThread, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QInputDialog,
    QVBoxLayout,
    QWidget,
)

from batch import is_valid_pdf
from document_group import GroupCancelled, build_document
from progress_store import ProgressStore
from resume_dialog import choose_existing_run


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".pdf"}
INVALID_NAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class SelectAllLineEdit(QLineEdit):
    focused = Signal()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        self.selectAll()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.focused.emit()


class TemplateManagerDialog(QDialog):
    def __init__(self, templates: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schnellvorlagen verwalten")
        self.templates = [dict(template) for template in templates]
        layout = QVBoxLayout(self)
        self.template_list = QListWidget()
        layout.addWidget(self.template_list)

        actions = QHBoxLayout()
        self.add_button = QPushButton("Hinzufügen")
        self.add_button.clicked.connect(self.add_template)
        actions.addWidget(self.add_button)
        self.rename_button = QPushButton("Umbenennen")
        self.rename_button.clicked.connect(self.rename_template)
        actions.addWidget(self.rename_button)
        self.delete_button = QPushButton("Löschen")
        self.delete_button.clicked.connect(self.delete_template)
        actions.addWidget(self.delete_button)
        self.up_button = QPushButton("Nach oben")
        self.up_button.clicked.connect(lambda: self.move_template(-1))
        actions.addWidget(self.up_button)
        self.down_button = QPushButton("Nach unten")
        self.down_button.clicked.connect(lambda: self.move_template(1))
        actions.addWidget(self.down_button)
        layout.addLayout(actions)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self, selected: int = 0) -> None:
        self.template_list.clear()
        for template in self.templates:
            self.template_list.addItem(template["name"])
        if self.templates:
            self.template_list.setCurrentRow(
                min(max(selected, 0), len(self.templates) - 1)
            )

    def add_template(self) -> None:
        name, accepted = QInputDialog.getText(self, "Vorlage hinzufügen", "Name:")
        name = name.strip()
        if not accepted:
            return
        if not name:
            QMessageBox.warning(self, "Ungültige Vorlage", "Bitte einen Namen eingeben.")
            return
        self.templates.append(
            {"name": name, "prefix": f"{name}_", "document_type": None, "tags": []}
        )
        self.refresh(len(self.templates) - 1)

    def rename_template(self) -> None:
        index = self.template_list.currentRow()
        if index < 0:
            return
        old_name = self.templates[index]["name"]
        name, accepted = QInputDialog.getText(
            self, "Vorlage umbenennen", "Name:", text=old_name
        )
        name = name.strip()
        if not accepted:
            return
        if not name:
            QMessageBox.warning(self, "Ungültige Vorlage", "Bitte einen Namen eingeben.")
            return
        self.templates[index]["name"] = name
        self.templates[index]["prefix"] = f"{name}_"
        self.refresh(index)

    def delete_template(self) -> None:
        index = self.template_list.currentRow()
        if index < 0:
            return
        name = self.templates[index]["name"]
        if (
            QMessageBox.question(
                self, "Vorlage löschen", f"Soll die Vorlage „{name}“ gelöscht werden?"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        del self.templates[index]
        self.refresh(index)

    def move_template(self, direction: int) -> None:
        index = self.template_list.currentRow()
        target = index + direction
        if index < 0 or not 0 <= target < len(self.templates):
            return
        self.templates[index], self.templates[target] = (
            self.templates[target],
            self.templates[index],
        )
        self.refresh(target)


def list_supported_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise ValueError("Der ausgewählte Quellordner ist nicht verfügbar.")
    return sorted(
        (
            path
            for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        ),
        key=lambda path: path.name.casefold(),
    )


def read_pdf_preview(path: Path, maximum_size: QSize) -> QImage:
    document = pdfium.PdfDocument(str(path))
    try:
        if len(document) < 1:
            raise ValueError(f"Das PDF kann nicht geöffnet werden: {path.name}")
        page = document[0]
        width, height = page.get_size()
        if width <= 0 or height <= 0:
            raise ValueError("Die erste PDF-Seite hat keine gültige Größe.")
        scale = min(
            maximum_size.width() / width,
            maximum_size.height() / height,
        )
        try:
            rendered = page.render(scale=scale).to_pil().convert("RGBA")
            return QImage(
                rendered.tobytes(),
                rendered.width,
                rendered.height,
                rendered.width * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()
        finally:
            page.close()
    finally:
        document.close()


def validate_new_name(name: str) -> str:
    if not name or not name.strip():
        raise ValueError("Bitte einen neuen Dateinamen eingeben.")
    if name in {".", ".."} or INVALID_NAME_CHARACTERS.search(name):
        raise ValueError("Der Dateiname enthält ungültige Zeichen.")
    if name.endswith((" ", ".")):
        raise ValueError("Der Dateiname darf nicht mit einem Leerzeichen oder Punkt enden.")
    if name.split(".", 1)[0].upper() in RESERVED_NAMES:
        raise ValueError("Dieser Dateiname ist unter Windows nicht zulässig.")
    return name


class RenamePreviewSignals(QObject):
    finished = Signal(int, QImage, str)


class RenamePreviewTask(QRunnable):
    def __init__(self, path: Path, generation: int, maximum_size: QSize):
        super().__init__()
        self.path = path
        self.generation = generation
        self.maximum_size = maximum_size
        self.signals = RenamePreviewSignals()

    def run(self) -> None:
        try:
            if self.path.suffix.lower() == ".pdf":
                image = read_pdf_preview(self.path, self.maximum_size)
            else:
                reader = QImageReader(str(self.path))
                reader.setAutoTransform(True)
                original_size = reader.size()
                if original_size.isValid():
                    scale = min(
                        1.0,
                        self.maximum_size.width() / original_size.width(),
                        self.maximum_size.height() / original_size.height(),
                    )
                    if scale < 1:
                        reader.setScaledSize(
                            QSize(
                                max(1, round(original_size.width() * scale)),
                                max(1, round(original_size.height() * scale)),
                            )
                        )
                image = reader.read()
                if image.isNull():
                    raise ValueError(reader.errorString())
            error = ""
        except Exception as exception:
            logger.exception("Could not load preview for %s", self.path)
            image = QImage()
            error = str(exception)
        self.signals.finished.emit(
            self.generation,
            image,
            error,
        )


class DocumentWorker(QThread):
    result = Signal(str)

    def __init__(self, sources: list[Path], destination: Path):
        super().__init__()
        self.sources = sources
        self.destination = destination
        self.cancelled = Event()

    def run(self) -> None:
        try:
            build_document(self.sources, self.destination, self.cancelled)
            self.result.emit("")
        except GroupCancelled:
            self.result.emit("cancelled")
        except Exception as error:
            logger.exception("Could not create document %s", self.destination)
            self.result.emit(str(error))


class RenameTab(QWidget):
    def __init__(self, store: ProgressStore | None = None, parent=None):
        super().__init__(parent)
        self.store = store or ProgressStore()
        self.files: list[Path] = []
        self.current_index = 0
        self.renamed_count = 0
        self.skipped_count = 0
        self.active_name_field: QLineEdit | None = None
        self.applied_template_prefix: dict[QLineEdit, str] = {}
        self.run_source: Path | None = None
        self.run_destination: Path | None = None
        self.run_items: list[dict] = []
        self.document_members: list[dict] = []
        self.completed_groups: list[dict] = []
        self.total_count = 0
        self.resumed_count = 0
        self.current_item: dict | None = None
        self.document_worker: DocumentWorker | None = None
        self.run_active = False
        self.cancel_requested = False
        self.close_after_document = False
        self.preview_generation = 0
        self.preview_busy = False
        self.preview_pending: tuple[Path, int] | None = None
        self.preview_task: RenamePreviewTask | None = None
        self.current_preview = QImage()
        self.preview_pool = QThreadPool(self)
        self.preview_pool.setMaxThreadCount(1)
        self.group_state_timer = QTimer(self)
        self.group_state_timer.setSingleShot(True)
        self.group_state_timer.setInterval(250)
        self.group_state_timer.timeout.connect(self._persist_document_state)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        folder_row = QHBoxLayout()
        self.select_folder_button = QPushButton("Quellordner auswählen")
        self.select_folder_button.clicked.connect(self.select_folder)
        folder_row.addWidget(self.select_folder_button)
        self.folder_label = QLabel("Kein Quellordner ausgewählt.")
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        folder_row.addWidget(self.folder_label, 1)
        layout.addLayout(folder_row)

        preview_group = QGroupBox("Dateivorschau")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel("Bitte einen Quellordner auswählen.")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(320, 260)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.preview_label.setStyleSheet("background: white; border: 1px solid #808080;")
        preview_layout.addWidget(self.preview_label, 1)
        layout.addWidget(preview_group, 1)

        self.current_file_label = QLabel("Aktuelle Datei: –")
        layout.addWidget(self.current_file_label)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Neuer Dateiname (ohne Erweiterung):"))
        self.new_name_edit = SelectAllLineEdit()
        self.new_name_edit.setEnabled(False)
        self.new_name_edit.focused.connect(
            lambda: self.set_active_name_field(self.new_name_edit)
        )
        name_row.addWidget(self.new_name_edit, 1)
        layout.addLayout(name_row)

        buttons = QHBoxLayout()
        self.save_button = QPushButton("Speichern & Weiter")
        self.save_button.clicked.connect(self.save_and_continue)
        self.save_button.setEnabled(False)
        buttons.addWidget(self.save_button)
        self.skip_button = QPushButton("Überspringen")
        self.skip_button.clicked.connect(self.skip_current)
        self.skip_button.setEnabled(False)
        buttons.addWidget(self.skip_button)
        self.cancel_button = QPushButton("Abbrechen")
        self.cancel_button.clicked.connect(self.cancel_run)
        self.cancel_button.setEnabled(False)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        template_group = QGroupBox("Schnellvorlagen")
        template_layout = QVBoxLayout(template_group)
        template_header = QHBoxLayout()
        template_header.addStretch(1)
        self.manage_templates_button = QPushButton("Vorlagen verwalten...")
        self.manage_templates_button.clicked.connect(self.manage_templates)
        template_header.addWidget(self.manage_templates_button)
        template_layout.addLayout(template_header)
        self.template_buttons_layout = QGridLayout()
        template_layout.addLayout(self.template_buttons_layout)
        layout.addWidget(template_group)

        self.group_box = QGroupBox("Dokumentengruppe")
        group_layout = QVBoxLayout(self.group_box)
        self.document_pages = QListWidget()
        self.document_pages.setMaximumHeight(80)
        group_layout.addWidget(self.document_pages)
        self.document_count_label = QLabel("0 Seiten gesammelt")
        group_layout.addWidget(self.document_count_label)
        group_name_row = QHBoxLayout()
        group_name_row.addWidget(QLabel("Dokumentname:"))
        self.document_name_edit = SelectAllLineEdit()
        self.document_name_edit.setEnabled(False)
        self.document_name_edit.focused.connect(
            lambda: self.set_active_name_field(self.document_name_edit)
        )
        self.document_name_edit.textChanged.connect(
            lambda: self.group_state_timer.start()
        )
        group_name_row.addWidget(self.document_name_edit, 1)
        group_layout.addLayout(group_name_row)
        group_buttons = QHBoxLayout()
        self.add_to_document_button = QPushButton("Zum Dokument hinzufügen")
        self.add_to_document_button.clicked.connect(self.add_current_to_document)
        group_buttons.addWidget(self.add_to_document_button)
        self.remove_page_button = QPushButton("Seite entfernen")
        self.remove_page_button.clicked.connect(self.remove_document_page)
        group_buttons.addWidget(self.remove_page_button)
        self.finish_document_button = QPushButton("Dokument abschließen")
        self.finish_document_button.clicked.connect(self.finish_document)
        self.finish_document_button.setEnabled(False)
        group_buttons.addWidget(self.finish_document_button)
        group_layout.addLayout(group_buttons)
        layout.addWidget(self.group_box)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.progress_label = QLabel("Bereit.")
        layout.addWidget(self.progress_label)
        self.refresh_template_buttons()
        self.setup_shortcuts()

    def set_active_name_field(self, field: QLineEdit) -> None:
        self.active_name_field = field

    def refresh_template_buttons(self) -> None:
        while self.template_buttons_layout.count():
            item = self.template_buttons_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        templates = self.store.get_templates()
        for index, template in enumerate(templates):
            button = QPushButton(template["name"])
            button.clicked.connect(
                lambda checked=False, template_index=index: self.apply_template(
                    template_index
                )
            )
            self.template_buttons_layout.addWidget(button, index // 4, index % 4)

    def manage_templates(self) -> None:
        dialog = TemplateManagerDialog(self.store.get_templates(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.store.save_templates(dialog.templates)
            self.refresh_template_buttons()

    def apply_template(self, index: int) -> None:
        templates = self.store.get_templates()
        if not 0 <= index < len(templates):
            return
        field = self.active_name_field or self.new_name_edit
        prefix = templates[index]["prefix"]
        current = field.text()
        previous_prefix = self.applied_template_prefix.get(field, "")
        if previous_prefix and current.startswith(previous_prefix):
            current = current[len(previous_prefix) :]
        field.setText(prefix + current)
        field.setCursorPosition(len(prefix))
        field.setFocus()
        self.applied_template_prefix[field] = prefix

    def setup_shortcuts(self) -> None:
        self.shortcuts = []
        bindings = [
            (QKeySequence(Qt.Key.Key_Return), self.handle_enter),
            (QKeySequence(Qt.Key.Key_Enter), self.handle_enter),
            (QKeySequence(Qt.Key.Key_Right), self.handle_right_arrow),
            (QKeySequence("Ctrl+Z"), self.handle_undo),
        ]
        bindings.extend(
            (
                QKeySequence(Qt.Key.Key_F1 + index),
                lambda i=index: self.apply_template(i)
                if self.shortcut_is_active()
                else None,
            )
            for index in range(8)
        )
        for key_sequence, callback in bindings:
            shortcut = QShortcut(key_sequence, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self.shortcuts.append(shortcut)

    def shortcut_is_active(self) -> bool:
        if QApplication.activeModalWidget() is not None:
            return False
        if QApplication.activeWindow() is not self.window():
            return False
        focus = QApplication.focusWidget()
        return focus is None or focus is self or self.isAncestorOf(focus)

    def handle_enter(self) -> None:
        if not self.shortcut_is_active():
            return
        focus = QApplication.focusWidget()
        if focus is self.new_name_edit:
            self.save_and_continue()
        elif focus is self.document_name_edit and self.document_members:
            self.finish_document()

    def handle_right_arrow(self) -> None:
        if not self.shortcut_is_active():
            return
        focus = QApplication.focusWidget()
        if focus in (
            self.new_name_edit,
            self.document_name_edit,
            self.document_pages,
            self.manage_templates_button,
        ):
            return
        self.skip_current()

    def handle_undo(self) -> None:
        if not self.shortcut_is_active():
            return
        focus = QApplication.focusWidget()
        if focus in (self.new_name_edit, self.document_name_edit):
            focus.undo()
            return
        self.undo_last_rename()

    def select_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Quellordner auswählen")
        if folder:
            self.start_with_folder(Path(folder))

    def start_with_folder(self, folder: Path, action: str | None = None) -> None:
        try:
            paths = list_supported_files(folder)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Quellordner nicht verfügbar", str(error))
            return
        if not paths:
            QMessageBox.information(
                self,
                "Keine unterstützten Dateien",
                "Im ausgewählten Ordner wurden keine unterstützten Bild- oder PDF-Dateien gefunden.",
            )
            return

        existing = self.store.get_run("rename", folder, folder)
        has_progress = existing is not None and (
            bool(existing["items"])
            or bool(existing["state"].get("pending_group"))
            or bool(existing["state"].get("completed_groups"))
        )
        if action is None and has_progress:
            statuses = [item["status"] for item in existing["items"].values()]
            detail = (
                f"Erledigt: {sum(status in {'renamed', 'grouped'} for status in statuses)}  "
                f"Übersprungen: {statuses.count('skipped')}  "
                f"Noch ausstehend: {max(0, len(paths) - sum(status in {'renamed', 'grouped', 'skipped'} for status in statuses))}"
            )
            action = choose_existing_run(self, detail)
        if action == "cancel":
            return
        if action == "reset":
            self.store.reset_run("rename", folder, folder)
            self.run_active = False
            self.set_idle_state("Gespeicherter Vorgang wurde zurückgesetzt.")
            return
        if action == "new":
            self.store.reset_run("rename", folder, folder)
            existing = None
        elif action not in (None, "resume"):
            raise ValueError(f"Unbekannte Fortsetzungsoption: {action}")

        self.store.ensure_run("rename", folder, folder)
        existing = self.store.get_run("rename", folder, folder)
        existing_items = existing["items"] if existing else {}
        state = existing["state"] if existing and action == "resume" else {}
        self.run_source = folder
        self.run_destination = folder
        self.completed_groups = []
        valid_group_members = set()
        for group in state.get("completed_groups", []):
            output = folder / group.get("output_name", "")
            try:
                output_stat = output.stat()
                valid = (
                    output_stat.st_size == group.get("output_size")
                    and output_stat.st_mtime_ns == group.get("output_modified_ns")
                    and is_valid_pdf(output)
                )
            except OSError:
                valid = False
            if valid:
                self.completed_groups.append(group)
                valid_group_members.update(group.get("members", []))
        pending_group = state.get("pending_group") or {}
        pending_output_name = pending_group.get("output_name")
        if pending_output_name:
            output = folder / pending_output_name
            try:
                output_stat = output.stat()
                output_complete = (
                    output_stat.st_size == pending_group.get("output_size")
                    and output_stat.st_mtime_ns
                    == pending_group.get("output_modified_ns")
                    and is_valid_pdf(output)
                )
            except OSError:
                output_complete = False
            if output_complete:
                members = pending_group.get("members", [])
                for member in members:
                    self.store.put_item(
                        "rename",
                        folder,
                        folder,
                        member["source_name"],
                        member["current_name"],
                        member["file_size"],
                        member["modified_ns"],
                        "grouped",
                        output_name=pending_output_name,
                        output_size=output_stat.st_size,
                        output_modified_ns=output_stat.st_mtime_ns,
                    )
                group = {
                    "output_name": pending_output_name,
                    "output_size": output_stat.st_size,
                    "output_modified_ns": output_stat.st_mtime_ns,
                    "members": [member["source_name"] for member in members],
                }
                self.completed_groups.append(group)
                valid_group_members.update(group["members"])
                pending_group = {}
            else:
                pending_group.pop("output_name", None)
                pending_group.pop("output_size", None)
                pending_group.pop("output_modified_ns", None)
            existing = self.store.get_run("rename", folder, folder)
            existing_items = existing["items"] if existing else {}
        completed_outputs = {
            group["output_name"].casefold()
            for group in self.completed_groups
            if group.get("output_name")
            and (folder / group["output_name"]).is_file()
        }
        inventory = [path for path in paths if path.name.casefold() not in completed_outputs]
        self.document_members = [
            {
                **member,
                "path": folder / member["current_name"],
                "resumed": True,
            }
            for member in pending_group.get("members", [])
        ]
        self.document_name_edit.setText(pending_group.get("name", ""))
        self.document_name_edit.setEnabled(bool(self.document_members))
        if self.document_members:
            self.set_active_name_field(self.document_name_edit)
        else:
            self.set_active_name_field(self.new_name_edit)
        group_names = {
            member["current_name"].casefold() for member in self.document_members
        }
        records_by_current = {
            item["current_name"].casefold(): item for item in existing_items.values()
        }
        self.pending_files = []
        self.run_items = []
        self.renamed_count = 0
        self.skipped_count = 0
        for path in inventory:
            try:
                stat = path.stat()
            except OSError as error:
                logger.exception("Could not read source metadata for %s", path)
                QMessageBox.warning(
                    self, "Datei nicht verfügbar", f"{path.name}:\n{error}"
                )
                continue
            record = records_by_current.get(path.name.casefold())
            unchanged = record is not None and (
                record["file_size"] == stat.st_size
                and record["modified_ns"] == stat.st_mtime_ns
            )
            if unchanged and record["status"] in {"renamed", "skipped", "grouped"} and (
                record["status"] != "grouped"
                or record["source_name"] in valid_group_members
            ):
                if record["status"] == "renamed":
                    self.renamed_count += 1
                elif record["status"] == "skipped":
                    self.skipped_count += 1
                continue
            if path.name.casefold() in group_names:
                continue
            source_name = record["source_name"] if record else path.name
            item = {
                "path": path,
                "source_name": source_name,
                "file_size": stat.st_size,
                "modified_ns": stat.st_mtime_ns,
            }
            self.pending_files.append(item)
            self.run_items.append(item)
        self.files = [item["path"] for item in self.pending_files]
        self.total_count = len(inventory)
        self.current_index = self.total_count - len(self.pending_files)
        self.run_active = True
        self.folder_label.setText(str(folder))
        self.progress.setRange(0, max(1, self.total_count))
        self.progress.setValue(self.total_count - len(self.pending_files))
        self.select_folder_button.setEnabled(False)
        self.refresh_document_group()
        self._persist_document_state()
        self.show_current_file()

    def show_current_file(self) -> None:
        if not self.pending_files:
            self.current_item = None
            if self.document_members:
                self.current_file_label.setText(
                    "Keine weiteren Dateien – Dokumentengruppe abschließen."
                )
                self.new_name_edit.clear()
                self.new_name_edit.setEnabled(False)
                self.save_button.setEnabled(False)
                self.skip_button.setEnabled(False)
                self.add_to_document_button.setEnabled(False)
                self.cancel_button.setEnabled(True)
                self.progress.setValue(self.total_count)
                self.progress_label.setText(
                    f"{self.total_count} von {self.total_count} Dateien durchgesehen"
                )
                self.preview_label.setPixmap(QPixmap())
                self.preview_label.setText("Dokumentengruppe kann abgeschlossen werden.")
            else:
                self.finish_run()
            return

        self.current_item = self.pending_files[0]
        path = self.current_item["path"]
        self.current_file_label.setText(f"Aktuelle Datei: {path.name}")
        self.new_name_edit.setText(path.stem)
        self.applied_template_prefix.pop(self.new_name_edit, None)
        self.new_name_edit.setEnabled(True)
        self.save_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        self.add_to_document_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.progress.setValue(self.total_count - len(self.pending_files))
        self.progress_label.setText(
            f"Datei {self.total_count - len(self.pending_files) + 1} von "
            f"{self.total_count} – {path.name}"
        )
        self.current_preview = QImage()
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("Vorschau wird geladen...")
        self.request_preview(path)

    def request_preview(self, path: Path) -> None:
        self.preview_generation += 1
        request = (path, self.preview_generation)
        if self.preview_busy:
            self.preview_pending = request
            return
        self.start_preview(*request)

    def start_preview(self, path: Path, generation: int) -> None:
        self.preview_busy = True
        self.preview_task = RenamePreviewTask(path, generation, QSize(1000, 650))
        self.preview_task.signals.finished.connect(self.preview_finished)
        self.preview_pool.start(self.preview_task)

    def preview_finished(self, generation: int, image: QImage, error: str) -> None:
        self.preview_busy = False
        self.preview_task = None
        if generation == self.preview_generation:
            if image.isNull():
                self.current_preview = QImage()
                self.preview_label.setText(f"Vorschau nicht verfügbar: {error}")
            else:
                self.current_preview = image
                self.update_preview()
                self.preview_label.setText("")
        if self.preview_pending is not None:
            path, pending_generation = self.preview_pending
            self.preview_pending = None
            self.start_preview(path, pending_generation)

    def save_and_continue(self) -> None:
        if not self.pending_files or self.run_source is None:
            return
        item = self.pending_files[0]
        current = item["path"]
        try:
            new_name = validate_new_name(self.new_name_edit.text())
        except ValueError as error:
            QMessageBox.warning(self, "Ungültiger Dateiname", str(error))
            self.new_name_edit.setFocus()
            return

        destination = current.with_name(new_name + current.suffix)
        same_path = os.path.normcase(str(destination)) == os.path.normcase(str(current))
        if str(destination) == str(current):
            self._save_item_status(item, "skipped", current)
            self.skipped_count += 1
        elif destination.exists() and not same_path:
            QMessageBox.warning(
                self,
                "Dateiname bereits vorhanden",
                f"Die Datei „{destination.name}“ existiert bereits. Bitte einen anderen Namen eingeben.",
            )
            self.new_name_edit.setFocus()
            return
        else:
            try:
                stat = current.stat()
                current.rename(destination)
            except OSError as error:
                logger.exception("Could not rename %s to %s", current, destination)
                QMessageBox.warning(
                    self,
                    "Datei konnte nicht umbenannt werden",
                    f"„{current.name}“ konnte nicht umbenannt werden:\n{error}",
                )
                return
            self._save_item_status(item, "renamed", destination, stat=stat)
            self.store.add_undo(
                self.run_source,
                current.name,
                destination.name,
                stat.st_size,
                stat.st_mtime_ns,
            )
            self.renamed_count += 1
        self.advance()

    def skip_current(self) -> None:
        if not self.pending_files or self.run_source is None:
            return
        item = self.pending_files[0]
        try:
            item["path"].stat()
        except OSError as error:
            logger.exception("Could not skip unavailable file %s", item["path"])
            self._save_item_status(item, "missing", item["path"], error=str(error))
            QMessageBox.warning(
                self, "Datei nicht verfügbar", f"{item['path'].name}:\n{error}"
            )
        else:
            self._save_item_status(item, "skipped", item["path"])
            self.skipped_count += 1
        self.advance()

    def _save_item_status(
        self,
        item: dict,
        status: str,
        path: Path,
        stat=None,
        error: str = "",
        output_name: str = "",
    ) -> None:
        if self.run_source is None or self.run_destination is None:
            return
        if stat is None:
            try:
                stat = path.stat()
            except OSError:
                stat = None
        file_size = stat.st_size if stat is not None else item.get("file_size", 0)
        modified_ns = stat.st_mtime_ns if stat is not None else item.get("modified_ns", 0)
        item["path"] = path
        item["file_size"] = file_size
        item["modified_ns"] = modified_ns
        self.store.put_item(
            "rename",
            self.run_source,
            self.run_destination,
            item["source_name"],
            path.name,
            file_size,
            modified_ns,
            status,
            error=error,
            output_name=output_name,
        )

    def advance(self) -> None:
        if self.pending_files:
            self.pending_files.pop(0)
        self.files = [item["path"] for item in self.pending_files]
        self.current_index += 1
        self.show_current_file()

    def add_current_to_document(self) -> None:
        if not self.pending_files or self.run_source is None:
            return
        item = self.pending_files[0]
        path = item["path"]
        try:
            stat = path.stat()
        except OSError as error:
            QMessageBox.warning(self, "Datei nicht verfügbar", str(error))
            return
        if not self.document_members:
            self.document_name_edit.setText(self.new_name_edit.text() or path.stem)
            self.applied_template_prefix.pop(self.document_name_edit, None)
            self.document_name_edit.setEnabled(True)
            self.set_active_name_field(self.document_name_edit)
        member = {
            "source_name": item["source_name"],
            "current_name": path.name,
            "file_size": stat.st_size,
            "modified_ns": stat.st_mtime_ns,
            "path": path,
            "resumed": False,
        }
        self.document_members.append(member)
        self.document_members.sort(
            key=lambda page: page["source_name"].casefold()
        )
        self._save_item_status(item, "group_pending", path, stat=stat)
        self.refresh_document_group()
        self._persist_document_state()
        self.advance()

    def refresh_document_group(self) -> None:
        self.document_pages.clear()
        for member in self.document_members:
            self.document_pages.addItem(member["current_name"])
        count = len(self.document_members)
        self.document_count_label.setText(
            f"{count} {'Seite' if count == 1 else 'Seiten'} gesammelt"
        )
        self.remove_page_button.setEnabled(count > 0 and self.run_active)
        self.finish_document_button.setEnabled(
            count > 0 and self.document_worker is None and self.run_active
        )
        self.add_to_document_button.setEnabled(
            bool(self.pending_files) and self.document_worker is None and self.run_active
        )
        if count == 0:
            self.document_name_edit.clear()
            self.document_name_edit.setEnabled(False)
            self.applied_template_prefix.pop(self.document_name_edit, None)
            self.set_active_name_field(self.new_name_edit)
        else:
            self.document_name_edit.setEnabled(
                self.document_worker is None and self.run_active
            )

    def remove_document_page(self) -> None:
        index = self.document_pages.currentRow()
        if not 0 <= index < len(self.document_members) or self.run_source is None:
            return
        member = self.document_members.pop(index)
        path = member["path"]
        try:
            stat = path.stat()
        except OSError as error:
            logger.exception("Could not remove unavailable document page %s", path)
            self._save_item_status(member, "missing", path, error=str(error))
            QMessageBox.warning(
                self, "Seite nicht verfügbar", f"{path.name}:\n{error}"
            )
        else:
            item = {
                "path": path,
                "source_name": member["source_name"],
                "file_size": stat.st_size,
                "modified_ns": stat.st_mtime_ns,
            }
            self._save_item_status(item, "pending", path, stat=stat)
            self.pending_files.append(item)
            self.pending_files.sort(key=lambda queued: queued["path"].name.casefold())
            self.files = [queued["path"] for queued in self.pending_files]
        self.refresh_document_group()
        self._persist_document_state()
        self.show_current_file()

    def _persist_document_state(self) -> None:
        if self.run_source is None or self.run_destination is None:
            return
        run = self.store.get_run("rename", self.run_source, self.run_destination)
        state = run["state"] if run else {}
        state["completed_groups"] = self.completed_groups
        if self.document_members:
            state["pending_group"] = {
                "name": self.document_name_edit.text(),
                "members": [
                    {
                        key: member[key]
                        for key in (
                            "source_name",
                            "current_name",
                            "file_size",
                            "modified_ns",
                        )
                    }
                    for member in self.document_members
                ],
            }
        else:
            state.pop("pending_group", None)
        self.store.save_state("rename", self.run_source, self.run_destination, state)

    def finish_document(self) -> None:
        if (
            not self.document_members
            or self.run_source is None
            or self.document_worker is not None
        ):
            return
        try:
            name = validate_new_name(self.document_name_edit.text())
        except ValueError as error:
            QMessageBox.warning(self, "Ungültiger Dokumentname", str(error))
            self.document_name_edit.setFocus()
            return
        destination = self.run_source / f"{name}.pdf"
        if destination.exists():
            QMessageBox.warning(
                self,
                "Dateiname bereits vorhanden",
                f"Die Datei „{destination.name}“ existiert bereits. Es wurde nichts überschrieben.",
            )
            self.document_name_edit.setFocus()
            return
        for member in self.document_members:
            try:
                stat = member["path"].stat()
            except OSError as error:
                logger.exception(
                    "Document page became unavailable: %s", member["path"]
                )
                QMessageBox.warning(
                    self,
                    "Seite nicht verfügbar",
                    f"{member['current_name']}:\n{error}\n"
                    "Die Dokumentengruppe bleibt erhalten.",
                )
                return
            if (
                stat.st_size != member["file_size"]
                or stat.st_mtime_ns != member["modified_ns"]
            ):
                QMessageBox.warning(
                    self,
                    "Seite wurde verändert",
                    f"{member['current_name']} wurde seit dem Hinzufügen verändert. "
                    "Die Gruppe bleibt erhalten.",
                )
                return
        self.group_state_timer.stop()
        self._persist_document_state()

        self.document_worker = DocumentWorker(
            [member["path"] for member in self.document_members], destination
        )
        self.document_worker.result.connect(self.document_finished)
        self.document_worker.start()
        self.refresh_document_group()
        self.save_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress_label.setText("Dokument wird erstellt...")

    def document_finished(self, error: str) -> None:
        worker = self.document_worker
        self.document_worker = None
        if worker is None:
            return
        if not error:
            destination = worker.destination
            try:
                stat = destination.stat()
                if not is_valid_pdf(destination):
                    raise OSError("Die erstellte PDF-Datei ist nicht lesbar.")
                run = self.store.get_run(
                    "rename", self.run_source, self.run_destination
                )
                state = run["state"] if run else {}
                state["pending_group"] = {
                    **state.get("pending_group", {}),
                    "output_name": destination.name,
                    "output_size": stat.st_size,
                    "output_modified_ns": stat.st_mtime_ns,
                }
                self.store.save_state(
                    "rename", self.run_source, self.run_destination, state
                )
                for member in self.document_members:
                    self._save_item_status(
                        member,
                        "grouped",
                        member["path"],
                        output_name=destination.name,
                    )
                self.completed_groups.append(
                    {
                        "output_name": destination.name,
                        "output_size": stat.st_size,
                        "output_modified_ns": stat.st_mtime_ns,
                        "members": [
                            member["source_name"] for member in self.document_members
                        ],
                    }
                )
                self.document_members = []
                self._persist_document_state()
            except (OSError, sqlite3.Error, KeyError, TypeError) as exception:
                logger.exception("Could not persist completed document %s", destination)
                error = str(exception)
        if self.close_after_document:
            return
        if error and error != "cancelled":
            QMessageBox.warning(
                self,
                "Dokument konnte nicht erstellt werden",
                f"{error}\nDie Dokumentengruppe bleibt erhalten.",
            )
            self.refresh_document_group()
            self.show_current_file()
            return
        self.refresh_document_group()
        if getattr(self, "cancel_requested", False):
            self.cancel_requested = False
            self.pending_files = []
            self.document_members.sort(
                key=lambda member: member["source_name"].casefold()
            )
            self.files = []
            self.run_active = False
            self.set_idle_state("Vorgang abgebrochen.")
            QMessageBox.information(self, "Abgebrochen", "Der Vorgang wurde abgebrochen.")
            return
        if error == "cancelled":
            self.progress_label.setText(
                "Dokumenterstellung abgebrochen; die Gruppe ist weiterhin gespeichert."
            )
        self.show_current_file()

    def undo_last_rename(self) -> None:
        if self.run_source is None:
            return
        entry = self.store.last_undo(self.run_source)
        if entry is None:
            QMessageBox.information(self, "Rückgängig", "Keine Umbenennung zum Rückgängigmachen gefunden.")
            return
        original = self.run_source / entry["old_name"]
        renamed = self.run_source / entry["new_name"]
        if original.exists():
            QMessageBox.warning(
                self,
                "Rückgängigmachen nicht möglich",
                f"„{original.name}“ existiert bereits. Es wurde nichts überschrieben.",
            )
            return
        try:
            stat = renamed.stat()
            if (
                stat.st_size != entry["file_size"]
                or stat.st_mtime_ns != entry["modified_ns"]
            ):
                raise OSError("Die Datei wurde seit der Umbenennung verändert.")
            renamed.rename(original)
        except OSError as error:
            logger.exception("Could not undo rename %s", renamed)
            QMessageBox.warning(self, "Rückgängigmachen fehlgeschlagen", str(error))
            return

        run = self.store.get_run("rename", self.run_source, self.run_source)
        record = next(
            (
                item
                for item in (run or {}).get("items", {}).values()
                if item["current_name"] == renamed.name and item["status"] == "renamed"
            ),
            None,
        )
        item = {
            "source_name": record["source_name"] if record else original.name,
            "path": original,
        }
        original_stat = stat
        self._save_item_status(item, "pending", original, stat=original_stat)
        self.store.mark_undo_done(entry["id"])
        self.renamed_count = max(0, self.renamed_count - 1)
        self.pending_files.append(
            {
                "path": original,
                "source_name": item["source_name"],
                "file_size": original_stat.st_size,
                "modified_ns": original_stat.st_mtime_ns,
            }
        )
        self.pending_files.sort(key=lambda queued: queued["path"].name.casefold())
        self.files = [queued["path"] for queued in self.pending_files]
        self.run_active = True
        self.current_index = max(0, self.total_count - len(self.pending_files) - self.renamed_count - self.skipped_count)
        self.select_folder_button.setEnabled(False)
        self.show_current_file()

    def cancel_run(self) -> None:
        if self.document_worker is not None and self.document_worker.isRunning():
            self.group_state_timer.stop()
            self._persist_document_state()
            self.cancel_requested = True
            self.document_worker.cancelled.set()
            self.cancel_button.setEnabled(False)
            self.progress_label.setText("Dokumenterstellung wird abgebrochen...")
            return
        if not self.pending_files and not self.document_members:
            return
        self.group_state_timer.stop()
        self._persist_document_state()
        self.pending_files = []
        self.files = []
        self.run_items = []
        self.run_active = False
        self.preview_generation += 1
        self.preview_pending = None
        self.set_idle_state("Vorgang abgebrochen.")
        QMessageBox.information(
            self,
            "Abgebrochen",
            f"Der Vorgang wurde abgebrochen.\nUmbenannt: {self.renamed_count}\n"
            f"Übersprungen: {self.skipped_count}",
        )

    def finish_run(self) -> None:
        total = self.total_count
        self.run_active = False
        self.preview_generation += 1
        self.preview_pending = None
        self.progress.setValue(total)
        self.set_idle_state(
            f"Abgeschlossen: {self.renamed_count} umbenannt, "
            f"{self.skipped_count} übersprungen."
        )
        QMessageBox.information(
            self,
            "Durchlauf abgeschlossen",
            f"Alle Dateien wurden bearbeitet.\nUmbenannt: {self.renamed_count}\n"
            f"Übersprungen: {self.skipped_count}\n"
            f"Dokumente erstellt: {len(self.completed_groups)}",
        )

    def set_idle_state(self, message: str) -> None:
        self.current_file_label.setText("Aktuelle Datei: –")
        self.select_folder_button.setEnabled(True)
        self.new_name_edit.clear()
        self.new_name_edit.setEnabled(False)
        self.save_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.add_to_document_button.setEnabled(False)
        self.remove_page_button.setEnabled(bool(self.document_members))
        self.finish_document_button.setEnabled(
            bool(self.document_members)
            and self.document_worker is None
            and self.run_active
        )
        self.refresh_document_group()
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(message)
        self.progress_label.setText(message)

    def prepare_to_close(self) -> None:
        self.group_state_timer.stop()
        self._persist_document_state()

    def closeEvent(self, event) -> None:
        self.prepare_to_close()
        if self.document_worker is not None and self.document_worker.isRunning():
            self.close_after_document = True
            self.document_worker.cancelled.set()
            self.document_worker.finished.connect(self.close)
            event.ignore()
            return
        self.preview_pool.waitForDone()
        event.accept()

    def update_preview(self) -> None:
        if not self.current_preview.isNull():
            pixmap = QPixmap.fromImage(self.current_preview).scaled(
                self.preview_label.contentsRect().size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.preview_label.setPixmap(pixmap)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_preview()
