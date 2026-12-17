"""Manual image renaming tab for PaperB&W."""

import os
import re
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
import pypdfium2 as pdfium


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
            image = QImage()
            error = str(exception)
        self.signals.finished.emit(
            self.generation,
            image,
            error,
        )


class RenameTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.files: list[Path] = []
        self.current_index = 0
        self.renamed_count = 0
        self.skipped_count = 0
        self.preview_generation = 0
        self.preview_busy = False
        self.preview_pending: tuple[Path, int] | None = None
        self.preview_task: RenamePreviewTask | None = None
        self.current_preview = QImage()
        self.preview_pool = QThreadPool(self)
        self.preview_pool.setMaxThreadCount(1)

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
        self.new_name_edit = QLineEdit()
        self.new_name_edit.setEnabled(False)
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

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.progress_label = QLabel("Bereit.")
        layout.addWidget(self.progress_label)

    def select_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Quellordner auswählen")
        if folder:
            self.start_with_folder(Path(folder))

    def start_with_folder(self, folder: Path) -> None:
        try:
            files = list_supported_files(folder)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Quellordner nicht verfügbar", str(error))
            return
        if not files:
            QMessageBox.information(
                self,
                "Keine unterstützten Dateien",
                "Im ausgewählten Ordner wurden keine unterstützten Bild- oder PDF-Dateien gefunden.",
            )
            return

        self.files = files
        self.current_index = 0
        self.renamed_count = 0
        self.skipped_count = 0
        self.folder_label.setText(str(folder))
        self.progress.setRange(0, len(files))
        self.progress.setValue(0)
        self.select_folder_button.setEnabled(False)
        self.show_current_file()

    def show_current_file(self) -> None:
        if self.current_index >= len(self.files):
            self.finish_run()
            return

        path = self.files[self.current_index]
        self.current_file_label.setText(f"Aktuelle Datei: {path.name}")
        self.new_name_edit.setText(path.stem)
        self.new_name_edit.setEnabled(True)
        self.save_button.setEnabled(True)
        self.skip_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.progress.setValue(self.current_index)
        self.progress_label.setText(
            f"Datei {self.current_index + 1} von {len(self.files)} – {path.name}"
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
        if self.current_index >= len(self.files):
            return
        current = self.files[self.current_index]
        try:
            new_name = validate_new_name(self.new_name_edit.text())
        except ValueError as error:
            QMessageBox.warning(self, "Ungültiger Dateiname", str(error))
            self.new_name_edit.setFocus()
            return

        destination = current.with_name(new_name + current.suffix)
        same_path = os.path.normcase(str(destination)) == os.path.normcase(str(current))
        if str(destination) == str(current):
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
                current.rename(destination)
            except OSError as error:
                QMessageBox.warning(
                    self,
                    "Datei konnte nicht umbenannt werden",
                    f"„{current.name}“ konnte nicht umbenannt werden:\n{error}",
                )
                return
            self.files[self.current_index] = destination
            self.renamed_count += 1
        self.advance()

    def skip_current(self) -> None:
        if self.current_index >= len(self.files):
            return
        self.skipped_count += 1
        self.advance()

    def advance(self) -> None:
        self.current_index += 1
        self.show_current_file()

    def cancel_run(self) -> None:
        if self.current_index >= len(self.files):
            return
        self.files = []
        self.current_index = 0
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
        total = len(self.files)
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
            f"Übersprungen: {self.skipped_count}",
        )

    def set_idle_state(self, message: str) -> None:
        self.current_file_label.setText("Aktuelle Datei: –")
        self.select_folder_button.setEnabled(True)
        self.new_name_edit.clear()
        self.new_name_edit.setEnabled(False)
        self.save_button.setEnabled(False)
        self.skip_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(message)
        self.progress_label.setText(message)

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
