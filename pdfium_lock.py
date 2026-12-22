"""Serialize PDFium calls made by preview and OCR workers."""

from threading import RLock


pdfium_lock = RLock()
