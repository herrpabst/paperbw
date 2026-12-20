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
import cv2
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from pypdf import PdfReader

import main
from main import MainWindow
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
                window.choose_image, window.start_button,
                window.rename_tab.save_button, window.merge_tab.save_button,
            ):
                self.assertFalse(button.icon().isNull())
                self.assertFalse(button.icon().pixmap(32, 32).isNull())
            window.close()

    def test_folder_and_preview_locations_are_independent_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            rename_folder = root / "rename"
            merge_folder = root / "merge"
            preview_folder = root / "preview"
            for folder in (source, target, rename_folder, merge_folder, preview_folder):
                folder.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "input.png")
            Image.new("RGB", (40, 60), "white").save(rename_folder / "scan.png")
            Image.new("RGB", (40, 60), "white").save(merge_folder / "merge.png")
            preview_path = preview_folder / "test.png"
            Image.new("RGB", (40, 60), "white").save(preview_path)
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
            with patch(
                "main.QFileDialog.getOpenFileName", return_value=(str(preview_path), "")
            ) as dialog:
                window.select_preview()
                self.assertEqual(dialog.call_args.args[2], str(source))
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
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
            with patch("main.QFileDialog.getOpenFileName", return_value=("", "")) as dialog:
                reopened.select_preview()
                self.assertEqual(dialog.call_args.args[2], str(preview_folder))
            self.assertEqual(reopened.source_edit.text(), str(source))
            self.assertEqual(reopened.destination_edit.text(), str(target))
            self.assertEqual(reopened.rename_tab.folder_selector.path_edit.text(), str(rename_folder))
            self.assertEqual(reopened.merge_tab.folder_selector.path_edit.text(), str(merge_folder))
            self.assertIsNone(reopened.preview_path)
            self.assertIsNone(reopened.worker)
            self.assertFalse(reopened.rename_tab.run_active)
            self.assertTrue(reopened.rename_tab.preview_label.image.isNull())
            self.assertEqual(reopened.merge_tab.file_list.count(), 0)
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
            with patch("main.QMessageBox.information"):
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
            window = MainWindow()
            window.show()
            window.source_edit.setText(str(source))
            window.destination_edit.setText(str(target))
            window.preview_path = path
            window.request_preview()
            window.slider.setValue(170)
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            self.assertFalse(window.binary_image.isNull())
            self.assertTrue(window.start_button.isEnabled())
            with patch("main.QMessageBox.information") as success:
                window.start_batch()
                self.wait_for(lambda: window.worker is None)
            self.assertEqual(success.call_count, 1)
            self.assertTrue((target / "test.pdf").is_file())
            window.close()

    def test_grayscale_slider_updates_preview_and_selects_binary_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "gradient.png"
            gradient = np.tile(np.arange(256, dtype=np.uint8), (256, 1))
            Image.fromarray(gradient).convert("RGB").save(path)
            window = MainWindow(ProgressStore(root / "state.sqlite3"))
            window.preview_path = path
            window.request_preview()
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            image = window.binary_image
            pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                image.height(), image.bytesPerLine()
            )[:, :image.width()].copy()
            self.assertGreater(len(np.unique(pixels)), 2)

            window.levels_slider.setValue(2)
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            image = window.binary_image
            pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
                image.height(), image.bytesPerLine()
            )[:, :image.width()]
            self.assertEqual(set(np.unique(pixels)), {0, 255})
            self.assertEqual(window.levels_label.text(), "2 (Schwarz-Weiß)")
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
            with patch("main.QMessageBox.information"):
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
                patch("main.QMessageBox.information"),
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
            self.assertEqual(window.levels_slider.value(), 256)
            window.levels_slider.setValue(8)
            window.deskew_checkbox.setChecked(True)
            window.preview_path = path
            window.request_preview()
            self.wait_for(lambda: window.preview_status.text() == "Vorschau bereit.")
            preview = window.binary_image
            self.assertGreater(preview.width(), image.shape[1])
            preview_pixels = np.frombuffer(preview.constBits(), dtype=np.uint8).reshape(
                preview.height(), preview.bytesPerLine()
            )[:, :preview.width()].copy()
            with patch("main.QMessageBox.information"):
                window.start_batch()
                self.assertFalse(window.deskew_checkbox.isEnabled())
                self.assertFalse(window.levels_slider.isEnabled())
                self.wait_for(lambda: window.worker is None)
            output = np.array(PdfReader(target / "scan.pdf").pages[0].images[0].image.convert("L"))
            np.testing.assert_array_equal(preview_pixels, output)
            self.assertTrue(window.progress_store.get_run("processing", source, target)["state"]["deskew"])
            self.assertEqual(window.progress_store.get_run("processing", source, target)["state"]["levels"], 8)
            self.assertLessEqual(len(np.unique(output)), 8)
            window.close()

            resumed = MainWindow(ProgressStore(database))
            resumed.source_edit.setText(str(source))
            resumed.destination_edit.setText(str(target))
            resumed.preview_path = path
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
                    patch("main.QMessageBox.information"),
                    patch.object(main.PreviewTask, "run", wait_for_release),
                ):
                    resumed.start_batch()
                    self.wait_for(lambda: started.is_set() and resumed.worker is None)
                    self.assertTrue(resumed.deskew_checkbox.isChecked())
                    self.assertEqual(resumed.levels_slider.value(), 8)
                    self.assertFalse(resumed.start_button.isEnabled())
                    release.set()
                    self.wait_for(lambda: resumed.preview_status.text() == "Vorschau bereit.")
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
                "main.QMessageBox.information"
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
                        self.assertIsNone(window.preview_path)
                        self.assertTrue(window.original_image.isNull())
                        self.assertTrue(window.binary_image.isNull())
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
