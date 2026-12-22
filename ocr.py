"""Add a searchable text layer to scanned PDF files."""

import logging
import os
import shutil
import stat
import tempfile
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
import pytesseract
from PIL import Image
from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import ContentStream, DecodedStreamObject, NameObject

from pdfium_lock import pdfium_lock

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

TEXT_ALREADY_PRESENT = "text_already_present"
OCR_COMPLETED = "ocr_completed"


def _configure_tesseract() -> None:
    if shutil.which("tesseract"):
        return
    candidates = []
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            candidates.append(Path(root) / "Tesseract-OCR" / "tesseract.exe")
            if variable == "LOCALAPPDATA":
                candidates[-1] = (
                    Path(root) / "Programs" / "Tesseract-OCR" / "tesseract.exe"
                )
    for candidate in candidates:
        if candidate.is_file():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            return


_configure_tesseract()


def has_extractable_text(path: Path) -> bool:
    with path.open("rb") as source:
        reader = PdfReader(source, strict=False)
        return _reader_has_extractable_text(reader)


def _reader_has_extractable_text(reader: PdfReader) -> bool:
    return any((page.extract_text() or "").strip() for page in reader.pages)


def _remove_images(page, reader: PdfReader) -> None:
    resources = page.get("/Resources")
    if resources is None:
        return
    resources = resources.get_object()
    xobjects = resources.get("/XObject")
    if xobjects is None:
        return
    xobjects = xobjects.get_object()
    image_names = {
        name for name, reference in xobjects.items()
        if reference.get_object().get("/Subtype") == "/Image"
    }
    if not image_names:
        return

    content = ContentStream(page.get_contents(), reader)
    content.operations = [
        (operands, operator)
        for operands, operator in content.operations
        if not (
            operator == b"Do" and operands and operands[0] in image_names
        )
    ]
    image_free_content = DecodedStreamObject()
    image_free_content.set_data(content.get_data())
    page[NameObject("/Contents")] = image_free_content
    for name in image_names:
        del xobjects[name]


def _render_for_ocr(page) -> Image.Image:
    width, height = page.get_size()
    if width <= 0 or height <= 0:
        raise ValueError("Eine PDF-Seite hat keine gültige Größe.")
    scale = 300 / 72
    maximum_pixels = 40_000_000
    if width * height * scale * scale > maximum_pixels:
        scale = (maximum_pixels / (width * height)) ** 0.5
    rendered = page.render(scale=scale).to_pil().convert("RGB")
    rendered.info["dpi"] = (scale * 72, scale * 72)
    return rendered


def add_searchable_text(path: Path) -> str:
    """OCR textless pages and replace the PDF only after validating new text.

    Pages with no OCR result remain untouched. If none yields text, fail
    rather than reporting success based on text that was already present.
    """
    if path.is_symlink():
        raise ValueError("Verknüpfungen werden aus Sicherheitsgründen nicht verändert.")
    initial_stat = path.stat()
    initial_identity = (
        initial_stat.st_dev, initial_stat.st_ino,
        initial_stat.st_size, initial_stat.st_mtime_ns,
    )
    temporary_path = None

    try:
        with path.open("rb") as source:
            reader = PdfReader(source, strict=False)
            if reader.is_encrypted:
                raise ValueError("Verschlüsselte PDFs können nicht bearbeitet werden.")
            if not reader.pages:
                raise ValueError("Das PDF enthält keine Seiten.")
            original_text = [
                page.extract_text() or "" for page in reader.pages
            ]
            if all(text.strip() for text in original_text):
                return TEXT_ALREADY_PRESENT

            with pdfium_lock:
                pdf_document = pdfium.PdfDocument(str(path))
            try:
                with pdfium_lock:
                    page_count = len(pdf_document)
                if page_count != len(reader.pages):
                    raise ValueError("Die PDF-Seiten konnten nicht vollständig gelesen werden.")
                writer = PdfWriter()
                writer.clone_document_from_reader(reader)
                recognized_pages = []

                for index, original_page in enumerate(writer.pages):
                    if original_text[index].strip():
                        continue
                    with pdfium_lock:
                        rendered_page = pdf_document[index]
                        try:
                            image = _render_for_ocr(rendered_page)
                        finally:
                            rendered_page.close()
                    try:
                        overlay_data = pytesseract.image_to_pdf_or_hocr(
                            image, extension="pdf", lang="deu+eng"
                        )
                    finally:
                        image.close()

                    overlay_reader = PdfReader(BytesIO(overlay_data), strict=False)
                    if not overlay_reader.pages:
                        raise ValueError("Die OCR lieferte kein gültiges Ergebnis.")
                    overlay_page = overlay_reader.pages[0]
                    if not (overlay_page.extract_text() or "").strip():
                        continue
                    _remove_images(overlay_page, overlay_reader)

                    original_page.transfer_rotation_to_content()
                    original_box = original_page.cropbox
                    overlay_box = overlay_page.mediabox
                    overlay_width = float(overlay_box.width)
                    overlay_height = float(overlay_box.height)
                    if overlay_width <= 0 or overlay_height <= 0:
                        raise ValueError("Die OCR-Seite hat keine gültige Größe.")
                    transformation = (
                        Transformation()
                        .scale(
                            float(original_box.width) / overlay_width,
                            float(original_box.height) / overlay_height,
                        )
                        .translate(float(original_box.left), float(original_box.bottom))
                    )
                    original_page.merge_transformed_page(
                        overlay_page, transformation, over=True
                    )
                    recognized_pages.append(index)
            finally:
                with pdfium_lock:
                    pdf_document.close()

            if not recognized_pages:
                raise ValueError("Es konnte kein Text in der PDF-Datei erkannt werden.")

            with tempfile.NamedTemporaryFile(
                prefix=".paperbw-ocr-", suffix=".tmp",
                dir=path.parent, delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                writer.write(temporary)
                temporary.flush()
                os.fsync(temporary.fileno())

        current_stat = path.stat()
        current_identity = (
            current_stat.st_dev, current_stat.st_ino,
            current_stat.st_size, current_stat.st_mtime_ns,
        )
        if current_identity != initial_identity:
            raise ValueError("Die Datei wurde während der Texterkennung verändert.")

        validated = PdfReader(str(temporary_path), strict=False)
        if len(validated.pages) != len(original_text) or any(
            not (validated.pages[index].extract_text() or "").strip()
            for index in recognized_pages
        ) or any(
            (validated.pages[index].extract_text() or "") != text
            for index, text in enumerate(original_text) if text.strip()
        ):
            raise ValueError("Die erzeugte PDF-Datei enthält keine gültige Textebene.")

        os.chmod(temporary_path, stat.S_IMODE(initial_stat.st_mode))
        os.replace(temporary_path, path)
        temporary_path = None
        return OCR_COMPLETED
    except Exception:
        logger.exception("Could not add OCR text to %s", path)
        raise
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
