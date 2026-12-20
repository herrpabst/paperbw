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


def initial_folder(
    store: ProgressStore, purpose: str, parent: QWidget, current: str = "",
    fallback: str = "", *, legacy_fallback: bool = True,
) -> str:
    try:
        last_folder = store.get_last_folder(purpose, legacy_fallback=legacy_fallback)
    except sqlite3.Error as error:
        QMessageBox.warning(parent, "Ordnerauswahl", f"Letzter Ordner konnte nicht gelesen werden: {error}")
        last_folder = ""
    return next(
        (path for path in (current, last_folder, fallback) if path and Path(path).is_dir()),
        "",
    )


def remember_folder(store: ProgressStore, purpose: str, folder: str, parent: QWidget) -> None:
    try:
        store.set_last_folder(purpose, folder)
    except sqlite3.Error as error:
        QMessageBox.warning(parent, "Ordnerauswahl", f"Letzter Ordner konnte nicht gespeichert werden: {error}")


class FolderSelector(QWidget):
    folder_selected = Signal(str)

    def __init__(
        self, title: str, store: ProgressStore, *, history_key: str,
        read_only: bool = False, parent=None,
    ):
        super().__init__(parent)
        self.store = store
        self.history_key = history_key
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
        initial = initial_folder(self.store, self.history_key, self, current)
        folder = QFileDialog.getExistingDirectory(self, "Ordner auswählen", initial)
        if not folder:
            return
        remember_folder(self.store, self.history_key, folder, self)
        self.folder_selected.emit(folder)
