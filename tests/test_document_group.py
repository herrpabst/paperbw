import tempfile
import unittest
from pathlib import Path
from threading import Event

from PIL import Image
from pypdf import PdfReader, PdfWriter

from document_group import GroupCancelled, build_document


class DocumentGroupTests(unittest.TestCase):
    def test_merges_pdf_pages_and_images_without_changing_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_pdf = root / "existing.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=120, height=240)
            writer.add_blank_page(width=300, height=150)
            with source_pdf.open("wb") as stream:
                writer.write(stream)
            image_path = root / "scan.png"
            Image.new("RGB", (80, 40), "white").save(image_path)
            originals = {path: path.read_bytes() for path in (source_pdf, image_path)}
            destination = root / "combined.pdf"

            build_document([source_pdf, image_path], destination, Event())

            pages = PdfReader(destination).pages
            self.assertEqual(len(pages), 3)
            self.assertEqual((float(pages[0].mediabox.width), float(pages[0].mediabox.height)), (120, 240))
            self.assertEqual((float(pages[1].mediabox.width), float(pages[1].mediabox.height)), (300, 150))
            self.assertNotEqual(
                (float(pages[1].mediabox.width), float(pages[1].mediabox.height)),
                (float(pages[2].mediabox.width), float(pages[2].mediabox.height)),
            )
            self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_existing_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scan.png"
            Image.new("RGB", (20, 20), "white").save(image)
            destination = root / "existing.pdf"
            destination.write_bytes(b"keep")

            with self.assertRaises(FileExistsError):
                build_document([image], destination, Event())

            self.assertEqual(destination.read_bytes(), b"keep")
            self.assertEqual(image.exists(), True)

    def test_cancel_does_not_remove_group_sources_or_publish_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "scan.png"
            Image.new("RGB", (20, 20), "white").save(image)
            cancelled = Event()
            cancelled.set()

            with self.assertRaises(GroupCancelled):
                build_document([image], root / "result.pdf", cancelled)

            self.assertTrue(image.is_file())
            self.assertFalse((root / "result.pdf").exists())
