import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtWidgets import QApplication

from rename_tab import RenameTab, list_supported_files, validate_new_name


class RenameTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail("Zeitüberschreitung beim Warten auf die Vorschau.")
            time.sleep(0.01)
        self.app.processEvents()

    def make_image(self, path: Path, color: str) -> bytes:
        Image.new("RGB", (40, 30), color).save(path)
        return path.read_bytes()

    def test_lists_only_supported_direct_files_alphabetically(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nested").mkdir()
            for name in ("z.PNG", "document.pdf", "A.jpg", "ignore.txt"):
                (root / name).write_bytes(b"file")
            (root / "nested" / "inside.png").write_bytes(b"file")

            self.assertEqual(
                [path.name for path in list_supported_files(root)],
                ["A.jpg", "document.pdf", "z.PNG"],
            )

    def test_validate_new_name_rejects_empty_windows_names(self):
        for invalid in ("", "   ", "bad/name", "trailing.", "CON"):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                validate_new_name(invalid)
        self.assertEqual(validate_new_name("New name"), "New name")

    def test_rename_skip_and_report_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.png"
            second = root / "b.jpg"
            first_bytes = self.make_image(first, "red")
            second_bytes = self.make_image(second, "blue")
            tab = RenameTab()
            with patch("rename_tab.QMessageBox.information") as info:
                tab.start_with_folder(root)
                self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
                self.assertEqual(tab.new_name_edit.text(), "a")
                tab.new_name_edit.setText("renamed")
                tab.save_and_continue()
                self.assertFalse(first.exists())
                self.assertEqual((root / "renamed.png").read_bytes(), first_bytes)
                self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
                self.assertEqual(tab.new_name_edit.text(), "b")
                tab.skip_current()
                self.assertTrue(second.exists())
                self.assertEqual(second.read_bytes(), second_bytes)
                self.assertEqual(info.call_count, 1)

            self.assertIn("1 umbenannt", tab.progress_label.text())
            self.assertIn("1 übersprungen", tab.progress_label.text())
            tab.preview_pool.waitForDone()
            tab.close()

    def test_existing_destination_does_not_overwrite_or_advance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            target = root / "taken.png"
            source_bytes = self.make_image(source, "red")
            target_bytes = self.make_image(target, "blue")
            tab = RenameTab()
            tab.start_with_folder(root)
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.new_name_edit.setText("taken")

            with patch("rename_tab.QMessageBox.warning") as warning:
                tab.save_and_continue()

            self.assertEqual(warning.call_count, 1)
            self.assertEqual(tab.current_index, 0)
            self.assertEqual(source.read_bytes(), source_bytes)
            self.assertEqual(target.read_bytes(), target_bytes)
            tab.preview_pool.waitForDone()
            tab.close()

    def test_pdf_preview_and_rename_preserve_document_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.pdf"
            Image.new("RGB", (80, 60), "white").save(source, format="PDF")
            original_bytes = source.read_bytes()
            tab = RenameTab()

            with patch("rename_tab.QMessageBox.information"):
                tab.start_with_folder(root)
                self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
                self.assertFalse(tab.current_preview.isNull())
                tab.new_name_edit.setText("renamed-scan")
                tab.save_and_continue()

            renamed = root / "renamed-scan.pdf"
            self.assertFalse(source.exists())
            self.assertEqual(renamed.read_bytes(), original_bytes)
            tab.preview_pool.waitForDone()
            tab.close()

    def test_cancel_keeps_completed_rename_and_leaves_remaining_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.png"
            second = root / "b.png"
            first_bytes = self.make_image(first, "red")
            second_bytes = self.make_image(second, "blue")
            tab = RenameTab()
            tab.start_with_folder(root)
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.new_name_edit.setText("renamed")
            tab.save_and_continue()
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")

            with patch("rename_tab.QMessageBox.information") as info:
                tab.cancel_run()

            self.assertEqual(info.call_count, 1)
            self.assertFalse(first.exists())
            self.assertEqual((root / "renamed.png").read_bytes(), first_bytes)
            self.assertEqual(second.read_bytes(), second_bytes)
            self.assertFalse(tab.save_button.isEnabled())
            tab.preview_pool.waitForDone()
            tab.close()


if __name__ == "__main__":
    unittest.main()
