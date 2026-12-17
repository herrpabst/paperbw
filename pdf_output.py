"""Write each processed document as a single, monochrome PDF."""

import os
import tempfile
from pathlib import Path
from threading import Event

import numpy as np
from PIL import Image, features


class ProcessingCancelled(Exception):
    pass


def save_pdf(binary: np.ndarray, destination: Path, cancelled: Event) -> None:
    """Publish a complete PDF without replacing an existing file."""
    if cancelled.is_set():
        raise ProcessingCancelled()
    if not features.check("libtiff"):
        raise RuntimeError("Die benötigte TIFF-Unterstützung für Schwarz-Weiß-PDFs fehlt.")

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".paperbw-", suffix=".tmp", dir=destination.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            image = Image.fromarray(binary).convert("1", dither=Image.Dither.NONE)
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
