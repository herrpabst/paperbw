"""Small original pixel-art icons for common actions."""

from functools import lru_cache

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QPolygon


@lru_cache(maxsize=None)
def retro_icon(name: str) -> QIcon:
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)

    def rect(x: int, y: int, width: int, height: int, color: str) -> None:
        painter.fillRect(x, y, width, height, QColor(color))

    def polygon(points: list[tuple[int, int]], color: str) -> None:
        painter.setBrush(QColor(color))
        painter.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))

    if name == "folder":
        polygon([(1, 3), (6, 3), (8, 5), (14, 5), (14, 12), (1, 12)], "#202020")
        polygon([(2, 4), (6, 4), (7, 6), (13, 6), (13, 11), (2, 11)], "#e8ac20")
        polygon([(1, 7), (15, 7), (13, 13), (0, 13)], "#202020")
        polygon([(2, 8), (14, 8), (12, 12), (1, 12)], "#ffdf63")
        rect(3, 8, 10, 1, "#fff5a8")
    elif name == "photo":
        rect(1, 1, 14, 14, "#202020")
        rect(2, 2, 12, 12, "#d4d0c8")
        rect(3, 3, 10, 10, "#80c8e8")
        rect(10, 4, 2, 2, "#fff09a")
        polygon([(3, 11), (6, 7), (8, 9), (10, 7), (13, 11), (13, 13), (3, 13)], "#397949")
        polygon([(3, 12), (6, 9), (8, 11), (10, 9), (13, 12), (13, 13), (3, 13)], "#70ac59")
    elif name == "scanner":
        rect(4, 0, 8, 9, "#202020")
        rect(5, 1, 6, 7, "#ffffff")
        rect(6, 3, 4, 1, "#606060")
        rect(6, 5, 4, 1, "#606060")
        polygon([(2, 8), (4, 6), (12, 6), (14, 8), (14, 10), (2, 10)], "#202020")
        polygon([(3, 8), (5, 7), (11, 7), (13, 8)], "#eeeeee")
        rect(1, 9, 14, 6, "#202020")
        rect(2, 10, 12, 4, "#a9a9a9")
        rect(3, 10, 10, 1, "#ffffff")
        rect(3, 12, 7, 1, "#606060")
        rect(12, 12, 1, 1, "#168420")
    elif name == "save":
        polygon([(1, 1), (12, 1), (15, 4), (15, 15), (1, 15)], "#202020")
        polygon([(2, 2), (12, 2), (14, 4), (14, 14), (2, 14)], "#173c88")
        rect(4, 2, 8, 5, "#bcbcbc")
        rect(5, 2, 5, 4, "#e5e5e5")
        rect(10, 2, 2, 4, "#303030")
        rect(4, 9, 9, 5, "#f5f5f5")
        rect(5, 10, 7, 1, "#808080")
        rect(5, 12, 7, 1, "#808080")
    elif name == "merge":
        rect(1, 1, 9, 11, "#202020")
        rect(2, 2, 7, 9, "#dadada")
        rect(3, 3, 4, 1, "#808080")
        rect(4, 4, 9, 11, "#202020")
        rect(5, 5, 7, 9, "#ffffff")
        rect(6, 7, 5, 1, "#808080")
        rect(6, 9, 5, 1, "#808080")
        rect(6, 11, 4, 1, "#808080")
        polygon([(10, 10), (13, 10), (13, 8), (16, 12), (13, 16), (13, 14), (10, 14)], "#173c88")
    elif name == "rename":
        rect(2, 2, 11, 12, "#202020")
        rect(3, 3, 9, 10, "#f3f0df")
        rect(4, 5, 6, 1, "#808080")
        rect(4, 8, 7, 1, "#808080")
        polygon([(11, 9), (13, 7), (15, 9), (13, 11)], "#173c88")
        rect(8, 11, 7, 2, "#173c88")
    elif name == "delete":
        rect(3, 4, 10, 11, "#202020")
        rect(4, 5, 8, 9, "#d6d2c8")
        rect(6, 2, 4, 3, "#202020")
        rect(5, 7, 1, 6, "#a02c2c")
        rect(8, 7, 1, 6, "#a02c2c")
        rect(11, 7, 1, 6, "#a02c2c")
    elif name == "refresh":
        rect(4, 1, 7, 1, "#202020")
        rect(2, 2, 10, 2, "#202020")
        rect(2, 4, 3, 2, "#202020")
        polygon([(9, 3), (15, 3), (12, 7)], "#202020")
        rect(4, 2, 7, 1, "#52a44c")
        rect(3, 3, 2, 2, "#52a44c")
        polygon([(10, 4), (14, 4), (12, 6)], "#52a44c")
        rect(5, 14, 7, 1, "#202020")
        rect(4, 12, 10, 2, "#202020")
        rect(11, 10, 3, 2, "#202020")
        polygon([(1, 12), (7, 12), (4, 8)], "#202020")
        rect(5, 13, 7, 1, "#52a44c")
        rect(11, 11, 2, 2, "#52a44c")
        polygon([(2, 11), (6, 11), (4, 9)], "#52a44c")
    elif name == "select_all":
        rect(1, 1, 14, 14, "#202020")
        rect(2, 2, 12, 12, "#ffffff")
        for y in (3, 7, 11):
            rect(3, y, 10, 3, "#173c88")
            rect(4, y + 1, 2, 1, "#ffffff")
            rect(7, y + 1, 5, 1, "#d0dfff")
    elif name == "ocr":
        rect(2, 1, 12, 14, "#202020")
        rect(3, 2, 10, 12, "#ffffff")
        rect(5, 4, 6, 1, "#173c88")
        rect(4, 6, 8, 1, "#173c88")
        rect(5, 8, 6, 1, "#173c88")
        rect(4, 10, 8, 1, "#173c88")
        rect(6, 12, 4, 1, "#173c88")
    else:
        painter.end()
        raise ValueError(f"Unbekanntes Retro-Icon: {name}")

    painter.end()
    icon = QIcon()
    for size in (16, 32, 48, 64):
        scaled = image.scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        icon.addPixmap(QPixmap.fromImage(scaled))
    return icon
