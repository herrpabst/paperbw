import math
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from image_processing import deskew_image, process_image, to_black_and_white


def document(kind):
    image = np.full((1000, 800, 3), 255 if kind == "text" else 75, np.uint8)
    if kind != "text":
        cv2.rectangle(image, (90, 60), (710, 940), (245, 245, 245), -1)
    if kind != "page":
        for index in range(9):
            cv2.putText(
                image, "Invoice 1234567 amount", (145, 200 + index * 70),
                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2, cv2.LINE_AA,
            )
    cv2.circle(image, (180, 140), 7, (255, 0, 0), -1)
    cv2.circle(image, (620, 140), 7, (0, 255, 0), -1)
    return image


def rotate(image, angle, background):
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
    return cv2.warpAffine(image, matrix, (width, height), borderValue=background)


def marker_angle(image):
    red = (image[:, :, 0] > 200) & (image[:, :, 1] < 50) & (image[:, :, 2] < 50)
    green = (image[:, :, 1] > 200) & (image[:, :, 0] < 50) & (image[:, :, 2] < 50)
    red_y, red_x = np.nonzero(red)
    green_y, green_x = np.nonzero(green)
    if not len(red_x) or not len(green_x):
        raise AssertionError("Farbmarkierung wurde abgeschnitten.")
    return math.degrees(math.atan2(green_y.mean() - red_y.mean(), green_x.mean() - red_x.mean()))


class DeskewTests(unittest.TestCase):
    def test_deskew_failure_falls_back_to_original_image(self):
        image = document("text")
        with patch("image_processing.deskew_image", side_effect=RuntimeError("deskew failed")):
            result = process_image(image, 160, levels=2, deskew=True)
        self.assertEqual(result.shape, image.shape[:2])
        self.assertEqual(result.dtype, np.uint8)

    def test_corrects_text_and_page_edges_without_cropping(self):
        for kind in ("text", "page", "both"):
            for angle in (2, 4, -4, 8, -8):
                with self.subTest(kind=kind, angle=angle):
                    background = (255, 255, 255) if kind == "text" else (75, 75, 75)
                    original = rotate(document(kind), angle, background)
                    before = original.copy()
                    result = deskew_image(original)
                    self.assertIsNot(result, original)
                    self.assertGreaterEqual(result.shape[0], original.shape[0])
                    self.assertGreaterEqual(result.shape[1], original.shape[1])
                    self.assertLess(abs(marker_angle(result)), 0.5)
                    np.testing.assert_array_equal(original, before)

    def test_unsure_or_already_straight_images_are_not_rotated(self):
        blank = np.full((1000, 800, 3), 255, np.uint8)
        dark_box = blank.copy()
        cv2.rectangle(dark_box, (120, 90), (680, 900), (20, 20, 20), -1)
        ruled = blank.copy()
        for y in range(130, 850, 75):
            cv2.line(ruled, (80, y), (720, y), (0, 0, 0), 2)
        perspective = np.full((1000, 800, 3), 75, np.uint8)
        cv2.fillConvexPoly(
            perspective, np.array([[100, 100], [700, 130], [650, 880], [150, 920]]),
            (245, 245, 245),
        )
        noise = np.random.default_rng(42).integers(0, 256, (600, 800, 3), dtype=np.uint8)
        cases = [
            blank,
            document("text"),
            rotate(document("text"), 12, (255, 255, 255)),
            rotate(document("page"), 12, (75, 75, 75)),
            rotate(dark_box, 4, (255, 255, 255)),
            rotate(ruled, 4, (255, 255, 255)),
            perspective,
            noise,
        ]
        for index, image in enumerate(cases):
            with self.subTest(case=index):
                self.assertIs(deskew_image(image), image)

    def test_conflicting_page_and_text_angles_are_not_rotated(self):
        page = np.full((1000, 800, 3), 75, np.uint8)
        cv2.rectangle(page, (90, 60), (710, 940), (245, 245, 245), -1)
        page = rotate(page, 4, (75, 75, 75))
        text = np.full((1000, 800), 255, np.uint8)
        for index in range(9):
            cv2.putText(
                text, "Invoice 1234567 amount", (145, 200 + index * 70),
                cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2, cv2.LINE_AA,
            )
        text = rotate(text, -4, 255)
        page[text < 80] = 0
        self.assertIs(deskew_image(page), page)

    def test_disabled_option_preserves_existing_processing(self):
        image = rotate(document("text"), 4, (255, 255, 255))
        original = to_black_and_white(image, 160)
        explicitly_disabled = to_black_and_white(image, 160, deskew=False)
        corrected = to_black_and_white(image, 160, deskew=True)
        np.testing.assert_array_equal(original, explicitly_disabled)
        self.assertEqual(original.shape, image.shape[:2])
        self.assertGreater(corrected.shape[0], original.shape[0])
        self.assertGreater(corrected.shape[1], original.shape[1])
