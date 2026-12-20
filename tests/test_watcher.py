"""The drag watcher, with Windows' key state stood in for: idle, it reads only the mouse button; a key
held before the button went down is no trigger, and one pressed mid-drag is - unless a game has the
mouse or the screen.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_watcher.py
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift import watcher, win32  # noqa: E402


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.down: set[int] = set()
        self.reads: list[int] = []
        self.pos = QPoint(100, 100)

        def key_down(vk):
            self.reads.append(vk)
            return vk in self.down
        self.game = ''
        self.untouched = 0.0
        patches = [mock.patch.object(win32, 'key_down', key_down),
                   mock.patch.object(win32, 'game_in_front', lambda: self.game),
                   mock.patch.object(win32, 'primary_button', lambda: 0x01),
                   mock.patch.object(win32, 'idle_seconds', lambda: self.untouched),
                   mock.patch.object(watcher.QCursor, 'pos', lambda: self.pos)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.watch = watcher.DragWatcher({'convert': 'shift', 'tools': 'ctrl', 'actions': 'alt'})
        self.watch._threshold = 4
        self.triggered = []
        self.watch.triggered.connect(self.triggered.append)

    def test_idle_reads_only_the_button(self):
        self.reads.clear()                      # (the keys are read once as it starts)
        for _ in range(10):
            self.watch._poll()
        self.assertEqual(self.reads, [0x01] * 10)

    def test_it_looks_less_often_while_nothing_is_touched(self):
        # Each poll woke the laptop several times (2026-12-20): nothing touched for a while, the
        # button is looked at every REST_INTERVAL, and every IDLE_INTERVAL again from the first touch.
        self.watch._timer.start(watcher.IDLE_INTERVAL)
        self.untouched = watcher.REST_AFTER - 0.5
        self.watch._poll()
        self.assertEqual(self.watch._timer.interval(), watcher.IDLE_INTERVAL, 'just used: as quick as ever')
        self.untouched = watcher.REST_AFTER + 0.5
        self.watch._poll()
        self.assertEqual(self.watch._timer.interval(), watcher.REST_INTERVAL)
        self.untouched = 0.0
        self.watch._poll()
        self.assertEqual(self.watch._timer.interval(), watcher.IDLE_INTERVAL, 'touched: quick again')
        self.untouched = watcher.REST_AFTER + 5
        self.down = {0x01}                      # a button down is a drag to watch, however long since the last input
        self.watch._poll()
        self.assertEqual(self.watch._timer.interval(), watcher.DRAG_INTERVAL)
        self.down.clear()
        self.watch._poll()
        self.assertEqual(self.watch._timer.interval(), watcher.IDLE_INTERVAL, 'released: as for any idle poll')
        self.watch._timer.stop()

    def test_a_key_held_from_the_start_is_no_trigger_but_one_pressed_mid_drag_is(self):
        shift, ctrl = win32.TRIGGER_KEYS['shift'], win32.TRIGGER_KEYS['ctrl']
        self.down |= {shift, 0x01}               # Shift held as the button goes down (Explorer's move-drag)
        self.watch._poll()
        self.pos = QPoint(140, 100)              # past the drag threshold
        self.watch._poll()
        self.assertEqual(self.triggered, [])
        self.down.add(ctrl)                      # Ctrl pressed mid-drag
        self.watch._poll()
        self.assertEqual(self.triggered, ['tools'])

    def test_no_trigger_while_a_game_has_the_mouse(self):
        # Firing while crouching: the button held, the mouse moved, then Ctrl (2026-12-12).
        ctrl = win32.TRIGGER_KEYS['ctrl']
        for why in ('hidden cursor', 'cursor held', 'full screen'):
            self.game = why
            self.down = {0x01}
            self.watch._poll()
            self.pos = QPoint(self.pos.x() + 40, 100)
            self.watch._poll()
            self.down.add(ctrl)
            self.watch._poll()
            self.down.clear()
            self.watch._poll()
            self.assertEqual(self.triggered, [], why)


class GameInFrontTests(unittest.TestCase):
    """The shapes of a game's window and of a cursor a game keeps, on either display (the user's
    second one is left of and below the main one)."""
    MAIN = (0, 0, 1920, 1080)
    SECOND = (-1920, 719, 0, 1799)

    def test_full_screen_on_either_display(self):
        for whole in (self.MAIN, self.SECOND):
            work = (whole[0], whole[1], whole[2], whole[3] - 48)
            borderless = 0x80000000                         # WS_POPUP
            self.assertTrue(win32.covers_display(borderless, False, whole, whole, work))
            short = (whole[0], whole[1], whole[2], whole[3] - 1)  # VALORANT unfocused, 1 px short
            self.assertTrue(win32.covers_display(borderless, False, short, whole, work))
            titled = win32.WS_CAPTION                       # a window with a title bar, however big
            self.assertFalse(win32.covers_display(titled, False, whole, whole, work))
            half = (whole[0], whole[1], whole[0] + 960, whole[3])
            self.assertFalse(win32.covers_display(borderless, False, half, whole, work))
            self.assertFalse(win32.covers_display(borderless, True, whole, whole, whole))  # maximised

    def test_a_cursor_held_in_a_window(self):
        desktop = (-1920, 0, 1920, 1799)
        self.assertFalse(win32.clip_is_tight(desktop, desktop))
        self.assertTrue(win32.clip_is_tight(self.MAIN, desktop))
        self.assertTrue(win32.clip_is_tight(self.SECOND, desktop))
        self.assertTrue(win32.clip_is_tight((960, 540, 961, 541), desktop))   # pinned to the middle

    def test_it_answers(self):
        self.assertIn(win32.game_in_front(), ('', 'hidden cursor', 'cursor held', 'full screen'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
