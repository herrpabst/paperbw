"""Validation and sequential document processing."""

import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Callable

from PIL import UnidentifiedImageError
from pypdf import PdfReader

from image_processing import SUPPORTED_EXTENSIONS, load_image, process_image
from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT, add_searchable_text, has_extractable_text
from pdf_output import ProcessingCancelled, save_pdf
from progress_store import ProgressStore


logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


@dataclass
class BatchResult:
    succeeded: int
    failed: int
    cancelled: bool
    errors: list[str]
    resumed: int = 0
    ocr_succeeded: int = 0
    ocr_skipped: int = 0
    ocr_failed: int = 0
    ocr_success_files: list[str] = field(default_factory=list)
    ocr_skipped_files: list[str] = field(default_factory=list)
    ocr_errors: list[str] = field(default_factory=list)


def list_source_images(source: Path) -> list[Path]:
    if not source.is_dir():
        raise ValueError("Der Quellordner ist ungültig oder nicht erreichbar.")
    return sorted(
        (path for path in source.iterdir()
         if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=lambda path: path.name.casefold(),
    )


def validate_folders(
    source: Path, destination: Path, allow_existing: bool = False,
    images: list[Path] | None = None,
) -> list[Path]:
    if not source.is_dir():
        raise ValueError("Der Quellordner ist ungültig oder nicht erreichbar.")
    if not destination.is_dir():
        raise ValueError("Der Zielordner ist ungültig oder nicht erreichbar.")
    if os.path.samefile(source, destination):
        raise ValueError("Quellordner und Zielordner müssen unterschiedlich sein.")

    selected_images = list_source_images(source) if images is None else list(images)
    if not selected_images:
        raise ValueError("Im Quellordner wurden keine unterstützten Bilder gefunden.")

    existing = {path.name.casefold() for path in destination.iterdir()}
    planned: set[str] = set()
    for path in selected_images:
        output_name = f"{path.stem}.pdf"
        key = output_name.casefold()
        if (key in existing and not allow_existing) or key in planned:
            raise ValueError(
                f"Namenskonflikt: „{output_name}“ ist bereits vorhanden "
                "oder würde mehrfach erzeugt. Es wurde nichts überschrieben."
            )
        planned.add(key)
    return selected_images


def is_valid_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            reader = PdfReader(stream, strict=False)
            return bool(reader.pages)
    except Exception:
        return False


def describe_error(error: Exception) -> str:
    if isinstance(error, FileExistsError):
        return "Eine Datei oder ein Ordner existiert bereits; es wurde nichts überschrieben."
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
    store: ProgressStore | None = None,
    source: Path | None = None,
    resume: bool = False,
    deskew: bool = False,
    levels: int = 2,
    ocr: bool = False,
) -> BatchResult:
    succeeded = 0
    resumed = 0
    errors: list[str] = []
    ocr_succeeded = 0
    ocr_skipped = 0
    ocr_failed = 0
    ocr_success_files: list[str] = []
    ocr_skipped_files: list[str] = []
    ocr_errors: list[str] = []
    run = (
        store.get_run("processing", source, destination)
        if store is not None and source is not None
        else None
    )
    records = run["items"] if run else {}
    for index, path in enumerate(images, start=1):
        if cancelled.is_set():
            break
        progress(index, len(images), path.name)
        output = destination / f"{path.stem}.pdf"
        try:
            source_stat = path.stat()
        except OSError as error:
            message = describe_error(error)
            logger.exception("Could not read source metadata for %s", path)
            errors.append(f"{path.name}: {message}")
            if store is not None and source is not None:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    0, 0, "failed", error=message, output_name=output.name,
                )
            continue
        record = records.get(path.name)
        source_matches = record is not None and (
            record["file_size"] == source_stat.st_size
            and record["modified_ns"] == source_stat.st_mtime_ns
        )
        output_matches_record = False
        if record is not None and record["output_name"] == output.name:
            try:
                output_stat = output.stat()
                output_matches_record = (
                    record["output_size"] == output_stat.st_size
                    and record["output_modified_ns"] == output_stat.st_mtime_ns
                )
            except OSError:
                pass
        completed = (
            resume
            and source_matches
            and record["status"] == "succeeded"
            and output_matches_record
            and is_valid_pdf(output)
        )
        if completed and ocr:
            try:
                completed = has_extractable_text(output)
            except Exception:
                logger.exception("Could not verify OCR text in %s", output)
                completed = False
        owned_output = (
            record is not None
            and record["status"] == "succeeded"
            and output_matches_record
        )
        previous_output_retained = owned_output and output.exists()
        if output.exists() and not owned_output:
            message = describe_error(FileExistsError(output.name))
            errors.append(f"{path.name}: {message}")
            if store is not None and source is not None and not previous_output_retained:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    source_stat.st_size, source_stat.st_mtime_ns, "failed",
                    error=message, output_name=output.name,
                )
            continue
        try:
            if completed:
                resumed += 1
                if ocr:
                    ocr_skipped += 1
                    ocr_skipped_files.append(output.name)
                continue
            rgb = load_image(path)
            if cancelled.is_set():
                if store is not None and source is not None:
                    store.put_item(
                        "processing", source, destination, path.name, path.name,
                        source_stat.st_size, source_stat.st_mtime_ns, "pending",
                        output_name=output.name,
                    )
                break
            processed = process_image(rgb, threshold, levels=levels, deskew=deskew)
            del rgb
            current_stat = path.stat()
            if (
                source_stat.st_size != current_stat.st_size
                or source_stat.st_mtime_ns != current_stat.st_mtime_ns
            ):
                raise ValueError("Die Quelldatei wurde während der Verarbeitung verändert.")
            if store is not None and source is not None and not previous_output_retained:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    source_stat.st_size, source_stat.st_mtime_ns, "processing",
                    output_name=output.name,
                )
            if previous_output_retained:
                with tempfile.TemporaryDirectory(
                    prefix=".paperbw-reprocess-", dir=destination
                ) as directory:
                    replacement = Path(directory) / output.name
                    save_pdf(processed, replacement, cancelled, grayscale=levels > 2)
                    if cancelled.is_set():
                        raise ProcessingCancelled()
                    current_output = output.stat()
                    if (
                        output.is_symlink()
                        or current_output.st_size != record["output_size"]
                        or current_output.st_mtime_ns != record["output_modified_ns"]
                    ):
                        raise ValueError("Die vorhandene PDF-Datei wurde während der Verarbeitung verändert.")
                    os.replace(replacement, output)
                previous_output_retained = False
            else:
                save_pdf(processed, output, cancelled, grayscale=levels > 2)
            del processed
            if ocr and not cancelled.is_set():
                try:
                    ocr_result = add_searchable_text(output)
                    if ocr_result == OCR_COMPLETED:
                        ocr_succeeded += 1
                        ocr_success_files.append(output.name)
                    elif ocr_result == TEXT_ALREADY_PRESENT:
                        ocr_skipped += 1
                        ocr_skipped_files.append(output.name)
                    else:
                        raise ValueError(f"Unbekanntes OCR-Ergebnis: {ocr_result}")
                except Exception as error:
                    message = describe_error(error)
                    logger.exception("OCR failed for %s", output)
                    ocr_failed += 1
                    ocr_errors.append(f"{path.name}: {message}")
            output_stat = output.stat()
            if store is not None and source is not None:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    source_stat.st_size, source_stat.st_mtime_ns, "succeeded",
                    output_name=output.name,
                    output_size=output_stat.st_size,
                    output_modified_ns=output_stat.st_mtime_ns,
                )
            succeeded += 1
        except ProcessingCancelled:
            if store is not None and source is not None and not previous_output_retained:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    source_stat.st_size, source_stat.st_mtime_ns, "pending",
                    output_name=output.name,
                )
            break
        except Exception as error:
            message = describe_error(error)
            logger.exception("Image processing failed for %s", path)
            errors.append(f"{path.name}: {message}")
            if store is not None and source is not None and not previous_output_retained:
                store.put_item(
                    "processing", source, destination, path.name, path.name,
                    source_stat.st_size, source_stat.st_mtime_ns, "failed",
                    error=message, output_name=output.name,
                )
    return BatchResult(
        succeeded, len(errors), cancelled.is_set(), errors, resumed,
        ocr_succeeded, ocr_skipped, ocr_failed, ocr_success_files,
        ocr_skipped_files, ocr_errors,
    )
