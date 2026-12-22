import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QItemSelectionModel, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMessageBox
from pypdf import PdfReader, PdfWriter

from document_group import build_document
from main import MainWindow
from file_preview import OCRSelectableFilePreview
from merge_tab import MergeTab, RENAME_NO_TEXT_HINT, RENAME_TEXT_HINT, snake_case
from ocr import OCR_COMPLETED
from progress_store import ProgressStore
from rename_tab import RenameTab
from template_controls import TemplateControls, TemplateManagerDialog


class MergeTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail("Zeitüberschreitung beim Zusammenfassen.")
            time.sleep(0.01)
        self.app.processEvents()

    @staticmethod
    def make_pdf(path, width):
        writer = PdfWriter()
        writer.add_blank_page(width=width, height=200)
        with path.open("wb") as stream:
            writer.write(stream)

    @staticmethod
    def make_searchable_pdf(path, text):
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(width=500, height=120)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): writer._add_object(font),
            }),
        })
        content = DecodedStreamObject()
        content.set_data(
            b"BT /F1 14 Tf 3 Tr 10 60 Td (" + text.encode("ascii") + b") Tj ET"
        )
        page[NameObject("/Contents")] = writer._add_object(content)
        with path.open("wb") as stream:
            writer.write(stream)

    def make_tab(self, root):
        tab = MergeTab(ProgressStore(root / "state.sqlite3"))
        self.addCleanup(tab.prepare_to_close)
        self.addCleanup(tab.close)
        return tab

    @staticmethod
    def select(tab, *names):
        for index in range(tab.file_list.count()):
            item = tab.file_list.item(index)
            item.setSelected(item.text() in names)

    def test_merge_filename_click_does_not_select_all_text(self):
        with tempfile.TemporaryDirectory() as directory:
            tab = self.make_tab(Path(directory))
            tab.show()
            tab.name_edit.setText("Rechnung 2026")
            tab.name_edit.setFocus()
            QTest.mouseClick(tab.name_edit, Qt.MouseButton.LeftButton)
            self.assertFalse(tab.name_edit.hasSelectedText())

    def test_merge_uses_list_order_keeps_sources_and_reloads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_pdf(root / "a.pdf", 100)
            self.make_pdf(root / "b.pdf", 300)
            (root / "ignored.txt").write_text("ignored")
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.assertEqual([tab.file_list.item(i).text() for i in range(2)], ["a.pdf", "b.pdf"])
            tab.delete_checkbox.setChecked(False)
            tab.file_list.item(1).setSelected(True)
            tab.file_list.item(0).setSelected(True)
            tab.file_list.setCurrentItem(tab.file_list.item(1), QItemSelectionModel.SelectionFlag.NoUpdate)
            self.wait_for(lambda: not tab.preview.busy)
            self.assertFalse(tab.preview.image.isNull())
            tab.name_edit.setText("Ergebnis")
            tab.save()
            self.wait_for(lambda: tab.worker is None)

            self.assertEqual(
                [float(page.mediabox.width) for page in PdfReader(root / "Ergebnis.pdf").pages],
                [100, 300],
            )
            self.assertTrue((root / "a.pdf").exists())
            self.assertTrue((root / "b.pdf").exists())
            self.assertEqual(tab.file_list.count(), 3)
            self.assertEqual(tab.file_list.selectedItems(), [])
            self.assertEqual(tab.name_edit.text(), "")
            self.assertFalse(tab.delete_checkbox.isChecked())
            tab.prepare_to_close()

    def test_optional_deletion_and_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new("RGB", (30, 40), "white").save(root / "scan.png")
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, "scan.png")
            tab.name_edit.setText("combined")
            tab.delete_checkbox.setChecked(True)
            tab.save()
            self.wait_for(lambda: tab.worker is None)
            self.assertFalse((root / "scan.png").exists())
            self.assertTrue((root / "combined.pdf").exists())
            self.assertEqual(tab.file_list.count(), 1)
            self.assertEqual(tab.file_list.item(0).text(), "combined.pdf")
            self.assertFalse(tab.delete_checkbox.isChecked())
            tab.prepare_to_close()

    def test_file_action_button_activation_and_direct_rename_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (30, 40), "white").save(first)
            Image.new("RGB", (30, 40), "white").save(second)
            tab = self.make_tab(root)
            tab.open_folder(root)

            self.assertFalse(tab.rename_button.isEnabled())
            self.assertFalse(tab.delete_button.isEnabled())
            tab.file_list.item(0).setSelected(True)
            self.assertTrue(tab.rename_button.isEnabled())
            self.assertTrue(tab.delete_button.isEnabled())
            tab.file_list.item(1).setSelected(True)
            self.assertFalse(tab.rename_button.isEnabled())
            self.assertTrue(tab.delete_button.isEnabled())

            tab.file_list.clearSelection()
            tab.file_list.item(0).setSelected(True)
            with patch.object(tab, "get_rename_name", return_value=("z-renamed", True)):
                tab.rename_selected()
            self.assertTrue((root / "z-renamed.png").exists())
            self.assertEqual(
                [tab.file_list.item(i).text() for i in range(tab.file_list.count())],
                ["b.png", "z-renamed.png"],
            )

            tab.file_list.clearSelection()
            tab.file_list.item(0).setSelected(True)
            tab.file_list.item(1).setSelected(True)
            with patch("merge_tab.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                tab.delete_selected()
            self.assertEqual(tab.file_list.count(), 0)
            tab.prepare_to_close()

    def test_ocr_button_accepts_multiple_selections(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_pdf(root / "a.pdf", 100)
            self.make_pdf(root / "b.pdf", 100)
            Image.new("RGB", (30, 40), "white").save(root / "image.png")
            tab = self.make_tab(root)
            tab.open_folder(root)

            self.assertFalse(tab.ocr_button.isEnabled())
            self.select(tab, "a.pdf")
            self.assertTrue(tab.ocr_button.isEnabled())
            self.select(tab, "a.pdf", "b.pdf")
            self.assertTrue(tab.ocr_button.isEnabled())
            self.select(tab, "image.png")
            self.assertFalse(tab.ocr_button.isEnabled())
            self.select(tab, "a.pdf", "image.png")
            self.assertTrue(tab.ocr_button.isEnabled())

    def test_select_all_toggle_matches_file_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_pdf(root / "a.pdf", 100)
            self.make_pdf(root / "b.pdf", 100)
            tab = self.make_tab(root)
            tab.open_folder(root)
            tab.select_all_button.click()
            self.assertEqual(len(tab.file_list.selectedItems()), 2)
            self.assertEqual(tab.select_all_button.text(), "Alle abwählen")
            tab.select_all_button.click()
            self.assertEqual(len(tab.file_list.selectedItems()), 0)
            self.assertEqual(tab.select_all_button.text(), "Alle auswählen")

    def test_ocr_runs_with_busy_dialog_and_refreshes_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.pdf"
            self.make_pdf(source, 100)
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, source.name)
            started = Event()
            release = Event()

            def recognize(_path):
                started.set()
                release.wait(5)
                return OCR_COMPLETED

            tab.show()
            with patch("merge_tab.add_searchable_text", side_effect=recognize), patch(
                "merge_tab.QMessageBox.information"
            ) as information:
                tab.ocr_button.click()
                self.wait_for(started.is_set)
                self.assertIsNotNone(tab.ocr_progress)
                self.assertEqual(
                    (tab.ocr_progress.minimum(), tab.ocr_progress.maximum()), (0, 1)
                )
                self.assertFalse(tab.ocr_button.isEnabled())
                release.set()
                self.wait_for(lambda: tab.ocr_worker is None)
                self.wait_for(lambda: not tab.preview.busy)

            information.assert_called_once_with(
                tab, "Texterkennung abgeschlossen",
                "Die Texterkennung wurde erfolgreich abgeschlossen. "
                "Die Datei enthält nun eine durchsuchbare Textebene.",
            )
            self.assertEqual(tab.preview.path, source)

    def test_multi_ocr_lists_success_and_failure_by_filename(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("success.pdf", "failure.pdf"):
                self.make_pdf(root / name, 100)
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, "success.pdf", "failure.pdf")

            def recognize(path):
                if path.name == "failure.pdf":
                    raise RuntimeError("Tesseract is unavailable")
                return OCR_COMPLETED

            tab.show()
            with patch("merge_tab.add_searchable_text", side_effect=recognize), patch(
                "merge_tab.show_result_dialog"
            ) as warning:
                tab.ocr_button.click()
                self.wait_for(lambda: tab.ocr_worker is None)

            warning.assert_called_once()
            message = warning.call_args.args[2]
            self.assertIn("success.pdf", message)
            self.assertIn("failure.pdf: Tesseract is unavailable", message)

    def test_rename_preview_selection_replaces_name_and_keeps_template_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.pdf"
            self.make_searchable_pdf(source, "123 123 123123 Max Mustermann")
            tab = self.make_tab(root)
            seen = {}

            def interact():
                dialog = self.app.activeModalWidget()
                try:
                    preview = dialog.findChild(OCRSelectableFilePreview)
                    name_edit = dialog.findChild(QLineEdit)
                    templates = dialog.findChild(TemplateControls)
                    hint = dialog.findChild(QLabel, "renamePreviewHint")
                    self.wait_for(
                        lambda: preview.text_layer_checked and not preview.busy
                        and preview.has_text_layer
                    )
                    self.assertEqual(hint.text(), RENAME_TEXT_HINT)
                    templates.template_list.setCurrentRow(1)
                    text = "".join(character for character, _ in preview.glyphs)
                    rects = preview.character_rectangles()

                    def select_range(start, end):
                        QTest.mousePress(
                            preview, Qt.MouseButton.LeftButton,
                            pos=rects[start].center().toPoint(),
                        )
                        QTest.mouseMove(
                            preview, rects[end].center().toPoint(), delay=10
                        )
                        QTest.mouseRelease(
                            preview, Qt.MouseButton.LeftButton,
                            pos=rects[end].center().toPoint(),
                        )

                    select_range(0, len("123 123 123123") - 1)
                    self.assertEqual(name_edit.text(), "Rechnung_123_123_123123")
                    start = text.index("Max Mustermann")
                    select_range(start, start + len("Max Mustermann") - 1)
                    self.assertEqual(name_edit.text(), "Rechnung_max_mustermann")
                    seen["name"] = name_edit.text()
                except Exception as error:
                    seen["error"] = error
                finally:
                    dialog.reject()

            QTimer.singleShot(0, interact)
            tab.get_rename_name(source)
            self.assertNotIn("error", seen, seen.get("error"))
            self.assertEqual(seen["name"], "Rechnung_max_mustermann")

    def test_rename_preview_without_ocr_keeps_manual_input_available(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.pdf"
            self.make_pdf(source, 100)
            tab = self.make_tab(root)
            seen = {}

            def interact():
                dialog = self.app.activeModalWidget()
                try:
                    preview = dialog.findChild(OCRSelectableFilePreview)
                    name_edit = dialog.findChild(QLineEdit)
                    hint = dialog.findChild(QLabel, "renamePreviewHint")
                    self.wait_for(lambda: preview.text_layer_checked and not preview.busy)
                    self.assertFalse(preview.has_text_layer)
                    self.assertEqual(hint.text(), RENAME_NO_TEXT_HINT)
                    name_edit.setText("manual_name")
                    self.assertEqual(name_edit.text(), "manual_name")
                    seen["manual_name"] = name_edit.text()
                except Exception as error:
                    seen["error"] = error
                finally:
                    dialog.reject()

            QTimer.singleShot(0, interact)
            tab.get_rename_name(source)
            self.assertNotIn("error", seen, seen.get("error"))
            self.assertEqual(seen["manual_name"], "manual_name")

    def test_snake_case_handles_requested_examples(self):
        self.assertEqual(snake_case("123 123 123123"), "123_123_123123")
        self.assertEqual(snake_case("Rechnung Dezember 2026"), "rechnung_dezember_2026")
        self.assertEqual(snake_case("Max Mustermann"), "max_mustermann")

    def test_rename_pdf_does_not_change_or_check_originals_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.pdf"
            self.make_pdf(source, 100)
            originals = root / "Originale"
            originals.mkdir()
            photo = originals / "scan.png"
            conflict = originals / "new.jpg"
            photo.write_bytes(b"original")
            conflict.write_bytes(b"other")
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, source.name)
            with patch.object(tab, "get_rename_name", return_value=("new", True)), patch(
                "merge_tab.QMessageBox.warning"
            ) as warning:
                tab.rename_selected()
            warning.assert_not_called()
            self.assertTrue((root / "new.pdf").is_file())
            self.assertEqual(photo.read_bytes(), b"original")
            self.assertEqual(conflict.read_bytes(), b"other")
            self.assertFalse((originals / "new.png").exists())

    def test_refresh_button_reloads_file_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_pdf(root / "b.pdf", 100)
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.make_pdf(root / "a.pdf", 100)
            self.assertEqual(tab.folder_selector.open_button.text(), "Aktualisieren")
            tab.folder_selector.open_button.click()
            self.assertEqual(
                [tab.file_list.item(i).text() for i in range(tab.file_list.count())],
                ["a.pdf", "b.pdf"],
            )

    def test_saved_folder_is_loaded_automatically_on_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_pdf(root / "b.pdf", 100)
            self.make_pdf(root / "a.pdf", 100)
            store = ProgressStore(root / "state.sqlite3")
            store.set_last_folder("merge.source", str(root))
            tab = MergeTab(store)
            self.addCleanup(tab.close)
            self.wait_for(lambda: tab.folder == root)
            self.assertEqual(
                [tab.file_list.item(i).text() for i in range(tab.file_list.count())],
                ["a.pdf", "b.pdf"],
            )
            self.assertEqual(tab.file_list.selectedItems(), [])

    def test_manual_folder_selection_prevents_startup_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_folder = root / "old"
            new_folder = root / "new"
            old_folder.mkdir()
            new_folder.mkdir()
            self.make_pdf(old_folder / "old.pdf", 100)
            self.make_pdf(new_folder / "new.pdf", 100)
            store = ProgressStore(root / "state.sqlite3")
            store.set_last_folder("merge.source", str(old_folder))
            tab = MergeTab(store)
            self.addCleanup(tab.close)
            tab.open_folder(new_folder)
            self.app.processEvents()
            self.assertEqual(tab.folder, new_folder)
            self.assertEqual(tab.file_list.item(0).text(), "new.pdf")

    def test_unavailable_saved_folder_is_reported_at_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "missing"
            store = ProgressStore(root / "state.sqlite3")
            store.set_last_folder("merge.source", str(missing))
            tab = MergeTab(store)
            self.addCleanup(tab.close)
            with patch("merge_tab.QMessageBox.warning") as warning:
                self.wait_for(lambda: not tab.initial_folder_timer.isActive())
            warning.assert_called_once()
            self.assertIsNone(tab.folder)
            self.assertEqual(tab.folder_selector.path_edit.text(), str(missing))

    def test_changed_source_is_not_deleted_and_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scan.png"
            Image.new("RGB", (30, 40), "white").save(source)
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, source.name)
            tab.name_edit.setText("combined")
            tab.delete_checkbox.setChecked(True)

            def change_source(sources, destination, cancelled):
                build_document(sources, destination, cancelled)
                with source.open("ab") as stream:
                    stream.write(b"changed")

            with patch("merge_tab.build_document", side_effect=change_source), patch(
                "merge_tab.QMessageBox.warning"
            ) as warning:
                tab.save()
                self.wait_for(lambda: tab.worker is None)
            self.assertTrue(source.exists())
            self.assertTrue((root / "combined.pdf").exists())
            warning.assert_called_once()
            self.assertIn("scan.png", warning.call_args.args[2])
            tab.prepare_to_close()

    def test_conflict_and_invalid_input_never_delete_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "broken.pdf"
            source.write_bytes(b"not a pdf")
            destination = root / "existing.pdf"
            destination.write_bytes(b"keep")
            tab = self.make_tab(root)
            tab.open_folder(root)
            self.select(tab, source.name)
            tab.delete_checkbox.setChecked(True)
            with patch("merge_tab.QMessageBox.warning") as warning:
                tab.name_edit.setText("existing")
                tab.save()
                self.assertIsNone(tab.worker)
                tab.name_edit.setText("new")
                tab.save()
                self.wait_for(lambda: tab.worker is None)
            self.assertEqual(warning.call_count, 2)
            self.assertEqual(source.read_bytes(), b"not a pdf")
            self.assertEqual(destination.read_bytes(), b"keep")
            self.assertFalse((root / "new.pdf").exists())
            tab.prepare_to_close()

    def test_legacy_group_can_be_restored_and_completed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = [root / "a.png", root / "b.png"]
            for path in files:
                Image.new("RGB", (30, 40), "white").save(path)
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("rename", root, root)
            members = []
            for path in files:
                stat = path.stat()
                members.append({
                    "source_name": path.name, "current_name": path.name,
                    "file_size": stat.st_size, "modified_ns": stat.st_mtime_ns,
                })
                store.put_item("rename", root, root, path.name, path.name,
                               stat.st_size, stat.st_mtime_ns, "group_pending")
            pending = {"name": "Alt", "members": members}
            store.save_state("rename", root, root, {"pending_group": pending})
            tab = MergeTab(store)
            with patch("merge_tab.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                tab.open_folder(root)
            self.assertEqual(tab.name_edit.text(), "Alt")
            self.assertEqual(len(tab.file_list.selectedItems()), 2)
            self.assertEqual(store.get_run("rename", root, root)["state"]["pending_group"], pending)
            self.select(tab, "a.png")
            tab.save()
            self.wait_for(lambda: tab.worker is None)
            run = store.get_run("rename", root, root)
            self.assertNotIn("pending_group", run["state"])
            self.assertEqual(run["items"]["a.png"]["status"], "grouped")
            self.assertEqual(run["items"]["b.png"]["status"], "pending")
            self.assertTrue((root / "Alt.pdf").exists())
            tab.prepare_to_close()
            tab.close()

    def test_pending_legacy_group_is_not_lost_in_rename_tab(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "a.png"
            Image.new("RGB", (30, 40), "white").save(path)
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("rename", root, root)
            stat = path.stat()
            member = {"source_name": path.name, "current_name": path.name,
                      "file_size": stat.st_size, "modified_ns": stat.st_mtime_ns}
            pending = {"name": "Alt", "members": [member]}
            store.save_state("rename", root, root, {"pending_group": pending})
            tab = RenameTab(store)
            with patch("rename_tab.QMessageBox.information") as info:
                tab.start_with_folder(root, action="resume")
            info.assert_called_once()
            self.assertFalse(tab.run_active)
            self.assertEqual(store.get_run("rename", root, root)["state"]["pending_group"], pending)
            tab.close()

    def test_legacy_state_failure_keeps_sources_and_reports_created_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            Image.new("RGB", (30, 40), "white").save(source)
            stat = source.stat()
            member = {"source_name": source.name, "current_name": source.name,
                      "file_size": stat.st_size, "modified_ns": stat.st_mtime_ns}
            pending = {"name": "Alt", "members": [member]}
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("rename", root, root)
            store.put_item("rename", root, root, source.name, source.name,
                           stat.st_size, stat.st_mtime_ns, "group_pending")
            store.save_state("rename", root, root, {"pending_group": pending})
            tab = MergeTab(store)
            with patch("merge_tab.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                tab.open_folder(root)
            tab.delete_checkbox.setChecked(True)
            with patch.object(
                store, "complete_legacy_group", side_effect=sqlite3.OperationalError("locked")
            ), patch("merge_tab.QMessageBox.warning") as warning:
                tab.save()
                self.wait_for(lambda: tab.worker is None)
            self.assertTrue(source.exists())
            self.assertTrue((root / "Alt.pdf").exists())
            self.assertEqual(store.get_run("rename", root, root)["state"]["pending_group"], pending)
            self.assertIn("PDF-Datei wurde erstellt", warning.call_args.args[2])
            self.assertEqual(tab.file_list.count(), 2)
            tab.prepare_to_close()
            tab.close()

    def test_declined_legacy_group_cannot_be_modified_by_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            Image.new("RGB", (30, 40), "white").save(source)
            stat = source.stat()
            member = {"source_name": source.name, "current_name": source.name,
                      "file_size": stat.st_size, "modified_ns": stat.st_mtime_ns}
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("rename", root, root)
            store.save_state("rename", root, root, {"pending_group": {"members": [member]}})
            tab = MergeTab(store)
            with patch("merge_tab.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                tab.open_folder(root)
            self.select(tab, source.name)
            tab.name_edit.setText("combined")
            tab.delete_checkbox.setChecked(True)
            with patch("merge_tab.QMessageBox.warning") as warning:
                tab.save()
            warning.assert_called_once()
            self.assertIsNone(tab.worker)
            self.assertTrue(source.exists())
            tab.close()

    def test_closing_while_merging_cancels_without_deleting_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "a.png"
            Image.new("RGB", (30, 40), "white").save(source)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            tab = window.merge_tab
            tab.open_folder(root)
            self.select(tab, source.name)
            tab.name_edit.setText("combined")
            tab.delete_checkbox.setChecked(True)
            started = Event()
            release = Event()

            def wait_before_build(sources, destination, cancelled):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test timed out")
                build_document(sources, destination, cancelled)

            with patch("merge_tab.build_document", side_effect=wait_before_build):
                tab.save()
                self.assertTrue(started.wait(5))
                window.close()
                release.set()
                self.wait_for(lambda: tab.worker is None)
            self.assertTrue(source.exists())
            self.assertFalse((root / "combined.pdf").exists())

    def test_template_changes_are_shared_between_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            templates = window.progress_store.get_templates()
            templates[0]["name"] = "Neu"
            templates[0]["prefix"] = "Neu_"
            window.progress_store.save_templates(templates)
            window.rename_tab.template_controls.templates_changed.emit()
            window.merge_tab.name_edit.setText("Dokument")
            window.merge_tab.template_controls.apply(0)
            self.assertEqual(window.merge_tab.name_edit.text(), "Neu_Dokument")
            self.assertEqual(window.merge_tab.template_controls.template_list.item(1).text(), "Neu")
            window.close()

    def test_template_list_applies_replaces_and_clears_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            tab = self.make_tab(Path(directory))
            controls = tab.template_controls
            names = [template["prefix"] for template in tab.store.get_templates()]
            tab.name_edit.setText("Dokument")
            self.assertEqual(controls.template_list.item(0).text(), "Keine")
            controls.template_list.setCurrentRow(1)
            self.assertEqual(tab.name_edit.text(), names[0] + "Dokument")
            controls.apply(1)
            self.assertEqual(controls.template_list.currentRow(), 2)
            self.assertEqual(tab.name_edit.text(), names[1] + "Dokument")
            controls.template_list.setCurrentRow(0)
            self.assertEqual(tab.name_edit.text(), "Dokument")
            tab.name_edit.setText(names[0] + "Manuell")
            controls.template_list.setCurrentRow(1)
            controls.template_list.setCurrentRow(0)
            self.assertEqual(tab.name_edit.text(), names[0] + "Manuell")

    def test_template_list_stays_scrollable_and_keeps_filename_after_management(self):
        with tempfile.TemporaryDirectory() as directory:
            tab = self.make_tab(Path(directory))
            tab.show()
            controls = tab.template_controls
            controls.template_list.setCurrentRow(1)
            tab.name_edit.setText(tab.name_edit.text() + "Dokument")
            before = tab.name_edit.text()
            height = controls.template_list.height()

            dialog = TemplateManagerDialog(tab.store.get_templates(), controls)

            def add_templates():
                for index in range(20):
                    dialog.templates.append({
                        "name": f"Vorlage {index}", "prefix": f"Vorlage{index}_",
                        "document_type": None, "tags": [],
                    })
                return QDialog.DialogCode.Accepted

            with patch("template_controls.TemplateManagerDialog", return_value=dialog), patch.object(
                dialog, "exec", side_effect=add_templates
            ):
                controls.manage()
            self.app.processEvents()
            self.assertEqual(tab.name_edit.text(), before)
            self.assertEqual(controls.template_list.currentRow(), 1)
            self.assertEqual(controls.template_list.height(), height)
            self.assertGreater(controls.template_list.verticalScrollBar().maximum(), 0)
            self.assertGreaterEqual(
                controls.template_list.viewport().height(),
                6 * controls.template_list.sizeHintForRow(0),
            )

            def rename_template():
                dialog.templates[0]["name"] = "Geändert"
                dialog.templates[0]["prefix"] = "Geändert_"
                return QDialog.DialogCode.Accepted

            with patch("template_controls.TemplateManagerDialog", return_value=dialog), patch.object(
                dialog, "exec", side_effect=rename_template
            ):
                controls.manage()
            self.assertEqual(tab.name_edit.text(), before)
            self.assertEqual(controls.template_list.currentRow(), -1)
            controls.template_list.setCurrentRow(0)
            self.assertEqual(tab.name_edit.text(), "Dokument")

    def test_rename_dialog_shares_managed_templates_and_keeps_name(self):
        with tempfile.TemporaryDirectory() as directory:
            tab = self.make_tab(Path(directory))
            seen = {}

            def use_dialog():
                dialog = self.app.activeModalWidget()
                try:
                    controls = dialog.findChild(TemplateControls)
                    field = dialog.findChild(QLineEdit)
                    controls.template_list.setCurrentRow(1)
                    field.setText(field.text() + "_eingabe")
                    seen["before"] = field.text()
                    manager = TemplateManagerDialog(tab.store.get_templates(), controls)
                    manager.templates.append({
                        "name": "Neu", "prefix": "Neu_",
                        "document_type": None, "tags": [],
                    })
                    with patch("template_controls.TemplateManagerDialog", return_value=manager), \
                            patch.object(manager, "exec", return_value=QDialog.DialogCode.Accepted):
                        controls.manage()
                    seen["after"] = field.text()
                    seen["shared"] = [
                        tab.template_controls.template_list.item(index).text()
                        for index in range(tab.template_controls.template_list.count())
                    ]
                finally:
                    dialog.reject()

            QTimer.singleShot(0, use_dialog)
            tab.get_rename_name(Path(directory) / "scan.pdf")
            self.assertEqual(seen["before"], seen["after"])
            self.assertIn("Neu", seen["shared"])

    def test_merge_controls_fit_at_minimum_window_size(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            window.resize(window.minimumSize())
            tab = window.merge_tab
            window.tabs.setCurrentWidget(tab)
            window.show()
            self.app.processEvents()
            for widget in (tab.file_list, tab.preview, tab.name_edit, tab.save_button):
                position = widget.mapTo(tab, widget.rect().topLeft())
                self.assertGreaterEqual(position.x(), 0)
                self.assertGreaterEqual(position.y(), 0)
                self.assertLessEqual(position.x() + widget.width(), tab.width())
                self.assertLessEqual(position.y() + widget.height(), tab.height())
            preview_bottom = tab.preview.mapTo(tab, tab.preview.rect().topLeft()).y() + tab.preview.height()
            name_top = tab.name_edit.mapTo(tab, tab.name_edit.rect().topLeft()).y()
            self.assertLessEqual(preview_bottom, name_top)
            window.close()
