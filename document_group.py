"""Merge image files and existing PDF pages into a new PDF document."""

import os
import tempfile
from io import BytesIO
from pathlib import Path
from threading import Event

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter


class GroupCancelled(Exception):
    pass


def build_document(sources: list[Path], destination: Path, cancelled: Event) -> None:
    if not sources:
        raise ValueError("Das Dokument enthält keine Seiten.")
    if destination.exists():
        raise FileExistsError(f"Die Datei „{destination.name}“ existiert bereits.")

    writer = PdfWriter()
    open_streams = []
    image_buffers = []
    temporary_path = None
    try:
        for source in sources:
            if cancelled.is_set():
                raise GroupCancelled()
            if source.suffix.lower() == ".pdf":
                stream = source.open("rb")
                open_streams.append(stream)
                reader = PdfReader(stream, strict=False)
                if not reader.pages:
                    raise ValueError(f"Das PDF enthält keine lesbaren Seiten: {source.name}")
            else:
                buffer = BytesIO()
                image_buffers.append(buffer)
                with Image.open(source) as opened:
                    opened.seek(0)
                    image = ImageOps.exif_transpose(opened)
                    if "A" in image.getbands() or "transparency" in image.info:
                        rgba = image.convert("RGBA")
                        flattened = Image.new("RGB", image.size, "white")
                        flattened.paste(rgba, mask=rgba.getchannel("A"))
                        image = flattened
                    else:
                        image = image.convert("RGB")
                    image.save(buffer, format="PDF", resolution=300.0)
                buffer.seek(0)
                reader = PdfReader(buffer, strict=False)
            writer.append(reader, import_outline=False)

        if cancelled.is_set():
            raise GroupCancelled()
        with tempfile.NamedTemporaryFile(
            prefix=".paperbw-group-", suffix=".tmp", dir=destination.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            writer.write(temporary)
            temporary.flush()
            os.fsync(temporary.fileno())

        if cancelled.is_set():
            raise GroupCancelled()
        if os.name == "nt":
            os.rename(temporary_path, destination)
        else:
            os.link(temporary_path, destination)
            temporary_path.unlink()
        temporary_path = None
    finally:
        for stream in open_streams:
            stream.close()
        for buffer in image_buffers:
            buffer.close()
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
