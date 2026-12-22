"""Document image loading and deterministic grayscale conversion."""

import math
import logging
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


def load_image(path: Path, page_index: int = 0) -> np.ndarray:
    """Load an image frame, honoring camera orientation, as an RGB array."""
    with Image.open(path) as image:
        image.seek(page_index)
        oriented = ImageOps.exif_transpose(image)
        if "A" in oriented.getbands() or "transparency" in oriented.info:
            rgba = oriented.convert("RGBA")
            flattened = Image.new("RGB", oriented.size, "white")
            flattened.paste(rgba, mask=rgba.getchannel("A"))
            return np.array(flattened)
        return np.array(oriented.convert("RGB"))


def _page_edge_angle(gray: np.ndarray) -> float | None:
    height, width = gray.shape
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if cv2.contourArea(contour) < width * height * 0.25:
            break
        polygon = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        points = polygon.reshape(4, 2).astype(float)
        angles = []
        for index in range(4):
            dx, dy = points[(index + 1) % 4] - points[index]
            if math.hypot(dx, dy) < min(width, height) * 0.15:
                break
            angle = (math.degrees(math.atan2(dy, dx)) + 45) % 90 - 45
            angles.append(angle)
        if len(angles) != 4:
            continue
        median = float(np.median(angles))
        if abs(median) > 10 or max(abs(angle - median) for angle in angles) > 0.75:
            continue
        center = points.mean(axis=0)
        contrast = []
        distance = max(4.0, min(width, height) * 0.01)
        for index in range(4):
            start, end = points[index], points[(index + 1) % 4]
            midpoint = (start + end) / 2
            inward = center - midpoint
            inward /= np.linalg.norm(inward)
            for fraction in (0.2, 0.4, 0.6, 0.8):
                position = start + fraction * (end - start)
                inner = np.rint(position + distance * inward).astype(int)
                outer = np.rint(position - distance * inward).astype(int)
                if (
                    0 <= inner[0] < width and 0 <= inner[1] < height
                    and 0 <= outer[0] < width and 0 <= outer[1] < height
                ):
                    contrast.append(int(gray[inner[1], inner[0]]) - int(gray[outer[1], outer[0]]))
        if len(contrast) >= 12 and np.median(contrast) >= 20 and sum(
            value >= 12 for value in contrast
        ) >= len(contrast) * 0.75:
            return median
    return None


