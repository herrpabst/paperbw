"""Reusable asynchronous preview for images and PDF pages."""

import logging
import math
from pathlib import Path

import pypdfium2 as pdfium
from PySide6.QtCore import (
    QObject, QPointF, QRunnable, QRectF, QSize, QThreadPool, QTimer, Qt, Signal,
)
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from pdfium_lock import pdfium_lock
from preview_canvas import PreviewCanvas


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


def _validate_page_index(page_index: int, count: int) -> None:
    if (
        not isinstance(page_index, int) or isinstance(page_index, bool)
        or not 0 <= page_index < count
    ):
        raise ValueError(f"Ungültiger Seitenindex {page_index!r} (Anzahl: {count}).")


def read_pdf_preview(path: Path, maximum_size: QSize, page_index: int = 0) -> QImage:
    """Render a zero-based PDF page at the requested maximum size."""
    with pdfium_lock:
        document = pdfium.PdfDocument(str(path))
        try:
            _validate_page_index(page_index, len(document))
            page = document[page_index]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0:
                    raise ValueError("Die PDF-Seite hat keine gültige Größe.")
                scale = min(maximum_size.width() / width, maximum_size.height() / height)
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
    def __init__(
        self, path: Path, generation: int, maximum_size: QSize, page_index: int = 0,
    ):
        super().__init__()
        self.path = path
        self.generation = generation
        self.maximum_size = maximum_size
        self.page_index = page_index
        self.signals = PreviewSignals()

    def run(self) -> None:
        try:
            if self.path.suffix.lower() == ".pdf":
                image = read_pdf_preview(self.path, self.maximum_size, self.page_index)
            else:
                reader = QImageReader(str(self.path))
                reader.setAutoTransform(True)
                if self.path.suffix.lower() in (".tif", ".tiff"):
                    if not reader.canRead():
                        raise ValueError(reader.errorString())
                    _validate_page_index(self.page_index, reader.imageCount())
                    if self.page_index and not reader.jumpToImage(self.page_index):
                        raise ValueError(
                            f"TIFF-Seite {self.page_index} nicht verfügbar: "
                            f"{reader.errorString()}"
                        )
                else:
                    _validate_page_index(self.page_index, 1)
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
        self.pending: tuple[Path, int, QSize, int] | None = None
        self.task: PreviewTask | None = None
        self.path: Path | None = None
        self.page_index = 0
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
        self.page_index = 0
        self.requested_size = QSize()
        self.resolution_timer.stop()
        self.clear_image(message)

    def show_file(self, path: Path, page_index: int = 0) -> None:
        """Asynchronously show a zero-based PDF page or TIFF frame."""
        self.clear_preview("Vorschau wird geladen...")
        self.path = path
        self.page_index = page_index
        self._queue_request(QSize(1000, 650))

    def _queue_request(self, size: QSize) -> None:
        if self.path is None:
            return
        self.generation += 1
        self.requested_size = size
        request = (self.path, self.generation, size, self.page_index)
        if self.busy:
            self.pending = request
        else:
            self._start(*request)

    def _start(self, path: Path, generation: int, size: QSize, page_index: int) -> None:
        self.busy = True
        self.task = PreviewTask(path, generation, size, page_index)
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
        if self.task is None or self.task.generation != generation:
            return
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


class OCRTextSignals(QObject):
    finished = Signal(int, float, float, object, str)


def rotate_text_box(
    box: tuple[float, float, float, float],
    page_width: float,
    page_height: float,
    rotation: int,
) -> tuple[float, float, float, float]:
    left, bottom, right, top = box
    if rotation == 90:
        return bottom, page_width - right, top, page_width - left
    if rotation == 180:
        return (
            page_width - right, page_height - top,
            page_width - left, page_height - bottom,
        )
    if rotation == 270:
        return page_height - top, left, page_height - bottom, right
    return box


class OCRTextTask(QRunnable):
    def __init__(self, path: Path, generation: int, page_index: int = 0):
        super().__init__()
        self.path = path
        self.generation = generation
        self.page_index = page_index
        self.signals = OCRTextSignals()

    def run(self) -> None:
        try:
            with pdfium_lock:
                document = pdfium.PdfDocument(str(self.path))
                try:
                    _validate_page_index(self.page_index, len(document))
                    page = document[self.page_index]
                    try:
                        width, height = page.get_size()
                        rotation = page.get_rotation()
                        page_width, page_height = (
                            (height, width) if rotation in (90, 270) else (width, height)
                        )
                        text_page = page.get_textpage()
                        try:
                            glyphs = []
                            for index in range(text_page.count_chars()):
                                text = text_page.get_text_range(index, 1)
                                if not text:
                                    continue
                                box = rotate_text_box(
                                    text_page.get_charbox(index),
                                    page_width, page_height, rotation,
                                )
                                glyphs.append((text, box))
                        finally:
                            text_page.close()
                    finally:
                        page.close()
                finally:
                    document.close()
            error = ""
        except Exception as exception:
            logger.exception("Could not read the PDF text layer from %s", self.path)
            width = height = 0.0
            glyphs = []
            error = str(exception)
        self.signals.finished.emit(self.generation, width, height, glyphs, error)


