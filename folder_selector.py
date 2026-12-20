"""Reusable folder selection control."""

import sqlite3
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from progress_store import ProgressStore
from retro_icons import retro_icon


class FolderSelector(QWidget):
    folder_selected = Signal(str)

    def __init__(
        self, title: str, store: ProgressStore, *, read_only: bool = False, parent=None
    ):
        super().__init__(parent)
        self.store = store
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(title))
        row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(read_only)
        row.addWidget(self.path_edit, 1)
        self.browse_button = QPushButton("Durchsuchen...")
        self.browse_button.setIcon(retro_icon("folder"))
        self.browse_button.clicked.connect(self.select_folder)
        row.addWidget(self.browse_button)
        layout.addLayout(row)

    def select_folder(self) -> None:
        current = self.path_edit.text().strip()
        try:
            last_folder = self.store.get_last_folder()
        except sqlite3.Error as error:
            QMessageBox.warning(self, "Ordnerauswahl", f"Letzter Ordner konnte nicht gelesen werden: {error}")
            last_folder = ""
        initial = next(
            (path for path in (current, last_folder) if path and Path(path).is_dir()),
            "",
        )
        folder = QFileDialog.getExistingDirectory(self, "Ordner auswählen", initial)
        if not folder:
            return
        try:
            self.store.set_last_folder(folder)
        except sqlite3.Error as error:
            QMessageBox.warning(self, "Ordnerauswahl", f"Letzter Ordner konnte nicht gespeichert werden: {error}")
        self.folder_selected.emit(folder)
