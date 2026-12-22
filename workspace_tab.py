"""Document preparation workspace."""

import logging
import sqlite3
import tempfile
from dataclasses import replace
from pathlib import Path
from threading import Event

from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QObject, QRunnable, QRectF, QThread, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QProgressBar, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from file_helpers import list_supported_files, snake_case, validate_new_name
from file_preview import OCRSelectableFilePreview
from folder_selector import FolderSelector
from image_processing import load_image, process_image
from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT
from progress_store import ProgressStore
from result_dialog import show_result_dialog
from template_controls import TemplateControls
from workspace_processing import ExportOptions, PageSpec, WorkspaceCancelled, export_document


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class PreviewSignals(QObject):
    finished = Signal(int, QImage, str)


class ProcessPreviewTask(QRunnable):
    def __init__(self, generation: int, page: PageSpec, options: ExportOptions):
        super().__init__()
        self.generation = generation
        self.page = page
        self.options = options
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            rgb = load_image(self.page.path, self.page.page_index)
            pixels = process_image(
                rgb, self.options.threshold,
                levels=self.options.levels, deskew=self.options.deskew,
                deskew_strict=True,
            )
            height, width = pixels.shape
            image = QImage(
                pixels.data, width, height, pixels.strides[0],
                QImage.Format.Format_Grayscale8,
            ).copy()
            error = ""
        except Exception as exception:
            logger.exception("Could not process preview for %s", self.page.path)
            image = QImage()
            error = str(exception)
        self.signals.finished.emit(self.generation, image, error)


class WorkspacePreview(OCRSelectableFilePreview):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rotation = 0
        self.unrotated_image = QImage()

    def clear_image(self, message: str) -> None:
        self.unrotated_image = QImage()
        super().clear_image(message)

    def set_image(self, image: QImage, *, reset_view: bool = True) -> None:
        self.unrotated_image = image
        rotated = image.transformed(QTransform().rotate(self.rotation))
        super().set_image(rotated, reset_view=reset_view)

    def set_rotation(self, rotation: int) -> None:
        self.rotation = rotation % 360
        if not self.unrotated_image.isNull():
            self.set_image(self.unrotated_image, reset_view=False)

    def character_rectangles(self) -> list[QRectF]:
        bounds = self.image_rect()
        if bounds.isEmpty() or self.page_width <= 0 or self.page_height <= 0:
            return []
        rectangles = []
        for _, (left, bottom, right, top) in self.glyphs:
            x = left / self.page_width
            y = (self.page_height - top) / self.page_height
            width = (right - left) / self.page_width
            height = (top - bottom) / self.page_height
            if self.rotation == 90:
                x, y, width, height = 1 - y - height, x, height, width
            elif self.rotation == 180:
                x, y = 1 - x - width, 1 - y - height
            elif self.rotation == 270:
                x, y, width, height = y, 1 - x - width, height, width
            rectangles.append(QRectF(
                bounds.left() + x * bounds.width(),
                bounds.top() + y * bounds.height(),
                width * bounds.width(), height * bounds.height(),
            ))
        return rectangles


class WorkspaceWorker(QThread):
    progress = Signal(int, int, str)
    result = Signal(object)

    def __init__(
        self, jobs: list[tuple[Path, list[PageSpec]]], options: ExportOptions,
        identities: dict[Path, tuple[int, int]],
    ):
        super().__init__()
        self.jobs = jobs
        self.options = options
        self.identities = identities
        self.cancelled = Event()

    def run(self) -> None:
        succeeded = []
        errors = []
        total = sum(len(pages) for _, pages in self.jobs)
        completed = 0
        for destination, pages in self.jobs:
            if self.cancelled.is_set():
                break

            def progress(index: int, _total: int, name: str) -> None:
                self.progress.emit(completed + index - 1, total, name)

            try:
                for page in pages:
                    stat = page.path.stat()
                    if (stat.st_size, stat.st_mtime_ns) != self.identities[page.path]:
                        raise ValueError(f"Quelldatei wurde seit der Auswahl verändert: {page.path.name}")
                if any(
                    entry.name.casefold() == destination.name.casefold()
                    for entry in destination.parent.iterdir()
                ):
                    raise FileExistsError(
                        f"Die Datei „{destination.name}“ existiert bereits."
                    )
                status = export_document(
                    pages, destination, self.options, self.cancelled, progress
                )
                succeeded.append((destination.name, status))
            except WorkspaceCancelled:
                self.cancelled.set()
                break
            except Exception as error:
                logger.exception("Could not export %s", destination)
                errors.append(f"{destination.name}: {error}")
            completed += len(pages)
            self.progress.emit(completed, total, destination.name)
        self.result.emit({
            "succeeded": succeeded, "errors": errors,
            "cancelled": self.cancelled.is_set(),
        })


