"""The petals of a drop: inside their own window all the way, gone within 2 seconds, never in the way.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_burst.py
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QPoint, QRectF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift.app import Controller  # noqa: E402
from dropshift.ui import burst, theme, ukon  # noqa: E402


class BurstTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        patches = [mock.patch.object(burst.time, 'perf_counter', lambda: self.now),
                   mock.patch.object(theme, 'motion_on', lambda: True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.petals = burst.PetalBurst()
        self.addCleanup(self.petals.deleteLater)
        self.addCleanup(self.petals.stop)
        self.spot = app.primaryScreen().geometry().center()

    def step(self, age: float):
        self.now = 100.0 + age
        self.petals._step()

    def test_petals_stay_inside_the_window_all_the_way(self):
        self.petals.throw(self.spot)
        window = QRectF(self.petals.rect())
        self.assertEqual(len(self.petals._shown), 22)
        for ms in range(0, int(burst.LASTS * 1000), 4):
            self.step(ms / 1000)
            for where, picture, opacity in self.petals._shown:
                there = QRectF(where, picture.deviceIndependentSize())
                self.assertTrue(window.contains(there), f'{there} outside {window} at {ms} ms')
                self.assertTrue(0 < opacity <= 1)

    def test_it_ends_by_itself_within_2_seconds(self):
        self.petals.throw(self.spot)
        self.assertTrue(self.petals.isVisible() and self.petals._timer.isActive())
        self.assertLess(burst.LASTS, 2)
        self.now += 2.0
        QTest.qWait(80)             # its own timer, not a step from here
        self.assertFalse(self.petals.isVisible())
        self.assertFalse(self.petals._timer.isActive())
        self.assertEqual(self.petals._pictures, {})

    def test_the_place_goes_by_the_clock_not_by_ticks(self):
        self.petals.throw(self.spot)
        self.step(0.6)
        once = [where for where, *_ in self.petals._shown]
        self.now = 100.0
        self.petals.throw(self.spot)
        for ms in range(0, 601, 20):
            self.step(ms / 1000)
        self.assertEqual([where for where, *_ in self.petals._shown], once)

    def test_nothing_with_motion_off(self):
        with mock.patch.object(theme, 'motion_on', lambda: False), \
                mock.patch.object(ukon, 'picture') as picture:
            self.petals.throw(self.spot)
        self.assertFalse(self.petals.isVisible())
        self.assertFalse(self.petals._timer.isActive())
        picture.assert_not_called()

    def test_input_goes_through_and_focus_stays(self):
        flags = self.petals.windowFlags()
        for flag in (Qt.FramelessWindowHint, Qt.WindowStaysOnTopHint, Qt.WindowDoesNotAcceptFocus,
                     Qt.WindowTransparentForInput, Qt.NoDropShadowWindowHint):
            self.assertTrue(flags & flag, flag)
        self.assertEqual(self.petals.windowType(), Qt.Tool)
        for attribute in (Qt.WA_TranslucentBackground, Qt.WA_ShowWithoutActivating,
                          Qt.WA_TransparentForMouseEvents):
            self.assertTrue(self.petals.testAttribute(attribute), attribute)

    def test_a_second_throw_moves_it(self):
        self.petals.throw(self.spot)
        first = self.petals.geometry()
        self.step(1.0)
        self.petals.throw(self.spot + QPoint(40, 25))
        self.assertEqual(self.petals.geometry(), first.translated(40, 25))
        self.assertEqual(len(self.petals._shown), 22, 'from the start again')
        self.assertTrue(self.petals.isVisible() and self.petals._timer.isActive())

    def test_at_a_screen_edge_it_stays_on_that_screen(self):
        screen = app.primaryScreen().geometry()
        self.petals.throw(screen.topLeft() + QPoint(3, 3))
        self.assertTrue(screen.contains(self.petals.geometry()))

    def test_every_frame_asked_for_exists(self):
        asked, real = [], ukon.picture

        def picture(name, clip, at, *rest):
            asked.append((clip, at))
            return real(name, clip, at, *rest)

        with mock.patch.object(ukon, 'picture', picture):
            self.petals.throw(self.spot)
            for ms in range(0, int(burst.LASTS * 1000) + 20, 5):
                self.step(ms / 1000)
        clips = ukon.drawings('petals').clips
        self.assertTrue(asked)
        for clip, at in asked:
            self.assertIn(clip, clips)
            self.assertTrue(0 <= at < clips[clip][1] == 192, (clip, at))


class WiringTests(unittest.TestCase):
    """Controller._dropped on its own: a whole Controller would start the watcher and the tray."""

    def controller(self, throw):
        it = Controller.__new__(Controller)
        Controller.__base__.__init__(it)
        self.done = []
        it.perform = lambda op, paths: self.done.append((op, paths))
        it.petals = mock.Mock()
        it.petals.throw.side_effect = throw
        return it

    def test_the_job_does_not_wait_and_petals_follow(self):
        it = self.controller(None)
        op = mock.Mock(gui_thread=False)
        it._dropped(op, ['a'])
        self.assertEqual(self.done, [(op, ['a'])])
        it.petals.throw.assert_not_called()
        QTest.qWait(30)
        it.petals.throw.assert_called_once()

    def test_petals_that_fail_leave_the_job_be(self):
        it = self.controller(RuntimeError('no petals'))
        with mock.patch('traceback.print_exc') as printed:
            op = mock.Mock(gui_thread=False)
            it._dropped(op, ['a'])
            QTest.qWait(30)
        self.assertEqual(self.done, [(op, ['a'])])
        printed.assert_called_once()

    def test_no_petals_over_work_that_holds_the_event_loop(self):
        it = self.controller(None)
        it._dropped(mock.Mock(gui_thread=True), ['a'])
        QTest.qWait(30)
        self.assertEqual(len(self.done), 1)
        it.petals.throw.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
