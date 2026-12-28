"""A job's pop-up: its small blossom opens with the progress, gliding, turns pink once the job is done
and then sways, and runs no timer while there is nothing to move.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_toast.py
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift import win32  # noqa: E402
from dropshift.ui import suitetheme, suitetoast, theme, ukon  # noqa: E402
from dropshift.ui.toast import GLIDE_MS, LOOK_MS, PLAY_MS, SHADOW, Toast  # noqa: E402


class ToastTests(unittest.TestCase):
    motion = True

    def setUp(self):
        self.battery = False
        for patch in (mock.patch.object(theme, 'motion_on', lambda: self.motion),
                      mock.patch.object(ukon, 'on_battery', lambda: self.battery)):
            patch.start()
            self.addCleanup(patch.stop)
        self.toast = Toast('Converting photo.png to JPG', 'Starting…')
        self.toast.show()
        self.addCleanup(self.toast.deleteLater)
        self.addCleanup(self.toast.hide)

    def frame(self):
        return self.toast._clip, int(self.toast._at + 0.5)

    def step(self, limit=500):
        """The timer's slot by hand until it stops or has started swaying; the frames passed."""
        seen = [self.frame()]
        while self.toast._bloom.isActive() and self.toast._clip != 'loop' and len(seen) < limit:
            self.toast._tick()
            seen.append(self.frame())
        return seen

    def test_no_timer_while_waiting(self):
        self.assertFalse(self.toast._bloom.isActive())
        self.toast.set_progress(0.0)
        self.assertFalse(self.toast._bloom.isActive())
        self.assertEqual(self.frame(), ('open', 0))

    def test_without_its_drawings_the_words_still_show(self):
        self.toast._picture_key = None
        self.toast._bare = False
        with mock.patch.object(ukon, 'picture', side_effect=OSError('gone')), \
                mock.patch('traceback.print_exc') as printed, \
                mock.patch.object(suitetheme, 'draw_line', wraps=suitetheme.draw_line) as words:
            self.toast.set_progress(0.5)
            self.toast.grab()
            self.toast.grab()
        self.assertGreaterEqual(words.call_count, 4)
        printed.assert_called_once()
        self.assertFalse(self.toast._bloom.isActive())

    def test_opening_follows_progress_and_never_goes_back(self):
        self.toast.set_progress(0.5)
        self.assertEqual(self.frame(), ('open', 0), 'not at once')
        self.assertEqual(self.toast._bloom.interval(), GLIDE_MS)
        frames = [at for _, at in self.step()]
        self.assertEqual(frames, sorted(frames))
        self.assertLessEqual(max(b - a for a, b in zip(frames, frames[1:])), 2)
        self.assertEqual(frames[-1], 20)
        self.assertFalse(self.toast._bloom.isActive(), 'caught up')
        self.toast.set_progress(0.2)
        self.assertFalse(self.toast._bloom.isActive())
        self.assertEqual(self.frame(), ('open', 20))

    def test_the_whole_opening_takes_about_a_second(self):
        self.toast.set_progress(1.0)
        ticks = len(self.step()) - 1
        self.assertAlmostEqual(ticks * GLIDE_MS, 1000, delta=100)

    def test_quick_job_still_opens_then_turns_pink_then_sways(self):
        self.toast.finish('Saved photo.jpg')
        seen = self.step()
        clips = [clip for clip, _ in seen]
        self.assertEqual(clips, sorted(clips, key=['open', 'age', 'loop'].index))
        self.assertIn(('open', 39), seen)
        self.assertGreater(clips.count('open'), 25)
        self.assertEqual([at for clip, at in seen if clip == 'age'], list(range(10)))
        self.assertEqual(self.frame(), ('loop', 0))
        self.assertEqual(self.toast._bloom.interval(), PLAY_MS)
        for _ in range(41):
            self.toast._tick()
        self.assertEqual(self.frame(), ('loop', 1), 'round and round')

    def test_error_stops_where_it_is_and_stays_cream(self):
        self.toast.set_progress(0.8)
        for _ in range(5):
            self.toast._tick()
        here = self.frame()
        self.toast.finish('Convert failed', 'no', error=True)
        self.assertFalse(self.toast._bloom.isActive())
        self.toast.grab()
        self.assertFalse(self.toast._bloom.isActive(), 'painting does not wake it')
        self.assertEqual(self.frame(), here)

    def test_holds_still_on_battery(self):
        self.battery = True
        self.toast.finish('Done')
        self.step()
        self.assertEqual(self.frame(), ('loop', 0))
        self.assertEqual(self.toast._bloom.interval(), LOOK_MS)
        self.toast._tick()
        self.assertEqual(self.frame(), ('loop', 0))
        self.battery = False                        # plugged in: seen at the next look
        self.toast._tick()
        self.assertEqual(self.toast._bloom.interval(), PLAY_MS)
        self.assertEqual(self.frame(), ('loop', 1))
        self.battery = True                         # pulled out: seen within 5 s
        for _ in range(LOOK_MS // PLAY_MS):
            self.toast._tick()
        self.assertEqual(self.toast._bloom.interval(), LOOK_MS)

    def test_folded_does_no_timer_work(self):
        self.toast.set_progress(0.5)
        self.toast.depth = 1
        self.toast.grab()
        self.assertFalse(self.toast._bloom.isActive())
        self.toast.set_progress(0.7)
        self.toast.finish('Done')
        self.assertFalse(self.toast._bloom.isActive())
        self.toast.depth = 0
        self.toast.grab()                           # in front again: it goes on
        self.assertTrue(self.toast._bloom.isActive())
        self.step()
        self.toast.depth = 2
        self.toast._tick()
        self.assertFalse(self.toast._bloom.isActive())
        self.assertEqual(self.frame(), ('loop', 0))

    def test_hidden_stops_the_timer(self):
        self.toast.finish('Done')
        self.toast.hide()
        self.assertFalse(self.toast._bloom.isActive())

    def test_motion_off_shows_the_right_frame_at_once(self):
        self.motion = False
        self.toast.set_progress(0.5)
        self.assertEqual(self.frame(), ('open', 20))
        self.toast.grab()
        self.assertFalse(self.toast._bloom.isActive())
        self.toast.finish('Done')
        self.assertEqual(self.frame(), ('loop', 0))
        self.toast.grab()
        self.assertFalse(self.toast._bloom.isActive())

    def test_motion_off_error_stays(self):
        self.motion = False
        self.toast.set_progress(0.5)
        self.toast.finish('Failed', error=True)
        self.assertEqual(self.frame(), ('open', 20))

    def test_only_the_flower_is_repainted_and_not_unpacked_twice(self):
        with mock.patch.object(ukon, 'picture', wraps=ukon.picture) as picture:
            self.toast.grab()
            self.toast.grab()
        self.assertLessEqual(picture.call_count, 1)
        self.toast.set_progress(1.0)
        with mock.patch.object(self.toast, 'update') as update:
            self.toast._tick()
        (rect,), _ = update.call_args
        self.assertIsInstance(rect, QRect)
        self.assertLess(rect.width(), self.toast.width() / 2)

    def test_words_and_track_start_right_of_the_flower(self):
        words, rects = [], []

        class Recording(QPainter):
            def drawRoundedRect(self, rect, *args):
                rects.append(rect)
                super().drawRoundedRect(rect, *args)

        self.toast.set_progress(0.5)
        with mock.patch.object(suitetoast, 'QPainter', Recording), \
                mock.patch.object(suitetheme, 'draw_line', lambda p, rect, *args: words.append(rect)):
            self.toast.grab()
        right = SHADOW + 70                         # the flower's box ends here
        self.assertEqual(len(words), 2)
        self.assertTrue(all(rect.left() >= right for rect in words))
        tracks = [rect for rect in rects if rect.height() == 4]
        self.assertEqual(len(tracks), 2)
        self.assertTrue(all(rect.left() >= right for rect in tracks))

    def test_it_stays_while_the_job_runs_and_then_has_its_time(self):
        self.assertFalse(self.toast._timer.isActive())
        self.toast.set_progress(0.5)
        self.assertFalse(self.toast._timer.isActive())
        with mock.patch.object(self.toast, 'close_toast') as closed:
            self.click(self.toast._card.center())       # still going: only its x puts it away
        closed.assert_not_called()
        self.toast.finish('Done')
        self.assertEqual(self.toast._timer.interval(), suitetoast.LINGER)
        self.assertTrue(self.toast._timer.isActive())

    def test_show_in_folder_by_the_button_or_the_card(self):
        for spot in ('_action_rect', '_card'):
            toast = Toast('Converting')
            self.addCleanup(toast.deleteLater)
            toast.finish('Saved test_toast.py', outputs=[Path(__file__)])
            self.assertEqual(toast.action[0], 'Show in folder')
            with mock.patch.object(win32, 'show_in_explorer') as show, mock.patch.object(toast, 'close_toast'):
                self.click(getattr(toast, spot).center(), toast)
            show.assert_called_once_with(Path(__file__))

    def click(self, spot, toast=None):
        QTest.mouseClick(toast or self.toast, Qt.LeftButton, pos=spot.toPoint())


if __name__ == '__main__':
    unittest.main(verbosity=2)
