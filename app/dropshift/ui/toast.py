"""Small cards in the corner of the screen showing each job's progress and result."""

from __future__ import annotations

import traceback
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget

from .. import win32
from . import icons, suitesettings, theme, ukon

SHADOW = 0 if theme.glass_on() else 14       # on glass, Windows draws the shadow
WIDTH = 330
HEIGHT = 74
LINGER = 6000       # ms a finished toast stays up (not counting while hovered)
TEXT_LEFT = 72      # px into the card, past the blossom
OPEN = 39           # the blossom's fully open frame
GLIDE_MS = 30       # between frames while it opens
GLIDE_STEP = OPEN * GLIDE_MS / 1000     # frames: never faster than all of it in a second
PLAY_MS = 100       # ...and while it turns pink and sways (10 fps)
LOOK_MS = 5000      # between looks at the battery


class Toast(QWidget):
    closed = Signal(object)
    hovered = Signal(bool)          # the pointer came onto it (True) or left it

    def __init__(self, title: str, detail: str = ''):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        theme.frost(self, own_mode=True)       # light or dark by what is behind it
        self.setMouseTracking(True)
        self.resize(WIDTH + 2 * SHADOW, HEIGHT + 2 * SHADOW)
        self.title, self.detail = title, detail
        self.fraction: float | None = 0.0
        self.error = False
        self.outputs: list[Path] = []
        self._hover = ''
        self.depth = 0              # in the stack: 0 in front, or how many are in front of it, folded
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_toast)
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
    def _card(self) -> QRectF:
        return QRectF(SHADOW, SHADOW, WIDTH, HEIGHT)

    @property
    def _close_rect(self) -> QRectF:
        return QRectF(self._card.right() - 30, self._card.top() + 8, 22, 22)

    @property
    def _show_rect(self) -> QRectF:
        return QRectF(self._card.right() - 112, self._card.bottom() - 30, 100, 22)

    @property
    def _flower_box(self) -> QRectF:
        return QRectF(self._card.left() + 2, self._card.top() - 1, 68, 78)

    def set_progress(self, fraction: float) -> None:
        self.fraction = fraction
        # Never back: a lower number mustn't close the flower again.
        self._wanted = max(self._wanted, OPEN * max(0.0, min(1.0, fraction)))
        self._follow()
        self.update()

    def finish(self, title: str, detail: str = '', outputs: list[Path] | None = None,
               error: bool = False) -> None:
        self.title, self.detail, self.error = title, detail, error
        self.outputs = [p for p in (outputs or []) if p.exists()]
        self.fraction = None
        if error:                   # it stops where it is, and doesn't turn pink
            self._wanted = self._at
            self._done = False
            self._bloom.stop()
        else:
            self._wanted, self._done = float(OPEN), True
            self._follow()
        self.update()
        self._timer.start(LINGER * (2 if error else 1))

    def close_toast(self) -> None:
        theme.fade_out(self, self._closed)

    def _closed(self) -> None:
        self.hide()
        self.closed.emit(self)
        self.deleteLater()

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

    def showEvent(self, event):
        self._hidden = False
        self._wake()
        super().showEvent(event)

    def hideEvent(self, event):
        self._hidden = True
        self._bloom.stop()
        super().hideEvent(event)

    # ------------------------------------------------------------------ mouse

    def enterEvent(self, event):
        self._timer.stop()
        self.hovered.emit(True)

    def leaveEvent(self, event):
        self._hover = ''
        self.update()
        self.hovered.emit(False)
        if self.fraction is None:
            self._timer.start(LINGER // 2)

    def mouseMoveEvent(self, event):
        pos = event.position()
        hover = 'close' if self._close_rect.contains(pos) else (
            'show' if self.outputs and self._show_rect.contains(pos) else '')
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.PointingHandCursor if hover else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event):
        pos = event.position()
        if self._close_rect.contains(pos):
            self.close_toast()
        elif self.outputs and (self._show_rect.contains(pos) or self._card.contains(pos)):
            win32.show_in_explorer(self.outputs[0])
            self.close_toast()

    # ------------------------------------------------------------------ painting

    @theme.in_mode
    def paintEvent(self, event):
        c = theme.colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        card = suitesettings.toast_card(self._card, self.depth)
        if theme.glass_on():
            theme.paint_glass(p, card)
        else:
            theme.paint_shadow(p, card, 12, SHADOW - 2, c.shadow)
            p.setPen(c.border)
            p.setBrush(c.card)
            p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        if self.depth:                  # folded behind the one in front: only its edge shows
            self._bloom.stop()
            p.end()
            return

        self._wake()                    # it may just have come to the front again
        if not self._bare:
            try:
                self._paint_flower(p, card)
            except Exception:  # noqa: BLE001 - only a flower: what the job says must show without it
                traceback.print_exc()
                self._bare = True
                self._bloom.stop()
        left, width = card.left() + TEXT_LEFT, card.width() - TEXT_LEFT - 40
        p.setFont(theme.font(9.5, QFont.DemiBold))
        p.setPen(c.error if self.error else c.text)
        metrics = QFontMetrics(p.font())
        theme.draw_line(p, QRectF(left, card.top() + 10, width, 22), Qt.AlignVCenter,
                   metrics.elidedText(self.title, Qt.ElideMiddle, int(width)))
        p.setFont(theme.font(9))
        p.setPen(c.dim)
        metrics = QFontMetrics(p.font())
        detail_w = width + 30 if not self.outputs else width - 80
        theme.draw_line(p, QRectF(left, card.top() + 32, detail_w, 18), Qt.AlignVCenter,
                   metrics.elidedText(self.detail, Qt.ElideRight, int(detail_w)))

        if self.fraction is not None:
            track = QRectF(left, card.bottom() - 18, card.width() - TEXT_LEFT - 16, 4)
            p.setPen(Qt.NoPen)
            p.setBrush(c.track)
            p.drawRoundedRect(track, 2, 2)
            p.setBrush(c.hover)
            done = QRectF(track)
            done.setWidth(max(4.0, track.width() * self.fraction))
            p.drawRoundedRect(done, 2, 2)
        elif self.outputs:
            p.setPen(Qt.NoPen)
            p.setBrush(c.hover if self._hover == 'show' else c.chip)
            p.drawRoundedRect(self._show_rect, 7, 7)
            p.setFont(theme.font(9, QFont.DemiBold))
            p.setPen(c.hover_text if self._hover == 'show' else c.text)
            p.drawText(self._show_rect, Qt.AlignCenter, 'Show in folder')

        p.drawPixmap(self._close_rect.adjusted(4, 4, -4, -4).toRect(),
                     icons.glyph('close_x', c.text if self._hover == 'close' else c.dim, 14, 2))
        p.end()


class ToastStack:
    """Keeps toasts stacked upwards from the bottom-right corner."""

    def __init__(self):
        self._toasts: list[Toast] = []
        self._spread = False
        self._fold = QTimer()           # the pointer gone from all of them: folded again, a moment later
        self._fold.setSingleShot(True)
        self._fold.setInterval(200)
        self._fold.timeout.connect(lambda: self._spread_out(False))

    def show(self, title: str, detail: str = '') -> Toast:
        toast = Toast(title, detail)
        toast.closed.connect(self._closed)
        toast.hovered.connect(self._hovered)
        self._toasts.append(toast)
        self._reflow()
        toast.show()
        return toast

    def _closed(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        self._reflow()

    def _hovered(self, on: bool) -> None:
        if on:
            self._fold.stop()
            self._spread_out(True)
        else:
            self._fold.start()

    def _spread_out(self, spread: bool) -> None:
        if spread != self._spread:
            self._spread = spread
            self._reflow()

    def _reflow(self) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        suitesettings.stack_toasts(self._toasts, QPoint(area.right() - 8, area.bottom() - 8), SHADOW, self._spread)
