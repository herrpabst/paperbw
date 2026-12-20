"""Manual image renaming tab for PaperB&W."""

import os
import logging
import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from batch import is_valid_pdf
from file_helpers import SelectAllLineEdit, list_supported_files, validate_new_name
from file_preview import FilePreview
from folder_selector import FolderSelector
from original_files import ORIGINALS_FOLDER, find_original, rename_with_original
from progress_store import ProgressStore
from resume_dialog import choose_existing_run
from retro_icons import retro_icon
from template_controls import TemplateControls


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class RenameTab(QWidget):
    def __init__(self, store: ProgressStore | None = None, parent=None):
        super().__init__(parent)
        self.store = store or ProgressStore()
        self.files: list[Path] = []
        self.current_index = 0
        self.renamed_count = 0
        self.skipped_count = 0
        self.run_source: Path | None = None
        self.run_destination: Path | None = None
        self.run_items: list[dict] = []
        self.completed_groups: list[dict] = []
        self.total_count = 0
        self.resumed_count = 0
        self.current_item: dict | None = None
        self.run_active = False

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.folder_selector = FolderSelector(
            "Quellordner", self.store, history_key="rename.source", read_only=True, reopen=True
        )
        self.folder_selector.folder_selected.connect(
            lambda folder: self.start_with_folder(Path(folder))
        )
        self.select_folder_button = self.folder_selector.browse_button
        assert self.folder_selector.open_button is not None
        self.open_folder_button = self.folder_selector.open_button
        layout.addWidget(self.folder_selector)

        preview_group = QGroupBox("Dateivorschau")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = FilePreview()
        self.preview_label.clear_preview("Bitte einen Quellordner auswählen.")
        self.preview_pool = self.preview_label.pool
        preview_layout.addWidget(self.preview_label, 1)
        layout.addWidget(preview_group, 1)

        self.current_file_label = QLabel("Aktuelle Datei: –")
        layout.addWidget(self.current_file_label)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Neuer Dateiname (ohne Erweiterung):"))
        self.new_name_edit = SelectAllLineEdit()
        self.new_name_edit.setEnabled(False)
        name_row.addWidget(self.new_name_edit, 1)
        layout.addLayout(name_row)

        buttons = QHBoxLayout()
        self.save_button = QPushButton("Speichern & Weiter")
        self.save_button.setIcon(retro_icon("save"))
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

        self.template_controls = TemplateControls(self.store, lambda: self.new_name_edit)
        layout.addWidget(self.template_controls)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.progress_label = QLabel("Bereit.")
        layout.addWidget(self.progress_label)
        self.setup_shortcuts()

    def apply_template(self, index: int) -> None:
        self.template_controls.apply(index)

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

    def handle_right_arrow(self) -> None:
        if not self.shortcut_is_active():
            return
        focus = QApplication.focusWidget()
        if focus in (self.new_name_edit, self.template_controls.manage_button):
            return
        self.skip_current()

    def handle_undo(self) -> None:
        if not self.shortcut_is_active():
            return
        focus = QApplication.focusWidget()
        if focus is self.new_name_edit:
            focus.undo()
            return
        self.undo_last_rename()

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
                state.pop("pending_group", None)
                state["completed_groups"] = self.completed_groups
                self.store.save_state("rename", folder, folder, state)
            else:
                pending_group.pop("output_name", None)
                pending_group.pop("output_size", None)
                pending_group.pop("output_modified_ns", None)
            existing = self.store.get_run("rename", folder, folder)
            existing_items = existing["items"] if existing else {}
        if pending_group.get("members"):
            QMessageBox.information(
                self,
                "Unvollständige Dokumentengruppe",
                "Für diesen Ordner gibt es eine unvollständige Dokumentengruppe. "
                "Bitte öffne den Ordner im Reiter „Dateien zusammenfassen“, "
                "um sie fortzusetzen.",
            )
            return
        completed_outputs = {
            group["output_name"].casefold()
            for group in self.completed_groups
            if group.get("output_name")
            and (folder / group["output_name"]).is_file()
        }
        inventory = [path for path in paths if path.name.casefold() not in completed_outputs]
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
        self.folder_selector.path_edit.setText(str(folder))
        self.progress.setRange(0, max(1, self.total_count))
        self.progress.setValue(self.total_count - len(self.pending_files))
        self.select_folder_button.setEnabled(False)
        self.open_folder_button.setEnabled(False)
        self.show_current_file()

    def show_current_file(self) -> None:
        if not self.pending_files:
            self.current_item = None
            self.finish_run()
            return

        self.current_item = self.pending_files[0]
        path = self.current_item["path"]
        self.current_file_label.setText(f"Aktuelle Datei: {path.name}")
        self.new_name_edit.setText(path.stem)
        self.template_controls.reset_field(self.new_name_edit)
        self.new_name_edit.setEnabled(True)
        self.save_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.progress.setValue(self.total_count - len(self.pending_files))
        self.progress_label.setText(
            f"Datei {self.total_count - len(self.pending_files) + 1} von "
            f"{self.total_count} – {path.name}"
        )
        self.preview_label.show_file(path)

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
                original = find_original(current)
                target_original = find_original(destination)
                if target_original is not None and target_original != original:
                    raise FileExistsError(
                        f"Zum neuen Namen existiert bereits das Originalbild „{target_original.name}“."
                    )
                original_stat = original.stat() if original is not None else None
                original_destination = (
                    original.with_name(new_name + original.suffix) if original is not None else None
                )
                rename_with_original(current, destination, original, original_destination)
            except (OSError, ValueError) as error:
                logger.exception("Could not rename %s to %s", current, destination)
                QMessageBox.warning(
                    self,
                    "Datei konnte nicht umbenannt werden",
                    f"„{current.name}“ konnte nicht umbenannt werden:\n{error}",
                )
                return
            try:
                self._save_item_status(item, "renamed", destination, stat=stat)
                self.store.add_undo(
                    self.run_source,
                    current.name,
                    destination.name,
                    stat.st_size,
                    stat.st_mtime_ns,
                    original.name if original is not None else None,
                    original_destination.name if original_destination is not None else None,
                    original_stat.st_size if original_stat is not None else None,
                    original_stat.st_mtime_ns if original_stat is not None else None,
                )
            except sqlite3.Error as error:
                logger.exception("Could not save rename progress for %s", destination)
                QMessageBox.warning(
                    self, "Fortschritt konnte nicht gespeichert werden",
                    f"Die Dateien wurden umbenannt, aber der Fortschritt oder das "
                    f"Rückgängigmachen konnte nicht gespeichert werden:\n{error}",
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
            original_image = None
            restored_image = None
            target_original = find_original(original)
            if entry["original_new_name"] is not None:
                original_image = self.run_source / ORIGINALS_FOLDER / entry["original_new_name"]
                restored_image = self.run_source / ORIGINALS_FOLDER / entry["original_old_name"]
                image_stat = original_image.stat()
                if (
                    image_stat.st_size != entry["original_size"]
                    or image_stat.st_mtime_ns != entry["original_modified_ns"]
                ):
                    raise OSError("Das Originalbild wurde seit der Umbenennung verändert.")
            if target_original is not None and target_original != original_image:
                raise FileExistsError(
                    f"Zum ursprünglichen Namen existiert bereits „{target_original.name}“."
                )
            rename_with_original(renamed, original, original_image, restored_image)
        except (OSError, ValueError) as error:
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
        self.open_folder_button.setEnabled(False)
        self.show_current_file()

    def cancel_run(self) -> None:
        if not self.pending_files:
            return
        self.pending_files = []
        self.files = []
        self.run_items = []
        self.run_active = False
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
        self.progress.setValue(total)
        self.set_idle_state(
            f"Abgeschlossen: {self.renamed_count} umbenannt, "
            f"{self.skipped_count} übersprungen."
        )
        QMessageBox.information(
            self,
            "Durchlauf abgeschlossen",
            f"Alle Dateien wurden bearbeitet.\nUmbenannt: {self.renamed_count}\n"
            f"Übersprungen: {self.skipped_count}",
        )

    def set_idle_state(self, message: str) -> None:
        self.current_file_label.setText("Aktuelle Datei: –")
        self.select_folder_button.setEnabled(True)
        self.open_folder_button.setEnabled(bool(self.folder_selector.path_edit.text().strip()))
        self.new_name_edit.clear()
        self.new_name_edit.setEnabled(False)
        self.save_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.preview_label.clear_preview(message)
        self.progress_label.setText(message)

    def prepare_to_close(self) -> None:
        self.preview_label.shutdown()

    def closeEvent(self, event) -> None:
        self.prepare_to_close()
        event.accept()
