import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
import pypdfium2 as pdfium
from pypdf import PdfReader, PdfWriter
from pypdf._page import PageObject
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
    def render_page(path: Path, index: int = 0) -> np.ndarray:
        document = pdfium.PdfDocument(str(path))
        try:
            page = document[index]
            try:
                return np.asarray(page.render().to_pil().convert("RGB")).copy()
            finally:
                page.close()
        finally:
            document.close()

    @classmethod
    def make_mixed_pdf(
        cls, path: Path, image_pages: int = 1, blank_first: bool = False
    ) -> None:
        cls.make_pdf(path, "existing text")
        reader = PdfReader(BytesIO(path.read_bytes()))
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        first_page = writer.pages[0]
        content = DecodedStreamObject()
        content.set_data(first_page.get_contents().get_data().replace(b"3 Tr", b"0 Tr"))
        first_page[NameObject("/Contents")] = writer._add_object(content)
        for index in range(image_pages):
            page = writer.add_blank_page(width=120, height=80)
            if index == 0:
                page[NameObject("/Rotate")] = NumberObject(90)
            if not (blank_first and index == 0):
                content = DecodedStreamObject()
                content.set_data(b"0.2 0.4 0.8 rg 10 15 70 35 re f")
                page[NameObject("/Contents")] = writer._add_object(content)
        with path.open("wb") as stream:
            writer.write(stream)

    @staticmethod
    def empty_ocr_pdf(image: Image.Image, extension: str, lang: str) -> bytes:
        writer = PdfWriter()
        writer.add_blank_page(width=120, height=80)
        output = BytesIO()
        writer.write(output)
        return output.getvalue()

    def test_ocr_adds_searchable_layer_without_changing_page_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scan.pdf"
            self.make_pdf(path)
            original_appearance = self.render_page(path)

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
                self.render_page(path), original_appearance
            )
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])

    def test_existing_text_skips_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "searchable.pdf"
            self.make_pdf(path, "already searchable")
            reader = PdfReader(BytesIO(path.read_bytes()))
            writer = PdfWriter()
            writer.append(reader)
            writer.add_page(reader.pages[0])
            with path.open("wb") as stream:
                writer.write(stream)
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
            original_appearance = self.render_page(path)

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.fake_ocr_pdf,
            ):
                result = add_searchable_text(path)

            self.assertEqual(result, OCR_COMPLETED)
            np.testing.assert_array_equal(
                self.render_page(path), original_appearance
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

    def test_mixed_pdf_only_ocr_missing_text_and_preserves_appearance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.pdf"
            self.make_mixed_pdf(path)
            appearances = [self.render_page(path, index) for index in range(2)]

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.fake_ocr_pdf,
            ) as recognize:
                result = add_searchable_text(path)

            self.assertEqual(result, OCR_COMPLETED)
            recognize.assert_called_once()
            pages = PdfReader(path).pages
            self.assertEqual(len(pages), 2)
            self.assertEqual(pages[0].extract_text().strip(), "existing text")
            self.assertIn("recognized text", pages[1].extract_text())
            for index, appearance in enumerate(appearances):
                np.testing.assert_array_equal(self.render_page(path, index), appearance)

    def test_mixed_pdf_ocr_error_after_success_preserves_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.pdf"
            self.make_mixed_pdf(path, image_pages=2)
            original = path.read_bytes()

            def recognize(image, extension, lang):
                if recognize.calls:
                    raise RuntimeError("Tesseract failed")
                recognize.calls += 1
                return self.fake_ocr_pdf(image, extension, lang)

            recognize.calls = 0
            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=recognize,
            ) as mock_recognize:
                with self.assertRaisesRegex(RuntimeError, "Tesseract failed"):
                    add_searchable_text(path)

            self.assertEqual(mock_recognize.call_count, 2)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])

    def test_empty_ocr_page_does_not_prevent_other_pages_becoming_searchable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.pdf"
            self.make_mixed_pdf(path, image_pages=2, blank_first=True)
            original_appearance = self.render_page(path, 1)

            def recognize(image, extension, lang):
                if recognize.calls == 0:
                    recognize.calls += 1
                    return self.empty_ocr_pdf(image, extension, lang)
                return self.fake_ocr_pdf(image, extension, lang)

            recognize.calls = 0
            with patch("ocr.pytesseract.image_to_pdf_or_hocr", side_effect=recognize):
                result = add_searchable_text(path)

            self.assertEqual(result, OCR_COMPLETED)
            pages = PdfReader(path).pages
            self.assertEqual(pages[0].extract_text().strip(), "existing text")
            self.assertFalse(pages[1].extract_text().strip())
            self.assertIn("recognized text", pages[2].extract_text())
            np.testing.assert_array_equal(self.render_page(path, 1), original_appearance)

    def test_no_new_text_in_mixed_pdf_is_not_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.pdf"
            self.make_mixed_pdf(path, blank_first=True)
            original = path.read_bytes()

            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.empty_ocr_pdf,
            ) as recognize:
                with self.assertRaisesRegex(ValueError, "kein Text"):
                    add_searchable_text(path)

            recognize.assert_called_once()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])

    def test_validation_requires_text_on_each_recognized_page(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.pdf"
            self.make_mixed_pdf(path, image_pages=2)
            original = path.read_bytes()

            merge_page = PageObject.merge_transformed_page

            def merge_only_first(*args, **kwargs):
                merge_only_first.calls += 1
                if merge_only_first.calls == 1:
                    return merge_page(*args, **kwargs)

            merge_only_first.calls = 0
            with patch(
                "ocr.pytesseract.image_to_pdf_or_hocr",
                side_effect=self.fake_ocr_pdf,
            ), patch.object(
                PageObject, "merge_transformed_page",
                autospec=True, side_effect=merge_only_first,
            ):
                with self.assertRaisesRegex(ValueError, "keine gültige Textebene"):
                    add_searchable_text(path)

            self.assertEqual(merge_only_first.calls, 2)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob(".paperbw-ocr-*")), [])


if __name__ == "__main__":
    unittest.main()
