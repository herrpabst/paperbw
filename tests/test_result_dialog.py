import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QDialogButtonBox

from result_dialog import ResultDialog


class ResultDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_long_mixed_results_remain_scrollable_and_fit_on_screen(self):
        successes = [f"Dokument_{index:03}.pdf" for index in range(150)]
        failures = [f"Fehler_{index:03}.pdf: Fehlergrund" for index in range(75)]
        message = (
            "Texterkennung abgeschlossen.\n\nErfolgreich:\n"
            + "\n".join(successes)
            + "\n\nFehlgeschlagen:\n"
            + "\n".join(failures)
        )
        dialog = ResultDialog(None, "Texterkennung", message)
        dialog.show()
        self.app.processEvents()
        try:
            available = dialog.screen().availableGeometry()
            self.assertLessEqual(dialog.frameGeometry().height(), available.height())
            self.assertLessEqual(dialog.frameGeometry().width(), available.width())
            self.assertEqual(dialog.text.toPlainText(), message)
            scrollbar = dialog.text.verticalScrollBar()
            self.assertGreater(scrollbar.maximum(), 0)
            scrollbar.setValue(scrollbar.maximum())
            self.assertEqual(scrollbar.value(), scrollbar.maximum())
            buttons = dialog.findChild(QDialogButtonBox)
            self.assertTrue(buttons.isVisible())
            self.assertLessEqual(buttons.geometry().bottom(), dialog.rect().bottom())
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()
