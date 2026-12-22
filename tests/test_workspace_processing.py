import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import workspace_processing as workspace
from ocr import OCR_COMPLETED, TEXT_ALREADY_PRESENT
from pdf_output import ProcessingCancelled
from workspace_processing import (
    ExportOptions, PageSpec, SourceChangedError, WorkspaceCancelled, export_document,
)


class WorkspaceProcessingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix=".workspace-tests-", dir=".")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).absolute()
        self.target = self.root / "result.pdf"
        self.cancelled = Event()
        self.progress = []

    def image(self, name="scan.png", color="red", size=(80, 40)):
        path = self.root / name
        with Image.new("RGB", size, color) as image:
            image.save(path)
        return path

    def pdf(self):
        path = self.root / "source.pdf"
        with PdfWriter() as writer:
            for width in (100, 200, 300):
                writer.add_blank_page(width=width, height=400)
            writer.pages[1].rotate(90)
            with path.open("wb") as stream:
                writer.write(stream)
        return path

    def export(self, pages, options=None, progress=None):
        return export_document(
            pages, self.target, options or ExportOptions(), self.cancelled,
            progress or (lambda *values: self.progress.append(values)),
        )

    def assert_clean(self):
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob(".paperbw-*")))

    def test_selected_pdf_order_repeated_pages_and_rotation_preserve_sources(self):
        path = self.pdf()
        original = path.read_bytes()
        with patch.object(workspace, "load_image", side_effect=AssertionError("rasterized")):
            status = self.export([
                PageSpec(path, 2, 90), PageSpec(path, 0, -90),
                PageSpec(path, 1, 180), PageSpec(path, 2),
            ], ExportOptions(enhance=True))
        self.assertEqual(status, "")
        with self.target.open("rb") as stream:
            pages = PdfReader(stream).pages
            self.assertEqual([float(p.mediabox.width) for p in pages], [300, 100, 200, 300])
            self.assertEqual([p.rotation for p in pages], [90, 270, 270, 0])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.progress, [(index, 4, path.name) for index in range(1, 5)])
        self.assertFalse(list(self.root.glob(".paperbw-*")))

    def test_mixed_image_pdf_keeps_image_quality_and_sources(self):
        image, pdf = self.image(), self.pdf()
        originals = {path: path.read_bytes() for path in (image, pdf)}
        with patch.object(workspace, "process_image", side_effect=AssertionError("enhanced")):
            self.export([PageSpec(image, rotation=90), PageSpec(pdf, 1)])
        with self.target.open("rb") as stream:
            pages = PdfReader(stream).pages
            self.assertEqual(len(pages), 2)
            self.assertEqual(pages[0].rotation, 90)
            self.assertAlmostEqual(float(pages[0].mediabox.width), 80 * 72 / 300)
            self.assertEqual(float(pages[1].mediabox.width), 200)
            exported = np.array(list(pages[0].images)[0].image)
        with Image.open(image) as opened:
            np.testing.assert_array_equal(exported, np.array(opened.convert("RGB")))
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_exif_orientation_and_transparency(self):
        oriented = self.root / "oriented.jpg"
        with Image.new("RGB", (80, 40), "blue") as image:
            exif = Image.Exif()
            exif[274] = 6
            image.save(oriented, exif=exif)
        transparent = self.root / "transparent.png"
        with Image.new("RGBA", (30, 20), (255, 0, 0, 0)) as image:
            image.save(transparent)
        self.export([PageSpec(oriented), PageSpec(transparent)])
        with self.target.open("rb") as stream:
            pages = PdfReader(stream).pages
            self.assertAlmostEqual(float(pages[0].mediabox.width), 40 * 72 / 300)
            self.assertAlmostEqual(float(pages[0].mediabox.height), 80 * 72 / 300)
            self.assertTrue(np.all(np.array(list(pages[1].images)[0].image) >= 250))

    def test_tiff_selected_frame_with_and_without_enhancement(self):
        path = self.root / "frames.tiff"
        with Image.new("RGB", (80, 40), "red") as first:
            with Image.new("RGB", (30, 60), "blue") as second:
                first.save(path, save_all=True, append_images=[second])
        original = path.read_bytes()
        for enhance in (False, True):
            with self.subTest(enhance=enhance):
                self.export([PageSpec(path, 1)], ExportOptions(enhance=enhance, levels=4))
                with self.target.open("rb") as stream:
                    page = PdfReader(stream).pages[0]
                    self.assertAlmostEqual(float(page.mediabox.width), 30 * 72 / 300)
                    self.assertAlmostEqual(float(page.mediabox.height), 60 * 72 / 300)
                    if not enhance:
                        pixels = np.array(list(page.images)[0].image)
                        self.assertGreater(float(pixels[:, :, 2].mean()), 240)
                self.target.unlink()
        self.assertEqual(path.read_bytes(), original)

    def test_enhancement_uses_existing_helpers_and_options(self):
        image = self.image()
        real_load, real_process, real_save = workspace.load_image, workspace.process_image, workspace.save_pdf
        with (
            patch.object(workspace, "load_image", wraps=real_load) as load,
            patch.object(workspace, "process_image", wraps=real_process) as process,
            patch.object(workspace, "save_pdf", wraps=real_save) as save,
        ):
            self.export([PageSpec(image)], ExportOptions(True, 140, 4, True))
        load.assert_called_once_with(image)
        self.assertEqual(process.call_args.args[1], 140)
        self.assertEqual(
            process.call_args.kwargs,
            {"levels": 4, "deskew": True, "deskew_strict": True},
        )
        self.assertTrue(save.call_args.kwargs["grayscale"])

    def test_failed_ocr_leaves_no_destination_and_does_not_change_source(self):
        path = self.pdf()
        original = path.read_bytes()

        def fail(temporary):
            self.assertNotEqual(temporary, path)
            self.assertNotEqual(temporary, self.target)
            self.assertFalse(self.target.exists())
            temporary.write_bytes(b"partial OCR")
            raise RuntimeError("OCR failed")

        with patch.object(workspace, "add_searchable_text", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "OCR failed"):
                self.export([PageSpec(path)], ExportOptions(ocr=True))
        self.assert_clean()
        self.assertEqual(path.read_bytes(), original)

    def test_failed_deskew_is_reported_without_publishing(self):
        image = self.image()
        original = image.read_bytes()
        with patch("image_processing.deskew_image", side_effect=RuntimeError("deskew failed")):
            with self.assertRaisesRegex(RuntimeError, "deskew failed"):
                self.export([PageSpec(image)], ExportOptions(enhance=True, deskew=True))
        self.assert_clean()
        self.assertEqual(image.read_bytes(), original)

    def test_ocr_status_and_unknown_status(self):
        image = self.image()
        for status in (OCR_COMPLETED, TEXT_ALREADY_PRESENT, "unknown"):
            with self.subTest(status=status):
                with patch.object(workspace, "add_searchable_text", return_value=status):
                    if status == "unknown":
                        with self.assertRaises(ValueError):
                            self.export([PageSpec(image)], ExportOptions(ocr=True))
                        self.assert_clean()
                    else:
                        self.assertEqual(self.export([PageSpec(image)], ExportOptions(ocr=True)), status)
                        self.target.unlink()

    def test_invalid_ocr_output_is_not_published(self):
        image = self.image()

        def corrupt(temporary):
            with PdfWriter() as writer:
                with temporary.open("wb") as stream:
                    writer.write(stream)
            return OCR_COMPLETED

        with patch.object(workspace, "add_searchable_text", side_effect=corrupt):
            with self.assertRaises(ValueError):
                self.export([PageSpec(image)], ExportOptions(ocr=True))
        self.assert_clean()

    def test_binary_enhancement_and_rotation(self):
        image = self.image()
        original = image.read_bytes()
        self.export([PageSpec(image, rotation=180)], ExportOptions(enhance=True))
        with self.target.open("rb") as stream:
            page = PdfReader(stream).pages[0]
            self.assertEqual(page.rotation, 180)
            pixels = np.array(list(page.images)[0].image.convert("L"))
            self.assertTrue(set(np.unique(pixels)).issubset({0, 255}))
        self.assertEqual(image.read_bytes(), original)

    def test_real_ocr_helper_preserves_already_present_text(self):
        path = self.root / "text.pdf"
        with PdfWriter() as writer:
            page = writer.add_blank_page(width=200, height=200)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({
                    NameObject("/F1"): DictionaryObject({
                        NameObject("/Type"): NameObject("/Font"),
                        NameObject("/Subtype"): NameObject("/Type1"),
                        NameObject("/BaseFont"): NameObject("/Helvetica"),
                    }),
                }),
            })
            content = DecodedStreamObject()
            content.set_data(b"BT /F1 12 Tf 10 100 Td (Workspace text) Tj ET")
            page[NameObject("/Contents")] = content
            with path.open("wb") as stream:
                writer.write(stream)
        original = path.read_bytes()
        self.assertEqual(self.export([PageSpec(path)], ExportOptions(ocr=True)), TEXT_ALREADY_PRESENT)
        with self.target.open("rb") as stream:
            self.assertIn("Workspace text", PdfReader(stream).pages[0].extract_text())
        self.assertEqual(path.read_bytes(), original)

    def test_existing_and_racing_destination_are_not_overwritten(self):
        path = self.image()
        self.target.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.export([PageSpec(path)])
        self.assertEqual(self.target.read_bytes(), b"existing")
        self.target.unlink()

        operation = "rename" if os.name == "nt" else "link"
        publish = getattr(workspace.os, operation)

        def create_collision(source, destination):
            self.target.write_bytes(b"competitor")
            return publish(source, destination)

        with patch.object(workspace.os, operation, side_effect=create_collision):
            with self.assertRaises(FileExistsError):
                self.export([PageSpec(path)])
        self.assertEqual(self.target.read_bytes(), b"competitor")
        self.assertFalse(list(self.root.glob(".paperbw-*")))

    def test_cancellation_initially_and_at_page_callbacks(self):
        path = self.image()
        original = path.read_bytes()
        for stop in range(3):
            with self.subTest(stop=stop):
                self.cancelled.clear()

                def cancel(done, total, description):
                    if done == stop:
                        self.cancelled.set()

                if stop == 0:
                    self.cancelled.set()
                with patch.object(workspace, "add_searchable_text", return_value=OCR_COMPLETED):
                    with self.assertRaises(WorkspaceCancelled):
                        self.export([PageSpec(path), PageSpec(path)], progress=cancel)
                self.assert_clean()
                self.assertEqual(path.read_bytes(), original)

    def test_cancel_during_ocr_and_progress_failure_do_not_publish(self):
        path = self.pdf()

        def cancel_ocr(temporary):
            self.cancelled.set()
            return OCR_COMPLETED

        with patch.object(workspace, "add_searchable_text", side_effect=cancel_ocr):
            with self.assertRaises(WorkspaceCancelled):
                self.export([PageSpec(path)], ExportOptions(ocr=True))
        self.assert_clean()
        self.cancelled.clear()

        def fail(done, total, description):
            if done == total:
                raise RuntimeError("callback failed")

        with self.assertRaisesRegex(RuntimeError, "callback failed"):
            self.export([PageSpec(path)], progress=fail)
        self.assert_clean()

    def test_source_changes_including_unprocessed_source_and_during_ocr(self):
        for phase in ("before", "ocr", "replace"):
            with self.subTest(phase=phase):
                path = self.image()
                initial = path.stat()

                def change():
                    if phase == "replace":
                        replacement = self.image("replacement.png", color="blue")
                        os.replace(replacement, path)
                    else:
                        path.write_bytes(path.read_bytes() + b"changed")
                        os.utime(path, ns=(initial.st_atime_ns, initial.st_mtime_ns))

                def progress(done, total, description):
                    if (
                        phase in ("before", "replace") and done == 1
                    ):
                        change()

                def ocr(temporary):
                    if phase == "ocr":
                        change()
                    return OCR_COMPLETED

                with patch.object(workspace, "add_searchable_text", side_effect=ocr):
                    with self.assertRaises(SourceChangedError):
                        self.export([PageSpec(path)], ExportOptions(ocr=True), progress)
                self.assert_clean()

    def test_helper_cancellation_is_exposed_as_workspace_cancelled(self):
        image = self.image()
        with patch.object(workspace, "save_pdf", side_effect=ProcessingCancelled):
            with self.assertRaises(WorkspaceCancelled):
                self.export([PageSpec(image)], ExportOptions(enhance=True))
        self.assert_clean()

    def test_cancellation_after_loading_processing_and_writing(self):
        image = self.image()
        for helper in ("load_image", "process_image", "save_pdf"):
            self.cancelled.clear()
            real = getattr(workspace, helper)

            def cancel_after(*args, **kwargs):
                result = real(*args, **kwargs)
                self.cancelled.set()
                return result

            with self.subTest(helper=helper):
                with patch.object(workspace, helper, side_effect=cancel_after):
                    with self.assertRaises(WorkspaceCancelled):
                        self.export([PageSpec(image)], ExportOptions(enhance=True, levels=4))
                self.assert_clean()

    def test_cancellation_and_source_change_after_final_pdf_write(self):
        image = self.image()
        write = PdfWriter.write
        for action in ("cancel", "change"):
            self.cancelled.clear()

            def after_write(writer, stream):
                result = write(writer, stream)
                if getattr(stream, "name", None) and Path(stream.name).name == "final.pdf":
                    if action == "cancel":
                        self.cancelled.set()
                    else:
                        image.write_bytes(image.read_bytes() + b"changed")
                return result

            with self.subTest(action=action):
                expected = WorkspaceCancelled if action == "cancel" else SourceChangedError
                with patch.object(PdfWriter, "write", after_write):
                    with self.assertRaises(expected):
                        self.export([PageSpec(image)])
                self.assert_clean()

    def test_later_source_change_is_detected_before_it_is_processed(self):
        first, later = self.image(), self.pdf()

        def change_later(index, total, name):
            if index == 1:
                later.write_bytes(b"changed")

        with self.assertRaises(SourceChangedError):
            self.export([PageSpec(first), PageSpec(later)], progress=change_later)
        self.assert_clean()

    def test_progress_counters_restart_for_each_export(self):
        image = self.image()
        self.export([PageSpec(image), PageSpec(image)])
        self.target.unlink()
        self.export([PageSpec(image)])
        self.assertEqual(self.progress, [(1, 2, image.name), (2, 2, image.name), (1, 1, image.name)])

    def test_source_cannot_be_its_own_destination(self):
        path = self.pdf()
        original = path.read_bytes()
        self.target = path
        with self.assertRaises(FileExistsError):
            self.export([PageSpec(path)])
        self.assertEqual(path.read_bytes(), original)

    def test_removed_source_is_reported_as_changed(self):
        image = self.image()

        def remove_source(index, total, name):
            image.unlink()

        with self.assertRaises(SourceChangedError):
            self.export([PageSpec(image)], progress=remove_source)
        self.assert_clean()

    def test_invalid_inputs_and_pages_do_not_publish(self):
        pdf, image = self.pdf(), self.image()
        cases = [
            ([], ExportOptions()),
            ([PageSpec(pdf, -1)], ExportOptions()),
            ([PageSpec(pdf, 3)], ExportOptions()),
            ([PageSpec(image, 1)], ExportOptions()),
            ([PageSpec(image, True)], ExportOptions()),
            ([PageSpec(pdf, rotation=45)], ExportOptions()),
            ([PageSpec(pdf, rotation=90.0)], ExportOptions()),
            ([PageSpec(pdf)], ExportOptions(threshold=256)),
            ([PageSpec(pdf)], ExportOptions(levels=1)),
        ]
        for pages, options in cases:
            with self.subTest(pages=pages, options=options):
                with self.assertRaises(ValueError):
                    self.export(pages, options)
                self.assert_clean()

    def test_empty_encrypted_and_corrupt_pdfs_are_rejected(self):
        path = self.root / "invalid.pdf"
        for kind in ("empty", "encrypted", "corrupt"):
            with self.subTest(kind=kind):
                if kind == "corrupt":
                    path.write_bytes(b"not a PDF")
                else:
                    with PdfWriter() as writer:
                        if kind == "encrypted":
                            writer.add_blank_page(width=100, height=100)
                            writer.encrypt("password")
                        with path.open("wb") as stream:
                            writer.write(stream)
                with self.assertRaises((ValueError, PdfReadError)):
                    self.export([PageSpec(path)])
                self.assert_clean()


if __name__ == "__main__":
    unittest.main()
