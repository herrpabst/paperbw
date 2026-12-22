"""Independent, transactional export of an ordered document workspace.

``PageSpec`` selects a zero-based PDF page or image frame; rotations are clockwise
integer multiples of 90 degrees (including negative values). PDF pages retain
their content and text, even with ``enhance=True``; enhancement applies to images.
Images are embedded as losslessly compressed RGB data after EXIF/alpha handling.

``export_document`` returns an OCR status constant, or "" when OCR is disabled.
It raises ``WorkspaceCancelled`` at checkpoints before/after progress callbacks,
page loading/processing, PDF writing, OCR, and immediately before publication.
Callbacks receive (one_based_page_index, page_count, source_filename) once before
each selected page, with counters local to this export invocation. They run
synchronously and must not manipulate pipeline-owned temporary files. Callback exceptions
propagate, like processing errors, without publishing an output.
Source changes raise ``SourceChangedError``; collisions raise ``FileExistsError``.
OCR is local, synchronous, and cannot be interrupted inside the OCR helper.
"""

import os
import stat
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Event
from typing import Callable

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from image_processing import SUPPORTED_EXTENSIONS, load_image, process_image
from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT, add_searchable_text
from pdf_output import ProcessingCancelled, save_pdf


@dataclass(frozen=True)
class PageSpec:
    path: Path
    page_index: int = 0
    rotation: int = 0


@dataclass(frozen=True)
class ExportOptions:
    enhance: bool = False
    threshold: int = 160
    levels: int = 2
    deskew: bool = False
    ocr: bool = False


class SourceChangedError(ValueError):
    """A source was replaced, removed, or modified during export."""


class WorkspaceCancelled(ProcessingCancelled):
    """Public cancellation signal for workspace exports, distinct from failures."""


def _identity(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev, metadata.st_ino, metadata.st_size,
        metadata.st_mtime_ns, metadata.st_ctime_ns,
    )


def _check_sources(sources: dict[Path, tuple[int, ...]]) -> None:
    for path, expected in sources.items():
        try:
            current = _identity(path.stat())
        except OSError as error:
            raise SourceChangedError(f"Quelldatei nicht mehr verfügbar: {path.name}") from error
        if current != expected:
            raise SourceChangedError(f"Quelldatei wurde verändert: {path.name}")


def _check_cancelled(cancelled: Event) -> None:
    if cancelled.is_set():
        raise WorkspaceCancelled()


def _rgb_frame(path: Path, index: int, stack: ExitStack) -> Image.Image:
    opened = stack.enter_context(Image.open(path))
    try:
        opened.seek(index)
    except EOFError as error:
        raise ValueError(f"Ungültiger Bildindex {index}: {path.name}") from error
    oriented = ImageOps.exif_transpose(opened)
    stack.callback(oriented.close)
    if "A" in oriented.getbands() or "transparency" in oriented.info:
        rgba = oriented.convert("RGBA")
        stack.callback(rgba.close)
        alpha = rgba.getchannel("A")
        stack.callback(alpha.close)
        rgb = Image.new("RGB", oriented.size, "white")
        stack.callback(rgb.close)
        rgb.paste(rgba, mask=alpha)
    else:
        rgb = oriented.convert("RGB")
        stack.callback(rgb.close)
    return rgb


def _write_rgb_page(image: Image.Image, output: BytesIO) -> None:
    width, height = image.size
    page_width, page_height = width * 72 / 300, height * 72 / 300
    with PdfWriter() as writer:
        page = writer.add_blank_page(width=page_width, height=page_height)
        bitmap = DecodedStreamObject()
        bitmap.set_data(image.tobytes())
        bitmap.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        })
        image_ref = writer._add_object(bitmap.flate_encode())
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): image_ref})
        })
        contents = DecodedStreamObject()
        contents.set_data(
            f"q {page_width:.8f} 0 0 {page_height:.8f} 0 0 cm /Im0 Do Q".encode("ascii")
        )
        page[NameObject("/Contents")] = writer._add_object(contents)
        writer.write(output)
    output.seek(0)


