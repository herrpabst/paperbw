"""Preserve original photographs and locate their corresponding PDFs."""

import os
import shutil
import tempfile
from pathlib import Path
from threading import Event

from image_processing import SUPPORTED_EXTENSIONS
from pdf_output import ProcessingCancelled


ORIGINALS_FOLDER = "Originale"


def _same_contents(first: Path, second: Path) -> bool:
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as a, second.open("rb") as b:
        while True:
            left = a.read(1024 * 1024)
            right = b.read(1024 * 1024)
            if left != right:
                return False
            if not left:
                return True


def copy_original(source: Path, destination: Path, cancelled: Event) -> Path:
    """Keep an unchanged copy without replacing an existing original."""
    if cancelled.is_set():
        raise ProcessingCancelled()
    folder = destination / ORIGINALS_FOLDER
    folder.mkdir(exist_ok=True)
    matching_stems = [
        path for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        and path.stem.casefold() == source.stem.casefold()
    ]
    if any(path.name.casefold() != source.name.casefold() for path in matching_stems):
        raise ValueError(
            f"Zu „{source.stem}“ existiert bereits ein anderes Originalbild. "
            "Es wurde nichts überschrieben."
        )
    matches = [path for path in folder.iterdir() if path.name.casefold() == source.name.casefold()]
    if len(matches) > 1:
        raise ValueError(f"Mehrere Originaldateien heißen „{source.name}“.")
    if matches:
        if matches[0].is_file():
            if os.path.samefile(source, matches[0]):
                raise ValueError(
                    f"„{source.name}“ ist bereits die Datei im Originale-Ordner; "
                    "es wurde keine unabhängige Kopie erstellt."
                )
            initial = source.stat()
            identical = _same_contents(source, matches[0])
            after = source.stat()
            if initial.st_size != after.st_size or initial.st_mtime_ns != after.st_mtime_ns:
                raise ValueError(f"Die Quelldatei „{source.name}“ wurde beim Vergleichen verändert.")
            if identical:
                return matches[0]
        raise ValueError(
            f"Die Originalkopie „{matches[0].name}“ existiert bereits mit anderem Inhalt. "
            "Sie wurde nicht überschrieben."
        )
    initial = source.stat()
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".paperbw-original-", suffix=".tmp", dir=folder, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, temporary, length=1024 * 1024)
        shutil.copystat(source, temporary_path)
        after = source.stat()
        if (
            initial.st_size != after.st_size
            or initial.st_mtime_ns != after.st_mtime_ns
            or not _same_contents(source, temporary_path)
        ):
            raise ValueError(f"Die Quelldatei „{source.name}“ wurde beim Kopieren verändert.")
        if cancelled.is_set():
            raise ProcessingCancelled()
        target = folder / source.name
        rename_without_overwrite(temporary_path, target)
        temporary_path = None
        return target
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def find_original(pdf: Path) -> Path | None:
    if pdf.suffix.lower() != ".pdf":
        return None
    folder = pdf.parent / ORIGINALS_FOLDER
    if not folder.exists():
        return None
    if not folder.is_dir():
        raise ValueError(f"„{ORIGINALS_FOLDER}“ ist kein Ordner.")
    matches = [
        path for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        and path.stem.casefold() == pdf.stem.casefold()
    ]
    if len(matches) > 1:
        raise ValueError(
            f"Zu „{pdf.name}“ wurden mehrere Originalbilder gefunden. "
            "Bitte den Konflikt im Originale-Ordner auflösen."
        )
    return matches[0] if matches else None


def check_rename_target(source: Path, target: Path) -> None:
    for existing in target.parent.iterdir():
        if existing.name.casefold() == target.name.casefold() and existing != source:
            raise FileExistsError(f"„{target.name}“ existiert bereits.")


def rename_without_overwrite(source: Path, target: Path) -> None:
    """Rename in one directory, never replacing an unrelated file."""
    check_rename_target(source, target)
    if os.name == "nt" or os.path.normcase(str(source)) == os.path.normcase(str(target)):
        os.rename(source, target)
    else:
        os.link(source, target)
        try:
            source.unlink()
        except OSError:
            target.unlink()
            raise


def rename_with_original(
    source: Path, target: Path, original: Path | None, original_target: Path | None
) -> None:
    check_rename_target(source, target)
    if original is not None and original_target is not None:
        check_rename_target(original, original_target)
        rename_without_overwrite(original, original_target)
    try:
        rename_without_overwrite(source, target)
    except OSError as error:
        if original is not None and original_target is not None:
            try:
                rename_without_overwrite(original_target, original)
            except OSError as rollback_error:
                raise OSError(
                    f"{error}\nDas Originalbild konnte nicht zurückbenannt werden: "
                    f"{rollback_error}\nBitte „{original_target}“ manuell prüfen."
                ) from error
        raise
