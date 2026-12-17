"""Document image loading and deterministic black-and-white conversion."""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}


def load_image(path: Path) -> np.ndarray:
    """Load the first image, honoring camera orientation, as an RGB array."""
    with Image.open(path) as image:
        image.seek(0)
        oriented = ImageOps.exif_transpose(image)
        if "A" in oriented.getbands() or "transparency" in oriented.info:
            rgba = oriented.convert("RGBA")
            flattened = Image.new("RGB", oriented.size, "white")
            flattened.paste(rgba, mask=rgba.getchannel("A"))
            return np.array(flattened)
        return np.array(oriented.convert("RGB"))


def to_black_and_white(rgb: np.ndarray, threshold: int) -> np.ndarray:
    """Even out broad lighting variations before applying a fixed threshold."""
    if not 0 <= threshold <= 255:
        raise ValueError("Der Schwellenwert muss zwischen 0 und 255 liegen.")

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
    _, binary = cv2.threshold(contrasted, threshold, 255, cv2.THRESH_BINARY)
    return binary