def export_document(
    pages: list[PageSpec],
    destination: Path,
    options: ExportOptions,
    cancelled: Event,
    progress: Callable[[int, int, str], None],
) -> str:
    """Publish a new PDF atomically, never overwriting an existing directory entry.

    The destination directory must exist. All scratch files live in a private
    directory beside the destination, on the same filesystem. Only owned scratch
    files are cleaned up; sources and pre-existing targets are never written.
    Source identity, size and nanosecond modification/change times are checked
    throughout export, including after OCR and the final progress callback.
    ``threshold`` (0..255) and ``levels`` (2..256) must always be valid integers.
    """
    _check_cancelled(cancelled)
    selected = list(pages)
    if not selected:
        raise ValueError("Das Dokument enthält keine Seiten.")
    for value, lower, upper, name in (
        (options.threshold, 0, 255, "Schwellenwert"),
        (options.levels, 2, 256, "Graustufen"),
    ):
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(f"{name} muss eine ganze Zahl zwischen {lower} und {upper} sein.")

    destination = Path(destination).absolute()
    if os.path.lexists(destination):
        raise FileExistsError(f"Die Datei „{destination.name}“ existiert bereits.")
    if not destination.parent.is_dir():
        raise ValueError("Der Zielordner existiert nicht.")

    sources: dict[Path, tuple[int, ...]] = {}
    normalized = []
    for spec in selected:
        if type(spec.page_index) is not int or spec.page_index < 0:
            raise ValueError("Seitenindizes müssen nichtnegative ganze Zahlen sein.")
        if type(spec.rotation) is not int or spec.rotation % 90:
            raise ValueError("Drehungen müssen ganzzahlige Vielfache von 90 Grad sein.")
        path = Path(spec.path).absolute()
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS | {".pdf"}:
            raise ValueError(f"Nicht unterstützte Quelldatei: {path.name}")
        if path not in sources:
            metadata = path.stat()
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError(f"Keine reguläre Quelldatei: {path.name}")
            sources[path] = _identity(metadata)
        normalized.append(PageSpec(path, spec.page_index, spec.rotation % 360))

    def checkpoint() -> None:
        _check_cancelled(cancelled)
        _check_sources(sources)

    checkpoint()
    status = ""
    with tempfile.TemporaryDirectory(
        prefix=".paperbw-workspace-", dir=destination.parent
    ) as directory, ExitStack() as stack:
        scratch = Path(directory)
        writer = PdfWriter()
        stack.callback(writer.close)
        readers: dict[Path, PdfReader] = {}
        for step, spec in enumerate(normalized, 1):
            checkpoint()
            progress(step, len(normalized), spec.path.name)
            checkpoint()
            if spec.path.suffix.lower() == ".pdf":
                if spec.path not in readers:
                    stream = stack.enter_context(spec.path.open("rb"))
                    # Windows stat/fstat can report different ctime semantics.
                    if _identity(os.fstat(stream.fileno()))[:4] != sources[spec.path][:4]:
                        raise SourceChangedError(f"Quelldatei wurde verändert: {spec.path.name}")
                    reader = PdfReader(stream, strict=False)
                    if reader.is_encrypted:
                        raise ValueError("Verschlüsselte PDFs können nicht bearbeitet werden.")
                    readers[spec.path] = reader
                reader = readers[spec.path]
                if spec.page_index >= len(reader.pages):
                    raise ValueError(f"Ungültiger PDF-Seitenindex: {spec.page_index}")
                page = writer.add_page(reader.pages[spec.page_index])
            else:
                buffer = stack.enter_context(BytesIO())
                with ExitStack() as images:
                    image = _rgb_frame(spec.path, spec.page_index, images)
                    _check_cancelled(cancelled)
                    if options.enhance:
                        if spec.page_index == 0:
                            rgb = load_image(spec.path)
                        else:
                            rgb = load_image(spec.path, spec.page_index)
                        _check_cancelled(cancelled)
                        pixels = process_image(
                            rgb, options.threshold, levels=options.levels,
                            deskew=options.deskew, deskew_strict=True,
                        )
                        _check_cancelled(cancelled)
                        processed_path = scratch / f"page-{step}.pdf"
                        try:
                            save_pdf(
                                pixels, processed_path, cancelled,
                                grayscale=options.levels > 2,
                            )
                        except ProcessingCancelled as error:
                            raise WorkspaceCancelled() from error
                        pdf_stream = stack.enter_context(processed_path.open("rb"))
                        image_reader = PdfReader(pdf_stream, strict=False)
                    else:
                        _write_rgb_page(image, buffer)
                        image_reader = PdfReader(buffer, strict=False)
                    _check_cancelled(cancelled)
                    page = writer.add_page(image_reader.pages[0])
            if spec.rotation:
                page.rotate(spec.rotation)
            checkpoint()

        final_path = scratch / "final.pdf"
        _check_cancelled(cancelled)
        with final_path.open("xb") as output:
            writer.write(output)
            output.flush()
            os.fsync(output.fileno())
        checkpoint()
        if options.ocr:
            _check_cancelled(cancelled)
            status = add_searchable_text(final_path)
            _check_cancelled(cancelled)
            if status not in (OCR_COMPLETED, TEXT_ALREADY_PRESENT):
                raise ValueError(f"Unbekanntes OCR-Ergebnis: {status}")
            checkpoint()

        with final_path.open("rb") as output:
            result = PdfReader(output, strict=False)
            if result.is_encrypted or len(result.pages) != len(normalized):
                raise ValueError("Die erzeugte PDF-Datei ist ungültig.")
        checkpoint()
        if os.name == "nt":
            # Unlike replace(), Windows rename never overwrites an existing entry.
            os.rename(final_path, destination)
        else:
            # Linking is atomic and exclusive, including for dangling symlinks.
            os.link(final_path, destination)
    return status
