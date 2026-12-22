"""Select documents from a folder and combine them into a PDF."""

import logging
import sqlite3
from pathlib import Path
from threading import Event

from PySide6.QtCore import QItemSelectionModel, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QDialog, QDialogButtonBox, QProgressDialog,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from batch import is_valid_pdf
from document_group import GroupCancelled, build_document
from file_helpers import (
    list_supported_files, rename_without_overwrite, snake_case, validate_new_name,
)
from file_preview import FilePreview, OCRSelectableFilePreview
from folder_selector import FolderSelector
from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT, add_searchable_text
from progress_store import ProgressStore
from result_dialog import show_result_dialog
from retro_icons import retro_icon
from template_controls import TemplateControls


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

OCR_SUCCESS_MESSAGE = (
    "Die Texterkennung wurde erfolgreich abgeschlossen. "
    "Die Datei enthält nun eine durchsuchbare Textebene."
)
OCR_FAILURE_MESSAGE = (
    "Die Texterkennung konnte nicht erfolgreich abgeschlossen werden. "
    "Die Datei wurde nicht verändert."
)
RENAME_TEXT_HINT = (
    "Markiere den gewünschten Text in der Vorschau, um ihn als Dateinamen "
    "zu übernehmen."
)
RENAME_NO_TEXT_HINT = (
    "Für diese Datei ist keine Texterkennung vorhanden. "
    "Bitte führe zunächst die Texterkennung durch."
)


def file_identity(path: Path) -> tuple[int, int, int, int]:
    stat = path.lstat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


class MergeWorker(QThread):
    result = Signal(object)

    def __init__(
        self, sources: list[Path], destination: Path, delete_sources: bool,
        store: ProgressStore, legacy_group: dict | None,
    ):
        super().__init__()
        self.sources = sources
        self.destination = destination
        self.delete_sources = delete_sources
        self.store = store
        self.legacy_group = legacy_group
        self.cancelled = Event()

    def run(self) -> None:
        output_created = False
        try:
            identities = {path: file_identity(path) for path in self.sources}
            if self.legacy_group is not None:
                for member in self.legacy_group["members"]:
                    path = self.destination.parent / member["current_name"]
                    if path in identities and identities[path][2:] != (
                        member["file_size"], member["modified_ns"]
                    ):
                        raise ValueError(f"„{path.name}“ wurde seit dem Wiederherstellen verändert.")
            build_document(self.sources, self.destination, self.cancelled)
            output_created = True
            if not is_valid_pdf(self.destination):
                raise ValueError("Die erstellte PDF-Datei ist nicht lesbar; Quelldateien bleiben erhalten.")
            if self.legacy_group is not None:
                for path, identity in identities.items():
                    if file_identity(path) != identity:
                        raise ValueError(f"„{path.name}“ wurde während der Erstellung verändert.")
                self.store.complete_legacy_group(
                    self.destination.parent, self.legacy_group,
                    {path.name.casefold() for path in self.sources}, self.destination,
                )
            failures = []
            if self.delete_sources:
                for path in self.sources:
                    if self.cancelled.is_set():
                        failures.append(f"{path.name}: Löschen wegen Abbruch nicht durchgeführt.")
                        continue
                    try:
                        if path.is_symlink() or file_identity(path) != identities[path]:
                            raise OSError("Datei wurde verändert oder ist eine Verknüpfung.")
                        path.unlink()
                    except OSError as error:
                        logger.warning("Could not delete source %s: %s", path, error)
                        failures.append(f"{path.name}: {error}")
            self.result.emit({"error": "", "failures": failures, "output_created": True})
        except GroupCancelled:
            self.result.emit({"error": "cancelled", "failures": [], "output_created": False})
        except Exception as error:
            logger.exception("Could not merge documents into %s", self.destination)
            self.result.emit({"error": str(error), "failures": [], "output_created": output_created})


