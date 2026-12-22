"""Scrollable result messages for batch operations."""

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout


class ResultDialog(QDialog):
    def __init__(self, parent, title: str, message: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText(message)
        layout.addWidget(self.text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        screen = parent.screen() if parent is not None else QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = max(1, available.width() - 64)
            height = max(1, available.height() - 64)
            self.setMaximumSize(width, height)
            self.resize(min(600, width), min(480, height))
        else:
            self.resize(600, 480)


def show_result_dialog(parent, title: str, message: str) -> None:
    ResultDialog(parent, title, message).exec()
