import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pypdf import PdfReader

from document_group import build_document
from progress_store import ProgressStore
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

    @staticmethod
    def make_tab(root: Path) -> RenameTab:
        return RenameTab(store=ProgressStore(root / "progress.sqlite3"))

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
            tab = self.make_tab(root)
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
            tab = self.make_tab(root)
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
            tab = self.make_tab(root)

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
            tab = self.make_tab(root)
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

    def test_missing_file_is_recorded_without_crashing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            self.make_image(source, "red")
            tab = self.make_tab(root)
            tab.start_with_folder(root, action="new")
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            source.unlink()

            with patch("rename_tab.QMessageBox.warning"), patch(
                "rename_tab.QMessageBox.information"
            ):
                tab.skip_current()

            record = tab.store.get_run("rename", root, root)["items"]["a.png"]
            self.assertEqual(record["status"], "missing")
            tab.preview_pool.waitForDone()
            tab.close()

    def test_name_selects_on_click_and_templates_keep_existing_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scan.png"
            self.make_image(image, "white")
            tab = self.make_tab(root)
            tab.start_with_folder(root, action="new")
            tab.show()
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.new_name_edit.setText("Stadtwerke_2025-03")
            tab.set_active_name_field(tab.new_name_edit)

            tab.apply_template(0)
            self.assertEqual(tab.new_name_edit.text(), "Rechnung_Stadtwerke_2025-03")
            tab.apply_template(1)
            self.assertEqual(
                tab.new_name_edit.text(), "Versicherung_Stadtwerke_2025-03"
            )
            QTest.mouseClick(tab.new_name_edit, Qt.MouseButton.LeftButton)
            self.assertEqual(
                tab.new_name_edit.selectedText(), tab.new_name_edit.text()
            )
            tab.preview_pool.waitForDone()
            tab.close()

    def test_f1_selects_a_template_and_right_arrow_does_not_skip_in_name_field(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_image(root / "scan.png", "white")
            tab = self.make_tab(root)
            tab.start_with_folder(root, action="new")
            tab.show()
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.new_name_edit.setFocus()
            QTest.keyClick(tab.new_name_edit, Qt.Key.Key_F1)
            self.assertTrue(tab.new_name_edit.text().startswith("Rechnung_"))
            index = tab.current_index
            QTest.keyClick(tab.new_name_edit, Qt.Key.Key_Right)
            self.assertEqual(tab.current_index, index)
            tab.preview_pool.waitForDone()
            tab.close()

    def test_document_group_merge_and_group_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.png"
            second = root / "b.png"
            first_bytes = self.make_image(first, "red")
            second_bytes = self.make_image(second, "blue")
            database = root / "progress.sqlite3"
            tab = RenameTab(store=ProgressStore(database))
            tab.start_with_folder(root, action="new")
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.add_current_to_document()
            self.assertEqual(tab.document_pages.count(), 1)
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.add_current_to_document()
            self.assertEqual(tab.document_pages.count(), 2)

            with patch("rename_tab.QMessageBox.information"):
                tab.document_name_edit.setText("Rechnung_Stadtwerke")
                tab.finish_document()
                self.wait_for(lambda: tab.document_worker is None)

            output = root / "Rechnung_Stadtwerke.pdf"
            self.assertEqual(len(PdfReader(output).pages), 2)
            self.assertEqual(first.read_bytes(), first_bytes)
            self.assertEqual(second.read_bytes(), second_bytes)
            self.assertEqual(tab.completed_groups[0]["output_name"], output.name)
            tab.preview_pool.waitForDone()
            tab.close()

    def test_incomplete_group_is_restored_and_can_remove_a_page(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_image(root / "a.png", "red")
            self.make_image(root / "b.png", "blue")
            database = root / "progress.sqlite3"
            first_tab = RenameTab(store=ProgressStore(database))
            first_tab.start_with_folder(root, action="new")
            self.wait_for(
                lambda: first_tab.preview_label.text() != "Vorschau wird geladen..."
            )
            first_tab.add_current_to_document()
            first_tab.document_name_edit.setText("Grouped")
            with patch("rename_tab.QMessageBox.information"):
                first_tab.cancel_run()
            first_tab.preview_pool.waitForDone()
            first_tab.close()

            restored = RenameTab(store=ProgressStore(database))
            restored.start_with_folder(root, action="resume")
            self.assertEqual(restored.document_pages.count(), 1)
            self.assertEqual(restored.document_name_edit.text(), "Grouped")
            restored.document_pages.setCurrentRow(0)
            restored.remove_document_page()
            self.assertEqual(restored.document_pages.count(), 0)
            self.assertEqual(restored.pending_files[0]["path"].name, "a.png")
            restored.preview_pool.waitForDone()
            restored.close()

    def test_completed_group_with_missing_output_is_queued_again(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_image(root / "a.png", "red")
            self.make_image(root / "b.png", "blue")
            database = root / "progress.sqlite3"
            tab = RenameTab(store=ProgressStore(database))
            tab.start_with_folder(root, action="new")
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.add_current_to_document()
            self.wait_for(lambda: tab.preview_label.text() != "Vorschau wird geladen...")
            tab.add_current_to_document()
            with patch("rename_tab.QMessageBox.information"):
                tab.document_name_edit.setText("Combined")
                tab.finish_document()
                self.wait_for(lambda: tab.document_worker is None)
            (root / "Combined.pdf").unlink()
            tab.preview_pool.waitForDone()
            tab.close()

            restored = RenameTab(store=ProgressStore(database))
            restored.start_with_folder(root, action="resume")

            self.assertEqual(
                [item["path"].name for item in restored.pending_files],
                ["a.png", "b.png"],
            )
            restored.preview_pool.waitForDone()
            restored.close()

    def test_completed_group_is_recovered_after_state_commit_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.png"
            second = root / "b.png"
            self.make_image(first, "red")
            self.make_image(second, "blue")
            database = root / "progress.sqlite3"
            store = ProgressStore(database)
            store.ensure_run("rename", root, root)
            members = []
            for path in (first, second):
                stat = path.stat()
                member = {
                    "source_name": path.name,
                    "current_name": path.name,
                    "file_size": stat.st_size,
                    "modified_ns": stat.st_mtime_ns,
                }
                members.append(member)
                store.put_item(
                    "rename",
                    root,
                    root,
                    path.name,
                    path.name,
                    stat.st_size,
                    stat.st_mtime_ns,
                    "group_pending",
                )
            output = root / "Recovered.pdf"
            build_document([first, second], output, Event())
            output_stat = output.stat()
            store.save_state(
                "rename",
                root,
                root,
                {
                    "completed_groups": [],
                    "pending_group": {
                        "name": "Recovered",
                        "members": members,
                        "output_name": output.name,
                        "output_size": output_stat.st_size,
                        "output_modified_ns": output_stat.st_mtime_ns,
                    },
                },
            )
            tab = RenameTab(store=ProgressStore(database))

            with patch("rename_tab.QMessageBox.information"):
                tab.start_with_folder(root, action="resume")

            self.assertEqual(tab.pending_files, [])
            self.assertEqual(tab.document_members, [])
            self.assertEqual(tab.completed_groups[0]["output_name"], output.name)
            self.assertTrue(output.is_file())
            tab.preview_pool.waitForDone()
            tab.close()

    def test_undo_rename_after_reopening_the_same_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            self.make_image(source, "red")
            self.make_image(root / "b.png", "blue")
            database = root / "progress.sqlite3"
            first_tab = RenameTab(store=ProgressStore(database))
            first_tab.start_with_folder(root, action="new")
            self.wait_for(
                lambda: first_tab.preview_label.text() != "Vorschau wird geladen..."
            )
            first_tab.new_name_edit.setText("renamed")
            first_tab.save_and_continue()
            with patch("rename_tab.QMessageBox.information"):
                first_tab.cancel_run()
            first_tab.preview_pool.waitForDone()
            first_tab.close()

            restored = RenameTab(store=ProgressStore(database))
            restored.start_with_folder(root, action="resume")
            restored.show()
            restored.activateWindow()
            self.app.processEvents()
            restored.save_button.setFocus()
            QTest.keyClick(
                restored.save_button, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier
            )

            self.assertTrue(source.is_file())
            self.assertFalse((root / "renamed.png").exists())
            self.assertEqual(restored.new_name_edit.text(), "a")
            restored.preview_pool.waitForDone()
            restored.close()


if __name__ == "__main__":
    unittest.main()
