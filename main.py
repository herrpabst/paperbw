"""PaperB&W's single-window desktop interface."""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyleFactory,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from batch import BatchResult, describe_error, is_valid_pdf, process_batch, validate_folders
from image_processing import load_image, to_black_and_white
from progress_store import ProgressStore, default_database_path
from rename_tab import RenameTab
from resume_dialog import choose_existing_run


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class PreviewSignals(QObject):
    finished = Signal(int, QImage, QImage, str)


def preview_image(array) -> QImage:
    height, width = array.shape[:2]
    if array.ndim == 2:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_Grayscale8)
    else:
        image = QImage(array.data, width, height, array.strides[0], QImage.Format.Format_RGB888)
    return image.scaled(
        750, 500, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    ).copy()


class PreviewTask(QRunnable):
    def __init__(self, path: Path, threshold: int, generation: int):
        super().__init__()
        self.path = path
        self.threshold = threshold
        self.generation = generation
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            original = load_image(self.path)
            processed = to_black_and_white(original, self.threshold)
            self.signals.finished.emit(
                self.generation, preview_image(original), preview_image(processed), ""
            )
        except Exception as error:
            logger.exception("Could not load preview for %s", self.path)
            self.signals.finished.emit(self.generation, QImage(), QImage(), describe_error(error))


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
    ):
        super().__init__()
        self.images = images
        self.source = source
        self.destination = destination
        self.threshold = threshold
        self.store = store
        self.resume = resume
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
        self.worker: BatchWorker | None = None
        self.batch_result: BatchResult | None = None
        self.closing = False
        self.folder_buttons: list[QPushButton] = []
        self.progress_store = progress_store or ProgressStore()

        tabs = QTabWidget()
        self.tabs = tabs
        self.setCentralWidget(tabs)
        processing_tab = QWidget()
        tabs.addTab(processing_tab, "Bildverarbeitung")
        self.rename_tab = RenameTab(store=self.progress_store)
        tabs.addTab(self.rename_tab, "Dateien umbenennen")
        layout = QVBoxLayout(processing_tab)
        layout.setSpacing(8)

        self.source_edit = self.add_folder_row(
            layout, "Quellordner (Ordner mit den Originalfotos)"
        )
        self.destination_edit = self.add_folder_row(
            layout, "Zielordner (Hier werden die fertigen Bilder gespeichert)"
        )

        preview_group = QGroupBox("Testvorschau")
        preview_layout = QVBoxLayout(preview_group)
        controls = QHBoxLayout()
        self.choose_image = QPushButton("Testbild auswählen")
        self.choose_image.clicked.connect(self.select_preview)
        controls.addWidget(self.choose_image)
        controls.addWidget(QLabel("Schwarz-Weiß-Schwellenwert:"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 255)
        self.slider.setValue(160)
        self.slider.valueChanged.connect(self.threshold_changed)
        controls.addWidget(self.slider, 1)
        self.threshold_label = QLabel("160")
        self.threshold_label.setMinimumWidth(28)
        controls.addWidget(self.threshold_label)
        preview_layout.addLayout(controls)

        previews = QGridLayout()
        previews.addWidget(QLabel("Originalbild"), 0, 0)
        previews.addWidget(QLabel("Schwarz-Weiß"), 0, 1)
        self.original_label = self.make_preview_label()
        self.binary_label = self.make_preview_label()
        previews.addWidget(self.original_label, 1, 0)
        previews.addWidget(self.binary_label, 1, 1)
        previews.setColumnStretch(0, 1)
        previews.setColumnStretch(1, 1)
        previews.setRowStretch(1, 1)
        preview_layout.addLayout(previews, 1)
        self.preview_status = QLabel("Bitte ein Testbild auswählen.")
        preview_layout.addWidget(self.preview_status)
        layout.addWidget(preview_group, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status = QLabel("Bereit.")
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.start_button = QPushButton("▶ VERARBEITUNG STARTEN")
        self.start_button.setMinimumHeight(44)
        self.start_button.clicked.connect(self.start_batch)
        buttons.addWidget(self.start_button, 1)
        self.cancel_button = QPushButton("Abbrechen")
        self.cancel_button.setMinimumHeight(44)
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_batch)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.original_image = QImage()
        self.binary_image = QImage()

    def add_folder_row(self, layout: QVBoxLayout, title: str) -> QLineEdit:
        layout.addWidget(QLabel(title))
        row = QHBoxLayout()
        edit = QLineEdit()
        row.addWidget(edit, 1)
        browse = QPushButton("Durchsuchen...")
        browse.clicked.connect(lambda: self.select_folder(edit))
        self.folder_buttons.append(browse)
        row.addWidget(browse)
        layout.addLayout(row)
        return edit

    @staticmethod
    def make_preview_label() -> QLabel:
        label = QLabel("Keine Vorschau")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMinimumSize(200, 160)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        label.setStyleSheet("background: white; border: 1px solid #808080;")
        return label

    def select_folder(self, edit: QLineEdit) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner auswählen", edit.text())
        if folder:
            edit.setText(folder)

    def select_preview(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Testbild auswählen",
            self.source_edit.text(),
            "Bilder (*.jpg *.jpeg *.png *.bmp *.tif *.tiff);;Alle Dateien (*)",
        )
        if path:
            self.preview_path = Path(path)
            self.request_preview()

    def threshold_changed(self, value: int) -> None:
        self.threshold_label.setText(str(value))
        if self.preview_path:
            self.request_preview()

    def request_preview(self) -> None:
        self.preview_generation += 1
        self.preview_dirty = True
        self.start_button.setEnabled(False)
        self.preview_status.setText("Vorschau wird berechnet...")
        self.preview_timer.start()

    def start_preview(self) -> None:
        if self.preview_busy or not self.preview_dirty or self.preview_path is None:
            return
        self.preview_dirty = False
        self.preview_busy = True
        self.preview_task = PreviewTask(
            self.preview_path, self.slider.value(), self.preview_generation
        )
        self.preview_task.signals.finished.connect(self.preview_finished)
        self.preview_pool.start(self.preview_task)

    def preview_finished(self, generation: int, original: QImage, binary: QImage, error: str) -> None:
        self.preview_busy = False
        self.preview_task = None
        if generation == self.preview_generation:
            if error:
                self.original_image = QImage()
                self.binary_image = QImage()
                self.original_label.setText("Keine Vorschau")
                self.binary_label.setText("Keine Vorschau")
                self.preview_status.setText(f"Vorschau fehlgeschlagen: {error}")
            else:
                self.original_image = original
                self.binary_image = binary
                self.update_previews()
                self.preview_status.setText("Vorschau bereit.")
        if self.preview_dirty:
            self.preview_timer.start()
        elif self.worker is None:
            self.start_button.setEnabled(True)

    def update_previews(self) -> None:
        for label, image in (
            (self.original_label, self.original_image),
            (self.binary_label, self.binary_image),
        ):
            if not image.isNull():
                pixmap = QPixmap.fromImage(image).scaled(
                    label.contentsRect().size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                label.setPixmap(pixmap)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "original_image"):
            self.update_previews()

    def start_batch(self) -> None:
        source_text = self.source_edit.text().strip()
        destination_text = self.destination_edit.text().strip()
        if not source_text or not destination_text:
            QMessageBox.warning(self, "Ungültige Ordner", "Bitte Quell- und Zielordner auswählen.")
            return
        source = Path(source_text)
        destination = Path(destination_text)
        try:
            images = validate_folders(source, destination, allow_existing=True)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return

        existing = self.progress_store.get_run("processing", source, destination)
        has_progress = existing is not None and (
            bool(existing["items"]) or bool(existing["state"])
        )
        resume = False
        threshold = self.slider.value()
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
                self.status.setText("Gespeicherter Vorgang wurde zurückgesetzt.")
                return
            resume = action == "resume"
            if action == "new":
                self.progress_store.reset_run("processing", source, destination)
        if resume and existing:
            threshold = existing["state"].get("threshold", threshold)
            self.slider.setValue(threshold)

        try:
            images = validate_folders(
                source, destination, allow_existing=resume
            )
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Verarbeitung nicht gestartet", str(error))
            return

        self.progress_store.ensure_run(
            "processing",
            source,
            destination,
            {} if resume else {"threshold": threshold},
        )
        if not resume:
            self.progress_store.save_state(
                "processing", source, destination, {"threshold": threshold}
            )
        self.progress.setRange(0, len(images))
        self.progress.setValue(0)
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.source_edit.setEnabled(False)
        self.destination_edit.setEnabled(False)
        for button in self.folder_buttons:
            button.setEnabled(False)
        self.choose_image.setEnabled(False)
        self.slider.setEnabled(False)
        self.batch_result = None
        self.worker = BatchWorker(
            images,
            source,
            destination,
            threshold,
            self.progress_store,
            resume,
        )
        self.worker.progress.connect(self.batch_progress)
        self.worker.result.connect(self.batch_complete)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def offer_saved_run(self) -> None:
        try:
            run = self.progress_store.latest_run()
        except Exception as error:
            logger.exception("Could not load saved progress")
            QMessageBox.critical(
                self, "Fortschritt nicht verfügbar", f"Gespeicherter Fortschritt konnte nicht geladen werden:\n{error}"
            )
            return
        if run is None or (not run["items"] and not run["state"]):
            return
        source = Path(run["source_dir"])
        if run["kind"] == "processing":
            self.source_edit.setText(str(source))
            self.destination_edit.setText(run["destination_dir"])
            self.start_batch()
        elif run["kind"] == "rename":
            self.tabs.setCurrentWidget(self.rename_tab)
            self.rename_tab.start_with_folder(source)

    def batch_progress(self, index: int, total: int, name: str) -> None:
        self.progress.setValue(index - 1)
        self.status.setText(f"Verarbeite Bild {index} von {total}: {name}")

    def cancel_batch(self) -> None:
        if self.worker:
            self.worker.cancelled.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Abbruch angefordert – aktueller Schritt wird beendet...")

    def batch_complete(self, result: BatchResult) -> None:
        self.batch_result = result

    def worker_finished(self) -> None:
        result = self.batch_result
        worker = self.worker
        self.worker = None
        if self.closing:
            self.close()
            return
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.source_edit.setEnabled(True)
        self.destination_edit.setEnabled(True)
        for button in self.folder_buttons:
            button.setEnabled(True)
        self.choose_image.setEnabled(True)
        self.slider.setEnabled(True)
        if result is None or worker is None:
            QMessageBox.critical(self, "Fehler", "Die Verarbeitung wurde unerwartet beendet.")
            return
        self.progress.setValue(result.succeeded + result.failed + result.resumed)
        details = (
            f"Erfolgreich verarbeitet: {result.succeeded}\n"
            f"Bereits erledigt: {result.resumed}\n"
            f"Fehlgeschlagen: {result.failed}\n"
            f"Zielordner: {worker.destination}"
        )
        if result.errors:
            details += "\n\nFehler:\n" + "\n".join(result.errors[:5])
            if len(result.errors) > 5:
                details += f"\n... und {len(result.errors) - 5} weitere."
        if result.cancelled:
            self.status.setText("Verarbeitung abgebrochen.")
            QMessageBox.information(self, "Abgebrochen", "ABGEBROCHEN – Verarbeitung wurde vom Benutzer gestoppt.\n\n" + details)
        elif result.failed:
            self.status.setText("Verarbeitung mit Fehlern beendet.")
            QMessageBox.warning(self, "Verarbeitung mit Fehlern", "Die Verarbeitung wurde mit Fehlern beendet.\n\n" + details)
        else:
            self.status.setText("Verarbeitung erfolgreich abgeschlossen.")
            QMessageBox.information(self, "Erfolg", "SUCCESS – Verarbeitung erfolgreich abgeschlossen!\n\n" + details)

    def closeEvent(self, event) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.rename_tab.prepare_to_close()
            self.closing = True
            self.cancel_batch()
            event.ignore()
            return
        document_worker = self.rename_tab.document_worker
        if document_worker is not None and document_worker.isRunning():
            self.rename_tab.prepare_to_close()
            self.rename_tab.close_after_document = True
            document_worker.cancelled.set()
            document_worker.finished.connect(self.close)
            event.ignore()
            return
        self.rename_tab.prepare_to_close()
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
    QTimer.singleShot(0, window.offer_saved_run)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
