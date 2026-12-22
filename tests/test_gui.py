import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
import cv2
import numpy as np
from PySide6.QtWidgets import QApplication, QLabel, QStyle, QStyleOptionSlider
from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtTest import QTest
from pypdf import PdfReader

import main
from main import MainWindow
from ocr import OCR_COMPLETED
from progress_store import ProgressStore


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail("Zeitüberschreitung beim Warten auf die Oberfläche.")
            time.sleep(0.01)
        self.app.processEvents()

    def wait_for_preview(self, window):
        self.wait_for(
            lambda: window.preview_path is not None and not window.source_timer.isActive()
            and not window.preview_busy and not window.preview_dirty
            and not window.binary_image.isNull()
        )

    def test_help_menu_opens_scrollable_read_only_tutorial(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            self.addCleanup(window.close)
            window.show()
            menus = window.menuBar().actions()
            help_menu = next(action.menu() for action in menus if action.text() == "Hilfe")
            tutorial = {}

            def close_dialog():
                dialog = self.app.activeModalWidget()
                if dialog is not None:
                    tutorial["text"] = dialog.text.toPlainText()
                    tutorial["read_only"] = dialog.text.isReadOnly()
                    tutorial["scroll_max"] = dialog.text.verticalScrollBar().maximum()
                    dialog.reject()

            QTimer.singleShot(100, close_dialog)
            help_menu.actions()[0].trigger()
            self.assertTrue(tutorial["read_only"])
            self.assertGreater(tutorial["scroll_max"], 0)
            self.assertIn("BILDVERARBEITUNG", tutorial["text"])
            self.assertIn("DATEIEN BEARBEITEN", tutorial["text"])

    def test_retro_icons_are_attached_to_the_primary_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            folder_buttons = [
                *window.folder_buttons,
                window.rename_tab.select_folder_button,
                window.merge_tab.folder_selector.browse_button,
            ]
            folder_icon = folder_buttons[0].icon().cacheKey()
            self.assertTrue(all(not button.icon().isNull() for button in folder_buttons))
            self.assertTrue(all(button.icon().cacheKey() == folder_icon for button in folder_buttons))
            for button in (
                window.start_button,
                window.rename_tab.save_button, window.merge_tab.save_button,
                window.select_all_button, window.merge_tab.folder_selector.open_button,
            ):
                self.assertFalse(button.icon().isNull())
                self.assertFalse(button.icon().pixmap(32, 32).isNull())
            self.assertNotEqual(
                window.select_all_button.icon().cacheKey(),
                window.merge_tab.folder_selector.open_button.icon().cacheKey(),
            )
            window.close()

    def test_folder_locations_are_independent_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            rename_folder = root / "rename"
            merge_folder = root / "merge"
            for folder in (source, target, rename_folder, merge_folder):
                folder.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "input.png")
            Image.new("RGB", (40, 60), "white").save(rename_folder / "scan.png")
            Image.new("RGB", (40, 60), "white").save(merge_folder / "merge.png")
            database = root / "progress.sqlite3"
            window = MainWindow(ProgressStore(database))

            with patch("folder_selector.QFileDialog.getExistingDirectory", return_value=str(source)):
                window.folder_buttons[0].click()
            self.assertEqual(window.source_edit.text(), str(source))
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=str(target)
            ) as dialog:
                window.folder_buttons[1].click()
                self.assertEqual(dialog.call_args.args[2], "")

            rename = window.rename_tab
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=str(rename_folder)
            ) as dialog:
                rename.select_folder_button.click()
                self.assertEqual(dialog.call_args.args[2], "")
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=str(merge_folder)
            ) as dialog:
                window.merge_tab.folder_selector.browse_button.click()
                self.assertEqual(dialog.call_args.args[2], "")
            self.wait_for_preview(window)
            self.wait_for(lambda: not rename.preview_label.busy)
            self.assertTrue(rename.folder_selector.path_edit.isReadOnly())
            rename.folder_selector.path_edit.selectAll()
            rename.folder_selector.path_edit.copy()
            self.assertEqual(self.app.clipboard().text(), str(rename_folder))
            rename.preview_pool.waitForDone()
            window.close()

            reopened = MainWindow(ProgressStore(database))
            buttons = (
                (reopened.folder_buttons[0], source),
                (reopened.folder_buttons[1], target),
                (reopened.rename_tab.select_folder_button, rename_folder),
                (reopened.merge_tab.folder_selector.browse_button, merge_folder),
            )
            for button, expected in buttons:
                with patch(
                    "folder_selector.QFileDialog.getExistingDirectory", return_value=""
                ) as dialog:
                    button.click()
                    self.assertEqual(dialog.call_args.args[2], str(expected))
            self.wait_for_preview(reopened)
            self.assertEqual(reopened.source_edit.text(), str(source))
            self.assertEqual(reopened.destination_edit.text(), str(target))
            self.assertEqual(reopened.rename_tab.folder_selector.path_edit.text(), str(rename_folder))
            self.assertEqual(reopened.merge_tab.folder_selector.path_edit.text(), str(merge_folder))
            self.assertEqual(reopened.preview_path, source / "input.png")
            self.assertIsNone(reopened.worker)
            self.assertFalse(reopened.rename_tab.run_active)
            self.assertTrue(reopened.rename_tab.preview_label.image.isNull())
            self.assertEqual(reopened.merge_tab.file_list.count(), 1)
            self.assertEqual(reopened.merge_tab.file_list.item(0).text(), "merge.png")
            self.assertTrue(reopened.rename_tab.open_folder_button.isEnabled())
            reopened.rename_tab.open_folder_button.click()
            self.wait_for(lambda: not reopened.rename_tab.preview_label.busy)
            self.assertTrue(reopened.rename_tab.run_active)
            self.assertFalse(reopened.rename_tab.preview_label.image.isNull())
            self.assertFalse(reopened.rename_tab.open_folder_button.isEnabled())
            with patch("rename_tab.QMessageBox.information"):
                reopened.rename_tab.cancel_run()
            self.assertTrue(reopened.rename_tab.open_folder_button.isEnabled())
            self.assertIsNotNone(reopened.merge_tab.folder_selector.open_button)
            reopened.merge_tab.folder_selector.open_button.click()
            self.assertEqual(reopened.merge_tab.file_list.item(0).text(), "merge.png")
            with patch("main.show_result_dialog"):
                reopened.start_batch()
                self.wait_for(lambda: reopened.worker is None)
            self.assertTrue((target / "input.pdf").is_file())
            reopened.close()

    def test_manually_edited_and_cleared_folders_are_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            database = root / "progress.sqlite3"
            window = MainWindow(ProgressStore(database))
            window.show()
            for field, path in ((window.source_edit, source), (window.destination_edit, target)):
                field.setFocus()
                QTest.keyClicks(field, str(path))
                if field is window.source_edit:
                    QTest.keyClick(field, Qt.Key.Key_Return)
            window.close()

            reopened = MainWindow(ProgressStore(database))
            reopened.show()
            self.assertEqual(reopened.source_edit.text(), str(source))
            self.assertEqual(reopened.destination_edit.text(), str(target))
            reopened.source_edit.setFocus()
            QTest.keyClick(reopened.source_edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(reopened.source_edit, Qt.Key.Key_Backspace)
            QTest.keyClick(reopened.source_edit, Qt.Key.Key_Return)
            reopened.close()

            cleared = MainWindow(ProgressStore(database))
            self.assertEqual(cleared.source_edit.text(), "")
            self.assertEqual(cleared.destination_edit.text(), str(target))
            cleared.close()

    def test_unavailable_saved_folder_remains_visible_for_correction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ProgressStore(root / "state.sqlite3")
            missing = root / "not-connected"
            store.set_last_folder("processing.source", str(missing))
            window = MainWindow(store)
            self.assertEqual(window.source_edit.text(), str(missing))
            with patch("main.QMessageBox.warning") as warning:
                window.destination_edit.setText(str(root))
                window.start_batch()
            warning.assert_called_once()
            self.assertIsNone(window.worker)
            window.close()

    def test_saved_document_folders_require_a_path_and_report_missing_folders(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ProgressStore(root / "state.sqlite3")
            empty = MainWindow(store)
            self.assertFalse(empty.rename_tab.open_folder_button.isEnabled())
            self.assertFalse(empty.merge_tab.folder_selector.open_button.isEnabled())
            empty.close()

            missing = root / "not-connected"
            store.set_last_folder("rename.source", str(missing))
            store.set_last_folder("merge.source", str(missing))
            window = MainWindow(store)
            with patch("rename_tab.QMessageBox.warning") as warning:
                window.rename_tab.open_folder_button.click()
                window.merge_tab.folder_selector.open_button.click()
            self.assertEqual(warning.call_count, 2)
            self.assertFalse(window.rename_tab.run_active)
            self.assertEqual(window.merge_tab.file_list.count(), 0)
            window.close()

    def test_folder_dialog_prefers_current_path_and_rejects_empty_rename_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = root / "current"
            last = root / "last"
            current.mkdir()
            last.mkdir()
            window = MainWindow(ProgressStore(root / "progress.sqlite3"))
            window.progress_store.set_last_folder("processing.source", str(last))
            window.source_edit.setText(str(current))
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=""
            ) as dialog:
                window.folder_buttons[0].click()
                self.assertEqual(dialog.call_args.args[2], str(current))
            self.assertEqual(window.progress_store.get_last_folder("processing.source"), str(last))

            with (
                patch("folder_selector.QFileDialog.getExistingDirectory", return_value=str(current)),
                patch("rename_tab.QMessageBox.information") as info,
            ):
                window.rename_tab.select_folder_button.click()
            info.assert_called_once()
            self.assertEqual(window.rename_tab.folder_selector.path_edit.text(), "")
            window.close()

    def test_folder_history_storage_error_is_reported_without_losing_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            store = ProgressStore(root / "state.sqlite3")
            window = MainWindow(store)
            with (
                patch.object(store, "set_last_folder", side_effect=sqlite3.OperationalError("locked")),
                patch("folder_selector.QMessageBox.warning") as warning,
                patch("folder_selector.QFileDialog.getExistingDirectory", return_value=str(source)),
            ):
                window.folder_buttons[0].click()
            warning.assert_called_once()
            self.assertEqual(window.source_edit.text(), str(source))
            window.close()

    def test_preview_and_batch_complete_without_blocking_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            path = source / "test.png"
            Image.new("RGB", (200, 300), "white").save(path)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.show()
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            window.slider.setValue(170)
            self.wait_for_preview(window)
            self.assertFalse(window.binary_image.isNull())
            self.assertTrue(window.start_button.isEnabled())
            with patch("main.show_result_dialog") as success:
                window.start_batch()
                self.wait_for(lambda: window.worker is None)
            self.assertEqual(success.call_count, 1)
            self.assertTrue((target / "test.pdf").is_file())
            window.close()

    def test_source_list_supports_selection_and_converts_selected_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (80, 60), "white").save(source / "a.png")
            Image.new("RGB", (80, 60), "black").save(source / "b.jpg")
            (source / "ignored.pdf").write_bytes(b"not an image")
            nested = source / "nested"
            nested.mkdir()
            Image.new("RGB", (80, 60), "white").save(nested / "hidden.png")
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.show()
            window.tabs.setCurrentIndex(1)
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for_preview(window)
            self.assertEqual(
                [window.image_list.item(i).text() for i in range(window.image_list.count())],
                ["a.png", "b.jpg"],
            )
            self.assertEqual(window.preview_path, source / "a.png")
            self.assertEqual(len(window.image_list.selectedItems()), 1)
            first = window.binary_image.copy()
            item = window.image_list.item(1)
            QTest.mouseClick(
                window.image_list.viewport(), Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier, window.image_list.visualItemRect(item).center(),
            )
            self.wait_for_preview(window)
            self.assertEqual(window.preview_path, source / "b.jpg")
            self.assertNotEqual(window.binary_image, first)
            window.image_list.clearSelection()
            self.assertEqual(window.image_list.selectedItems(), [])
            QTest.mouseClick(
                window.image_list.viewport(), Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.ControlModifier, window.image_list.visualItemRect(item).center(),
            )
            self.assertEqual(window.image_list.selectedItems(), [item])
            QTest.keyClick(window.image_list, Qt.Key.Key_Up)
            self.wait_for_preview(window)
            self.assertEqual(window.preview_path, source / "a.png")
            QTest.keyClick(window.image_list, Qt.Key.Key_Down)
            self.wait_for_preview(window)
            self.assertEqual(window.preview_path, source / "b.jpg")
            self.assertTrue(window.start_button.isEnabled())
            window.image_list.selectAll()
            with patch("main.show_result_dialog"):
                window.start_button.click()
                self.wait_for(lambda: window.worker is None)
            self.assertTrue((target / "a.pdf").is_file())
            self.assertTrue((target / "b.pdf").is_file())
            window.close()

    def test_source_change_ignores_outdated_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_folder = root / "first"
            second_folder = root / "second"
            first_folder.mkdir()
            second_folder.mkdir()
            first = first_folder / "first.png"
            second = second_folder / "second.png"
            Image.new("RGB", (70, 50), "white").save(first)
            Image.new("RGB", (40, 60), "black").save(second)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            started = Event()
            release = Event()
            run_preview = main.PreviewTask.run

            def wait_for_first(task):
                if task.path == first:
                    started.set()
                    if not release.wait(5):
                        raise RuntimeError("Test timed out")
                run_preview(task)

            try:
                with patch.object(main.PreviewTask, "run", wait_for_first):
                    window.source_edit.setText(str(first_folder))
                    self.wait_for(started.is_set)
                    window.source_edit.setText(str(second_folder))
                    self.wait_for(lambda: window.preview_path == second)
                    self.assertTrue(window.binary_image.isNull())
                    release.set()
                    self.wait_for_preview(window)
                    self.assertEqual(window.preview_path, second)
                    self.assertEqual(window.binary_image.width(), 40)
            finally:
                release.set()
                window.close()

    def test_changed_source_list_is_refreshed_before_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "a.png")
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for_preview(window)
            Image.new("RGB", (40, 60), "black").save(source / "b.png")
            with patch("main.QMessageBox.information") as info:
                window.start_button.click()
            info.assert_called_once()
            self.assertIsNone(window.worker)
            self.assertEqual(window.image_list.count(), 2)
            self.assertEqual(len(window.image_list.selectedItems()), 1)
            self.assertFalse((target / "a.pdf").exists())
            self.wait_for_preview(window)
            window.close()

    def test_removed_source_images_clear_the_list_before_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            image = source / "a.png"
            Image.new("RGB", (40, 60), "white").save(image)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for_preview(window)
            image.unlink()
            with patch("main.QMessageBox.information") as info:
                window.start_button.click()
            info.assert_called_once()
            self.assertEqual(window.image_list.count(), 0)
            self.assertIsNone(window.preview_path)
            self.assertFalse(window.start_button.isEnabled())
            self.assertIsNone(window.worker)
            window.close()

    def test_empty_and_unavailable_sources_show_a_hint_and_disable_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "empty"
            source.mkdir()
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(root / "missing"))
            self.wait_for(lambda: not window.source_timer.isActive())
            self.assertIn("nicht verfügbar", window.binary_label.text())
            self.assertFalse(window.start_button.isEnabled())
            window.source_edit.setText(str(source))
            self.wait_for(lambda: not window.source_timer.isActive())
            self.assertIn("keine unterstützten Bilder", window.binary_label.text())
            self.assertFalse(window.start_button.isEnabled())
            window.source_edit.clear()
            self.assertIn("Quellordner auswählen", window.binary_label.text())
            self.assertEqual(window.image_list.count(), 0)
            window.close()

    def test_failed_preview_does_not_prevent_processing_other_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            (source / "a.png").write_bytes(b"not an image")
            Image.new("RGB", (40, 60), "white").save(source / "b.png")
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for(
                lambda: window.preview_path == source / "a.png"
                and not window.preview_busy and not window.preview_dirty
            )
            self.assertIn("Vorschau fehlgeschlagen", window.preview_status.text())
            self.assertTrue(window.start_button.isEnabled())
            window.image_list.selectAll()
            with patch("main.show_result_dialog") as warning:
                window.start_button.click()
                self.wait_for(lambda: window.worker is None)
            warning.assert_called_once()
            self.assertTrue((target / "b.pdf").is_file())
            window.close()

    def test_selected_image_batch_can_run_with_ocr_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "a.png")
            Image.new("RGB", (40, 60), "white").save(source / "b.png")
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for(
                lambda: window.preview_path == source / "a.png"
                and not window.preview_busy and not window.preview_dirty
            )
            window.image_list.clearSelection()
            window.image_list.item(1).setSelected(True)
            window.ocr_checkbox.setChecked(True)

            with patch("batch.add_searchable_text", return_value=OCR_COMPLETED), patch(
                "main.show_result_dialog"
            ) as information:
                window.start_button.click()
                self.wait_for(lambda: window.worker is None)

            self.assertTrue((target / "b.pdf").is_file())
            self.assertFalse((target / "a.pdf").exists())
            self.assertIn("b.pdf", information.call_args.args[2])
            window.close()

    def test_batch_result_keeps_all_successes_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            successes = [f"success-{index}.pdf" for index in range(100)]
            errors = [f"failure-{index}.png: Grund" for index in range(20)]
            window.batch_result = main.BatchResult(
                100, len(errors), False, errors,
                ocr_succeeded=len(successes), ocr_success_files=successes,
                ocr_failed=1, ocr_errors=["ocr-error.pdf: Grund"],
            )
            window.worker = SimpleNamespace(destination=Path(directory), ocr=True)
            with patch("main.show_result_dialog") as dialog:
                window.worker_finished()

            title, message = dialog.call_args.args[1:]
            self.assertEqual(title, "Verarbeitung mit Fehlern")
            for entry in successes + errors + ["ocr-error.pdf: Grund"]:
                self.assertIn(entry, message)
            window.close()

    def test_batch_locks_tabs_and_resets_progress_for_all_outcomes(self):
        outcomes = (
            main.BatchResult(1, 0, False, []),
            main.BatchResult(0, 1, False, ["Fehler"]),
            main.BatchResult(0, 0, True, []),
            None,
        )
        for outcome in outcomes:
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, target = root / "in", root / "out"
                source.mkdir()
                target.mkdir()
                Image.new("RGB", (40, 60), "white").save(source / "a.png")
                window = MainWindow(ProgressStore(root / "state.sqlite3"))
                window.show()
                window.source_edit.setText(str(source))
                window.destination_edit.setText(str(target))
                self.wait_for_preview(window)
                started = Event()
                release = Event()

                def process(_images, _destination, _threshold, _cancelled, progress, *_args):
                    progress(2, 2, "a.png")
                    started.set()
                    if not release.wait(5):
                        raise RuntimeError("Test timed out")
                    return outcome

                try:
                    with patch("main.process_batch", process), patch(
                        "main.show_result_dialog"
                    ), patch("main.QMessageBox.critical"):
                        window.start_batch()
                        self.wait_for(lambda: started.is_set() and window.progress.value() == 1)
                        self.assertFalse(window.tabs.tabBar().isEnabled())
                        self.assertFalse(window.tabs.isTabEnabled(1))
                        QTest.keyClick(
                            window.tabs, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier
                        )
                        self.assertEqual(window.tabs.currentIndex(), 0)
                        release.set()
                        self.wait_for(lambda: window.worker is None)
                        self.assertEqual(window.progress.value(), 0)
                        self.assertTrue(window.tabs.tabBar().isEnabled())
                        self.assertTrue(window.tabs.isTabEnabled(1))
                finally:
                    release.set()
                    if window.worker is not None:
                        self.wait_for(lambda: window.worker is None)
                    window.close()

    def test_closing_during_batch_requests_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "a.png")
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.show()
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.wait_for_preview(window)
            started = Event()
            cancelled = Event()

            def wait_for_cancel(_images, _destination, _threshold, cancel, *_args):
                started.set()
                if not cancel.wait(5):
                    raise RuntimeError("Test timed out")
                cancelled.set()
                return main.BatchResult(0, 0, True, [])

            with patch("main.process_batch", wait_for_cancel):
                window.start_button.click()
                self.wait_for(started.is_set)
                window.close()
                self.wait_for(lambda: window.worker is None)
            self.assertTrue(cancelled.is_set())
            self.assertFalse(window.isVisible())

    def test_grayscale_slider_updates_preview_and_selects_binary_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "gradient.png"
            gradient = np.tile(np.arange(256, dtype=np.uint8), (256, 1))
            Image.fromarray(gradient).convert("RGB").save(path)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.source_edit.setText(str(root))
            self.wait_for_preview(window)
            image = window.binary_image
            pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                image.height(), image.bytesPerLine()
            )[:, :image.width()].copy()
            self.assertEqual(set(np.unique(pixels)), {0, 255})
            self.assertEqual(window.levels_label.text(), "2 (Schwarz-Weiß)")

            QTest.keyClick(window.levels_slider, Qt.Key.Key_Right)
            self.wait_for_preview(window)
            self.assertEqual(window.levels_slider.value(), 8)
            image = window.binary_image
            pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                image.height(), image.bytesPerLine()
            )[:, :image.width()]
            self.assertGreater(len(np.unique(pixels)), 2)
            QTest.keyClick(window.levels_slider, Qt.Key.Key_Left)
            self.wait_for_preview(window)
            self.assertEqual(window.levels_label.text(), "2 (Schwarz-Weiß)")
            window.close()

    def test_grayscale_slider_snaps_user_input_but_keeps_restored_values(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            window.show()
            slider = window.levels_slider
            QTest.keyClick(slider, Qt.Key.Key_Right)
            self.assertEqual(slider.value(), 8)
            QTest.keyClick(slider, Qt.Key.Key_Right)
            self.assertEqual(slider.value(), 16)
            QTest.keyClick(slider, Qt.Key.Key_End)
            self.assertEqual(slider.value(), 256)
            QTest.keyClick(slider, Qt.Key.Key_Left)
            self.assertEqual(slider.value(), 248)
            slider.setValue(13)
            self.assertEqual(slider.value(), 13)
            QTest.keyClick(slider, Qt.Key.Key_Left)
            self.assertEqual(slider.value(), 8)
            slider.setValue(13)
            QTest.keyClick(slider, Qt.Key.Key_Right)
            self.assertEqual(slider.value(), 16)
            slider.setValue(13)
            QTest.keyClick(slider, Qt.Key.Key_PageDown)
            self.assertEqual(slider.value(), 8)

            option = QStyleOptionSlider()
            slider.initStyleOption(option)
            handle = slider.style().subControlRect(
                QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, slider
            ).center()
            target = QPoint(slider.width() // 2, handle.y())
            QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, handle)
            QTest.mouseMove(slider, target, 20)
            QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
            self.assertGreater(slider.value(), 16)
            self.assertEqual(slider.value() % 8, 0)
            window.close()

    def test_processing_sliders_and_labels_are_aligned(self):
        with tempfile.TemporaryDirectory() as directory:
            window = MainWindow(ProgressStore(Path(directory) / "state.sqlite3"))
            window.show()
            titles = {
                label.text(): label for label in window.findChildren(QLabel)
                if label.text() in ("Helligkeit / S/W-Schwelle:", "Graustufen:")
            }
            for width, height in ((620, 560), (930, 760)):
                window.resize(width, height)
                self.app.processEvents()
                for left, right in (
                    (titles["Helligkeit / S/W-Schwelle:"], titles["Graustufen:"]),
                    (window.slider, window.levels_slider),
                    (window.threshold_label, window.levels_label),
                ):
                    self.assertEqual((left.x(), left.width()), (right.x(), right.width()))
            window.close()

    def test_batch_resume_reuses_only_recorded_successful_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            database = root / "progress.sqlite3"
            Image.new("RGB", (40, 60), "white").save(source / "scan.png")
            window = MainWindow(ProgressStore(database))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            with patch("main.show_result_dialog"):
                window.start_batch()
                self.wait_for(lambda: window.worker is None)
            first_pdf = (target / "scan.pdf").read_bytes()
            window.close()

            resumed = MainWindow(ProgressStore(database))
            resumed.source_edit.setText(str(source))
            resumed.destination_edit.setText(str(target))
            resumed.deskew_checkbox.setChecked(True)
            with (
                patch("main.choose_existing_run", return_value="resume"),
                patch("main.show_result_dialog"),
                patch("batch.load_image", side_effect=AssertionError("should resume")),
            ):
                resumed.start_batch()
                self.wait_for(lambda: resumed.worker is None)

            self.assertEqual(resumed.batch_result.resumed, 1)
            self.assertFalse(resumed.deskew_checkbox.isChecked())
            self.assertEqual((target / "scan.pdf").read_bytes(), first_pdf)
            resumed.close()

    def test_deskew_preview_matches_batch_and_resume_restores_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            image = np.full((1000, 800, 3), 255, np.uint8)
            for index in range(9):
                cv2.putText(image, "Invoice 1234567 amount", (145, 200 + index * 70),
                            cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2, cv2.LINE_AA)
            matrix = cv2.getRotationMatrix2D((400, 500), 4, 1)
            image = cv2.warpAffine(image, matrix, (800, 1000), borderValue=(255, 255, 255))
            path = source / "scan.png"
            Image.fromarray(image).save(path)
            database = root / "progress.sqlite3"
            window = MainWindow(ProgressStore(database))
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            self.assertEqual(window.levels_slider.value(), 2)
            window.levels_slider.setValue(13)
            window.deskew_checkbox.setChecked(True)
            self.wait_for_preview(window)
            preview = window.binary_image
            self.assertGreater(preview.width(), image.shape[1])
            preview_pixels = np.frombuffer(preview.constBits(), dtype=np.uint8).reshape(
                preview.height(), preview.bytesPerLine()
            )[:, :preview.width()].copy()
            with patch("main.show_result_dialog"):
                window.start_batch()
                self.assertFalse(window.deskew_checkbox.isEnabled())
                self.assertFalse(window.levels_slider.isEnabled())
                self.wait_for(lambda: window.worker is None)
            output = np.array(PdfReader(target / "scan.pdf").pages[0].images[0].image.convert("L"))
            np.testing.assert_array_equal(preview_pixels, output)
            self.assertTrue(window.progress_store.get_run("processing", source, target)["state"]["deskew"])
            self.assertEqual(window.progress_store.get_run("processing", source, target)["state"]["levels"], 13)
            self.assertLessEqual(len(np.unique(output)), 13)
            window.close()

            resumed = MainWindow(ProgressStore(database))
            resumed.source_edit.setText(str(source))
            resumed.destination_edit.setText(str(target))
            started = Event()
            release = Event()
            run_preview = main.PreviewTask.run

            def wait_for_release(task):
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test timed out")
                run_preview(task)

            try:
                with (
                    patch("main.choose_existing_run", return_value="resume"),
                    patch("main.show_result_dialog"),
                    patch.object(main.PreviewTask, "run", wait_for_release),
                ):
                    resumed.start_batch()
                    self.wait_for(lambda: started.is_set() and resumed.worker is None)
                    self.assertTrue(resumed.deskew_checkbox.isChecked())
                    self.assertEqual(resumed.levels_slider.value(), 13)
                    self.assertFalse(resumed.start_button.isEnabled())
                    release.set()
                    self.wait_for_preview(resumed)
                    self.assertTrue(resumed.start_button.isEnabled())
                    self.assertEqual(resumed.batch_result.resumed, 1)
            finally:
                release.set()
                resumed.close()

    def test_old_saved_processing_runs_resume_with_deskew_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            path = source / "scan.png"
            Image.new("RGB", (40, 60), "white").save(path)
            store = ProgressStore(root / "state.sqlite3")
            store.ensure_run("processing", source, target, {"threshold": 160})
            stat = path.stat()
            store.put_item(
                "processing", source, target, path.name, path.name,
                stat.st_size, stat.st_mtime_ns, "failed",
            )
            window = MainWindow(store)
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            window.deskew_checkbox.setChecked(True)
            with patch("main.choose_existing_run", return_value="resume"), patch(
                "main.show_result_dialog"
            ):
                window.start_batch()
                self.wait_for(lambda: window.worker is None)
            self.assertFalse(window.deskew_checkbox.isChecked())
            self.assertEqual(window.levels_slider.value(), 2)
            self.assertTrue((target / "scan.pdf").is_file())
            window.close()

    def test_application_startup_does_not_restore_saved_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            image = source / "scan.png"
            Image.new("RGB", (40, 60), "white").save(image)
            stat = image.stat()
            store = ProgressStore(root / "progress.sqlite3")
            store.set_last_folder("processing.source", str(source))
            store.set_last_folder("processing.destination", str(target))
            store.set_last_folder("rename.source", str(source))
            store.set_last_folder("merge.source", str(source))
            for kind, destination in (("processing", target), ("rename", source)):
                with self.subTest(kind=kind):
                    store.ensure_run(kind, source, destination)
                    store.put_item(
                        kind, source, destination, image.name, image.name,
                        stat.st_size, stat.st_mtime_ns, "failed", error="test failure",
                    )
                    windows = []

                    def create_window():
                        window = MainWindow(store)
                        windows.append(window)
                        return window

                    def inspect_startup():
                        self.app.processEvents()
                        window = windows[0]
                        self.assertEqual(window.tabs.currentIndex(), 0)
                        self.assertEqual(window.source_edit.text(), str(source))
                        self.assertEqual(window.destination_edit.text(), str(target))
                        self.wait_for_preview(window)
                        self.assertEqual(window.preview_path, image)
                        self.assertEqual(window.rename_tab.folder_selector.path_edit.text(), str(source))
                        self.assertEqual(window.rename_tab.new_name_edit.text(), "")
                        self.assertTrue(window.rename_tab.preview_label.image.isNull())
                        self.assertEqual(window.merge_tab.name_edit.text(), "")
                        self.assertEqual(window.merge_tab.folder_selector.path_edit.text(), str(source))
                        self.assertTrue(window.merge_tab.preview.image.isNull())
                        self.assertIsNotNone(store.get_run(kind, source, destination))
                        return 0

                    try:
                        with (
                            patch("main.QApplication", return_value=self.app),
                            patch("main.MainWindow", side_effect=create_window),
                            patch("main.default_database_path", return_value=root / "log.sqlite3"),
                            patch("main.RotatingFileHandler"),
                            patch("main.logging.basicConfig"),
                            patch("main.choose_existing_run") as processing_prompt,
                            patch("rename_tab.choose_existing_run") as rename_prompt,
                            patch.object(self.app, "exec", side_effect=inspect_startup),
                        ):
                            self.assertEqual(main.main(), 0)
                        processing_prompt.assert_not_called()
                        rename_prompt.assert_not_called()
                    finally:
                        for window in windows:
                            window.close()


if __name__ == "__main__":
    unittest.main()
