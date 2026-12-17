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