def _text_line_angle(gray: np.ndarray) -> tuple[float | None, bool]:
    height, width = gray.shape
    if min(height, width) < 80:
        return None, False
    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15
    )
    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(9, width // 80), 1)
    )
    joined = cv2.dilate(ink, kernel)
    edges = cv2.Canny(joined, 50, 150)
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 720, threshold=max(30, width // 25),
        minLineLength=max(45, width // 12), maxLineGap=max(8, width // 40),
    )
    if lines is None:
        return None, False
    if len(lines) > 5000:
        return None, True
    candidates = []
    for x1, y1, x2, y2 in lines[:, 0]:
        dx, dy = int(x2) - int(x1), int(y2) - int(y1)
        if dx == 0:
            continue
        angle = math.degrees(math.atan2(dy, dx))
        angle = (angle + 90) % 180 - 90
        if abs(angle) <= 10:
            length = math.hypot(dx, dy)
            center_y = (y1 + y2) / 2 + (dy / dx) * (width / 2 - (x1 + x2) / 2)
            candidates.append((angle, length, center_y))
    if len(candidates) < 6:
        return None, False
    _, _, stats, centroids = cv2.connectedComponentsWithStats(ink, connectivity=8)
    if len(stats) > 8000:
        return None, True
    components = []
    for stat, center in zip(stats[1:], centroids[1:]):
        component_width = stat[cv2.CC_STAT_WIDTH]
        component_height = stat[cv2.CC_STAT_HEIGHT]
        if (
            component_width >= 2 and component_height >= 3
            and component_width <= width * 0.08 and component_height <= height * 0.08
            and component_width <= component_height * 4
        ):
            components.append(center)

    def distinct_rows(values):
        rows = []
        for value in sorted(values):
            if not rows or value - rows[-1] > max(8, height * 0.015):
                rows.append(value)
        return rows

    all_rows = distinct_rows(candidate[2] for candidate in candidates)
    ambiguous = bool(
        len(components) >= 15 and len(all_rows) >= 3
        and all_rows[-1] - all_rows[0] >= height * 0.12
    )
    angles = np.array([candidate[0] for candidate in candidates])
    lengths = np.array([candidate[1] for candidate in candidates])
    order = np.argsort(angles)
    median_index = np.searchsorted(np.cumsum(lengths[order]), lengths.sum() / 2)
    median = float(angles[order[median_index]])
    inliers = [
        candidate for candidate in candidates if abs(candidate[0] - median) <= 0.6
    ]
    inlier_length = sum(candidate[1] for candidate in inliers)
    if len(inliers) < 6 or inlier_length < width or inlier_length < lengths.sum() * 0.85:
        return None, ambiguous
    rows = distinct_rows(candidate[2] for candidate in inliers)
    if len(rows) < 3 or rows[-1] - rows[0] < height * 0.12:
        return None, ambiguous
    row_components = [0] * len(rows)
    slope = math.tan(math.radians(median))
    for center in components:
        center_y = center[1] + slope * (width / 2 - center[0])
        nearest = min(range(len(rows)), key=lambda index: abs(rows[index] - center_y))
        if abs(rows[nearest] - center_y) <= max(12, height * 0.025):
            row_components[nearest] += 1
    if sum(count >= 3 for count in row_components) < 3:
        return None, ambiguous
    return median, False


def deskew_image(rgb: np.ndarray) -> np.ndarray:
    """Rotate only when page or text evidence gives a consistent angle."""
    height, width = rgb.shape[:2]
    scale = min(1.0, 1600 / max(height, width))
    small = cv2.resize(
        rgb, (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    page_angle = _page_edge_angle(gray)
    text_angle, text_ambiguous = _text_line_angle(gray)
    if text_ambiguous:
        return rgb
    if page_angle is not None and text_angle is not None:
        if abs(page_angle - text_angle) > 0.8:
            return rgb
        angle = (page_angle + text_angle) / 2
    else:
        angle = page_angle if page_angle is not None else text_angle
    if angle is None or abs(angle) < 0.35:
        return rgb
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
    cosine, sine = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_width = math.ceil(width * cosine + height * sine)
    new_height = math.ceil(height * cosine + width * sine)
    matrix[0, 2] += (new_width - width) / 2
    matrix[1, 2] += (new_height - height) / 2
    return cv2.warpAffine(
        rgb, matrix, (new_width, new_height), flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255),
    )


def process_image(
    rgb: np.ndarray, threshold: int, levels: int = 2, deskew: bool = False,
    *, deskew_strict: bool = False,
) -> np.ndarray:
    """Normalize lighting, then produce either binary or quantized grayscale pixels."""
    if not 0 <= threshold <= 255:
        raise ValueError("Der Schwellenwert muss zwischen 0 und 255 liegen.")
    if not 2 <= levels <= 256:
        raise ValueError("Die Anzahl der Graustufen muss zwischen 2 und 256 liegen.")

    if deskew:
        try:
            rgb = deskew_image(rgb)
        except Exception:
            logger.exception("Could not deskew image")
            if deskew_strict:
                raise
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    scale = min(1.0, 1000.0 / max(height, width))
    small = cv2.resize(
        gray,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    background = cv2.GaussianBlur(small, (0, 0), sigmaX=25, sigmaY=25)
    background = cv2.resize(background, (width, height), interpolation=cv2.INTER_LINEAR)
    background = np.maximum(background, 1)
    normalized = cv2.divide(gray, background, scale=255)
    contrasted = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8)).apply(normalized)
    if levels == 2:
        _, binary = cv2.threshold(contrasted, threshold, 255, cv2.THRESH_BINARY)
        return binary

    # The threshold is the luminance at which grayscale becomes paper white.
    white_point = max(threshold, 1)
    values = np.minimum(np.arange(256, dtype=np.float64) / white_point, 1.0)
    palette = np.rint(np.rint(values * (levels - 1)) * 255 / (levels - 1)).astype(np.uint8)
    return cv2.LUT(contrasted, palette)


def to_black_and_white(rgb: np.ndarray, threshold: int, deskew: bool = False) -> np.ndarray:
    return process_image(rgb, threshold, levels=2, deskew=deskew)
