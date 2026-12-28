"""A job's card: the suite's (suitetoast.py) with Dropshift's blossom at its left, which opens
with the job's progress."""

from __future__ import annotations

import traceback
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPixmap

from .. import win32
from . import suitetoast, theme, ukon
from .suitetoast import SHADOW

TEXT_LEFT = 72      # px into the card, past the blossom
OPEN = 39           # the blossom's fully open frame
GLIDE_MS = 30       # between frames while it opens
GLIDE_STEP = OPEN * GLIDE_MS / 1000     # frames: never faster than all of it in a second
PLAY_MS = 100       # ...and while it turns pink and sways (10 fps)
LOOK_MS = 5000      # between looks at the battery


class Toast(suitetoast.Toast):
    """Added to the app's stack with ToastStack.add. It stays while its job runs; finish() starts
    its time to close."""

    TEXT_LEFT = TEXT_LEFT

    def __init__(self, title: str, detail: str = ''):
        super().__init__(title, detail)
        self.fraction = 0.0             # a job from the start
        self._timer.stop()
        self.outputs: list[Path] = []
        self._clip, self._at = 'open', 0.0      # the blossom's frame now
        self._wanted = 0.0                      # how far open the progress asks for
        self._done = False                      # finished well: on to pink, then swaying
        self._looked = 0                        # ms of swaying since the last look at the battery
        self._hidden = False
        self._picture: QPixmap | None = None    # the frame last unpacked, and which it was
        self._picture_key = None
        self._bloom = QTimer(self)
        self._bloom.timeout.connect(self._tick)
        self._bare = False          # its drawings can't be read: the pop-up does without

    @property
    def _flower_box(self) -> QRectF:
        return QRectF(self._card.left() + 2, self._card.top() - 1, 68, 78)

    @property
    def dismissed(self) -> bool:
        """Put away. Its widget may be gone by now, so nothing more is drawn on it."""
        return self._leaving

    def set_progress(self, fraction: float) -> None:
        if self.dismissed:              # its job goes on
            return
        self.fraction = fraction
        # Never back: a lower number mustn't close the flower again.
        self._wanted = max(self._wanted, OPEN * max(0.0, min(1.0, fraction)))
        self._follow()
        self.update()

    def finish(self, title: str, detail: str = '', outputs: list[Path] | None = None,
               error: bool = False) -> None:
        if self.dismissed:              # the app says it on a new card
            return
        self.title, self.detail, self.error = title, detail, error
        self.outputs = [p for p in (outputs or []) if p.exists()]
        self.fraction = None
        if self.outputs:            # the button, or a click anywhere else on the card
            self.action = ('Show in folder', self._show_in_folder)
            self.clicked = self._show_in_folder
        if error:                   # it stops where it is, and doesn't turn pink
            self._wanted = self._at
            self._done = False
            self._bloom.stop()
        else:
            self._wanted, self._done = float(OPEN), True
            self._follow()
        self._say_aloud()
        self.update()
        self._linger()

    def _show_in_folder(self) -> None:
        win32.show_in_explorer(self.outputs[0])

    # ------------------------------------------------------------------ blossom

    def _follow(self) -> None:
        """Towards what is wanted: gliding there, or at once with animations off."""
        if theme.motion_on():
            self._wake()
            return
        self._bloom.stop()
        if self._done:
            self._clip, self._at = 'loop', 0.0
        else:
            self._at = self._wanted

    def _wake(self) -> None:
        """Runs the timer only if there is something to move and someone to see it."""
        if self._bare or self._bloom.isActive() or self._hidden or self.depth or not theme.motion_on():
            return
        if self._clip == 'open':
            if self._at < self._wanted or self._done:
                self._bloom.start(GLIDE_MS)
            return
        if self._clip == 'loop':
            self._look()
        else:
            self._bloom.setInterval(PLAY_MS)
        self._bloom.start()

    def _look(self) -> None:
        """On battery it holds still, only looking now and then whether it still is."""
        self._looked = 0
        self._bloom.setInterval(LOOK_MS if ukon.on_battery() else PLAY_MS)

    def _tick(self) -> None:
        if self.depth:              # folded away: painting it in front again wakes it
            self._bloom.stop()
            return
        if not theme.motion_on():   # turned off meanwhile
            self._follow()
            self.update()
            return
        shown = (self._clip, int(self._at + 0.5))
        if self._clip == 'open':
            self._at = min(self._wanted, self._at + GLIDE_STEP)
            if self._at >= self._wanted:
                if not self._done:
                    self._bloom.stop()
                elif shown[1] >= OPEN:      # fully open has been seen: now the heart turns pink
                    self._clip, self._at = 'age', 0.0
                    self._bloom.setInterval(PLAY_MS)
        elif self._clip == 'age':
            self._at += 1
            if self._at >= ukon.drawings('progress').clips['age'][1]:
                self._clip, self._at = 'loop', 0.0
                self._look()
        else:
            self._looked += self._bloom.interval()
            if self._looked >= LOOK_MS:
                self._look()
            if self._bloom.interval() == PLAY_MS:
                self._at = (self._at + 1) % ukon.drawings('progress').clips['loop'][1]
        if (self._clip, int(self._at + 0.5)) != shown:
            # Only the flower's part; wider than its box, as some screen scales draw it a little bigger.
            self.update(self._flower_box.adjusted(-8, -8, 8, 8).toAlignedRect())

    def _paint_flower(self, p: QPainter, card: QRectF) -> None:
        key = (self._clip, int(self._at + 0.5), theme.is_dark(), self.devicePixelRatioF())
        if key != self._picture_key:
            self._picture = ukon.picture('progress', *key, 1)
            self._picture_key = key
        ratio = key[3]
        size = self._picture.deviceIndependentSize()
        centre = self._flower_box.center()
        # On whole pixels of the screen, or the pixel art blurs.
        at = QPointF(round((centre.x() - size.width() / 2) * ratio) / ratio,
                     round((centre.y() - size.height() / 2) * ratio) / ratio)
        radius = 14 if theme.glass_on() else 12
        clip = QPainterPath()
        clip.addRoundedRect(card, radius, radius)
        p.save()
        p.setClipPath(clip, Qt.IntersectClip)
        p.drawPixmap(at, self._picture)
        p.restore()

    def paint_side(self, p: QPainter, card: QRectF) -> None:
        self._wake()                    # it may just have come to the front again
        if not self._bare:
            try:
                self._paint_flower(p, card)
            except Exception:  # noqa: BLE001 - only a flower: what the job says must show without it
                traceback.print_exc()
                self._bare = True
                self._bloom.stop()

    def paintEvent(self, event):
        if self.depth:                  # folded behind the one in front: nothing to move
            self._bloom.stop()
        super().paintEvent(event)

    def showEvent(self, event):
        self._hidden = False
        self._wake()
        super().showEvent(event)

    def hideEvent(self, event):
        self._hidden = True
        self._bloom.stop()
        super().hideEvent(event)
