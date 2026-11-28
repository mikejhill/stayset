"""Generate every brand asset from the icon master, docs/brand/icon.svg.

Writes the outlined light and dark wordmarks (Cascadia Code, SIL OFL 1.1,
converted to paths so no font ships), PNG icons, 2x PNG wordmarks, the
multi-size .ico, the social preview, and the app's packaged copies.

Usage (Windows, where Cascadia Code is installed):
    uv run poe brand
"""

from __future__ import annotations

import shutil
import struct
import sys
from pathlib import Path
from typing import Final

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QImage,
    QImageWriter,
    QPainter,
    QPainterPath,
)
from PySide6.QtSvg import QSvgRenderer

ROOT: Final = Path(__file__).resolve().parents[1]
BRAND: Final = ROOT / "docs" / "brand"
MASTER: Final = BRAND / "icon.svg"
PACKAGE: Final = ROOT / "src" / "stayset" / "gui" / "assets"
FONT_FILE: Final = Path("C:/Windows/Fonts/CascadiaCode.ttf")
NAME: Final = "Stayset"
TAGLINE: Final = "Windows settings that stay set."
PNG_SIZES: Final = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES: Final = (16, 20, 24, 32, 40, 48, 64, 256)
ICO_BIG: Final = 256  # stored as 0 in the .ico directory entry
TEXT_COLOURS: Final = {"light": "#0F766E", "dark": "#2DD4BF"}
SOCIAL_BG: Final = "#0F1317"
ICON_PX: Final = 40  # icon height inside the wordmark's 48-unit view box
TEXT_SIZE: Final = 30.0
TEXT_X: Final = 54.0
BASELINE: Final = 34.0


class Raster:
    """Renders SVG documents into PNG bytes."""

    @staticmethod
    def png(svg: bytes, width: int, height: int) -> bytes:
        """Render ``svg`` at ``width`` x ``height`` on transparency."""
        renderer = QSvgRenderer(QByteArray(svg))
        if not renderer.isValid():
            raise SystemExit("Not a valid SVG")
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
        painter.end()
        return Raster.encode(image)

    @staticmethod
    def encode(image: QImage) -> bytes:
        """PNG bytes of ``image``."""
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        QImageWriter(buffer, QByteArray(b"png")).write(image)
        return bytes(data.data())


class Outline:
    """Text as SVG path data, so the wordmark needs no font."""

    def __init__(self, font_file: Path) -> None:
        font_id = QFontDatabase.addApplicationFont(str(font_file))
        if font_id < 0:
            raise SystemExit(f"Cannot load {font_file}; install Cascadia Code")
        self._family = QFontDatabase.applicationFontFamilies(font_id)[0]

    def path(self, text: str, size: float, origin: QPointF) -> tuple[str, float]:
        """SVG ``d`` for ``text`` at ``origin`` (baseline), and its width."""
        font = QFont(self._family)
        font.setPixelSize(round(size))
        font.setWeight(QFont.Weight.DemiBold)
        shape = QPainterPath()
        shape.addText(origin, font, text)
        parts: list[str] = []
        index = 0
        while index < shape.elementCount():
            element = shape.elementAt(index)
            if element.isMoveTo():
                parts.append(f"M{element.x:.2f} {element.y:.2f}")
            elif element.isLineTo():
                parts.append(f"L{element.x:.2f} {element.y:.2f}")
            else:  # a cubic: this element and the next two
                c1, c2 = shape.elementAt(index + 1), shape.elementAt(index + 2)
                parts.append(
                    f"C{element.x:.2f} {element.y:.2f} {c1.x:.2f} {c1.y:.2f} "
                    f"{c2.x:.2f} {c2.y:.2f}"
                )
                index += 2
            index += 1
        bounds: QRectF = shape.boundingRect()
        return "".join(parts) + "Z", bounds.right()


class Brand:
    """Writes every derived asset."""

    def __init__(self) -> None:
        self.icon = MASTER.read_text(encoding="utf-8")
        self.outline = Outline(FONT_FILE)

    def icon_body(self) -> str:
        """The master's drawing, without its outer <svg> element."""
        start = self.icon.index(">") + 1
        return self.icon[start : self.icon.rindex("</svg>")]

    def wordmark(self, theme: str) -> tuple[str, int]:
        """An outlined wordmark SVG and its width in view-box units."""
        d, right = self.outline.path(NAME, TEXT_SIZE, QPointF(TEXT_X, BASELINE))
        width = int(right) + 6
        scale = ICON_PX / 32
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 48" '
            f'role="img" aria-label="{NAME}">'
            f'<g transform="translate(4 4) scale({scale})">{self.icon_body()}</g>'
            f'<path fill="{TEXT_COLOURS[theme]}" d="{d}"/></svg>\n'
        )
        return svg, width

    def social(self) -> bytes:
        """The 1280x640 repository preview: dark wordmark and tagline."""
        image = QImage(1280, 640, QImage.Format.Format_ARGB32)
        image.fill(QColor(SOCIAL_BG))
        svg, width = self.wordmark("dark")
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        height = 160.0
        drawn = width * height / 48
        renderer.render(painter, QRectF((1280 - drawn) / 2, 200, drawn, height))
        font = QFont("Segoe UI", 1)
        font.setPixelSize(40)
        painter.setFont(font)
        painter.setPen(QColor("#9BA5B4"))
        painter.drawText(
            QRectF(0, 400, 1280, 60), Qt.AlignmentFlag.AlignHCenter, TAGLINE
        )
        painter.end()
        return Raster.encode(image)

    @staticmethod
    def ico(images: dict[int, bytes]) -> bytes:
        """Pack PNGs into one .ico (PNG entries, Windows Vista and later)."""
        header = struct.pack("<HHH", 0, 1, len(images))
        offset = 6 + 16 * len(images)
        entries, blobs = b"", b""
        for size, blob in sorted(images.items()):
            edge = 0 if size >= ICO_BIG else size
            entries += struct.pack(
                "<BBBBHHII", edge, edge, 0, 0, 1, 32, len(blob), offset
            )
            blobs += blob
            offset += len(blob)
        return header + entries + blobs

    def write(self) -> list[Path]:
        """Generate everything; return the written paths."""
        icon = self.icon.encode()
        written: list[Path] = []

        def put(path: Path, data: bytes) -> None:
            path.write_bytes(data)
            written.append(path)

        for size in PNG_SIZES:
            put(BRAND / f"icon-{size}.png", Raster.png(icon, size, size))
        for theme in TEXT_COLOURS:
            svg, width = self.wordmark(theme)
            put(BRAND / f"wordmark-{theme}.svg", svg.encode())
            put(
                BRAND / f"wordmark-{theme}.png",
                Raster.png(svg.encode(), width * 4, 192),
            )
        ico = self.ico({s: Raster.png(icon, s, s) for s in ICO_SIZES})
        put(BRAND / "stayset.ico", ico)
        put(BRAND / "social-preview.png", self.social())
        for name in ("icon.svg", "stayset.ico"):
            shutil.copyfile(BRAND / name, PACKAGE / name)
            written.append(PACKAGE / name)
        return written


def main() -> int:
    """Generate the brand assets."""
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    del app
    written = Brand().write()
    for path in written:
        sys.stdout.write(f"{path.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