class OCRWorker(QThread):
    result = Signal(object)
    progress = Signal(int, int, str)

    def __init__(self, paths: list[Path]):
        super().__init__()
        self.paths = paths

    def run(self) -> None:
        results = {"succeeded": [], "already_present": [], "failed": []}
        for index, path in enumerate(self.paths, start=1):
            self.progress.emit(index - 1, len(self.paths), path.name)
            if path.suffix.lower() != ".pdf":
                results["failed"].append(
                    (path, "Texterkennung ist nur für PDF-Dateien verfügbar.")
                )
            else:
                try:
                    status = add_searchable_text(path)
                    if status == OCR_COMPLETED:
                        results["succeeded"].append(path)
                    elif status == TEXT_ALREADY_PRESENT:
                        results["already_present"].append(path)
                    else:
                        raise ValueError(f"Unbekanntes OCR-Ergebnis: {status}")
                except Exception as error:
                    logger.exception("OCR failed for %s", path)
                    results["failed"].append((path, str(error)))
            self.progress.emit(index, len(self.paths), path.name)
        self.result.emit(results)


class MergeTab(QWidget):
    def __init__(self, store: ProgressStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.folder: Path | None = None
        self.legacy_group: dict | None = None
        self.unresolved_legacy_group: dict | None = None
        self.worker: MergeWorker | None = None
        self.worker_result: dict | None = None
        self.ocr_worker: OCRWorker | None = None
        self.ocr_result: dict | None = None
        self.ocr_progress: QProgressDialog | None = None
        self.editing_enabled = True
        self.closing = False
        layout = QVBoxLayout(self)
        self.folder_selector = FolderSelector(
            "Quellordner", store, history_key="merge.source", read_only=True, reopen=True
        )
        self.folder_selector.folder_selected.connect(lambda folder: self.open_folder(Path(folder)))
        layout.addWidget(self.folder_selector)

        content = QHBoxLayout()
        list_group = QGroupBox("Dateien (alphabetische Reihenfolge)")
        list_layout = QVBoxLayout(list_group)
        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.file_list.currentItemChanged.connect(self.preview_current)
        self.file_list.itemSelectionChanged.connect(self.update_file_action_buttons)
        list_layout.addWidget(self.file_list)
        self.select_all_button = QPushButton("Alle auswählen")
        self.select_all_button.setIcon(retro_icon("select_all"))
        self.select_all_button.clicked.connect(self.toggle_select_all)
        self.select_all_button.setEnabled(False)
        list_layout.addWidget(self.select_all_button)
        list_layout.addWidget(QLabel("Formate: JPG, JPEG, PNG, BMP, TIFF, PDF"))
        file_buttons = QHBoxLayout()
        self.rename_button = QPushButton("Umbenennen")
        self.rename_button.setIcon(retro_icon("rename"))
        self.rename_button.clicked.connect(self.rename_selected)
        self.rename_button.setEnabled(False)
        file_buttons.addWidget(self.rename_button)
        self.ocr_button = QPushButton("Texterkennung")
        self.ocr_button.setIcon(retro_icon("ocr"))
        self.ocr_button.setEnabled(False)
        self.ocr_button.clicked.connect(self.recognize_text)
        file_buttons.addWidget(self.ocr_button)
        self.delete_button = QPushButton("Löschen")
        self.delete_button.setIcon(retro_icon("delete"))
        self.delete_button.clicked.connect(self.delete_selected)
        self.delete_button.setEnabled(False)
        file_buttons.addWidget(self.delete_button)
        list_layout.addLayout(file_buttons)
        content.addWidget(list_group, 1)
        preview_group = QGroupBox("Dateivorschau")
        preview_layout = QVBoxLayout(preview_group)
        self.preview = FilePreview()
        self.preview.setMinimumSize(160, 140)
        preview_layout.addWidget(self.preview)
        content.addWidget(preview_group, 2)
        layout.addLayout(content, 1)

        merge_group = QGroupBox("Dateien zusammenführen")
        merge_layout = QVBoxLayout(merge_group)
        merge_layout.setSpacing(6)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Name der neuen Datei (ohne Erweiterung):"))
        self.name_edit = QLineEdit()
        name_row.addWidget(self.name_edit, 1)
        merge_layout.addLayout(name_row)
        self.template_controls = TemplateControls(store, lambda: self.name_edit)
        merge_layout.addWidget(self.template_controls)
        self.delete_checkbox = QCheckBox("Ursprüngliche Dateien löschen")
        self.delete_checkbox.setChecked(False)
        merge_layout.addWidget(self.delete_checkbox)
        self.save_button = QPushButton("Dateien zusammenführen")
        self.save_button.setIcon(retro_icon("merge"))
        self.save_button.clicked.connect(self.save)
        merge_layout.addWidget(self.save_button)
        layout.addWidget(merge_group)
        self.status = QLabel("Bitte einen Quellordner auswählen.")
        layout.addWidget(self.status)
        self.shortcuts = []
        for index in range(8):
            shortcut = QShortcut(QKeySequence(Qt.Key.Key_F1 + index), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda i=index: self.template_controls.apply(i))
            self.shortcuts.append(shortcut)

        self.initial_folder_timer = QTimer(self)
        self.initial_folder_timer.setSingleShot(True)
        self.initial_folder_timer.timeout.connect(self.load_initial_folder)
        if self.folder_selector.path_edit.text().strip():
            self.initial_folder_timer.start(0)

    def load_initial_folder(self) -> None:
        folder = self.folder_selector.path_edit.text().strip()
        if folder and self.folder is None:
            self.open_folder(Path(folder))

    def open_folder(self, folder: Path) -> None:
        self.initial_folder_timer.stop()
        try:
            paths = list_supported_files(folder)
            run = self.store.get_run("rename", folder, folder)
        except (OSError, ValueError, sqlite3.Error) as error:
            logger.exception("Could not open merge folder %s", folder)
            QMessageBox.warning(self, "Quellordner nicht verfügbar", str(error))
            return
        self.folder = folder
        self.folder_selector.path_edit.setText(str(folder))
        self.legacy_group = None
        self.unresolved_legacy_group = None
        self.name_edit.clear()
        self.template_controls.reset_field(self.name_edit)
        self.delete_checkbox.setChecked(False)
        self.populate(paths)
        pending = (run or {}).get("state", {}).get("pending_group")
        if pending and pending.get("members"):
            self.unresolved_legacy_group = pending
            output_name = pending.get("output_name")
            output = folder / output_name if output_name else None
            if output is not None and output.is_file() and is_valid_pdf(output):
                stat = output.stat()
                if (stat.st_size, stat.st_mtime_ns) == (
                    pending.get("output_size"), pending.get("output_modified_ns")
                ):
                    QMessageBox.information(
                        self, "Dokument bereits erstellt",
                        "Die bisherige Dokumentengruppe wurde bereits erstellt. "
                        "Der gespeicherte Umbenennungsvorgang kann im anderen Reiter fortgesetzt werden.",
                    )
                    return
            if QMessageBox.question(
                self, "Dokumentengruppe fortsetzen",
                "Für diesen Ordner wurde eine unvollständige Dokumentengruppe gefunden. "
                "Soll sie zur Bearbeitung geladen werden?",
            ) == QMessageBox.StandardButton.Yes:
                self.restore_legacy_group(pending)

    def restore_legacy_group(self, pending: dict) -> None:
        assert self.folder is not None
        try:
            members = {}
            for member in pending["members"]:
                path = self.folder / member["current_name"]
                stat = path.stat()
                if (stat.st_size, stat.st_mtime_ns) != (
                    member["file_size"], member["modified_ns"]
                ):
                    raise ValueError(f"„{path.name}“ wurde verändert.")
                members[path.name.casefold()] = member
        except (OSError, ValueError, KeyError) as error:
            QMessageBox.warning(
                self, "Dokumentengruppe nicht verfügbar",
                f"Die gespeicherte Gruppe konnte nicht geladen werden: {error}",
            )
            return
        self.legacy_group = pending
        self.unresolved_legacy_group = None
        self.name_edit.setText(pending.get("name", ""))
        for index in range(self.file_list.count()):
            item = self.file_list.item(index)
            if item.text().casefold() in members:
                item.setSelected(True)
        selected = self.file_list.selectedItems()
        if selected:
            self.file_list.setCurrentItem(
                selected[0], QItemSelectionModel.SelectionFlag.NoUpdate
            )

    def populate(self, paths: list[Path]) -> None:
        self.file_list.clear()
        self.preview.clear_preview("Bitte eine Datei auswählen.")
        for path in paths:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.file_list.addItem(item)
        self.status.setText(f"{len(paths)} unterstützte Dateien gefunden.")
        self.update_file_action_buttons()

    def update_file_action_buttons(self) -> None:
        selected = self.file_list.selectedItems()
        selected_count = len(selected)
        count = self.file_list.count()
        self.select_all_button.setEnabled(self.editing_enabled and count > 0)
        self.select_all_button.setText(
            "Alle abwählen" if count and selected_count == count else "Alle auswählen"
        )
        self.rename_button.setEnabled(self.editing_enabled and selected_count == 1)
        self.ocr_button.setEnabled(
            self.editing_enabled
            and any(
                Path(item.data(Qt.ItemDataRole.UserRole)).suffix.lower() == ".pdf"
                for item in selected
            )
        )
        self.delete_button.setEnabled(self.editing_enabled and bool(selected))

    def toggle_select_all(self) -> None:
        if len(self.file_list.selectedItems()) == self.file_list.count():
            self.file_list.clearSelection()
        else:
            self.file_list.selectAll()

    def recognize_text(self) -> None:
        if not self.editing_enabled:
            return
        paths = [
            Path(self.file_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self.file_list.count())
            if self.file_list.item(index).isSelected()
        ]
        if not paths:
            return
        self.ocr_result = None
        self.ocr_worker = OCRWorker(paths)
        self.ocr_worker.result.connect(self.set_ocr_result)
        self.ocr_worker.progress.connect(self.ocr_progress_changed)
        self.ocr_worker.finished.connect(self.finish_ocr)
        self.ocr_progress = QProgressDialog(
            "Texterkennung wird vorbereitet...", "", 0, len(paths), self
        )
        self.ocr_progress.setCancelButton(None)
        self.ocr_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self.ocr_progress.setMinimumDuration(0)
        self.ocr_progress.setValue(0)
        self.ocr_progress.show()
        self.set_editing_enabled(False)
        self.ocr_worker.start()

    def ocr_progress_changed(self, index: int, total: int, name: str) -> None:
        if self.ocr_progress is not None:
            self.ocr_progress.setLabelText(
                f"Texterkennung ({index}/{total}): {name}"
            )
            self.ocr_progress.setValue(index)

    def set_ocr_result(self, result: dict) -> None:
        self.ocr_result = result

    def finish_ocr(self) -> None:
        worker = self.ocr_worker
        result = self.ocr_result
        self.ocr_worker = None
        if self.ocr_progress is not None:
            self.ocr_progress.close()
            self.ocr_progress = None
        self.set_editing_enabled(True)
        if worker is None or result is None:
            QMessageBox.warning(
                self, "Texterkennung fehlgeschlagen",
                f"{OCR_FAILURE_MESSAGE}\n\nDer Vorgang wurde unerwartet beendet.",
            )
            return
        if len(worker.paths) == 1 and result["already_present"]:
            QMessageBox.information(
                self, "Textebene bereits vorhanden",
                "Die ausgewählte Datei enthält bereits eine Textebene. "
                "Eine erneute OCR-Texterkennung ist nicht erforderlich.",
            )
        elif len(worker.paths) == 1 and result["succeeded"]:
            self.preview.show_file(worker.paths[0])
            QMessageBox.information(self, "Texterkennung abgeschlossen", OCR_SUCCESS_MESSAGE)
        elif len(worker.paths) == 1 and result["failed"]:
            path, error = result["failed"][0]
            QMessageBox.warning(
                self, "Texterkennung fehlgeschlagen",
                f"{OCR_FAILURE_MESSAGE}\n\n{path.name}: {error}",
            )
        else:
            sections = []
            if result["succeeded"]:
                sections.append(
                    f"Erfolgreich ({len(result['succeeded'])}):\n"
                    + "\n".join(f"• {path.name}" for path in result["succeeded"])
                )
            if result["already_present"]:
                sections.append(
                    f"Textebene bereits vorhanden ({len(result['already_present'])}):\n"
                    + "\n".join(f"• {path.name}" for path in result["already_present"])
                )
            if result["failed"]:
                sections.append(
                    f"Fehlgeschlagen ({len(result['failed'])}):\n"
                    + "\n".join(
                        f"• {path.name}: {error}" for path, error in result["failed"]
                    )
                )
            if result["failed"] and result["succeeded"]:
                summary = "Die Texterkennung wurde teilweise erfolgreich abgeschlossen."
            elif result["failed"]:
                summary = (
                    "Die Texterkennung konnte nicht erfolgreich abgeschlossen werden. "
                    "Die betroffenen Dateien wurden nicht verändert."
                )
            elif result["succeeded"]:
                summary = (
                    "Die Texterkennung wurde erfolgreich abgeschlossen. "
                    "Die Dateien enthalten nun durchsuchbare Textebenen."
                )
            else:
                summary = (
                    "Die ausgewählten Dateien enthalten bereits Textebenen. "
                    "Eine erneute OCR-Texterkennung ist nicht erforderlich."
                )
            message = summary + "\n\n" + "\n\n".join(sections)
            title = (
                "Texterkennung mit Fehlern" if result["failed"]
                else "Texterkennung abgeschlossen"
            )
            show_result_dialog(self, title, message)
            if result["succeeded"]:
                current = self.file_list.currentItem()
                current_path = (
                    Path(current.data(Qt.ItemDataRole.UserRole))
                    if current is not None else None
                )
                self.preview.show_file(
                    current_path if current_path in result["succeeded"]
                    else result["succeeded"][0]
                )

    def delete_selected(self) -> None:
        if self.folder is None:
            return
        selected = [
            Path(item.data(Qt.ItemDataRole.UserRole))
            for item in self.file_list.selectedItems()
        ]
        if not selected:
            return
        if QMessageBox.question(
            self,
            "Dateien löschen",
            f"{len(selected)} ausgewählte Datei{'en' if len(selected) != 1 else ''} endgültig löschen?",
        ) != QMessageBox.StandardButton.Yes:
            return
        deleted = 0
        failures = []
        for path in selected:
            try:
                path.unlink()
                deleted += 1
            except OSError as error:
                failures.append(f"{path.name}: {error}")
        try:
            self.populate(list_supported_files(self.folder))
        except (OSError, ValueError) as error:
            failures.append(str(error))
        if failures:
            QMessageBox.warning(
                self,
                "Löschen teilweise fehlgeschlagen",
                "\n".join(failures),
            )
        else:
            self.status.setText(f"{deleted} Datei{'en' if deleted != 1 else ''} gelöscht.")

    def rename_selected(self) -> None:
        selected = self.file_list.selectedItems()
        if len(selected) != 1:
            return
        source = Path(selected[0].data(Qt.ItemDataRole.UserRole))
        name, accepted = self.get_rename_name(source)
        if not accepted:
            return
        try:
            name = validate_new_name(name)
        except ValueError as error:
            QMessageBox.warning(self, "Ungültiger Dateiname", str(error))
            return
        target = source.with_name(f"{name}{source.suffix}")
        if target.exists() and target != source:
            QMessageBox.warning(
                self,
                "Dateiname bereits vorhanden",
                f"Die Datei „{target.name}“ existiert bereits. Es wurde nichts überschrieben.",
            )
            return
        try:
            rename_without_overwrite(source, target)
            self.populate(list_supported_files(source.parent))
            self.status.setText(f"Datei umbenannt: {target.name}")
        except (OSError, ValueError, FileExistsError) as error:
            QMessageBox.warning(self, "Datei konnte nicht umbenannt werden", str(error))

    def get_rename_name(self, source: Path) -> tuple[str, bool]:
        dialog = QDialog(self)
        dialog.setWindowTitle("Datei umbenennen")
        dialog.resize(780, 700)
        dialog_layout = QVBoxLayout(dialog)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Neuer Dateiname (ohne Erweiterung):"))
        name_edit = QLineEdit()
        name_edit.setMinimumWidth(360)
        name_edit.setText(source.stem)
        name_row.addWidget(name_edit, 1)
        dialog_layout.addLayout(name_row)
        preview_hint = QLabel(RENAME_TEXT_HINT)
        preview_hint.setObjectName("renamePreviewHint")
        preview_hint.setWordWrap(True)
        dialog_layout.addWidget(preview_hint)
        preview = OCRSelectableFilePreview(dialog)
        dialog_layout.addWidget(preview, 1)
        templates = TemplateControls(self.store, lambda: name_edit)
        templates.templates_changed.connect(self.template_controls.refresh)
        templates.templates_changed.connect(self.template_controls.templates_changed.emit)
        dialog_layout.addWidget(templates)

        def update_preview_hint(available: bool, error: str) -> None:
            if error:
                preview_hint.setText(f"Die Textebene konnte nicht gelesen werden: {error}")
            elif not preview.text_layer_checked:
                preview_hint.setText(RENAME_TEXT_HINT)
            else:
                preview_hint.setText(
                    RENAME_TEXT_HINT if available else RENAME_NO_TEXT_HINT
                )

        preview.text_layer_ready.connect(update_preview_hint)

        def use_selected_text(value: str) -> None:
            prefix = templates.applied_prefixes.get(name_edit, "")
            filename = prefix + snake_case(value)
            name_edit.setText(filename)
            name_edit.setCursorPosition(len(filename))

        preview.text_selected.connect(use_selected_text)
        preview.show_file(source)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        dialog_layout.addWidget(buttons)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        preview.shutdown()
        if not accepted:
            return "", False
        return name_edit.text(), True

    def preview_current(self, current, previous) -> None:
        if current is None:
            self.preview.clear_preview("Bitte eine Datei auswählen.")
        else:
            self.preview.show_file(Path(current.data(Qt.ItemDataRole.UserRole)))

    def save(self) -> None:
        if self.folder is None:
            QMessageBox.warning(self, "Kein Quellordner", "Bitte zuerst einen Quellordner auswählen.")
            return
        sources = [
            Path(self.file_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self.file_list.count()) if self.file_list.item(index).isSelected()
        ]
        if not sources:
            QMessageBox.warning(self, "Keine Dateien", "Bitte mindestens eine Datei auswählen.")
            return
        if self.unresolved_legacy_group is not None:
            pending_names = {
                member["current_name"].casefold()
                for member in self.unresolved_legacy_group["members"]
            }
            if any(path.name.casefold() in pending_names for path in sources):
                QMessageBox.warning(
                    self, "Gespeicherte Dokumentengruppe",
                    "Die Auswahl enthält Dateien einer gespeicherten Dokumentengruppe. "
                    "Bitte den Ordner erneut öffnen und die Gruppe fortsetzen.",
                )
                return
        try:
            name = validate_new_name(self.name_edit.text())
        except ValueError as error:
            QMessageBox.warning(self, "Ungültiger Dateiname", str(error))
            return
        destination = self.folder / f"{name}.pdf"
        if destination.exists():
            QMessageBox.warning(
                self, "Dateiname bereits vorhanden",
                f"Die Datei „{destination.name}“ existiert bereits. Es wurde nichts überschrieben.",
            )
            return
        self.worker_result = None
        self.worker = MergeWorker(
            sources, destination, self.delete_checkbox.isChecked(), self.store, self.legacy_group
        )
        self.worker.result.connect(self.set_worker_result)
        self.worker.finished.connect(self.finish_save)
        self.set_editing_enabled(False)
        self.status.setText("Dokument wird erstellt...")
        self.worker.start()

    def set_worker_result(self, result: dict) -> None:
        self.worker_result = result

    def set_editing_enabled(self, enabled: bool) -> None:
        self.editing_enabled = enabled
        for widget in (
            self.folder_selector, self.file_list, self.name_edit, self.template_controls,
            self.delete_checkbox, self.save_button,
        ):
            widget.setEnabled(enabled)
        self.update_file_action_buttons()

    def finish_save(self) -> None:
        worker = self.worker
        result = self.worker_result
        self.worker = None
        self.set_editing_enabled(True)
        if worker is None or result is None:
            QMessageBox.warning(self, "Fehler", "Die Dokumenterstellung wurde unerwartet beendet.")
            return
        error = result["error"]
        if error:
            if error == "cancelled":
                self.status.setText("Dokumenterstellung abgebrochen.")
            else:
                detail = (
                    "Die PDF-Datei wurde erstellt, aber der Vorgang konnte nicht abgeschlossen werden."
                    if result["output_created"] else "Es wurde keine PDF-Datei erstellt."
                )
                QMessageBox.warning(
                    self, "Dokument konnte nicht erstellt werden",
                    f"{error}\n{detail}\nQuelldateien wurden nicht gelöscht.",
                )
                self.status.setText("Dokumenterstellung fehlgeschlagen.")
                if result["output_created"]:
                    try:
                        self.populate(list_supported_files(worker.destination.parent))
                    except (OSError, ValueError) as exception:
                        QMessageBox.warning(self, "Ordner konnte nicht neu geladen werden", str(exception))
            return
        self.legacy_group = None
        self.name_edit.clear()
        self.template_controls.reset_field(self.name_edit)
        self.delete_checkbox.setChecked(False)
        try:
            self.populate(list_supported_files(worker.destination.parent))
        except (OSError, ValueError) as exception:
            QMessageBox.warning(self, "Ordner konnte nicht neu geladen werden", str(exception))
        failures = result["failures"]
        if failures:
            QMessageBox.warning(
                self, "Dokument erstellt",
                "Das PDF wurde erstellt. Einige Quelldateien wurden nicht gelöscht:\n"
                + "\n".join(failures),
            )
        else:
            self.status.setText(f"Dokument erstellt: {worker.destination.name}")

    def prepare_to_close(self) -> None:
        self.initial_folder_timer.stop()
        if self.worker is not None:
            self.worker.cancelled.set()
        if self.ocr_worker is not None:
            self.ocr_worker.wait()
        self.preview.shutdown()

    def closeEvent(self, event) -> None:
        if (
            (self.worker is not None and self.worker.isRunning())
            or (self.ocr_worker is not None and self.ocr_worker.isRunning())
        ):
            if not self.closing:
                worker = self.worker or self.ocr_worker
                worker.finished.connect(self.close)
            self.closing = True
            if self.worker is not None:
                self.worker.cancelled.set()
            event.ignore()
            return
        self.prepare_to_close()
        event.accept()
