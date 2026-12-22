"""Dropshift's cherry blossom, Ukon: cream-green, its heart turning pink with age, in fine pixel art.

It lies in the drop menu's middle, opens with each job's progress in its pop-up, and throws a few
petals where something is dropped. All of it is drawn beforehand (Hanami's build/blossoms/dropshift.py)
and unpacked a frame at a time."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

from .suitebloom import _Drawings, on_battery  # noqa: F401 - on_battery: for those who show it


@lru_cache(maxsize=None)
def drawings(name: str) -> _Drawings:
    """'menu', 'progress' or 'petals': read once, and kept packed."""
    return _Drawings(str(Path(__file__).with_name(f'ukon-{name}.bloom')))


def image(name: str, clip: str, at: int, dark: bool, ratio: float, cell: float) -> QImage:
    """One frame in pixels of the screen, a pixel of the art being cell px: a whole number of them,
    unless that makes it far bigger or smaller than it should be."""
    drawn = drawings(name)
    picture = drawn.image(clip, at, dark)
    whole = max(1, round(cell * ratio))
    if abs(whole / (cell * ratio) - 1) <= 0.2:
        return picture.scaled(drawn.width * whole, drawn.height * whole)
    return picture.scaled(drawn.width * 3, drawn.height * 3).scaled(
        round(drawn.width * cell * ratio), round(drawn.height * cell * ratio),
        Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def picture(name: str, clip: str, at: int, dark: bool, ratio: float, cell: float) -> QPixmap:
    pixmap = QPixmap.fromImage(image(name, clip, at, dark, ratio, cell))
    pixmap.setDevicePixelRatio(ratio)
    return pixmap
