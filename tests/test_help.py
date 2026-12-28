"""How it works and the tray's words say what the settings are now.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_help.py
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift.app import Controller  # noqa: E402
from dropshift.ui import dialogs  # noqa: E402

KEYS = {'convert': 'shift', 'tools': 'ctrl', 'actions': 'alt'}


class HelpTests(unittest.TestCase):
    def words(self, keys, folder='') -> str:
        dialog = dialogs.WelcomeDialog(keys, folder)
        self.addCleanup(dialog.deleteLater)
        return ' '.join(label.text() for label in dialog.findChildren(QLabel))

    def tip(self, keys) -> str:
        controller = mock.Mock(paused=False)
        controller.settings.keys = keys
        Controller._update_tooltip(controller)
        return controller.tray.set_menu.call_args.args[1]

    def test_where_results_go(self):
        self.assertIn('next to the original', self.words(KEYS))
        chosen = self.words(KEYS, 'D:/Converted')
        self.assertNotIn('next to the original', chosen)
        self.assertIn('the folder chosen in Settings', chosen)

    def test_where_it_is(self):
        dialog = dialogs.WelcomeDialog(KEYS)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog._where.text(), 'It runs in the tray.')
        dialog.set_in_suite(True)
        self.assertEqual(dialog._where.text(), "It is in Hanami's tray icon.")
        out = dialogs.WelcomeDialog(KEYS, in_tray=False)
        self.addCleanup(out.deleteLater)
        self.assertEqual(out._where.text(), 'It opens from Start or from Hanami.')

    def test_only_the_keys_in_use(self):
        keys = dict(KEYS, tools='off')
        for text in (self.words(keys), self.tip(keys)):
            self.assertIn('Shift', text)
            self.assertIn('Alt', text)
            self.assertNotIn('Ctrl', text)

    def test_every_key_off(self):
        keys = dict.fromkeys(KEYS, 'off')
        self.assertIn('keys are off', self.words(keys))
        self.assertIn('keys are off', self.tip(keys))
        self.assertNotIn('press', self.words(keys) + self.tip(keys))


if __name__ == '__main__':
    unittest.main(verbosity=2)
