"""Validation and sequential document processing."""

import os
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

from PIL import UnidentifiedImageError

from image_processing import SUPPORTED_EXTENSIONS, load_image, to_black_and_white
from pdf_output import ProcessingCancelled, save_pdf


@dataclass
class BatchResult:
    succeeded: int
    failed: int
    cancelled: bool
    errors: list[str]


def validate_folders(source: Path, destination: Path) -> list[Path]:
    if not source.is_dir():
        raise ValueError("Der Quellordner ist ungültig oder nicht erreichbar.")
    if not destination.is_dir():
        raise ValueError("Der Zielordner ist ungültig oder nicht erreichbar.")
    if os.path.samefile(source, destination):
        raise ValueError("Quellordner und Zielordner müssen unterschiedlich sein.")

    images = sorted(
        (path for path in source.iterdir()
         if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda path: path.name.casefold(),
    )
    if not images:
        raise ValueError("Im Quellordner wurden keine unterstützten Bilder gefunden.")

    existing = {path.name.casefold() for path in destination.iterdir()}
    planned: set[str] = set()
    for path in images:
        output_name = f"{path.stem}.pdf"
        key = output_name.casefold()
        if key in existing or key in planned:
            raise ValueError(
                f"Namenskonflikt: „{output_name}“ ist bereits vorhanden "
                "oder würde mehrfach erzeugt. Es wurde nichts überschrieben."
            )
        planned.add(key)
    return images


def describe_error(error: Exception) -> str:
    if isinstance(error, FileExistsError):
        return "Die PDF-Datei existiert bereits; sie wurde nicht überschrieben."
    if isinstance(error, PermissionError):
        return "Zugriff verweigert. Bitte Ordnerberechtigungen prüfen."
    if isinstance(error, UnidentifiedImageError):
        return "Die Bilddatei kann nicht gelesen werden."
    if isinstance(error, OSError):
        return f"Dateifehler: {error.strerror or str(error)}"
    return f"{type(error).__name__}: {error}"


def process_batch(
    images: list[Path],
    destination: Path,
    threshold: int,
    cancelled: Event,
    progress: Callable[[int, int, str], None],
) -> BatchResult:
    succeeded = 0
    errors: list[str] = []
    for index, path in enumerate(images, start=1):
        if cancelled.is_set():
            break
        progress(index, len(images), path.name)
        try:
            rgb = load_image(path)
            if cancelled.is_set():
                break
            binary = to_black_and_white(rgb, threshold)
            del rgb
            save_pdf(binary, destination / f"{path.stem}.pdf", cancelled)
            del binary
            succeeded += 1
        except ProcessingCancelled:
            break
        except Exception as error:
            errors.append(f"{path.name}: {describe_error(error)}")
    return BatchResult(succeeded, len(errors), cancelled.is_set(), errors)
