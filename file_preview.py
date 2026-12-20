"""Reusable asynchronous preview for images and the first page of PDFs."""

import logging
from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


def read_pdf_preview(path: Path, maximum_size: QSize) -> QImage:
    document = pdfium.PdfDocument(str(path))
    try:
        if len(document) < 1:
            raise ValueError(f"Das PDF kann nicht geöffnet werden: {path.name}")
        page = document[0]
        width, height = page.get_size()
        if width <= 0 or height <= 0:
            raise ValueError("Die erste PDF-Seite hat keine gültige Größe.")
        scale = min(maximum_size.width() / width, maximum_size.height() / height)
        try:
            rendered = page.render(scale=scale).to_pil().convert("RGBA")
            return QImage(
                rendered.tobytes(), rendered.width, rendered.height,
                rendered.width * 4, QImage.Format.Format_RGBA8888,
            ).copy()
        finally:
            page.close()
    finally:
        document.close()


class PreviewSignals(QObject):
    finished = Signal(int, QImage, str)


class PreviewTask(QRunnable):
    def __init__(self, path: Path, generation: int, maximum_size: QSize):
        super().__init__()
        self.path = path
        self.generation = generation
        self.maximum_size = maximum_size
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            if self.path.suffix.lower() == ".pdf":
                image = read_pdf_preview(self.path, self.maximum_size)
            else:
                reader = QImageReader(str(self.path))
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid():
                    scale = min(
                        1.0, self.maximum_size.width() / size.width(),
                        self.maximum_size.height() / size.height(),
                    )
                    if scale < 1:
                        reader.setScaledSize(QSize(
                            max(1, round(size.width() * scale)),
                            max(1, round(size.height() * scale)),
                        ))
                image = reader.read()
                if image.isNull():
                    raise ValueError(reader.errorString())
            error = ""
        except Exception as exception:
            logger.exception("Could not load preview for %s", self.path)
            image = QImage()
            error = str(exception)
        self.signals.finished.emit(self.generation, image, error)


class FilePreview(QLabel):
    def __init__(self, parent=None):
        super().__init__("Bitte eine Datei auswählen.", parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 260)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setStyleSheet("background: white; border: 1px solid #808080;")
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.image = QImage()
        self.generation = 0
        self.busy = False
        self.pending: tuple[Path, int] | None = None
        self.task: PreviewTask | None = None

    def clear_preview(self, message: str) -> None:
        self.generation += 1
        self.pending = None
        self.image = QImage()
        self.setPixmap(QPixmap())
        self.setText(message)

    def show_file(self, path: Path) -> None:
        self.clear_preview("Vorschau wird geladen...")
        request = (path, self.generation)
        if self.busy:
            self.pending = request
        else:
            self._start(*request)

    def _start(self, path: Path, generation: int) -> None:
        self.busy = True
        self.task = PreviewTask(path, generation, QSize(1000, 650))
        self.task.signals.finished.connect(self._finished)
        self.pool.start(self.task)

    def _finished(self, generation: int, image: QImage, error: str) -> None:
        self.busy = False
        self.task = None
        if generation == self.generation:
            self.image = image
            if image.isNull():
                self.setText(f"Vorschau nicht verfügbar: {error}")
            else:
                self.setText("")
                self._update_pixmap()
        if self.pending is not None:
            request = self.pending
            self.pending = None
            self._start(*request)

    def _update_pixmap(self) -> None:
        if not self.image.isNull():
            self.setPixmap(QPixmap.fromImage(self.image).scaled(
                self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_pixmap()

    def shutdown(self) -> None:
        self.clear_preview("Keine Vorschau")
        self.pool.waitForDone()
