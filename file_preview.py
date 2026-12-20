"""Reusable asynchronous preview for images and the first page of PDFs."""

import logging
import math
from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader

from preview_canvas import PreviewCanvas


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


class FilePreview(PreviewCanvas):
    def __init__(self, parent=None):
        super().__init__("Bitte eine Datei auswählen.", parent)
        self.setMinimumSize(320, 260)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.generation = 0
        self.busy = False
        self.pending: tuple[Path, int, QSize] | None = None
        self.task: PreviewTask | None = None
        self.path: Path | None = None
        self.requested_size = QSize()
        self.resolution_timer = QTimer(self)
        self.resolution_timer.setSingleShot(True)
        self.resolution_timer.setInterval(150)
        self.resolution_timer.timeout.connect(self._request_resolution)
        self.view_changed.connect(self._schedule_resolution)

    def clear_preview(self, message: str) -> None:
        self.generation += 1
        self.pending = None
        self.path = None
        self.requested_size = QSize()
        self.resolution_timer.stop()
        self.clear_image(message)

    def show_file(self, path: Path) -> None:
        self.clear_preview("Vorschau wird geladen...")
        self.path = path
        self._queue_request(QSize(1000, 650))

    def _queue_request(self, size: QSize) -> None:
        if self.path is None:
            return
        self.generation += 1
        self.requested_size = size
        request = (self.path, self.generation, size)
        if self.busy:
            self.pending = request
        else:
            self._start(*request)

    def _start(self, path: Path, generation: int, size: QSize) -> None:
        self.busy = True
        self.task = PreviewTask(path, generation, size)
        self.task.signals.finished.connect(self._finished)
        self.pool.start(self.task)

    def _schedule_resolution(self) -> None:
        if self.path is not None and not self.image.isNull():
            self.resolution_timer.start()

    def _request_resolution(self) -> None:
        if self.path is None or self.image.isNull():
            return
        factor = self.zoom * self.devicePixelRatioF()
        width = max(1000, math.ceil(self.contentsRect().width() * factor))
        height = max(650, math.ceil(self.contentsRect().height() * factor))
        scale = min(1.0, math.sqrt(16_000_000 / (width * height)))
        size = QSize(max(1, int(width * scale)), max(1, int(height * scale)))
        if (
            size.width() <= self.requested_size.width()
            and size.height() <= self.requested_size.height()
        ):
            return
        self._queue_request(size)

    def _finished(self, generation: int, image: QImage, error: str) -> None:
        self.busy = False
        self.task = None
        if generation == self.generation:
            if image.isNull():
                self.clear_image(f"Vorschau nicht verfügbar: {error}")
            else:
                self.set_image(image, reset_view=False)
                self._schedule_resolution()
        if self.pending is not None:
            request = self.pending
            self.pending = None
            self._start(*request)

    def shutdown(self) -> None:
        self.clear_preview("Keine Vorschau")
        self.pool.waitForDone()
