import os
import re
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import Image

from batch import process_batch, validate_folders
from image_processing import load_image, to_black_and_white
from pdf_output import ProcessingCancelled, save_pdf
from progress_store import ProgressStore


class ProcessingTests(unittest.TestCase):
    def test_binary_output_retains_text_under_uneven_lighting(self):
        image = np.full((300, 400, 3), 230, dtype=np.uint8)
        image[:, :200] = 145
        image[100:200, 80:83] = 35
        image[100:200, 280:283] = 35
        output = to_black_and_white(image, 160)
        self.assertEqual(set(np.unique(output)), {0, 255})
        self.assertEqual(output[150, 81], 0)
        self.assertEqual(output[150, 281], 0)
        self.assertEqual(output[150, 50], 255)
        self.assertEqual(output[150, 350], 255)
        self.assertTrue(np.all(to_black_and_white(image, 255) == 0))

    def test_exif_orientation_is_applied(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rotated.jpg"
            image = Image.new("RGB", (40, 20), "white")
            exif = image.getexif()
            exif[274] = 6
            image.save(path, exif=exif)
            self.assertEqual(load_image(path).shape, (40, 20, 3))

    def test_transparent_image_uses_white_background(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "transparent.png"
            image = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
            image.putpixel((1, 0), (0, 0, 0, 255))
            image.save(path)
            self.assertEqual(load_image(path).tolist(), [[[255, 255, 255], [0, 0, 0]]])

    def test_conflicts_are_found_before_processing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            (source / "scan.jpg").touch()
            (source / "SCAN.png").touch()
            with self.assertRaisesRegex(ValueError, "Namenskonflikt"):
                validate_folders(source, target)
            (source / "SCAN.png").unlink()
            (target / "SCAN.PDF").touch()
            with self.assertRaisesRegex(ValueError, "Namenskonflikt"):
                validate_folders(source, target)
            with self.assertRaisesRegex(ValueError, "unterschiedlich"):
                validate_folders(source, source)

    def test_pdf_is_monochrome_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "result.pdf"
            pixels = np.array([[0, 255] * 40] * 80, dtype=np.uint8)
            save_pdf(pixels, target, Event())
            pdf = target.read_bytes()
            self.assertTrue(pdf.startswith(b"%PDF-"))
            self.assertIn(b"/BitsPerComponent 1", pdf)
            with self.assertRaises(FileExistsError):
                save_pdf(pixels, target, Event())
            self.assertEqual(target.read_bytes(), pdf)
            self.assertEqual(list(Path(directory).glob(".paperbw-*")), [])

    def test_cancel_during_pdf_write_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "result.pdf"
            cancelled = Event()
            original_save = Image.Image.save

            def save_and_cancel(image, *args, **kwargs):
                original_save(image, *args, **kwargs)
                cancelled.set()

            with patch.object(Image.Image, "save", save_and_cancel):
                with self.assertRaises(ProcessingCancelled):
                    save_pdf(np.zeros((10, 10), dtype=np.uint8), target, cancelled)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_batch_continues_after_corrupt_image_and_ignores_subfolders(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            Image.new("RGB", (40, 60), "white").save(source / "one.png")
            (source / "bad.jpg").write_bytes(b"not an image")
            (source / "other.txt").touch()
            (source / "nested").mkdir()
            Image.new("RGB", (5, 5), "white").save(source / "nested" / "ignored.png")
            images = validate_folders(source, target)
            progress = []
            result = process_batch(images, target, 160, Event(), lambda *args: progress.append(args))
            self.assertEqual((result.succeeded, result.failed, result.cancelled), (1, 1, False))
            self.assertEqual(len(progress), 2)
            self.assertEqual([path.name for path in target.iterdir()], ["one.pdf"])

    def test_supported_formats_and_pdf_page_orientation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            for index, suffix in enumerate(("jpg", "jpeg", "png", "bmp", "tif", "tiff")):
                size = (96, 48) if index % 2 == 0 else (48, 96)
                Image.new("RGB", size, "white").save(source / f"scan{index}.{suffix}")
            result = process_batch(validate_folders(source, target), target, 160, Event(), lambda *_: None)
            self.assertEqual((result.succeeded, result.failed), (6, 0))
            for index in range(6):
                pdf = (target / f"scan{index}.pdf").read_bytes()
                match = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
                self.assertIsNotNone(match)
                width, height = (float(value) for value in match.groups())
                self.assertEqual(width > height, index % 2 == 0)

    def test_cancel_between_images_preserves_completed_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            for name in ("a.png", "b.png"):
                Image.new("RGB", (40, 60), "white").save(source / name)
            cancelled = Event()

            def on_progress(index, total, name):
                if index == 2:
                    cancelled.set()

            result = process_batch(validate_folders(source, target), target, 160, cancelled, on_progress)
            self.assertEqual((result.succeeded, result.failed, result.cancelled), (1, 0, True))
            self.assertEqual([p.name for p in target.iterdir()], ["a.pdf"])

    def test_resume_skips_only_a_successful_pdf_for_an_unchanged_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            database = root / "progress.sqlite3"
            image = source / "scan.png"
            Image.new("RGB", (40, 60), "white").save(image)
            store = ProgressStore(database)
            store.ensure_run("processing", source, target, {"threshold": 160})
            images = validate_folders(source, target)
            first = process_batch(images, target, 160, Event(), lambda *_: None, store, source)
            self.assertEqual(first.succeeded, 1)
            original_pdf = (target / "scan.pdf").read_bytes()

            with patch("batch.load_image", side_effect=AssertionError("should resume")):
                resumed = process_batch(
                    images, target, 160, Event(), lambda *_: None, store, source, True
                )

            self.assertEqual((resumed.succeeded, resumed.resumed, resumed.failed), (0, 1, 0))
            self.assertEqual((target / "scan.pdf").read_bytes(), original_pdf)

    def test_existing_pdf_without_recorded_success_is_not_treated_as_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            image = source / "scan.png"
            Image.new("RGB", (40, 60), "white").save(image)
            existing_pdf = target / "scan.pdf"
            existing_pdf.write_bytes(b"not a completed PaperB&W result")
            store = ProgressStore(root / "progress.sqlite3")
            store.ensure_run("processing", source, target)

            result = process_batch(
                validate_folders(source, target, allow_existing=True),
                target,
                160,
                Event(),
                lambda *_: None,
                store,
                source,
                True,
            )

            self.assertEqual((result.succeeded, result.failed, result.resumed), (0, 1, 0))
            self.assertEqual(existing_pdf.read_bytes(), b"not a completed PaperB&W result")

    def test_resume_reprocesses_changed_sources_and_retries_failed_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "in"
            target = root / "out"
            source.mkdir()
            target.mkdir()
            store = ProgressStore(root / "progress.sqlite3")
            image = source / "scan.png"
            image.write_bytes(b"invalid")
            store.ensure_run("processing", source, target, {"threshold": 160})

            failed = process_batch(
                [image], target, 160, Event(), lambda *_: None, store, source
            )
            self.assertEqual(failed.failed, 1)
            Image.new("RGB", (40, 60), "black").save(image)
            retried = process_batch(
                [image], target, 160, Event(), lambda *_: None, store, source, True
            )
            self.assertEqual((retried.succeeded, retried.failed), (1, 0))

            old_output = (target / "scan.pdf").read_bytes()
            previous = image.stat()
            Image.new("RGB", (40, 60), "white").save(image)
            os.utime(
                image,
                ns=(previous.st_atime_ns, previous.st_mtime_ns + 2_000_000_000),
            )
            reprocessed = process_batch(
                [image], target, 160, Event(), lambda *_: None, store, source, True
            )
            self.assertEqual((reprocessed.succeeded, reprocessed.resumed), (1, 0))
            self.assertNotEqual((target / "scan.pdf").read_bytes(), old_output)


if __name__ == "__main__":
    unittest.main()
