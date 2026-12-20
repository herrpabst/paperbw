"""Write each processed document as a single grayscale or monochrome PDF."""

import os
import tempfile
from pathlib import Path
from threading import Event

import numpy as np
from PIL import Image, features
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject


class ProcessingCancelled(Exception):
    pass


def save_pdf(
    pixels: np.ndarray, destination: Path, cancelled: Event, grayscale: bool = False
) -> None:
    """Publish a complete PDF without replacing an existing file."""
    if cancelled.is_set():
        raise ProcessingCancelled()
    if not grayscale and not features.check("libtiff"):
        raise RuntimeError("Die benötigte TIFF-Unterstützung für Schwarz-Weiß-PDFs fehlt.")

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".paperbw-", suffix=".tmp", dir=destination.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            if grayscale:
                height, width = pixels.shape
                writer = PdfWriter()
                page_width, page_height = width * 72 / 300, height * 72 / 300
                page = writer.add_blank_page(width=page_width, height=page_height)
                image = DecodedStreamObject()
                image.set_data(np.ascontiguousarray(pixels, dtype=np.uint8).tobytes())
                image.update({
                    NameObject("/Type"): NameObject("/XObject"),
                    NameObject("/Subtype"): NameObject("/Image"),
                    NameObject("/Width"): NumberObject(width),
                    NameObject("/Height"): NumberObject(height),
                    NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                    NameObject("/BitsPerComponent"): NumberObject(8),
                })
                image_ref = writer._add_object(image.flate_encode())
                page[NameObject("/Resources")] = DictionaryObject({
                    NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): image_ref})
                })
                contents = DecodedStreamObject()
                contents.set_data(
                    f"q {page_width:.8f} 0 0 {page_height:.8f} 0 0 cm /Im0 Do Q".encode("ascii")
                )
                page[NameObject("/Contents")] = writer._add_object(contents)
                writer.write(temporary)
            else:
                image = Image.fromarray(pixels).convert("1", dither=Image.Dither.NONE)
                image.save(temporary, format="PDF", resolution=300.0)

        if cancelled.is_set():
            raise ProcessingCancelled()

        if os.name == "nt":
            # Windows rename fails if the destination already exists.
            os.rename(temporary_path, destination)
        else:
            # A hard link provides the same atomic no-overwrite guarantee.
            os.link(temporary_path, destination)
            temporary_path.unlink()
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
