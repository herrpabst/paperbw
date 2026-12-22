"""PaperB&W's single-window desktop interface."""

import logging
import math
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSlider,
    QApplication,
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyleFactory,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from batch import (
    BatchResult, describe_error, is_valid_pdf, list_source_images, process_batch, validate_folders,
)
from folder_selector import FolderSelector
from help_dialog import HelpDialog
from image_processing import load_image, process_image
from merge_tab import MergeTab
from preview_canvas import PreviewCanvas
from progress_store import ProgressStore, default_database_path
from rename_tab import RenameTab
from result_dialog import show_result_dialog
from resume_dialog import choose_existing_run
from retro_icons import retro_icon
from workspace_tab import WorkspaceTab


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class PreviewSignals(QObject):
    finished = Signal(int, QImage, str)


def preview_image(array) -> QImage:
    height, width = array.shape[:2]
    if array.ndim == 2:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_Grayscale8)
    else:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_RGB888)
    scale = min(1.0, math.sqrt(16_000_000 / (width * height)))
    if scale < 1:
        return image.scaled(
            max(1, int(width * scale)), max(1, int(height * scale)),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return image.copy()


class PreviewTask(QRunnable):
    def __init__(
        self, path: Path, threshold: int, generation: int, deskew: bool = False,
        levels: int = 2,
    ):
        super().__init__()
        self.path = path
        self.threshold = threshold
        self.generation = generation
        self.deskew = deskew
        self.levels = levels
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            original = load_image(self.path)
            processed = process_image(
                original, self.threshold, levels=self.levels, deskew=self.deskew
            )
            self.signals.finished.emit(self.generation, preview_image(processed), "")
        except Exception as error:
            logger.exception("Could not load preview for %s", self.path)
            self.signals.finished.emit(self.generation, QImage(), describe_error(error))


class BatchWorker(QThread):
    progress = Signal(int, int, str)
    result = Signal(object)

    def __init__(
        self,
        images: list[Path],
        source: Path,
        destination: Path,
        threshold: int,
        store: ProgressStore,
        resume: bool,
        deskew: bool = False,
        levels: int = 2,
        ocr: bool = False,
    ):
        super().__init__()
        self.images = images
        self.source = source
        self.destination = destination
        self.threshold = threshold
        self.store = store
        self.resume = resume
        self.deskew = deskew
        self.levels = levels
        self.ocr = ocr
        self.cancelled = Event()

    def run(self) -> None:
        try:
            result = process_batch(
                self.images,
                self.destination,
                self.threshold,
                self.cancelled,
                self.progress.emit,
                self.store,
                self.source,
                self.resume,
                self.deskew,
                self.levels,
                self.ocr,
            )
        except Exception as error:
            logger.exception("Batch processing stopped unexpectedly")
            result = BatchResult(
                0,
                1,
                self.cancelled.is_set(),
                [f"Verarbeitung konnte nicht gespeichert werden: {describe_error(error)}"],
            )
        self.result.emit(result)


class MainWindow(QMainWindow):
    def __init__(self, progress_store: ProgressStore | None = None):
        super().__init__()
        self.setWindowTitle("PaperB&W")
        self.resize(930, 760)
        self.setMinimumSize(620, 560)
        self.preview_path: Path | None = None
        self.preview_generation = 0
        self.preview_busy = False
        self.preview_dirty = False
        self.preview_task: PreviewTask | None = None
        self.preview_pool = QThreadPool(self)
        self.preview_pool.setMaxThreadCount(1)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(200)
        self.preview_timer.timeout.connect(self.start_preview)
        self.source_timer = QTimer(self)
        self.source_timer.setSingleShot(True)
        self.source_timer.setInterval(300)
        self.source_timer.timeout.connect(self.refresh_source_images)
        self.worker: BatchWorker | None = None
        self.batch_result: BatchResult | None = None
        self.batch_tab_states: list[bool] | None = None
        self.closing = False
        self.folder_buttons: list[QPushButton] = []
        self.progress_store = progress_store or ProgressStore()

        help_menu = self.menuBar().addMenu("Hilfe")
        help_action = help_menu.addAction("Anleitung...")
        help_action.triggered.connect(self.show_help)

        tabs = QTabWidget()
        self.tabs = tabs
        self.setCentralWidget(tabs)
        self.workspace = WorkspaceTab(self.progress_store)
        self.workspace_container = QScrollArea()
        self.workspace_container.setWidgetResizable(True)
        self.workspace_container.setWidget(self.workspace)
        tabs.addTab(self.workspace_container, "Dokumente vorbereiten")
        processing_tab = QWidget()
        tabs.addTab(processing_tab, "Bildverarbeitung (klassisch)")
        self.rename_tab = RenameTab(store=self.progress_store)
        self.merge_tab = MergeTab(store=self.progress_store)
        tabs.addTab(self.merge_tab, "Dateien bearbeiten (klassisch)")
        self.workspace.busy_changed.connect(self.workspace_busy_changed)
        self.workspace.templates.templates_changed.connect(
            self.merge_tab.template_controls.refresh
        )
        self.workspace.templates.templates_changed.connect(
            self.rename_tab.template_controls.refresh
        )
        self.merge_tab.template_controls.templates_changed.connect(
            self.workspace.templates.refresh
        )
        self.rename_tab.template_controls.templates_changed.connect(
            self.merge_tab.template_controls.refresh
        )
        self.merge_tab.template_controls.templates_changed.connect(
            self.rename_tab.template_controls.refresh
        )
        layout = QVBoxLayout(processing_tab)
        layout.setSpacing(8)

        self.source_edit = self.add_folder_row(
            layout, "Quellordner (Ordner mit den Originalfotos)", "processing.source"
        )
        content = QHBoxLayout()
        list_group = QGroupBox("Bilder im Quellordner")
        list_layout = QVBoxLayout(list_group)
        self.image_list = QListWidget()
        self.image_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.image_list.currentItemChanged.connect(self.preview_current)
        self.image_list.itemSelectionChanged.connect(self.selection_changed)
        list_layout.addWidget(self.image_list)
        list_layout.addWidget(QLabel("Formate: JPG, JPEG, PNG, BMP, TIFF"))
        self.select_all_button = QPushButton("Alle auswählen")
        self.select_all_button.setIcon(retro_icon("select_all"))
        self.select_all_button.clicked.connect(self.toggle_select_all)
        list_layout.addWidget(self.select_all_button)
        content.addWidget(list_group, 1)

        preview_group = QGroupBox("Ergebnisvorschau")
        preview_layout = QVBoxLayout(preview_group)
        self.binary_label = self.make_preview_label()
        preview_layout.addWidget(self.binary_label, 1)
        self.preview_status = QLabel()
        self.preview_status.setWordWrap(True)
        self.preview_status.hide()
        preview_layout.addWidget(self.preview_status)
        content.addWidget(preview_group, 2)
        layout.addLayout(content, 1)

        controls = QGridLayout()
        controls.addWidget(QLabel("Helligkeit / S/W-Schwelle:"), 0, 0)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 255)
        self.slider.setValue(160)
        self.slider.valueChanged.connect(self.threshold_changed)
        controls.addWidget(self.slider, 0, 1)
        self.threshold_label = QLabel("160")
        controls.addWidget(self.threshold_label, 0, 2)

        controls.addWidget(QLabel("Graustufen:"), 1, 0)
        self.levels_slider = QSlider(Qt.Orientation.Horizontal)
        self.levels_slider.setRange(2, 256)
        self.levels_slider.setSingleStep(8)
        self.levels_slider.setPageStep(8)
        self.levels_slider.setValue(2)
        self.levels_slider.actionTriggered.connect(self.snap_levels)
        self.levels_slider.valueChanged.connect(self.levels_changed)
        controls.addWidget(self.levels_slider, 1, 1)
        self.levels_label = QLabel("2 (Schwarz-Weiß)")
        controls.addWidget(self.levels_label, 1, 2)
        controls.setColumnStretch(1, 1)
        layout.addLayout(controls)
        self.destination_edit = self.add_folder_row(
            layout, "Zielordner (Hier werden die fertigen Bilder gespeichert)", "processing.destination"
        )
        self.deskew_checkbox = QCheckBox("Begradigen (nur bei sicherer Erkennung)")
        self.deskew_checkbox.toggled.connect(self.deskew_changed)
        layout.addWidget(self.deskew_checkbox)
        self.ocr_checkbox = QCheckBox("Texterkennung (Deutsch und Englisch)")
        layout.addWidget(self.ocr_checkbox)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.start_button = QPushButton("AUSGEWÄHLTE BILDER IN PDFS UMWANDELN")
        self.start_button.setIcon(retro_icon("scanner"))
        self.start_button.setMinimumHeight(44)
        self.start_button.clicked.connect(self.start_batch)
        self.start_button.setEnabled(False)
        layout.addWidget(self.start_button)
        self.binary_image = QImage()
        self.binary_label.clear_image("Bitte einen Quellordner auswählen.")
        self.source_edit.textChanged.connect(self.source_changed)
        self.source_edit.editingFinished.connect(self.refresh_source_images)
        self.source_timer.start(0)

    def add_folder_row(self, layout: QVBoxLayout, title: str, history_key: str) -> QLineEdit:
        selector = FolderSelector(title, self.progress_store, history_key=history_key, parent=self)
        selector.folder_selected.connect(selector.path_edit.setText)
        self.folder_buttons.append(selector.browse_button)
        layout.addWidget(selector)
        return selector.path_edit

    @staticmethod
    def make_preview_label() -> PreviewCanvas:
        label = PreviewCanvas()
        label.setMinimumSize(200, 160)
        return label

    def source_changed(self, text: str) -> None:
        self.source_timer.stop()
        self.preview_timer.stop()
        self.preview_generation += 1
        self.preview_dirty = False
        self.preview_path = None
        self.binary_image = QImage()
        self.image_list.blockSignals(True)
        try:
            self.image_list.clear()
        finally:
            self.image_list.blockSignals(False)
        self.preview_status.hide()
        self.binary_label.clear_image(
            "Quellordner wird geladen..." if text.strip() else "Bitte einen Quellordner auswählen."
        )
        self.start_button.setEnabled(False)
        if text.strip():
            self.source_timer.start()

    def refresh_source_images(self) -> None:
        self.source_timer.stop()
        source_text = self.source_edit.text().strip()
        previous = self.preview_path
        self.preview_timer.stop()
        self.preview_generation += 1
        self.preview_dirty = False
        self.preview_path = None
        self.binary_image = QImage()
        self.image_list.blockSignals(True)
        try:
            self.image_list.clear()
            if not source_text:
                message = "Bitte einen Quellordner auswählen."
            else:
                try:
                    images = list_source_images(Path(source_text))
                except (OSError, ValueError) as error:
                    logger.warning("Could not list source folder %s: %s", source_text, error)
                    message = f"Quellordner nicht verfügbar:\n{error}"
                else:
                    for path in images:
                        item = QListWidgetItem(path.name)
                        item.setData(Qt.ItemDataRole.UserRole, str(path))
                        self.image_list.addItem(item)
                    message = "Im Quellordner wurden keine unterstützten Bilder gefunden."
        finally:
            self.image_list.blockSignals(False)
        self.preview_status.hide()
        self.binary_label.clear_image(message)
        if self.image_list.count():
            row = next(
                (index for index in range(self.image_list.count())
                 if Path(self.image_list.item(index).data(Qt.ItemDataRole.UserRole)) == previous),
                0,
            )
            self.image_list.setCurrentRow(row)
        self.update_start_enabled()

    def selection_changed(self) -> None:
        count = len(self.image_list.selectedItems())
        total = self.image_list.count()
        self.select_all_button.setText(
            "Alle abwählen" if total and count == total else "Alle auswählen"
        )
        self.update_start_enabled()

    def toggle_select_all(self) -> None:
        if len(self.image_list.selectedItems()) == self.image_list.count():
            self.image_list.clearSelection()
        else:
            self.image_list.selectAll()

    def preview_current(self, current: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        path = Path(current.data(Qt.ItemDataRole.UserRole))
        if self.preview_path != path:
            self.binary_label.clear_image("Vorschau wird berechnet...")
            self.binary_image = QImage()
        self.preview_path = path
        self.request_preview()

    def update_start_enabled(self) -> None:
        self.start_button.setEnabled(
            self.worker is None and self.preview_path is not None
            and bool(self.image_list.selectedItems())
            and not self.source_timer.isActive() and not self.preview_busy and not self.preview_dirty
        )

    def source_list_matches(self, images: list[Path], listed: list[Path]) -> bool:
        if images == listed:
            return True
        self.refresh_source_images()
        QMessageBox.information(
            self, "Quellordner aktualisiert",
            "Der Inhalt des Quellordners hat sich geändert. "
            "Die Liste wurde aktualisiert; bitte die Umwandlung erneut starten.",
        )
        return False

    def current_source_list_matches(self, source: Path, listed: list[Path]) -> bool:
        try:
            images = list_source_images(source)
        except (ValueError, OSError) as error:
            self.refresh_source_images()
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return False
        return self.source_list_matches(images, listed)

    def threshold_changed(self, value: int) -> None:
        self.threshold_label.setText(str(value))
        if self.preview_path:
            self.request_preview()

    def snap_levels(self, action: int) -> None:
        # Snap user interaction without changing exact values restored from older runs.
        position = self.levels_slider.sliderPosition()
        levels = (2, *range(8, 257, 8))
        if action in (
            QAbstractSlider.SliderAction.SliderSingleStepAdd.value,
            QAbstractSlider.SliderAction.SliderPageStepAdd.value,
        ):
            current = self.levels_slider.value()
            snapped = next((value for value in levels if value > current), levels[-1])
        elif action in (
            QAbstractSlider.SliderAction.SliderSingleStepSub.value,
            QAbstractSlider.SliderAction.SliderPageStepSub.value,
        ):
            current = self.levels_slider.value()
            snapped = next((value for value in reversed(levels) if value < current), levels[0])
        else:
            snapped = min(levels, key=lambda value: abs(value - position))
        self.levels_slider.setSliderPosition(snapped)

    def levels_changed(self, value: int) -> None:
        self.levels_label.setText("2 (Schwarz-Weiß)" if value == 2 else str(value))
        if self.preview_path:
            self.request_preview()

    def deskew_changed(self, checked: bool) -> None:
        if self.preview_path:
            self.request_preview()

    def request_preview(self) -> None:
        self.preview_generation += 1
        self.preview_dirty = True
        self.start_button.setEnabled(False)
        self.preview_status.setText("Vorschau wird berechnet...")
        self.preview_status.show()
        self.preview_timer.start()

    def start_preview(self) -> None:
        if self.preview_busy or not self.preview_dirty or self.preview_path is None:
            return
        self.preview_dirty = False
        self.preview_busy = True
        self.preview_task = PreviewTask(
            self.preview_path, self.slider.value(), self.preview_generation,
            self.deskew_checkbox.isChecked(),
            self.levels_slider.value(),
        )
        self.preview_task.signals.finished.connect(self.preview_finished)
        self.preview_pool.start(self.preview_task)

    def preview_finished(self, generation: int, binary: QImage, error: str) -> None:
        self.preview_busy = False
        self.preview_task = None
        if generation == self.preview_generation:
            if error:
                self.binary_image = QImage()
                self.binary_label.clear_image("Keine Vorschau")
                self.preview_status.setText(f"Vorschau fehlgeschlagen: {error}")
                self.preview_status.show()
            else:
                self.binary_image = binary
                self.binary_label.set_image(binary, reset_view=False)
                self.preview_status.clear()
                self.preview_status.hide()
        if self.preview_dirty:
            self.preview_timer.start()
        else:
            self.update_start_enabled()

    def start_batch(self) -> None:
        if self.source_timer.isActive():
            self.refresh_source_images()
        source_text = self.source_edit.text().strip()
        destination_text = self.destination_edit.text().strip()
        if not source_text or not destination_text:
            QMessageBox.warning(self, "Ungültige Ordner", "Bitte Quell- und Zielordner auswählen.")
            return
        source = Path(source_text)
        destination = Path(destination_text)
        listed = [
            Path(self.image_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self.image_list.count())
        ]
        selected = [
            Path(item.data(Qt.ItemDataRole.UserRole))
            for item in self.image_list.selectedItems()
        ]
        if not selected:
            QMessageBox.warning(self, "Keine Dateien ausgewählt", "Bitte mindestens ein Bild auswählen.")
            return
        try:
            images = list_source_images(source)
        except (ValueError, OSError) as error:
            self.refresh_source_images()
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return
        if not self.source_list_matches(images, listed):
            return
        stale_selected = [path for path in selected if path not in images]
        if stale_selected:
            self.refresh_source_images()
            QMessageBox.information(
                self, "Quellordner aktualisiert",
                "Die ausgewählten Dateien wurden geändert. "
                "Die Liste wurde aktualisiert; bitte die Auswahl erneut prüfen.",
            )
            return
        try:
            images = validate_folders(source, destination, allow_existing=True, images=selected)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return
        if not self.current_source_list_matches(source, listed):
            return

        existing = self.progress_store.get_run("processing", source, destination)
        has_progress = existing is not None and (
            bool(existing["items"]) or bool(existing["state"])
        )
        resume = False
        threshold = self.slider.value()
        deskew = self.deskew_checkbox.isChecked()
        levels = self.levels_slider.value()
        ocr = self.ocr_checkbox.isChecked()
        if has_progress:
            done = 0
            skipped = 0
            records = existing["items"]
            for image in images:
                record = records.get(image.name)
                try:
                    source_stat = image.stat()
                except OSError:
                    continue
                if (
                    record
                    and record["status"] == "skipped"
                    and record["file_size"] == source_stat.st_size
                    and record["modified_ns"] == source_stat.st_mtime_ns
                ):
                    skipped += 1
                elif record and record["status"] == "succeeded":
                    output = destination / f"{image.stem}.pdf"
                    try:
                        output_stat = output.stat()
                        matches = (
                            record["file_size"] == source_stat.st_size
                            and record["modified_ns"] == source_stat.st_mtime_ns
                            and record["output_name"] == output.name
                            and record["output_size"] == output_stat.st_size
                            and record["output_modified_ns"] == output_stat.st_mtime_ns
                            and is_valid_pdf(output)
                        )
                    except OSError:
                        matches = False
                    if matches:
                        done += 1
            pending = max(0, len(images) - done - skipped)
            action = choose_existing_run(
                self,
                f"Erledigt: {done}  Übersprungen: {skipped}  Noch ausstehend: {pending}",
            )
            if action == "cancel":
                return
            if action == "reset":
                self.progress_store.reset_run("processing", source, destination)
                QMessageBox.information(
                    self, "Vorgang zurückgesetzt", "Der gespeicherte Vorgang wurde zurückgesetzt."
                )
                return
            resume = action == "resume"
            if action == "new":
                self.progress_store.reset_run("processing", source, destination)
        if resume and existing:
            threshold = existing["state"].get("threshold", threshold)
            deskew = existing["state"].get("deskew", False)
            levels = existing["state"].get("levels", 2)
            ocr = existing["state"].get("ocr", False)
            self.slider.setValue(threshold)
            self.deskew_checkbox.setChecked(deskew)
            self.levels_slider.setValue(levels)
            self.ocr_checkbox.setChecked(ocr)

        try:
            images = validate_folders(
                source, destination, allow_existing=resume, images=selected
            )
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return
        if not self.current_source_list_matches(source, listed):
            return

        self.progress_store.ensure_run(
            "processing",
            source,
            destination,
            {} if resume else {
                "threshold": threshold, "deskew": deskew, "levels": levels, "ocr": ocr,
            },
        )
        if not resume:
            self.progress_store.save_state(
                "processing", source, destination,
                {"threshold": threshold, "deskew": deskew, "levels": levels, "ocr": ocr},
            )
        self.progress.setRange(0, len(images))
        self.progress.setValue(0)
        self.start_button.setEnabled(False)
        self.source_edit.setEnabled(False)
        self.destination_edit.setEnabled(False)
        for button in self.folder_buttons:
            button.setEnabled(False)
        self.image_list.setEnabled(False)
        self.slider.setEnabled(False)
        self.levels_slider.setEnabled(False)
        self.deskew_checkbox.setEnabled(False)
        self.ocr_checkbox.setEnabled(False)
        self.batch_tab_states = [
            self.tabs.isTabEnabled(index) for index in range(self.tabs.count())
        ]
        for index in range(self.tabs.count()):
            if index != self.tabs.currentIndex():
                self.tabs.setTabEnabled(index, False)
        self.tabs.tabBar().setEnabled(False)
        self.batch_result = None
        self.worker = BatchWorker(
            images,
            source,
            destination,
            threshold,
            self.progress_store,
            resume,
            deskew,
            levels,
            ocr,
        )
        self.worker.progress.connect(self.batch_progress)
        self.worker.result.connect(self.batch_complete)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def batch_progress(self, index: int, total: int, name: str) -> None:
        self.progress.setValue(index - 1)

    def cancel_batch(self) -> None:
        if self.worker:
            self.worker.cancelled.set()

    def batch_complete(self, result: BatchResult) -> None:
        self.batch_result = result

    def worker_finished(self) -> None:
        result = self.batch_result
        worker = self.worker
        self.worker = None
        self.progress.setValue(0)
        if self.batch_tab_states is not None:
            for index, enabled in enumerate(self.batch_tab_states):
                self.tabs.setTabEnabled(index, enabled)
            self.batch_tab_states = None
            self.tabs.tabBar().setEnabled(True)
        if self.closing:
            self.close()
            return
        self.source_edit.setEnabled(True)
        self.destination_edit.setEnabled(True)
        for button in self.folder_buttons:
            button.setEnabled(True)
        self.image_list.setEnabled(True)
        self.slider.setEnabled(True)
        self.levels_slider.setEnabled(True)
        self.deskew_checkbox.setEnabled(True)
        self.ocr_checkbox.setEnabled(True)
        self.update_start_enabled()
        if result is None or worker is None:
            QMessageBox.critical(self, "Fehler", "Die Verarbeitung wurde unerwartet beendet.")
            return
        details = (
            f"Erfolgreich verarbeitet: {result.succeeded}\n"
            f"Bereits erledigt: {result.resumed}\n"
            f"Fehlgeschlagen: {result.failed}\n"
            f"Zielordner: {worker.destination}"
        )
        if worker.ocr:
            details += (
                f"\n\nTexterkennung erfolgreich: {result.ocr_succeeded}\n"
                f"Textebene bereits vorhanden: {result.ocr_skipped}\n"
                f"Texterkennung fehlgeschlagen: {result.ocr_failed}"
            )
            if result.ocr_success_files:
                details += (
                    "\n\nErfolgreich erkannt:\n"
                    + "\n".join(result.ocr_success_files)
                )
            if result.ocr_skipped_files:
                details += (
                    "\n\nBereits durchsuchbar:\n"
                    + "\n".join(result.ocr_skipped_files)
                )
            if result.ocr_errors:
                details += "\n\nFehler bei der Texterkennung:\n" + "\n".join(result.ocr_errors)
        if result.errors:
            details += "\n\nFehler:\n" + "\n".join(result.errors)
        if result.cancelled:
            show_result_dialog(self, "Abgebrochen", "ABGEBROCHEN – Verarbeitung wurde vom Benutzer gestoppt.\n\n" + details)
        elif result.failed or result.ocr_failed:
            show_result_dialog(self, "Verarbeitung mit Fehlern", "Die Verarbeitung wurde mit Fehlern beendet.\n\n" + details)
        else:
            show_result_dialog(self, "Erfolg", "SUCCESS – Verarbeitung erfolgreich abgeschlossen!\n\n" + details)

    def show_help(self) -> None:
        HelpDialog(self).exec()

    def workspace_busy_changed(self, busy: bool) -> None:
        for index in range(self.tabs.count()):
            if self.tabs.widget(index) is not self.workspace_container:
                self.tabs.setTabEnabled(index, not busy)
        self.tabs.tabBar().setEnabled(not busy)

    def closeEvent(self, event) -> None:
        merge_worker = self.merge_tab.worker
        ocr_worker = self.merge_tab.ocr_worker
        workspace_worker = self.workspace.worker
        if (
            (self.worker is not None and self.worker.isRunning())
            or (merge_worker is not None and merge_worker.isRunning())
            or (ocr_worker is not None and ocr_worker.isRunning())
            or (workspace_worker is not None and workspace_worker.isRunning())
        ):
            if not self.closing:
                active_worker = (
                    merge_worker if merge_worker is not None and merge_worker.isRunning()
                    else ocr_worker if ocr_worker is not None and ocr_worker.isRunning()
                    else workspace_worker if workspace_worker is not None and workspace_worker.isRunning()
                    else None
                )
                if active_worker is not None:
                    active_worker.finished.connect(self.close)
            self.closing = True
            self.cancel_batch()
            self.workspace.closing = True
            self.workspace.cancel()
            if merge_worker is not None:
                merge_worker.cancelled.set()
            event.ignore()
            return
        for field in (self.source_edit, self.destination_edit):
            if field.isModified():
                field.editingFinished.emit()
        self.rename_tab.prepare_to_close()
        self.merge_tab.prepare_to_close()
        self.workspace.prepare_to_close()
        self.source_timer.stop()
        self.preview_timer.stop()
        self.preview_pool.waitForDone()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("PaperB&W")
    app.setOrganizationName("PaperB&W")
    log_path = default_database_path().with_name("paperbw.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        handlers=[
            RotatingFileHandler(
                log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
            )
        ],
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if "windows" in [name.lower() for name in QStyleFactory.keys()]:
        app.setStyle(QStyleFactory.create("windows"))
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#c0c0c0"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#c0c0c0"))
    palette.setColor(QPalette.ColorRole.Base, QColor("white"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("black"))
    palette.setColor(QPalette.ColorRole.Text, QColor("black"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("black"))
    app.setPalette(palette)
    app.setFont(QFont("Segoe UI", 9))
    try:
        window = MainWindow()
    except Exception as error:
        logger.exception("Could not initialize PaperB&W")
        QMessageBox.critical(
            None,
            "PaperB&W konnte nicht gestartet werden",
            f"Die Anwendung konnte nicht initialisiert werden:\n{error}",
        )
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
