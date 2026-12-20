"""Fit, zoom and pan an image within a reusable preview widget."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy


class PreviewCanvas(QLabel):
    view_changed = Signal()

    def __init__(self, message: str = "Keine Vorschau", parent=None):
        super().__init__(message, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setStyleSheet("background: white; border: 1px solid #808080;")
        self.image = QImage()
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag_position: QPointF | None = None

    def clear_image(self, message: str) -> None:
        self.image = QImage()
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag_position = None
        self.unsetCursor()
        self.setText(message)
        self.update()

    def set_image(self, image: QImage, *, reset_view: bool = True) -> None:
        if reset_view or self.image.isNull():
            self.zoom = 1.0
            self.offset = QPointF()
        self.image = image
        self.setText("")
        self._clamp_offset()
        self.update()

    def image_rect(self) -> QRectF:
        bounds = QRectF(self.contentsRect())
        if self.image.isNull() or bounds.isEmpty():
            return QRectF()
        scale = min(
            bounds.width() / self.image.width(), bounds.height() / self.image.height()
        ) * self.zoom
        width, height = self.image.width() * scale, self.image.height() * scale
        center = bounds.center() + self.offset
        return QRectF(center.x() - width / 2, center.y() - height / 2, width, height)

    def _clamp_offset(self) -> None:
        if self.image.isNull():
            self.offset = QPointF()
            return
        bounds = QRectF(self.contentsRect())
        image_rect = self.image_rect()
        x_limit = max(0.0, (image_rect.width() - bounds.width()) / 2)
        y_limit = max(0.0, (image_rect.height() - bounds.height()) / 2)
        self.offset = QPointF(
            min(x_limit, max(-x_limit, self.offset.x())),
            min(y_limit, max(-y_limit, self.offset.y())),
        )

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.image.isNull():
            painter = QPainter(self)
            painter.setClipRect(self.contentsRect())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.image_rect(), self.image)

    def wheelEvent(self, event) -> None:
        if self.image.isNull():
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if not delta:
            event.ignore()
            return
        steps = max(-20.0, min(20.0, delta / 120))
        new_zoom = max(1.0, min(8.0, self.zoom * (1.25 ** steps)))
        ratio = new_zoom / self.zoom
        anchor = event.position() - QPointF(self.contentsRect().center())
        self.offset = self.offset * ratio + anchor * (1 - ratio)
        self.zoom = new_zoom
        self._clamp_offset()
        self.update()
        self.view_changed.emit()
        event.accept()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and not self.image.isNull():
            self.drag_position = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.drag_position is not None:
            self.offset += event.position() - self.drag_position
            self.drag_position = event.position()
            self._clamp_offset()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self.drag_position is not None:
            self.drag_position = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._clamp_offset()
        self.view_changed.emit()
