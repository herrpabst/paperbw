import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject, NumberObject,
)

from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT, add_searchable_text


class OCRTests(unittest.TestCase):
    @staticmethod
    def make_pdf(path: Path, text: str = "", rotation: int = 0) -> None:
        writer = PdfWriter()
        page = writer.add_blank_page(width=120, height=80)
        if rotation:
            page[NameObject("/Rotate")] = NumberObject(rotation)
        if text:
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            })
            resources = DictionaryObject({
                NameObject("/Font"): DictionaryObject({
                    NameObject("/F1"): writer._add_object(font),
                }),
            })
            page[NameObject("/Resources")] = resources
            content = DecodedStreamObject()
            content.set_data(
                b"BT /F1 12 Tf 3 Tr 10 30 Td (" + text.encode("ascii") + b") Tj ET"
            )
            page[NameObject("/Contents")] = writer._add_object(content)
        with path.open("wb") as stream:
            writer.write(stream)

    @staticmethod
    def fake_ocr_pdf(image: Image.Image, extension: str, lang: str) -> bytes:
        dpi = image.info.get("dpi", (300, 300))[0]
        width = image.width * 72 / dpi
        height = image.height * 72 / dpi
        rgb = image.convert("RGB")
        writer = PdfWriter()
        page = writer.add_blank_page(width=width, height=height)
        image_stream = DecodedStreamObject()
        image_stream.set_data(np.asarray(rgb, dtype=np.uint8).tobytes())
        image_stream.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(rgb.width),
            NameObject("/Height"): NumberObject(rgb.height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        })
        image_reference = writer._add_object(image_stream)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({
                NameObject("/Im0"): image_reference,
            }),
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): writer._add_object(font),
            }),
        })
        content = DecodedStreamObject()
        content.set_data(
            f"q {width} 0 0 {height} 0 0 cm /Im0 Do Q\n".encode("ascii")
            + b"BT /F1 12 Tf 3 Tr 10 30 Td (recognized text) Tj ET"
        )
        page[NameObject("/Contents")] = writer._add_object(content)
        output = BytesIO()
        writer.write(output)
        rgb.close()
        return output.getvalue()

    @staticmethod
    def render_first_page(path: Path) -> np.ndarray:
        document = pdfium.PdfDocument(str(path))
        try:
            page = document[0]
            try:
                return np.asarray(page.render().to_pil().convert("RGB")).copy()
            finally:
                page.close()
        finally:
            document.close()

    def test_ocr_adds_searchable_layer_without_changing_page_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.pdf"
            self.make_pdf(path)
            original_appearance = self.render_first_page(path)

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.fake_ocr_pdf,
            ) as recognize:
                result = add_searchable_text(path)

            self.assertEqual(result, OCR_COMPLETED)
            recognize.assert_called_once()
            self.assertIsInstance(recognize.call_args.args[0], Image.Image)
            self.assertIn("recognized text", PdfReader(path).pages[0].extract_text())
            np.testing.assert_array_equal(
                self.render_first_page(path), original_appearance
            )
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])

    def test_existing_text_skips_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "searchable.pdf"
            self.make_pdf(path, "already searchable")
            original = path.read_bytes()

            with patch("ocr.pytesseract.image_to_pdf_or_hocr") as recognize:
                result = add_searchable_text(path)

            self.assertEqual(result, TEXT_ALREADY_PRESENT)
            recognize.assert_not_called()
            self.assertEqual(path.read_bytes(), original)

    def test_ocr_preserves_rotated_page_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rotated.pdf"
            self.make_pdf(path, rotation=90)
            original_appearance = self.render_first_page(path)

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.fake_ocr_pdf,
            ):
                result = add_searchable_text(path)

            self.assertEqual(result, OCR_COMPLETED)
            np.testing.assert_array_equal(
                self.render_first_page(path), original_appearance
            )
            self.assertIn("recognized text", PdfReader(path).pages[0].extract_text())

    def test_ocr_failure_leaves_original_file_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.pdf"
            self.make_pdf(path)
            original = path.read_bytes()

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=RuntimeError("Tesseract failed"),
            ):
                with self.assertRaisesRegex(RuntimeError, "Tesseract failed"):
                    add_searchable_text(path)

            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])


if __name__ == "__main__":
    unittest.main()
