"""Shared file-list and filename helpers."""

import os
import re
import unicodedata
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLineEdit


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".pdf"}
INVALID_NAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def snake_case(value: str) -> str:
    value = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", value)
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    normalized = unicodedata.normalize("NFKD", value.casefold())
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")


class SelectAllLineEdit(QLineEdit):
    focused = Signal()

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        self.selectAll()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.focused.emit()


def list_supported_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise ValueError("Der ausgewählte Quellordner ist nicht verfügbar.")
    return sorted(
        (path for path in folder.iterdir()
         if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda path: path.name.casefold(),
    )


def validate_new_name(name: str) -> str:
    if not name or not name.strip():
        raise ValueError("Bitte einen neuen Dateinamen eingeben.")
    if name in {".", ".."} or INVALID_NAME_CHARACTERS.search(name):
        raise ValueError("Der Dateiname enthält ungültige Zeichen.")
    if name.endswith((" ", ".")):
        raise ValueError("Der Dateiname darf nicht mit einem Leerzeichen oder Punkt enden.")
    if name.split(".", 1)[0].upper() in RESERVED_NAMES:
        raise ValueError("Dieser Dateiname ist unter Windows nicht zulässig.")
    return name


def rename_without_overwrite(source: Path, target: Path) -> None:
    """Rename in one directory, never replacing an unrelated file."""
    for existing in target.parent.iterdir():
        if existing.name.casefold() == target.name.casefold() and existing != source:
            raise FileExistsError(f"„{target.name}“ existiert bereits.")
    if os.name == "nt" or os.path.normcase(str(source)) == os.path.normcase(str(target)):
        os.rename(source, target)
    else:
        os.link(source, target)
        try:
            source.unlink()
        except OSError:
            target.unlink()
            raise
