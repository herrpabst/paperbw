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


if __name__ == "__main__":
    unittest.main()
