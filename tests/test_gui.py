import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtWidgets import QApplication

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

    def test_folder_selectors_share_last_location_and_allow_copying(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (40, 60), "white").save(target / "scan.png")
            database = root / "progress.sqlite3"
            window = MainWindow(ProgressStore(database))

            with patch("folder_selector.QFileDialog.getExistingDirectory", return_value=str(source)):
                window.folder_buttons[0].click()
            self.assertEqual(window.source_edit.text(), str(source))
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=str(target)
            ) as dialog:
                window.folder_buttons[1].click()
                self.assertEqual(dialog.call_args.args[2], str(source))

            rename = window.rename_tab
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=str(target)
            ) as dialog:
                rename.select_folder_button.click()
                self.assertEqual(dialog.call_args.args[2], str(target))
            self.wait_for(lambda: not rename.preview_busy)
            self.assertTrue(rename.folder_selector.path_edit.isReadOnly())
            rename.folder_selector.path_edit.selectAll()
            rename.folder_selector.path_edit.copy()
            self.assertEqual(self.app.clipboard().text(), str(target))
            rename.preview_pool.waitForDone()
            window.close()

            reopened = MainWindow(ProgressStore(database))
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=""
            ) as dialog:
                reopened.folder_buttons[0].click()
                self.assertEqual(dialog.call_args.args[2], str(target))
            self.assertEqual(reopened.source_edit.text(), "")
            self.assertEqual(reopened.progress_store.get_last_folder(), str(target))
            reopened.close()

    def test_folder_dialog_prefers_current_path_and_rejects_empty_rename_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current = root / "current"
            last = root / "last"
            current.mkdir()
            last.mkdir()
            window = MainWindow(ProgressStore(root / "progress.sqlite3"))
            window.progress_store.set_last_folder(str(last))
            window.source_edit.setText(str(current))
            with patch(
                "folder_selector.QFileDialog.getExistingDirectory", return_value=""
            ) as dialog:
                window.folder_buttons[0].click()
                self.assertEqual(dialog.call_args.args[2], str(current))
            self.assertEqual(window.progress_store.get_last_folder(), str(last))

            with (
                patch("folder_selector.QFileDialog.getExistingDirectory", return_value=str(current)),
                patch("rename_tab.QMessageBox.information") as info,
            ):
                window.rename_tab.select_folder_button.click()
            info.assert_called_once()
            self.assertEqual(window.rename_tab.folder_selector.path_edit.text(), "")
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
            with (
                patch("main.choose_existing_run", return_value="resume"),
                patch("main.QMessageBox.information"),
                patch("batch.load_image", side_effect=AssertionError("should resume")),
            ):
                resumed.start_batch()
                self.wait_for(lambda: resumed.worker is None)

            self.assertEqual(resumed.batch_result.resumed, 1)
            self.assertEqual((target / "scan.pdf").read_bytes(), first_pdf)
            resumed.close()

    def test_application_startup_offers_the_most_recent_saved_run(self):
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
            store.ensure_run("processing", source, target)
            store.put_item(
                "processing",
                source,
                target,
                image.name,
                image.name,
                stat.st_size,
                stat.st_mtime_ns,
                "failed",
                error="test failure",
            )
            window = MainWindow(store)

            with patch("main.choose_existing_run", return_value="cancel") as prompt:
                window.offer_saved_run()

            self.assertEqual(
                os.path.normcase(window.source_edit.text()),
                os.path.normcase(str(source)),
            )
            self.assertEqual(
                os.path.normcase(window.destination_edit.text()),
                os.path.normcase(str(target)),
            )
            self.assertEqual(prompt.call_count, 1)
            window.close()


if __name__ == "__main__":
    unittest.main()