class OCRSelectableFilePreview(FilePreview):
    text_layer_ready = Signal(bool, str)
    text_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text_pool = QThreadPool(self)
        self.text_pool.setMaxThreadCount(1)
        self.text_generation = 0
        self.text_task: OCRTextTask | None = None
        self.text_layer_checked = False
        self.page_width = 0.0
        self.page_height = 0.0
        self.glyphs: list[tuple[str, tuple[float, float, float, float]]] = []
        self.selection_anchor: int | None = None
        self.selection_end: int | None = None
        self.selecting = False
        self.setMouseTracking(True)

    @property
    def has_text_layer(self) -> bool:
        return any(text.strip() for text, _ in self.glyphs)

    def show_file(self, path: Path, page_index: int = 0) -> None:
        super().show_file(path, page_index)
        self.text_generation += 1
        self._clear_text_layer()
        self.text_layer_checked = False
        if path.suffix.lower() != ".pdf":
            self.text_layer_checked = True
            self.text_layer_ready.emit(False, "")
            return
        task = OCRTextTask(path, self.text_generation, page_index)
        task.signals.finished.connect(self._text_loaded)
        self.text_task = task
        self.text_pool.start(task)

    def clear_preview(self, message: str) -> None:
        self.text_generation += 1
        self._clear_text_layer()
        self.text_layer_checked = False
        super().clear_preview(message)
        self.text_layer_ready.emit(False, "")

    def _clear_text_layer(self) -> None:
        self.page_width = 0.0
        self.page_height = 0.0
        self.glyphs = []
        self.selection_anchor = None
        self.selection_end = None
        self.selecting = False
        self.update()

    def _text_loaded(
        self, generation: int, width: float, height: float,
        glyphs: list, error: str,
    ) -> None:
        if generation != self.text_generation:
            return
        self.text_task = None
        self.text_layer_checked = True
        self.page_width = width
        self.page_height = height
        self.glyphs = glyphs
        self.text_layer_ready.emit(self.has_text_layer, error)
        self.update()

    def character_rectangles(self) -> list[QRectF]:
        image_rect = self.image_rect()
        if (
            image_rect.isEmpty() or self.page_width <= 0 or self.page_height <= 0
        ):
            return []
        rectangles = []
        for _, (left, bottom, right, top) in self.glyphs:
            rectangles.append(QRectF(
                image_rect.left() + left / self.page_width * image_rect.width(),
                image_rect.top()
                + (self.page_height - top) / self.page_height * image_rect.height(),
                (right - left) / self.page_width * image_rect.width(),
                (top - bottom) / self.page_height * image_rect.height(),
            ))
        return rectangles

    def _character_at(self, position: QPointF) -> int | None:
        for index, rect in enumerate(self.character_rectangles()):
            if rect.adjusted(-1.5, -1.5, 1.5, 1.5).contains(position):
                return index
        return None

    def selected_text(self) -> str:
        if self.selection_anchor is None or self.selection_end is None:
            return ""
        first, last = sorted((self.selection_anchor, self.selection_end))
        return "".join(text for text, _ in self.glyphs[first:last + 1])

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.selection_anchor is None or self.selection_end is None:
            return
        first, last = sorted((self.selection_anchor, self.selection_end))
        painter = QPainter(self)
        painter.setClipRect(self.contentsRect())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(40, 100, 210, 115))
        for rect in self.character_rectangles()[first:last + 1]:
            painter.drawRect(rect)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.has_text_layer:
            index = self._character_at(event.position())
            if index is not None:
                self.selection_anchor = index
                self.selection_end = index
                self.selecting = True
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.selecting:
            index = self._character_at(event.position())
            if index is not None:
                self.selection_end = index
                self.update()
            event.accept()
            return
        if self.has_text_layer and self._character_at(event.position()) is not None:
            self.setCursor(Qt.CursorShape.IBeamCursor)
        elif self.drag_position is None:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.selecting:
            self.selecting = False
            selected = self.selected_text()
            if selected:
                self.text_selected.emit(selected)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def shutdown(self) -> None:
        self.clear_preview("Keine Vorschau")
        self.text_pool.waitForDone()
        super().shutdown()
