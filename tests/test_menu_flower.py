"""The drop menu's blossom: it lies under the menu's contents, dimmed under the small text, sways only
while the menu shows, and holds still on battery or with animations off.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_menu_flower.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QMimeData, QPoint, QRectF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift import menu as menu_module  # noqa: E402
from dropshift.menu import DIM, FLOWER_NUDGE, SWAY_MS, DropMenu  # noqa: E402
from dropshift.settings import Settings  # noqa: E402
from dropshift.ui import theme, ukon  # noqa: E402
from dropshift.ui.dialogs import WelcomeDialog  # noqa: E402
from dropshift.ui.home import HomeWindow, Results  # noqa: E402


class FlowerTests(unittest.TestCase):
    def setUp(self):
        self.battery, self.motion, self.dark = False, True, True
        for patch in (mock.patch.object(theme, 'motion_on', lambda: self.motion),
                      mock.patch.object(theme, 'is_dark', lambda: self.dark),
                      mock.patch.object(ukon, 'on_battery', lambda: self.battery),
                      mock.patch.object(menu_module.win32, 'nudge_cursor', lambda: None)):
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.picture = Path(folder.name) / 'holiday.png'
        self.picture.write_bytes(b'0' * 100)
        self.menu = DropMenu({'convert': 'shift', 'tools': 'ctrl', 'actions': 'alt'})
        self.addCleanup(self.menu.deleteLater)
        self.addCleanup(self.menu.dismiss)

    def show(self, mode='convert'):
        """Opened, and handed the files by a drag."""
        self.menu.open(mode, QPoint(300, 300))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.picture))])
        self.mime = mime                            # the event does not keep it
        event = QDragEnterEvent(QPoint(1, 1), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.menu.dragEnterEvent(event)
        self.assertTrue(event.isAccepted())

    def shade_at(self, x, y):
        """How much of the flower is left at that spot of the card."""
        shade = self.menu._mask
        ratio = shade.devicePixelRatio()
        return shade.pixelColor(int(x * ratio), int(y * ratio)).alpha() / 255

    def test_nothing_while_it_only_waits_for_a_drag(self):
        with mock.patch.object(ukon, 'image', wraps=ukon.image) as image:
            self.menu.open('convert', QPoint(300, 300))
            self.menu.grab()
        image.assert_not_called()
        self.assertFalse(self.menu._sway.isActive())

    def test_paints_the_flower_under_the_contents(self):
        self.show()
        with_flower = self.menu.grab().toImage()
        self.assertFalse(self.menu._picture.isNull())
        with mock.patch.object(self.menu, '_paint_flower', lambda p: None):
            without = self.menu.grab().toImage()
        self.assertNotEqual(with_flower, without)
        card = self.menu._card
        size = self.menu._picture.deviceIndependentSize()
        drawn = ukon.drawings('menu')
        for at, start, centre, nudge in ((drawn.middle[0], self.menu._spot.x(), card.center().x(), FLOWER_NUDGE[0]),
                                         (drawn.middle[1], self.menu._spot.y(), card.center().y(), FLOWER_NUDGE[1])):
            self.assertAlmostEqual(start + at * size.width() / drawn.width - centre, nudge, delta=1)
        self.assertGreater(size.width(), card.width() - 10)

    def test_its_branch_comes_in_over_the_top_or_the_right_of_every_menu(self):
        for mode in ('convert', 'tools', 'actions'):
            with self.subTest(mode):
                self.show(mode)
                self.menu.grab()
                self.assertLessEqual(self.menu._spot.top(), self.menu._card.top())
                self.assertGreaterEqual(self.menu._spot.right(), self.menu._card.right())
                self.menu.dismiss()

    def test_sways_while_shown_and_stops_when_hidden(self):
        self.show()
        self.assertTrue(self.menu._sway.isActive())
        self.assertEqual(self.menu._sway.interval(), SWAY_MS)
        self.menu.grab()
        first = self.menu._picture.copy()
        for _ in range(15):
            self.menu._tick()
        self.menu.grab()
        self.assertEqual(self.menu._at, 15)
        self.assertNotEqual(self.menu._picture, first)
        self.menu.dismiss()
        self.assertFalse(self.menu._sway.isActive())
        self.assertIsNone(self.menu._picture)
        self.menu.open('convert', QPoint(300, 300))
        self.assertFalse(self.menu._sway.isActive(), 'not until there are files')

    def test_the_loop_comes_round(self):
        self.show()
        for _ in range(61):
            self.menu._tick()
        self.assertEqual(self.menu._at, 1)

    def test_a_frame_repaints_within_the_card(self):
        self.show()
        self.menu.grab()
        with mock.patch.object(self.menu, 'update') as update:
            self.menu._tick()
        (area,), _ = update.call_args
        self.assertFalse(area.isEmpty())
        self.assertTrue(self.menu._card.toAlignedRect().contains(area))

    def test_holds_still_on_battery(self):
        self.battery = True
        self.show()
        self.assertFalse(self.menu._sway.isActive())
        self.menu.grab()
        self.assertFalse(self.menu._picture.isNull(), 'still, but there')
        self.battery = False
        self.menu._relayout()
        self.assertTrue(self.menu._sway.isActive())
        self.battery = True                         # pulled out while it shows
        self.menu._tick()
        self.assertFalse(self.menu._sway.isActive())
        self.assertEqual(self.menu._at, 0)

    def test_holds_still_with_animations_off(self):
        self.motion = False
        self.show()
        self.assertFalse(self.menu._sway.isActive())
        self.motion = True
        self.menu._move()
        self.assertTrue(self.menu._sway.isActive())
        self.motion = False                         # turned off while it shows
        self.menu._tick()
        self.assertFalse(self.menu._sway.isActive())

    def test_without_its_drawings_the_choices_still_show(self):
        with mock.patch.object(ukon, 'image', side_effect=OSError('gone')), \
                mock.patch('traceback.print_exc') as printed, \
                mock.patch.object(self.menu, '_paint_footer', wraps=self.menu._paint_footer) as footer:
            self.menu.prepare()
            self.show()
            self.menu.grab()
            self.menu.grab()
        footer.assert_called()
        printed.assert_called_once()
        self.assertFalse(self.menu._sway.isActive())

    def test_small_text_is_dimmed_in_both_themes(self):
        for dark in (True, False):
            self.dark = dark
            full, low = DIM[dark]
            self.show()
            self.menu.grab()
            card = self.menu._card
            tabs = [i.rect for i in self.menu._items if i.kind == 'tab']
            self.assertEqual(len(tabs), 3)
            label = self.menu._labels[0][0]
            places = [QRectF(self.menu._badge().right() + 10, self.menu._badge().top(), 120, 40),
                      QRectF(self.menu._footer_rect().left(), self.menu._footer_rect().top() + 4, 160, 18),
                      QRectF(label.left(), label.top() + 6, 40, 16), *tabs]
            for place in places:
                middle = place.center() - card.topLeft()
                self.assertLess(self.shade_at(middle.x(), middle.y()), (full + low) / 2, (dark, place))
            # Right of the header's words, nothing lies over it.
            self.assertAlmostEqual(self.shade_at(card.width() - 20, 30), full, delta=0.02)
            self.menu.dismiss()

    def test_the_words_of_an_empty_menu_are_dimmed(self):
        self.show()
        with mock.patch.object(menu_module.catalog, 'ops_for', lambda *a: []):
            self.menu._relayout()
        self.assertTrue(self.menu._empty)
        self.assertEqual(len(self.menu._words), 6, 'header, footer, three tabs and the message')

    def test_the_mask_is_kept_until_something_changes(self):
        self.show()
        self.menu.grab()
        mask = self.menu._mask
        self.menu._tick()
        self.menu.grab()
        self.menu._hover = next(i for i in self.menu._items if i.kind == 'op')
        self.menu.grab()
        self.assertIs(self.menu._mask, mask, 'not for a frame or a hover')
        self.dark = False
        self.menu.grab()
        self.assertIsNot(self.menu._mask, mask)
        mask = self.menu._mask
        self.menu.set_mode('tools')
        self.menu.grab()
        self.assertIsNot(self.menu._mask, mask)

    def test_prepare_reads_the_flower_without_showing_anything(self):
        self.menu.prepare()
        self.assertFalse(self.menu.isVisible())
        self.assertFalse(self.menu._sway.isActive())


class WindowsTests(unittest.TestCase):
    def test_home_and_welcome_have_the_flower_in_place_of_the_photo(self):
        settings = Settings()
        controller = SimpleNamespace(settings=settings, results=Results(), paused=False)
        for window in (HomeWindow(controller), WelcomeDialog(settings.keys)):
            with self.subTest(type(window).__name__):
                self.addCleanup(window.deleteLater)
                self.addCleanup(window.hide)
                window.show()
                QApplication.processEvents()
                bed = window.blossom._bed
                self.assertIs([w for w in window.children() if isinstance(w, QWidget)][0], bed)
                self.assertEqual(bed.geometry(), window.blossom.rect())
                window.blossom._find_words()
                self.assertTrue(window.blossom._words, 'dimmed under its words')
        self.assertEqual(list(Path(theme.__file__).parent.glob('*.jpg')), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
