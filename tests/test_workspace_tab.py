import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ocr import OCR_COMPLETED
from progress_store import ProgressStore
from workspace_processing import WorkspaceCancelled
from workspace_tab import WorkspacePreview, WorkspaceTab


class WorkspaceTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.source.mkdir()
        self.target.mkdir()
        self.tab = WorkspaceTab(ProgressStore(self.root / "state.sqlite3"))
        self.tab.show()
        self.addCleanup(self.close_tab)

    def close_tab(self):
        self.tab.prepare_to_close()
        self.tab.close()

    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.app.processEvents()
            if time.monotonic() > deadline:
                self.fail("Zeitüberschreitung beim Warten auf die Oberfläche.")
            time.sleep(0.01)
        self.app.processEvents()

    def test_select_sort_rotate_and_export_without_changing_sources(self):
        source = self.source / "document.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(width=100, height=300)
            writer.add_blank_page(width=200, height=300)
            with source.open("wb") as stream:
                writer.write(stream)
        original = source.read_bytes()
        self.tab.open_folder(str(self.source))
        self.tab.destination.path_edit.setText(str(self.target))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()
        self.assertEqual(self.tab.pages.count(), 2)
        self.tab.pages.setCurrentRow(1)
        self.tab.move_page(-1)
        self.tab.rotate_page(90)
        self.tab.name.setText("dokument")
        with patch("workspace_tab.show_result_dialog") as result:
            self.tab.start_export()
            self.wait_for(lambda: self.tab.worker is None)

        result.assert_called_once()
        output = self.target / "dokument.pdf"
        pages = PdfReader(output).pages
        self.assertEqual([float(page.mediabox.width) for page in pages], [200, 100])
        self.assertEqual(pages[0].rotation, 90)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.tab.progress.value(), 0)
        self.assertIn("Zuletzt exportiert: dokument.pdf", self.tab.pages.item(0).text())

    def test_rotation_keeps_text_selection_rectangles_aligned(self):
        preview = WorkspacePreview()
        self.addCleanup(preview.shutdown)
        preview.resize(400, 400)
        image = QImage(100, 200, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        preview.set_image(image)
        preview.page_width = 100
        preview.page_height = 200
        preview.glyphs = [("a", (10, 140, 30, 180))]
        preview.set_rotation(90)
        bounds = preview.image_rect()
        rect = preview.character_rectangles()[0]
        self.assertAlmostEqual((rect.left() - bounds.left()) / bounds.width(), 0.7)
        self.assertAlmostEqual((rect.top() - bounds.top()) / bounds.height(), 0.1)

    def test_image_preview_updates_for_optimisation(self):
        Image.new("RGB", (80, 120), "white").save(self.source / "image.png")
        self.tab.open_folder(str(self.source))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()
        self.tab.enhance.setChecked(True)
        self.wait_for(
            lambda: not self.tab.preview_timer.isActive()
            and not self.tab.preview_tasks
            and not self.tab.preview.image.isNull()
        )
        self.assertEqual(self.tab.preview.image.format(), self.tab.preview.image.Format.Format_Grayscale8)

    def test_individual_export_continues_after_name_conflict(self):
        for name in ("a.png", "b.png"):
            Image.new("RGB", (80, 120), "white").save(self.source / name)
        existing = self.target / "a.pdf"
        existing.write_bytes(b"existing")
        self.tab.open_folder(str(self.source))
        self.tab.destination.path_edit.setText(str(self.target))
        self.tab.files.selectAll()
        self.tab.add_selected_pages()
        self.tab.mode.setCurrentIndex(1)
        with patch("workspace_tab.show_result_dialog") as result:
            self.tab.start_export()
            self.wait_for(lambda: self.tab.worker is None)
        self.assertEqual(existing.read_bytes(), b"existing")
        self.assertTrue((self.target / "b.pdf").is_file())
        self.assertIn("a.pdf:", result.call_args.args[2])
        self.assertIn("b.pdf", result.call_args.args[2])

    def test_workspace_draft_restores_order_rotation_and_options(self):
        source = self.source / "document.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(width=100, height=300)
            writer.add_blank_page(width=200, height=300)
            with source.open("wb") as stream:
                writer.write(stream)
        self.tab.open_folder(str(self.source))
        self.tab.destination.path_edit.setText(str(self.target))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()
        self.tab.pages.setCurrentRow(1)
        self.tab.move_page(-1)
        self.tab.rotate_page(90)
        self.tab.name.setText("dokument")
        self.tab.enhance.setChecked(True)
        self.tab.ocr.setChecked(True)
        self.tab.save_draft()

        restored = WorkspaceTab(self.tab.store)
        self.addCleanup(restored.prepare_to_close)
        restored.restore_draft()
        pages = [
            restored.pages.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(restored.pages.count())
        ]
        self.assertEqual([(page.page_index, page.rotation) for page in pages], [(1, 90), (0, 0)])
        self.assertEqual(restored.name.text(), "dokument")
        self.assertEqual(restored.destination.path_edit.text(), str(self.target))
        self.assertTrue(restored.enhance.isChecked())
        self.assertTrue(restored.ocr.isChecked())

    def test_changed_source_is_not_silently_exported(self):
        source = self.source / "scan.png"
        Image.new("RGB", (80, 120), "white").save(source)
        self.tab.open_folder(str(self.source))
        self.tab.destination.path_edit.setText(str(self.target))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()
        self.tab.name.setText("dokument")
        Image.new("RGB", (81, 120), "black").save(source)
        with patch("workspace_tab.show_result_dialog") as result:
            self.tab.start_export()
            self.wait_for(lambda: self.tab.worker is None)
        self.assertFalse((self.target / "dokument.pdf").exists())
        self.assertIn("seit der Auswahl verändert", result.call_args.args[2])

    def test_restore_reports_changed_source_and_keeps_other_pages(self):
        for name in ("a.png", "b.png"):
            Image.new("RGB", (80, 120), "white").save(self.source / name)
        self.tab.open_folder(str(self.source))
        self.tab.files.selectAll()
        self.tab.add_selected_pages()
        self.tab.save_draft()
        Image.new("RGB", (81, 120), "black").save(self.source / "b.png")

        restored = WorkspaceTab(self.tab.store)
        self.addCleanup(restored.prepare_to_close)
        with patch("workspace_tab.show_result_dialog") as warning:
            restored.restore_draft()
        self.assertEqual(restored.pages.count(), 1)
        self.assertIn("a.png", restored.pages.item(0).text())
        self.assertIn("b.png", warning.call_args.args[2])

    def test_cancel_stops_processing_and_restores_controls(self):
        Image.new("RGB", (80, 120), "white").save(self.source / "scan.png")
        self.tab.open_folder(str(self.source))
        self.tab.destination.path_edit.setText(str(self.target))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()
        self.tab.name.setText("dokument")
        started = Event()

        def wait_for_cancel(_pages, _destination, _options, cancelled, _progress):
            started.set()
            if not cancelled.wait(5):
                raise RuntimeError("Test timed out")
            raise WorkspaceCancelled()

        with patch("workspace_tab.export_document", side_effect=wait_for_cancel), patch(
            "workspace_tab.show_result_dialog"
        ) as result:
            self.tab.start_export()
            self.wait_for(started.is_set)
            self.assertFalse(self.tab.files.isEnabled())
            self.assertTrue(self.tab.cancel_button.isEnabled())
            self.tab.cancel()
            self.wait_for(lambda: self.tab.worker is None)

        self.assertEqual(result.call_args.args[1], "Abgebrochen")
        self.assertTrue(self.tab.files.isEnabled())
        self.assertEqual(self.tab.progress.value(), 0)
        self.assertFalse((self.target / "dokument.pdf").exists())

    def test_temporary_ocr_text_is_available_for_name_without_changing_source(self):
        source = self.source / "scan.png"
        Image.new("RGB", (80, 120), "white").save(source)
        original = source.read_bytes()
        self.tab.open_folder(str(self.source))
        self.tab.files.item(0).setSelected(True)
        self.tab.add_selected_pages()

        def fake_ocr(_pages, destination, _options, _cancelled, _progress):
            with PdfWriter() as writer:
                page = writer.add_blank_page(width=200, height=200)
                font = writer._add_object(DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                    NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
                }))
                page[NameObject("/Resources")] = DictionaryObject({
                    NameObject("/Font"): DictionaryObject({
                        NameObject("/F1"): font,
                    }),
                })
                content = DecodedStreamObject()
                content.set_data(b"BT /F1 12 Tf 10 100 Td (Rechnung 123) Tj ET")
                page[NameObject("/Contents")] = writer._add_object(content)
                with destination.open("wb") as stream:
                    writer.write(stream)
            return OCR_COMPLETED

        with patch("workspace_tab.export_document", side_effect=fake_ocr):
            self.tab.recognize_for_name()
            self.wait_for(lambda: self.tab.worker is None)
            self.wait_for(
                lambda: self.tab.preview.text_layer_checked and not self.tab.preview.busy
            )
        self.assertTrue(self.tab.preview.has_text_layer)
        self.tab.templates.template_list.setCurrentRow(1)
        rectangles = self.tab.preview.character_rectangles()
        QTest.mousePress(
            self.tab.preview, Qt.MouseButton.LeftButton,
            pos=rectangles[0].center().toPoint(),
        )
        QTest.mouseMove(
            self.tab.preview, rectangles[-1].center().toPoint(), delay=10,
        )
        QTest.mouseRelease(
            self.tab.preview, Qt.MouseButton.LeftButton,
            pos=rectangles[-1].center().toPoint(),
        )
        self.assertEqual(self.tab.name.text(), "Rechnung_rechnung_123")
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(any(self.target.iterdir()))


if __name__ == "__main__":
    unittest.main()