class WorkspaceTab(QWidget):
    busy_changed = Signal(bool)

    def __init__(self, store: ProgressStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.folder: Path | None = None
        self.identities: dict[Path, tuple[int, int]] = {}
        self.page_status: dict[tuple[Path, int], str] = {}
        self.export_status: dict[tuple[Path, int], str] = {}
        self.worker: WorkspaceWorker | None = None
        self.worker_result = None
        self.closing = False
        self.preview_spec: PageSpec | None = None
        self.preview_generation = 0
        self.preview_pool = QThreadPool(self)
        self.preview_pool.setMaxThreadCount(1)
        self.preview_tasks: dict[int, ProcessPreviewTask] = {}
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(200)
        self.preview_timer.timeout.connect(self.start_processed_preview)
        self.temporary_previews: list[tempfile.TemporaryDirectory] = []
        self.ocr_preview_path: Path | None = None
        self.restoring = False

        layout = QVBoxLayout(self)
        self.source = FolderSelector(
            "1. Quelldateien: Ordner auswählen", store,
            history_key="workspace.source", read_only=True, reopen=True,
        )
        self.source.folder_selected.connect(self.open_folder)
        layout.addWidget(self.source)
        format_hint = QLabel(
            "Formate: JPG, JPEG, PNG, BMP, TIFF, PDF. Originaldateien bleiben unverändert."
        )
        format_hint.setWordWrap(True)
        layout.addWidget(format_hint)

        content = QHBoxLayout()
        files_group = QGroupBox("Dateien und Seiten")
        files_layout = QVBoxLayout(files_group)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files.currentItemChanged.connect(self.preview_file)
        self.files.itemSelectionChanged.connect(self.update_buttons)
        files_layout.addWidget(self.files, 1)
        self.select_all = QPushButton("Alle auswählen")
        self.select_all.clicked.connect(self.toggle_all)
        files_layout.addWidget(self.select_all)
        self.add_pages_button = QPushButton("Seiten hinzufügen")
        self.add_pages_button.clicked.connect(self.add_selected_pages)
        files_layout.addWidget(self.add_pages_button)
        files_layout.addWidget(QLabel("Dokumentseiten:"))
        self.pages = QListWidget()
        self.pages.currentItemChanged.connect(self.preview_page)
        files_layout.addWidget(self.pages, 1)
        page_buttons = QHBoxLayout()
        self.up_button = QPushButton("↑")
        self.up_button.setToolTip("Seite nach oben")
        self.up_button.clicked.connect(lambda: self.move_page(-1))
        self.down_button = QPushButton("↓")
        self.down_button.setToolTip("Seite nach unten")
        self.down_button.clicked.connect(lambda: self.move_page(1))
        self.remove_button = QPushButton("Entfernen")
        self.remove_button.clicked.connect(self.remove_page)
        for button in (self.up_button, self.down_button, self.remove_button):
            page_buttons.addWidget(button)
        files_layout.addLayout(page_buttons)
        content.addWidget(files_group, 2)

        preview_group = QGroupBox("2. Vorschau")
        preview_layout = QVBoxLayout(preview_group)
        self.preview = WorkspacePreview()
        self.preview.setMinimumSize(160, 140)
        self.preview.setWordWrap(True)
        self.preview.text_selected.connect(self.use_selected_text)
        self.preview.text_layer_ready.connect(self.text_layer_ready)
        preview_layout.addWidget(self.preview, 1)
        self.preview_hint = QLabel(
            "Seite wählen. Text einer vorhandenen Textebene kann als Name markiert werden."
        )
        self.preview_hint.setWordWrap(True)
        preview_layout.addWidget(self.preview_hint)
        rotate_row = QHBoxLayout()
        self.rotate_left = QPushButton("↶ 90°")
        self.rotate_left.clicked.connect(lambda: self.rotate_page(-90))
        self.rotate_right = QPushButton("↷ 90°")
        self.rotate_right.clicked.connect(lambda: self.rotate_page(90))
        rotate_row.addWidget(self.rotate_left)
        rotate_row.addWidget(self.rotate_right)
        preview_layout.addLayout(rotate_row)
        self.ocr_name_button = QPushButton("Text für Dateinamen")
        self.ocr_name_button.setToolTip(
            "Texterkennung auf einer temporären Kopie; die Quelldatei bleibt unverändert."
        )
        self.ocr_name_button.clicked.connect(self.recognize_for_name)
        preview_layout.addWidget(self.ocr_name_button)
        content.addWidget(preview_group, 3)

        settings_group = QGroupBox("3. Verarbeitung")
        settings = QHBoxLayout(settings_group)
        image_settings = QVBoxLayout()
        self.enhance = QCheckBox("Bilder optimieren")
        self.enhance.toggled.connect(self.update_buttons)
        self.enhance.toggled.connect(self.refresh_preview)
        image_settings.addWidget(self.enhance)
        grid = QGridLayout()
        grid.addWidget(QLabel("Helligkeit / S/W"), 0, 0)
        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(0, 255)
        self.threshold.setValue(160)
        self.threshold_value = QLabel("160")
        self.threshold.valueChanged.connect(lambda value: self.threshold_value.setText(str(value)))
        self.threshold.valueChanged.connect(self.refresh_preview)
        grid.addWidget(self.threshold, 1, 0)
        grid.addWidget(self.threshold_value, 1, 1)
        grid.addWidget(QLabel("Graustufen"), 2, 0)
        self.levels = QSlider(Qt.Orientation.Horizontal)
        self.levels.setRange(2, 256)
        self.levels.setValue(2)
        self.levels_value = QLabel("2")
        self.levels.valueChanged.connect(lambda value: self.levels_value.setText(str(value)))
        self.levels.valueChanged.connect(self.refresh_preview)
        grid.addWidget(self.levels, 3, 0)
        grid.addWidget(self.levels_value, 3, 1)
        image_settings.addLayout(grid)
        self.deskew = QCheckBox("Begradigen")
        self.deskew.toggled.connect(self.refresh_preview)
        image_settings.addWidget(self.deskew)
        settings.addLayout(image_settings, 1)
        text_settings = QVBoxLayout()
        self.ocr = QCheckBox("OCR (Deutsch + Englisch)")
        text_settings.addWidget(self.ocr)
        hint = QLabel(
            "Einstellungen gelten für die Dokumentseiten. "
            "Vorhandene PDF-Seiten bleiben bildlich unverändert."
        )
        hint.setWordWrap(True)
        text_settings.addWidget(hint)
        text_settings.addStretch(1)
        settings.addLayout(text_settings, 1)
        layout.addLayout(content, 1)
        layout.addWidget(settings_group)

        output = QGroupBox("4. Dokument erstellen")
        output_layout = QVBoxLayout(output)
        row = QHBoxLayout()
        row.addWidget(QLabel("Ausgabe:"))
        self.mode = QComboBox()
        self.mode.addItems(["Gemeinsames PDF", "Einzeln pro Datei"])
        self.mode.currentIndexChanged.connect(self.update_buttons)
        row.addWidget(self.mode, 1)
        output_layout.addLayout(row)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Dateiname:"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name ohne .pdf")
        name_row.addWidget(self.name, 1)
        output_layout.addLayout(name_row)
        self.templates = TemplateControls(store, lambda: self.name)
        self.templates.template_list.setFixedHeight(72)
        output_layout.addWidget(self.templates)
        self.destination = FolderSelector(
            "Zielordner", store, history_key="workspace.destination", read_only=True,
        )
        self.destination.folder_selected.connect(self.destination.path_edit.setText)
        output_layout.addWidget(self.destination)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        output_layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        self.status = QLabel("Dateien auswählen und zum Dokument hinzufügen.")
        self.status.setWordWrap(True)
        buttons.addWidget(self.status, 1)
        self.cancel_button = QPushButton("Abbrechen")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        buttons.addWidget(self.cancel_button)
        self.export_button = QPushButton("PDF erstellen")
        self.export_button.clicked.connect(self.start_export)
        buttons.addWidget(self.export_button)
        output_layout.addLayout(buttons)
        layout.addWidget(output)
        self.draft_timer = QTimer(self)
        self.draft_timer.setSingleShot(True)
        self.draft_timer.setInterval(500)
        self.draft_timer.timeout.connect(self.save_draft)
        for signal in (
            self.name.textChanged, self.mode.currentIndexChanged,
            self.enhance.toggled, self.threshold.valueChanged,
            self.levels.valueChanged, self.deskew.toggled, self.ocr.toggled,
            self.destination.path_edit.textChanged,
        ):
            signal.connect(self.schedule_draft)
        self.update_buttons()
        QTimer.singleShot(0, self.restore_draft)

    def open_folder(self, folder: str) -> None:
        try:
            paths = list_supported_files(Path(folder))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Quellordner nicht verfügbar", str(error))
            return
        changed = self.folder is not None and self.folder != Path(folder)
        if changed and self.pages.count() and not self.restoring:
            answer = QMessageBox.question(
                self, "Seitenliste ersetzen",
                "Beim Wechsel des Quellordners wird die aktuelle Seitenliste ersetzt. "
                "Fortfahren?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.source.path_edit.setText(str(self.folder))
                return
        preserve_pages = self.folder == Path(folder)
        self.folder = Path(folder)
        self.source.path_edit.setText(folder)
        self.files.clear()
        if not preserve_pages:
            self.pages.clear()
            self.identities.clear()
            self.page_status.clear()
            self.export_status.clear()
        self.preview_generation += 1
        self.preview_timer.stop()
        self.preview_spec = None
        self.preview.clear_preview("Bitte eine Datei auswählen.")
        for path in paths:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, path)
            self.files.addItem(item)
        self.status.setText(f"{len(paths)} unterstützte Dateien gefunden.")
        self.update_buttons()
        self.schedule_draft()

    def toggle_all(self) -> None:
        if len(self.files.selectedItems()) == self.files.count():
            self.files.clearSelection()
        else:
            self.files.selectAll()

    def preview_file(self, current, _previous) -> None:
        if current is not None:
            self.pages.setCurrentItem(None)
            self.preview_spec = PageSpec(current.data(Qt.ItemDataRole.UserRole))
            self.refresh_preview()

    @staticmethod
    def page_count(path: Path) -> int:
        if path.suffix.lower() == ".pdf":
            with path.open("rb") as stream:
                reader = PdfReader(stream, strict=False)
                return len(reader.pages)
        with Image.open(path) as image:
            return getattr(image, "n_frames", 1)

    def add_selected_pages(self) -> None:
        existing = {
            (self.pages.item(i).data(Qt.ItemDataRole.UserRole).path,
             self.pages.item(i).data(Qt.ItemDataRole.UserRole).page_index)
            for i in range(self.pages.count())
        }
        errors = []
        for index in range(self.files.count()):
            item = self.files.item(index)
            if not item.isSelected():
                continue
            path = item.data(Qt.ItemDataRole.UserRole)
            try:
                stat = path.stat()
                identity = (stat.st_size, stat.st_mtime_ns)
                if path in self.identities and self.identities[path] != identity:
                    raise ValueError(
                        "Datei wurde seit der Auswahl verändert; bitte ihre Seiten entfernen und neu hinzufügen."
                    )
                count = self.page_count(path)
                if not count:
                    raise ValueError("Die Datei enthält keine Seiten.")
                self.identities[path] = identity
                for page_index in range(count):
                    if (path, page_index) not in existing:
                        self.append_page(PageSpec(path, page_index))
                        existing.add((path, page_index))
            except Exception as error:
                logger.exception("Could not read pages from %s", path)
                errors.append(f"{path.name}: {error}")
        if self.pages.count() and self.pages.currentRow() < 0:
            self.pages.setCurrentRow(0)
        self.update_buttons()
        self.schedule_draft()
        if errors:
            show_result_dialog(self, "Dateien konnten nicht gelesen werden", "\n".join(errors))

    def append_page(self, page: PageSpec) -> None:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, page)
        self.update_page_label(item)
        self.pages.addItem(item)

    def update_page_label(self, item: QListWidgetItem) -> None:
        page = item.data(Qt.ItemDataRole.UserRole)
        angle = f" · {page.rotation}°" if page.rotation else ""
        status = self.page_status.get(
            (page.path, page.page_index),
            "OCR nicht geprüft" if page.path.suffix.lower() == ".pdf" else "Bild",
        )
        status_text = f" · {status}" if status else ""
        exported = self.export_status.get((page.path, page.page_index))
        export_text = f" · Zuletzt exportiert: {exported}" if exported else ""
        item.setText(
            f"{page.path.name} · Seite {page.page_index + 1}{angle}{status_text}{export_text}"
        )

    def preview_page(self, current, _previous) -> None:
        if current is not None:
            self.preview_spec = current.data(Qt.ItemDataRole.UserRole)
            self.refresh_preview()
        self.update_buttons()

    def rotate_page(self, direction: int) -> None:
        item = self.pages.currentItem()
        if item is None:
            return
        page = item.data(Qt.ItemDataRole.UserRole)
        page = replace(page, rotation=(page.rotation + direction) % 360)
        item.setData(Qt.ItemDataRole.UserRole, page)
        self.update_page_label(item)
        self.preview_spec = page
        self.preview.set_rotation(page.rotation)
        self.schedule_draft()

    def move_page(self, direction: int) -> None:
        row = self.pages.currentRow()
        target = row + direction
        if row >= 0 and 0 <= target < self.pages.count():
            item = self.pages.takeItem(row)
            self.pages.insertItem(target, item)
            self.pages.setCurrentRow(target)
            self.schedule_draft()

    def remove_page(self) -> None:
        row = self.pages.currentRow()
        if row >= 0:
            page = self.pages.takeItem(row).data(Qt.ItemDataRole.UserRole)
            self.page_status.pop((page.path, page.page_index), None)
            self.export_status.pop((page.path, page.page_index), None)
            if not any(
                self.pages.item(index).data(Qt.ItemDataRole.UserRole).path == page.path
                for index in range(self.pages.count())
            ):
                self.identities.pop(page.path, None)
        self.update_buttons()
        self.schedule_draft()

    def text_layer_ready(self, available: bool, error: str) -> None:
        if error:
            text = f"Textebene konnte nicht gelesen werden: {error}"
        elif available:
            text = "Text markieren, um ihn als Dateinamen zu übernehmen."
        else:
            text = "Keine Textebene auf dieser Seite. Name kann manuell eingegeben werden."
        self.preview_hint.setText(text)
        page = self.preview_spec
        if (
            page is not None and page.path.suffix.lower() == ".pdf"
            and page.path in self.identities
            and self.preview.path == page.path
            and self.preview.page_index == page.page_index
            and self.preview.text_layer_checked
        ):
            try:
                stat = page.path.stat()
                changed = (stat.st_size, stat.st_mtime_ns) != self.identities.get(page.path)
            except OSError:
                changed = True
            status = "Datei geändert" if changed else (
                "Prüfung fehlgeschlagen" if error
                else "Text vorhanden" if available else "Kein Text"
            )
            self.page_status[(page.path, page.page_index)] = status
            for index in range(self.pages.count()):
                item = self.pages.item(index)
                item_page = item.data(Qt.ItemDataRole.UserRole)
                if (item_page.path, item_page.page_index) == (page.path, page.page_index):
                    self.update_page_label(item)

    def use_selected_text(self, text: str) -> None:
        prefix = self.templates.applied_prefixes.get(self.name, "")
        self.name.setText(prefix + snake_case(text))

    def schedule_draft(self, *_args) -> None:
        if not self.restoring and not self.closing:
            self.draft_timer.start()

    def save_draft(self, *, notify: bool = False) -> None:
        if self.folder is None:
            return
        pages = []
        for index in range(self.pages.count()):
            page = self.pages.item(index).data(Qt.ItemDataRole.UserRole)
            size, modified_ns = self.identities[page.path]
            pages.append({
                "path": str(page.path), "page_index": page.page_index,
                "rotation": page.rotation, "size": size, "modified_ns": modified_ns,
            })
        draft = {
            "version": 1, "source": str(self.folder),
            "destination": self.destination.path_edit.text().strip(),
            "name": self.name.text(),
            "prefix": self.templates.applied_prefixes.get(self.name, ""),
            "mode": self.mode.currentIndex(), "pages": pages,
            "enhance": self.enhance.isChecked(), "threshold": self.threshold.value(),
            "levels": self.levels.value(), "deskew": self.deskew.isChecked(),
            "ocr": self.ocr.isChecked(),
        }
        try:
            self.store.save_workspace_draft(draft)
        except sqlite3.Error as error:
            logger.exception("Could not save document workspace")
            self.status.setText(f"Arbeitsstand konnte nicht gespeichert werden: {error}")
            if notify:
                QMessageBox.warning(
                    self, "Arbeitsstand nicht gespeichert",
                    f"Der Arbeitsstand konnte nicht gespeichert werden: {error}",
                )

    def restore_draft(self) -> None:
        if self.folder is not None or self.closing:
            return
        try:
            draft = self.store.get_workspace_draft()
        except (sqlite3.Error, ValueError) as error:
            logger.exception("Could not restore document workspace")
            QMessageBox.warning(self, "Arbeitsstand nicht verfügbar", str(error))
            return
        saved = self.source.path_edit.text().strip()
        if draft is None:
            if saved:
                self.open_folder(saved)
            return
        source = draft.get("source")
        if not isinstance(source, str) or not Path(source).is_dir():
            QMessageBox.warning(
                self, "Arbeitsstand nicht verfügbar",
                "Der gespeicherte Quellordner ist nicht verfügbar.",
            )
            return
        self.restoring = True
        failures = []
        try:
            self.open_folder(source)
            self.destination.path_edit.setText(str(draft.get("destination", "")))
            self.name.setText(str(draft.get("name", "")))
            prefix = draft.get("prefix", "")
            if isinstance(prefix, str) and prefix and self.name.text().startswith(prefix):
                self.templates.applied_prefixes[self.name] = prefix
                self.templates.refresh()
            mode = draft.get("mode", 0)
            if mode in (0, 1):
                self.mode.setCurrentIndex(mode)
            for key, control in (
                ("enhance", self.enhance), ("deskew", self.deskew), ("ocr", self.ocr)
            ):
                if isinstance(draft.get(key), bool):
                    control.setChecked(draft[key])
            for key, control, lower, upper in (
                ("threshold", self.threshold, 0, 255),
                ("levels", self.levels, 2, 256),
            ):
                value = draft.get(key)
                if type(value) is int and lower <= value <= upper:
                    control.setValue(value)
            entries = draft.get("pages", [])
            if not isinstance(entries, list):
                raise ValueError("Die gespeicherte Seitenliste ist ungültig.")
            counts: dict[Path, int] = {}
            for entry in entries:
                try:
                    path = Path(entry["path"])
                    page_index = entry["page_index"]
                    rotation = entry["rotation"]
                    if (
                        path.parent != self.folder
                        or type(page_index) is not int or page_index < 0
                        or type(rotation) is not int or rotation not in (0, 90, 180, 270)
                    ):
                        raise ValueError("Ungültige Seitenangaben.")
                    stat = path.stat()
                    identity = (stat.st_size, stat.st_mtime_ns)
                    if identity != (entry["size"], entry["modified_ns"]):
                        raise ValueError("Die Quelldatei wurde verändert.")
                    if path not in counts:
                        counts[path] = self.page_count(path)
                    if page_index >= counts[path]:
                        raise ValueError("Die Seite existiert nicht mehr.")
                    self.identities[path] = identity
                    self.append_page(PageSpec(path, page_index, rotation))
                except Exception as error:
                    logger.exception("Could not restore a document workspace page")
                    name = entry.get("path", "?") if isinstance(entry, dict) else "?"
                    failures.append(f"{name}: {error}")
            if self.pages.count():
                self.pages.setCurrentRow(0)
            self.update_buttons()
        except (TypeError, ValueError) as error:
            failures.append(str(error))
        finally:
            self.restoring = False
        if failures:
            show_result_dialog(
                self, "Arbeitsstand teilweise wiederhergestellt",
                "Einige Seiten konnten nicht wiederhergestellt werden:\n\n" + "\n".join(failures),
            )

    def export_options(self, *, ocr: bool | None = None) -> ExportOptions:
        return ExportOptions(
            enhance=self.enhance.isChecked(), threshold=self.threshold.value(),
            levels=self.levels.value(), deskew=self.deskew.isChecked(),
            ocr=self.ocr.isChecked() if ocr is None else ocr,
        )

    def refresh_preview(self, *_args) -> None:
        if self.preview_spec is None:
            return
        self.preview_generation += 1
        self.preview_timer.stop()
        page = self.preview_spec
        self.preview.set_rotation(page.rotation)
        if self.enhance.isChecked() and page.path.suffix.lower() != ".pdf":
            self.preview.clear_preview("Vorschau wird berechnet...")
            self.preview_timer.start()
        else:
            self.preview.show_file(page.path, page.page_index)

    def start_processed_preview(self) -> None:
        if self.preview_spec is None or self.preview_tasks:
            return
        generation = self.preview_generation
        task = ProcessPreviewTask(generation, self.preview_spec, self.export_options())
        self.preview_tasks[generation] = task
        task.signals.finished.connect(self.processed_preview_ready)
        self.preview_pool.start(task)

    def processed_preview_ready(self, generation: int, image: QImage, error: str) -> None:
        self.preview_tasks.pop(generation, None)
        if generation != self.preview_generation or self.closing:
            if (
                not self.closing and self.preview_spec is not None
                and self.enhance.isChecked()
                and self.preview_spec.path.suffix.lower() != ".pdf"
                and not self.preview_timer.isActive()
            ):
                self.preview_timer.start()
            return
        if image.isNull():
            self.preview.clear_preview(f"Vorschau nicht verfügbar: {error}")
        else:
            self.preview.set_image(image)

    def update_buttons(self) -> None:
        running = self.worker is not None
        selected = len(self.files.selectedItems())
        self.select_all.setEnabled(not running and self.files.count() > 0)
        self.select_all.setText(
            "Alle abwählen" if selected and selected == self.files.count() else "Alle auswählen"
        )
        self.add_pages_button.setEnabled(not running and selected > 0)
        page_selected = self.pages.currentItem() is not None
        row = self.pages.currentRow()
        self.up_button.setEnabled(not running and row > 0)
        self.down_button.setEnabled(
            not running and 0 <= row < self.pages.count() - 1
        )
        for button in (self.remove_button, self.rotate_left, self.rotate_right, self.ocr_name_button):
            button.setEnabled(not running and page_selected)
        for control in (self.threshold, self.levels, self.deskew):
            control.setEnabled(not running and self.enhance.isChecked())
        self.name.setEnabled(not running and self.mode.currentIndex() == 0)
        self.templates.setEnabled(not running and self.mode.currentIndex() == 0)
        self.export_button.setEnabled(not running and self.pages.count() > 0)
        self.cancel_button.setEnabled(running)

    def start_export(self) -> None:
        folder = Path(self.destination.path_edit.text().strip())
        if not self.destination.path_edit.text().strip() or not folder.is_dir():
            QMessageBox.warning(self, "Zielordner", "Bitte einen gültigen Zielordner auswählen.")
            return
        pages = [
            self.pages.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.pages.count())
        ]
        if not pages:
            return
        try:
            if self.mode.currentIndex() == 0:
                name = validate_new_name(self.name.text().strip())
                jobs = [(folder / f"{name}.pdf", pages)]
            else:
                grouped: dict[Path, list[PageSpec]] = {}
                for page in pages:
                    grouped.setdefault(page.path, []).append(page)
                jobs = [(folder / f"{path.stem}.pdf", group) for path, group in grouped.items()]
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Ausgabe nicht möglich", str(error))
            return
        self.start_jobs(jobs, self.export_options())

    def recognize_for_name(self) -> None:
        item = self.pages.currentItem()
        if item is None:
            return
        temporary = tempfile.TemporaryDirectory(prefix="paperbw-name-ocr-")
        self.temporary_previews.append(temporary)
        self.ocr_preview_path = Path(temporary.name) / "preview.pdf"
        self.start_jobs(
            [(self.ocr_preview_path, [item.data(Qt.ItemDataRole.UserRole)])],
            self.export_options(ocr=True),
        )

    def start_jobs(
        self, jobs: list[tuple[Path, list[PageSpec]]], options: ExportOptions,
    ) -> None:
        self.worker_result = None
        self.worker = WorkspaceWorker(jobs, options, dict(self.identities))
        self.worker.progress.connect(self.export_progress)
        self.worker.result.connect(self.set_result)
        self.worker.finished.connect(self.finish_export)
        self.progress.setRange(0, sum(len(group) for _, group in jobs))
        self.progress.setValue(0)
        for control in (self.source, self.destination, self.files, self.pages,
                        self.enhance, self.ocr, self.mode):
            control.setEnabled(False)
        self.update_buttons()
        self.busy_changed.emit(True)
        self.worker.start()

    def export_progress(self, count: int, total: int, name: str) -> None:
        self.progress.setValue(count)
        self.status.setText(f"Verarbeitung {count}/{total}: {name}")

    def set_result(self, result: dict) -> None:
        self.worker_result = result

    def cancel(self) -> None:
        if self.worker is not None:
            self.worker.cancelled.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Abbruch angefordert; aktueller Schritt wird beendet.")

    def finish_export(self) -> None:
        result = self.worker_result
        worker = self.worker
        ocr_preview_path = self.ocr_preview_path
        self.ocr_preview_path = None
        self.worker = None
        self.progress.setValue(0)
        for control in (self.source, self.destination, self.files, self.pages,
                        self.enhance, self.ocr, self.mode):
            control.setEnabled(True)
        self.update_buttons()
        self.busy_changed.emit(False)
        if self.closing:
            return
        if result is None:
            QMessageBox.warning(self, "Fehler", "Die Verarbeitung wurde unerwartet beendet.")
            return
        if ocr_preview_path is not None and result["succeeded"]:
            if self.preview_spec is not None:
                page = self.preview_spec
                self.page_status[(page.path, page.page_index)] = "OCR-Vorschau"
                for index in range(self.pages.count()):
                    item = self.pages.item(index)
                    item_page = item.data(Qt.ItemDataRole.UserRole)
                    if (item_page.path, item_page.page_index) == (page.path, page.page_index):
                        self.update_page_label(item)
            self.preview_generation += 1
            self.preview_timer.stop()
            self.preview.set_rotation(0)
            self.preview.show_file(ocr_preview_path)
            self.status.setText("Temporäre OCR-Vorschau erstellt; Quelle unverändert.")
            return
        if worker is not None:
            succeeded_names = {name for name, _ in result["succeeded"]}
            for destination, pages in worker.jobs:
                if destination.name in succeeded_names:
                    for page in pages:
                        self.export_status[(page.path, page.page_index)] = destination.name
            for index in range(self.pages.count()):
                self.update_page_label(self.pages.item(index))
        sections = []
        if result["succeeded"]:
            labels = {
                OCR_COMPLETED: "Texterkennung durchgeführt",
                TEXT_ALREADY_PRESENT: "Textebene bereits vorhanden",
            }
            sections.append(
                "Erstellt:\n" + "\n".join(
                    f"{name} – {labels[status]}" if status in labels else name
                    for name, status in result["succeeded"]
                )
            )
        if result["errors"]:
            sections.append("Fehlgeschlagen:\n" + "\n".join(result["errors"]))
        title = "Abgebrochen" if result["cancelled"] else (
            "Verarbeitung mit Fehlern" if result["errors"] else "Dokumente erstellt"
        )
        self.status.setText(title)
        show_result_dialog(self, title, "\n\n".join(sections) or "Es wurde keine Datei erstellt.")

    def prepare_to_close(self) -> None:
        self.draft_timer.stop()
        self.save_draft(notify=True)
        self.closing = True
        self.cancel()
        self.preview_timer.stop()
        self.preview_pool.waitForDone()
        self.preview.shutdown()
        for temporary in self.temporary_previews:
            temporary.cleanup()
        self.temporary_previews.clear()
