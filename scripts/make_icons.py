#!/usr/bin/env python3
"""Rasterise assets/phonon.svg into the PNG sizes a Linux desktop wants.

The SVG is the one source for the mark; this script is what turns it into the
files the launcher, icon theme and window manager read. Same idea as Lumo's
brand mark: draw once, install a stable raster.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtSvg import QSvgRenderer

REPO_DIRECTORY = Path(__file__).resolve().parent.parent
DEFAULT_SIZES = (128, 256, 512)


def render(source: Path, size: int, destination: Path) -> None:
    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise SystemExit(f"not a valid SVG: {source}")
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    renderer.render(painter)
    painter.end()
    if not image.save(str(destination), "PNG"):
        raise SystemExit(f"could not write {destination}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Render the Phonon icon PNGs")
    parser.add_argument("--source", type=Path, default=REPO_DIRECTORY / "assets" / "phonon.svg")
    parser.add_argument("--output", type=Path, default=REPO_DIRECTORY / "assets")
    parser.add_argument("--sizes", type=int, nargs="+", default=list(DEFAULT_SIZES))
    arguments = parser.parse_args()
    arguments.output.mkdir(parents=True, exist_ok=True)
    for size in arguments.sizes:
        destination = arguments.output / f"phonon-{size}.png"
        render(arguments.source, size, destination)
        print(destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
