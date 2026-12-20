import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pypdf import PdfWriter

from file_preview import FilePreview, read_pdf_preview
from main import MainWindow
from preview_canvas import PreviewCanvas
from progress_store import ProgressStore


class PreviewCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail("Zeitüberschreitung beim Laden der Vorschau.")
            time.sleep(0.01)
        self.app.processEvents()

    def wheel(self, widget, delta, position=None):
        point = QPointF(position or widget.rect().center())
        event = QWheelEvent(
            point, point, QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        self.app.sendEvent(widget, event)

    def test_wheel_zoom_anchor_middle_drag_and_reset(self):
        canvas = PreviewCanvas()
        canvas.resize(400, 300)
        canvas.show()
        image = QImage(1000, 1000, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        canvas.set_image(image)
        self.app.processEvents()
        pixel = canvas.grab().toImage().pixelColor(200, 150)
        self.assertGreater(pixel.red(), 200)
        self.assertLess(pixel.green(), 40)
        for _ in range(4):
            self.wheel(canvas, 120)
        anchor = QPoint(235, 165)
        before = canvas.image_rect()
        relative = (
            (anchor.x() - before.left()) / before.width(),
            (anchor.y() - before.top()) / before.height(),
        )
        self.wheel(canvas, 120, anchor)
        after = canvas.image_rect()
        self.assertAlmostEqual((anchor.x() - after.left()) / after.width(), relative[0], places=2)
        self.assertAlmostEqual((anchor.y() - after.top()) / after.height(), relative[1], places=2)

        old_offset = QPointF(canvas.offset)
        QTest.mousePress(canvas, Qt.MouseButton.MiddleButton, pos=QPoint(200, 150))
        QTest.mouseMove(canvas, QPoint(225, 175))
        QTest.mouseRelease(canvas, Qt.MouseButton.MiddleButton, pos=QPoint(225, 175))
        self.assertGreater(canvas.offset.x(), old_offset.x())
        self.assertGreater(canvas.offset.y(), old_offset.y())
        for _ in range(30):
            self.wheel(canvas, -120)
        self.assertEqual(canvas.zoom, 1.0)
        self.assertEqual(canvas.offset, QPointF())
        canvas.clear_image("Leer")
        self.assertTrue(canvas.image.isNull())
        self.assertEqual(canvas.text(), "Leer")
        canvas.close()

    def test_switching_files_ignores_outdated_preview_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=100, height=100)
            with first.open("wb") as stream:
                writer.write(stream)
            second = root / "second.png"
            Image.new("RGB", (200, 100), "blue").save(second)
            preview = FilePreview()
            started = Event()
            release = Event()

            def slow_pdf(path, size):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test timed out")
                return read_pdf_preview(path, size)

            with patch("file_preview.read_pdf_preview", side_effect=slow_pdf):
                preview.show_file(first)
                self.assertTrue(started.wait(5))
                preview.show_file(second)
                release.set()
                self.wait_for(lambda: not preview.busy and not preview.image.isNull())
            self.assertEqual(preview.path, second)
            self.assertGreater(preview.image.pixelColor(10, 10).blue(), 200)
            preview.shutdown()
            preview.close()

    def test_image_and_pdf_previews_reload_more_detail_when_zooming(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scan.png"
            Image.new("RGB", (2400, 1600), "white").save(image)
            pdf = root / "document.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=600, height=800)
            with pdf.open("wb") as stream:
                writer.write(stream)
            for path in (image, pdf):
                with self.subTest(path=path.name):
                    preview = FilePreview()
                    preview.resize(400, 300)
                    preview.show()
                    preview.show_file(path)
                    self.wait_for(lambda: not preview.busy and not preview.image.isNull())
                    initial_width = preview.image.width()
                    for _ in range(8):
                        self.wheel(preview, 120)
                    zoom = preview.zoom
                    self.wait_for(lambda: not preview.busy and preview.image.width() > initial_width)
                    self.assertEqual(preview.zoom, zoom)
                    preview.clear_preview("Leer")
                    self.assertEqual(preview.zoom, 1.0)
                    preview.shutdown()
                    preview.close()

    def test_processing_previews_keep_detail_and_zoom_across_threshold_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.png"
            second = root / "second.png"
            Image.new("RGB", (2400, 1600), "white").save(first)
            Image.new("RGB", (40, 60), "white").save(second)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.show()
            window.preview_path = first
            window.request_preview()
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            self.assertEqual(window.original_image.width(), 2400)
            self.assertEqual(window.binary_image.width(), 2400)
            for canvas in (window.original_label, window.binary_label):
                self.wheel(canvas, 120)
                self.assertGreater(canvas.zoom, 1.0)
            window.slider.setValue(170)
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            self.assertGreater(window.original_label.zoom, 1.0)
            self.assertGreater(window.binary_label.zoom, 1.0)
            with patch("main.QFileDialog.getOpenFileName", return_value=(str(second), "")):
                window.select_preview()
            self.assertEqual(window.original_label.zoom, 1.0)
            self.assertEqual(window.binary_label.zoom, 1.0)
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            window.close()

    def test_file_preview_is_used_by_both_document_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "scan.png"
            Image.new("RGB", (600, 800), "white").save(path)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.show()
            window.tabs.setCurrentWidget(window.rename_tab)
            window.rename_tab.start_with_folder(root, action="new")
            self.wait_for(lambda: not window.rename_tab.preview_label.busy)
            self.wheel(window.rename_tab.preview_label, 120)
            self.assertGreater(window.rename_tab.preview_label.zoom, 1.0)

            window.tabs.setCurrentWidget(window.merge_tab)
            window.merge_tab.open_folder(root)
            window.merge_tab.file_list.setCurrentRow(0)
            self.wait_for(lambda: not window.merge_tab.preview.busy)
            self.wheel(window.merge_tab.preview, 120)
            self.assertGreater(window.merge_tab.preview.zoom, 1.0)
            window.close()
