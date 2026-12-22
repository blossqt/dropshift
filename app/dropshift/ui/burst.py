"""A few cherry petals thrown up where a file was dropped: they turn, fall and fade within 2 seconds.

    PetalBurst().throw(QCursor.pos())
"""

from __future__ import annotations

import math
import random
import time
from functools import lru_cache

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPainter, QRegion
from PySide6.QtWidgets import QWidget

from . import theme, ukon

CELL = 1.5              # px: a pixel of the art
TICK_MS = 16
FADE_S = 0.45           # the last of each petal's life, spent fading
DRAG = 3.2              # how soon the throw is spent
_HALF = 21 * CELL * 1.2 / 2     # px: half a picture, at the largest ukon.image makes it


def _bits() -> tuple:
    """(shape, vx, vy, phase, spin, turn, ink, life) of each petal. Seeded: the same burst as was approved."""
    rnd = random.Random(5)
    shapes = ('classic long small side short classic small classic long short small classic side small '
              'classic short small long classic small side small').split()
    bits = []
    for i, shape in enumerate(shapes):
        a = math.radians(-90 + (i - 10.5) * 14 + rnd.uniform(-7, 7))        # a fan, upwards
        v = (95, 330, 190, 260, 140, 300, 225)[i % 7] * rnd.uniform(.9, 1.1)
        bits.append((shape, math.cos(a) * v, math.sin(a) * v - 40, rnd.random(),
                     rnd.choice((-1, 1)) * rnd.uniform(.5, 1.1), rnd.uniform(.5, 1.0),
                     'pink' if i % 4 == 0 else 'cream', rnd.uniform(1.25, 1.8)))
    return tuple(bits)


BITS = _bits()
LASTS = max(bit[-1] for bit in BITS)


def place(bit: tuple, age: float) -> tuple[float, float]:
    """Where a petal is, from the drop point."""
    _, vx, vy, phase, *_ = bit
    k = (1 - math.exp(-DRAG * age)) / DRAG
    return (vx * k + 9 * math.sin(age * 3 + phase * 6) * min(1, age),       # swaying once under way
            vy * k + 38 * age * age + 10 * age)


@lru_cache(maxsize=None)
def bounds() -> QRect:
    """All the ground the burst covers, from the drop point."""
    xs, ys = [0.0], [0.0]
    for bit in BITS:
        for step in range(int(bit[-1] * 100) + 1):
            x, y = place(bit, step / 100)
            xs.append(x)
            ys.append(y)
    edge = _HALF + 4            # and what a petal moves between two of those looks
    return QRectF(QPointF(min(xs) - edge, min(ys) - edge),
                  QPointF(max(xs) + edge, max(ys) + edge)).toAlignedRect()


class PetalBurst(QWidget):
    def __init__(self):
        # Seen and nothing else: the mouse and the keyboard go to whatever is under it.
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
                         | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._step)
        self._from = QPoint()
        self._start = 0.0
        self._dark = False
        self._pictures: dict = {}       # for one burst
        self._shown: list = []          # (where, picture, opacity)
        self._covered = QRegion()

    def throw(self, pos: QPoint) -> None:
        """A burst at that spot of the desktop, in place of any still falling."""
        self.stop()
        if not theme.motion_on():
            return
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        # Kept to the one screen: a window reaching onto a screen of another scale can be put wrong.
        area = bounds().translated(pos) & screen.geometry()
        if area.isEmpty():
            return
        self._from, self._dark = QPoint(pos), theme.is_dark()
        self.setGeometry(area)
        self.show()
        self._start = time.perf_counter()
        self._timer.start()
        self._step()

    def stop(self) -> None:
        self._timer.stop()
        if self.isVisible():
            self._shown = []
            self.repaint()              # or Windows shows these again, for a moment, at the next burst
            self.hide()
        self._shown, self._covered = [], QRegion()
        self._pictures.clear()

    def _step(self) -> None:
        try:
            self._move(time.perf_counter() - self._start)
        except Exception:
            self.stop()                 # not the same trouble again at every tick
            raise

    def _move(self, age: float) -> None:
        if age >= LASTS:
            self.stop()
            return
        ratio = self.devicePixelRatioF()
        left, top = self._from.x() - self.x(), self._from.y() - self.y()
        shown, covered = [], QRegion()
        for bit in BITS:
            shape, _, _, phase, spin, turn, ink, life = bit
            if age >= life:
                continue
            at = round((phase + turn * age) * 12) % 12 * 16 + round((phase + spin * age) * 16) % 16
            key = (f'{shape}-{ink}', at, ratio)
            picture = self._pictures.get(key)
            if picture is None:
                picture = self._pictures[key] = ukon.picture('petals', key[0], at, self._dark, ratio, CELL)
            x, y = place(bit, age)
            # its middle there, on a whole pixel of the screen
            where = QPointF(round((left + x) * ratio - picture.width() / 2) / ratio,
                            round((top + y) * ratio - picture.height() / 2) / ratio)
            shown.append((where, picture, min(1.0, (life - age) / FADE_S)))
            covered += QRectF(where, picture.deviceIndependentSize()).toAlignedRect()
        dirty = self._covered + covered
        self._shown, self._covered = shown, covered
        self.update(dirty)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        for where, picture, opacity in self._shown:
            painter.setOpacity(opacity)
            painter.drawPixmap(where, picture)
        painter.end()
