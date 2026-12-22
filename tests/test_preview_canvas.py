import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from file_preview import FilePreview, OCRSelectableFilePreview, OCRTextTask, read_pdf_preview
import file_preview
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

    def test_pdfium_preview_and_text_reads_do_not_overlap(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.pdf"
            self.make_multipage_pdf(path)
            real_document = file_preview.pdfium.PdfDocument
            counter_lock = Lock()
            active = 0
            maximum = 0

            class TrackedDocument:
                def __init__(self, filename):
                    nonlocal active, maximum
                    with counter_lock:
                        active += 1
                        maximum = max(maximum, active)
                    time.sleep(0.05)
                    self.document = real_document(filename)

                def __len__(self):
                    return len(self.document)

                def __getitem__(self, index):
                    return self.document[index]

                def close(self):
                    nonlocal active
                    self.document.close()
                    with counter_lock:
                        active -= 1

            with patch.object(file_preview.pdfium, "PdfDocument", TrackedDocument):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first = pool.submit(read_pdf_preview, path, QSize(400, 300))
                    second = pool.submit(OCRTextTask(path, 1).run)
                    self.assertFalse(first.result().isNull())
                    second.result()
            self.assertEqual(maximum, 1)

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

            def slow_pdf(path, size, page_index=0):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test timed out")
                return read_pdf_preview(path, size, page_index)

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

    @staticmethod
    def make_multipage_pdf(path):
        writer = PdfWriter()
        font = writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }))
        for width, height, text in ((200, 100, b"First"), (100, 200, b"Second")):
            page = writer.add_blank_page(width=width, height=height)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            content = DecodedStreamObject()
            content.set_data(b"BT /F1 14 Tf 10 60 Td (" + text + b") Tj ET")
            page[NameObject("/Contents")] = writer._add_object(content)
        with path.open("wb") as stream:
            writer.write(stream)

    def test_pdf_page_switch_invalid_indices_and_default(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pages.pdf"
            self.make_multipage_pdf(path)
            preview = FilePreview()
            self.addCleanup(preview.shutdown)
            for index in (0, 1, 0):
                preview.show_file(path, index)
                self.wait_for(lambda: not preview.busy)
                self.assertFalse(preview.image.isNull())
                self.assertEqual(preview.image.width() > preview.image.height(), index == 0)
            for index in (-1, 2, 1.5):
                preview.show_file(path, index)
                self.wait_for(lambda: not preview.busy)
                self.assertTrue(preview.image.isNull())
                self.assertIn("Ungültiger Seitenindex", preview.text())
            preview.show_file(path)
            self.wait_for(lambda: not preview.busy)
            self.assertGreater(preview.image.width(), preview.image.height())

    def test_stale_page_and_resolution_results_cannot_replace_new_page(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pages.pdf"
            self.make_multipage_pdf(path)
            preview = FilePreview()
            self.addCleanup(preview.shutdown)
            started, release = Event(), Event()
            next_started, next_release = Event(), Event()
            self.addCleanup(release.set)
            self.addCleanup(next_release.set)
            original = read_pdf_preview

            def slow_resolution(path, size, page_index=0):
                if size.width() > 1000 and page_index == 0:
                    started.set()
                    if not release.wait(5):
                        raise RuntimeError("Test timed out")
                if page_index == 1:
                    next_started.set()
                    if not next_release.wait(5):
                        raise RuntimeError("Test timed out")
                return original(path, size, page_index)

            with patch("file_preview.read_pdf_preview", side_effect=slow_resolution):
                preview.show_file(path)
                self.wait_for(lambda: not preview.busy)
                preview._queue_request(QSize(1500, 1000))
                self.assertTrue(started.wait(5))
                old_generation = preview.task.generation
                preview.show_file(path, 1)
                preview.show_file(path, 0)
                preview.show_file(path, 1)
                release.set()
                self.wait_for(next_started.is_set)
                self.assertTrue(preview.image.isNull())
                current_task = preview.task
                stale = QImage(10, 10, QImage.Format.Format_RGB32)
                preview._finished(old_generation, stale, "")
                self.assertTrue(preview.busy)
                self.assertIs(preview.task, current_task)
                self.assertTrue(preview.image.isNull())
                next_release.set()
                self.wait_for(lambda: not preview.busy)
                self.assertEqual(preview.page_index, 1)
                self.assertLess(preview.image.width(), preview.image.height())
                preview._finished(old_generation, stale, "")
                self.assertLess(preview.image.width(), preview.image.height())
                self.assertFalse(preview.busy)
                preview._queue_request(QSize(1500, 1000))
                self.wait_for(lambda: not preview.busy)
                self.assertEqual(preview.page_index, 1)
                self.assertLess(preview.image.width(), preview.image.height())
                self.assertGreater(preview.image.height(), 650)

    def test_tiff_frames_and_single_image_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "pages.tiff"
            Image.new("RGB", (120, 60), "red").save(
                path, save_all=True, append_images=[Image.new("RGB", (60, 120), "blue")]
            )
            preview = FilePreview()
            self.addCleanup(preview.shutdown)
            for index, color in ((0, "red"), (1, "blue")):
                preview.show_file(path, index)
                self.wait_for(lambda: not preview.busy)
                self.assertEqual(preview.image.pixelColor(10, 10).name(), {
                    "red": "#ff0000", "blue": "#0000ff",
                }[color])
            preview.show_file(path, 2)
            self.wait_for(lambda: not preview.busy)
            self.assertIn("Ungültiger Seitenindex", preview.text())
            image = root / "single.png"
            Image.new("RGB", (20, 20)).save(image)
            preview.show_file(image, 1)
            self.wait_for(lambda: not preview.busy)
            self.assertIn("Ungültiger Seitenindex", preview.text())

    def test_text_selection_tracks_page_and_rejects_stale_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pages.pdf"
            self.make_multipage_pdf(path)
            preview = OCRSelectableFilePreview()
            self.addCleanup(preview.shutdown)
            preview.resize(400, 300)
            preview.show()
            started, release = Event(), Event()
            next_started, next_release = Event(), Event()
            self.addCleanup(release.set)
            self.addCleanup(next_release.set)
            original = OCRTextTask.run

            def slow_text(task):
                if task.page_index == 0:
                    started.set()
                    if not release.wait(5):
                        raise RuntimeError("Test timed out")
                else:
                    next_started.set()
                    if not next_release.wait(5):
                        raise RuntimeError("Test timed out")
                original(task)

            with patch.object(OCRTextTask, "run", slow_text):
                preview.show_file(path)
                self.assertTrue(started.wait(5))
                old_generation = preview.text_generation
                preview.show_file(path, 1)
                release.set()
                self.wait_for(next_started.is_set)
                preview._text_loaded(old_generation, 1, 1, [("old", (0, 0, 1, 1))], "")
                self.assertFalse(preview.text_layer_checked)
                self.assertFalse(preview.has_text_layer)
                next_release.set()
                self.wait_for(lambda: preview.text_layer_checked and not preview.busy)
            text = "".join(char for char, _ in preview.glyphs)
            self.assertEqual(text, "Second")
            rects = preview.character_rectangles()
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=rects[0].center().toPoint())
            QTest.mouseMove(preview, rects[-1].center().toPoint())
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=rects[-1].center().toPoint())
            self.assertEqual(preview.selected_text(), "Second")
            preview.show_file(path, 2)
            self.wait_for(lambda: preview.text_layer_checked and not preview.busy)
            self.assertFalse(preview.has_text_layer)
            self.assertEqual(preview.selected_text(), "")
            self.assertIn("Ungültiger Seitenindex", preview.text())
            preview.show_file(path)
            self.wait_for(lambda: preview.text_layer_checked and not preview.busy)
            self.assertEqual("".join(char for char, _ in preview.glyphs), "First")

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
            window.source_edit.setText(str(root))
            self.wait_for(
                lambda: window.preview_path == first and not window.preview_busy
                and not window.preview_dirty and not window.binary_image.isNull()
            )
            self.assertEqual(window.binary_image.width(), 2400)
            self.wheel(window.binary_label, 120)
            self.assertGreater(window.binary_label.zoom, 1.0)
            window.slider.setValue(170)
            self.wait_for(lambda: not window.preview_busy and not window.preview_dirty)
            self.assertGreater(window.binary_label.zoom, 1.0)
            window.image_list.setCurrentRow(1)
            self.assertEqual(window.binary_label.zoom, 1.0)
            self.wait_for(
                lambda: window.preview_path == second and not window.preview_busy
                and not window.preview_dirty and not window.binary_image.isNull()
            )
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
