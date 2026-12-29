"""The home window, its Latest files, and Settings saving as each thing changes.

    %LOCALAPPDATA%\\DropshiftBuild\\venv\\Scripts\\python.exe tests\\test_home.py
"""

import dataclasses
import itertools
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['DROPSHIFT_DEV'] = '1'           # no welcome card
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QSettings, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

app = QApplication.instance() or QApplication([])

from dropshift import app as app_module  # noqa: E402
from dropshift import catalog, web, win32  # noqa: E402
from dropshift.jobs import Job, UserError  # noqa: E402
from dropshift.settings import Settings  # noqa: E402
from dropshift.ui import dialogs, home, suitebar, suitesettings, theme  # noqa: E402

theme.install(app)


# Under the stand-in for Windows of a Linux run, where there is one, as this process is.
SCALED = """
import sys, unittest, runpy
if sys.platform != 'win32':
    try:
        import winshim
    except ImportError:
        pass
tests = runpy.run_path(sys.argv[1])
suite = unittest.defaultTestLoader.loadTestsFromTestCase(tests['Lines'])
sys.exit(not unittest.TextTestRunner().run(suite).wasSuccessful())
"""


class HomeCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        ini = str(self.folder / 'settings.ini')

        class Kept(Settings):
            def __init__(self):
                self._store = QSettings(ini, QSettings.IniFormat)

        self.startup = False
        patches = [mock.patch.object(app_module, 'Settings', Kept),
                   mock.patch.object(app_module, 'SuiteTray'),
                   mock.patch.object(app_module.Controller, '_listen'),
                   mock.patch.object(app_module.DragWatcher, 'start'),
                   mock.patch.object(app_module.DragWatcher, 'stop'),
                   mock.patch.object(app_module.suiteocr, 'available', return_value=False),
                   mock.patch.object(win32, 'starts_with_windows', lambda: self.startup),
                   mock.patch.object(win32, 'set_start_with_windows',
                                     lambda on: setattr(self, 'startup', on))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.controller = app_module.Controller()
        self.addCleanup(self.close)

    def close(self):
        window = self.controller._home
        if window is not None:
            window.close()
            window.deleteLater()

    def open(self):
        self.controller.show_home()
        app.processEvents()
        return self.controller._home

    def words(self, window) -> str:
        return ' | '.join(line.text() for line in window.findChildren(QLabel) if line.isVisibleTo(window))

    def button(self, window, text) -> QPushButton:
        return next(b for b in window.findChildren(QPushButton) if b.text() == text and b.isVisibleTo(window))


class Opening(HomeCase):
    def test_a_start_shows_nothing_until_asked(self):
        self.assertIsNone(self.controller._home)
        self.controller.command('startup')
        self.assertIsNone(self.controller._home)
        self.controller.command('show')
        self.assertTrue(self.controller._home.isVisible())
        self.assertIsNone(self.controller._home.settings_page)

    def test_opened_by_hand_it_shows(self):
        self.controller.settings.welcomed = True
        with mock.patch.dict(os.environ, DROPSHIFT_DEV='0'):
            controller = app_module.Controller(startup=False)
        self.assertTrue(controller._home.isVisible())
        controller._home.close()

    def test_the_first_start_welcomes_then_shows_the_window(self):
        with mock.patch.dict(os.environ, DROPSHIFT_DEV='0'):
            controller = app_module.Controller(startup=False)
        self.assertIsNone(controller._home)
        controller._welcome.accept()
        self.assertTrue(controller._home.isVisible())
        controller._home.close()

    def test_a_start_at_sign_in_shows_nothing(self):
        with mock.patch.dict(os.environ, DROPSHIFT_DEV='0'), \
                mock.patch.object(app_module, 'WelcomeDialog') as welcome:
            controller = app_module.Controller(startup=True)
        welcome.assert_not_called()
        self.assertIsNone(controller._home)
        self.assertFalse(controller.settings.welcomed)

    def test_opened_by_hand_after_sign_in_it_welcomes_first(self):
        for open_it in (lambda c: c.command('show'), lambda c: c._tray_clicked('open')):
            self.controller.settings.welcomed = False
            with mock.patch.dict(os.environ, DROPSHIFT_DEV='0'):
                controller = app_module.Controller(startup=True)
                open_it(controller)
            self.assertIsNone(controller._home)
            controller._welcome.accept()
            self.assertTrue(controller._home.isVisible())
            self.assertTrue(controller.settings.welcomed)
            controller._home.close()

    def test_a_second_start_lets_the_running_one_come_forward(self):
        done = []
        socket = mock.Mock()
        socket.waitForConnected.return_value = True
        socket.write.side_effect = lambda _: done.append('asked')
        with mock.patch.object(app_module, 'QLocalSocket', return_value=socket), \
                mock.patch.object(app_module, 'server_pid', return_value=42), \
                mock.patch.object(app_module, 'let_forward', lambda pid: done.append(pid)):
            self.assertTrue(app_module.send('show'))
        self.assertEqual(done, [42, 'asked'])

    def test_quitting_from_the_first_welcome_opens_no_window(self):
        with mock.patch.dict(os.environ, DROPSHIFT_DEV='0'):
            controller = app_module.Controller(startup=False)
        with mock.patch.object(app_module.QApplication, 'quit', app.closeAllWindows), \
                mock.patch.object(controller, 'show_home') as shown:
            controller.quit()
        shown.assert_not_called()

    def test_a_hanami_that_will_not_start_is_said(self):
        window = self.open()
        with mock.patch.object(suitebar, 'open_hanami', return_value=False), \
                mock.patch.object(self.controller.toasts, 'show') as said:
            window.bar.hanami_button.click()
        self.assertEqual(said.call_args.args[0], "Hanami couldn't be opened")
        self.assertTrue(said.call_args.kwargs['error'])

    def test_the_logo_has_the_screens_own_pixels(self):
        shown = self.open().bar.logo.pixmap()
        self.assertEqual(shown.width(), round(suitebar.LOGO * shown.devicePixelRatio()))
        self.assertEqual(shown.devicePixelRatio(), app.primaryScreen().devicePixelRatio())

    def test_a_card_put_away_while_its_job_runs(self):
        for error, said in (('', 'Saved a.png'), ('This video has no sound', 'PNG failed')):
            job = Job(catalog.BY_ID['convert.image.png'], [self.folder / 'photo.jpg'], [])
            (self.folder / 'a.png').write_bytes(b'x')
            if not error:
                job.add(self.folder / 'a.png')
            card = self.controller._job_card('Converting photo.jpg to PNG')
            card.close_toast()
            QTest.qWait(600)                        # faded out and deleted
            card.set_progress(0.5)
            card.finish('Too late')
            self.controller._finished(job, error, card)
            self.assertEqual(self.controller.toasts.titles()[-1], said)
        self.controller.toasts.close_all()

    def test_corner_cards_go_in_one_stack(self):
        self.assertIs(self.controller.tray.toasts, self.controller.toasts)

    def test_the_tray_opens_it(self):
        items = self.controller.tray.set_menu.call_args.args[0]
        self.assertEqual((items[0]['id'], items[0]['text'], items[0].get('default')),
                         ('open', 'Open Dropshift', True))
        self.assertEqual([i['id'] for i in items if i.get('default')], ['open'])
        self.controller._tray_clicked('open')
        self.assertIsNone(self.controller._home.settings_page)
        self.controller._tray_clicked('settings')
        self.assertIsNotNone(self.controller._home.settings_page)

    def test_settings_command_and_esc(self):
        self.controller.command('settings')
        window = self.controller._home
        self.assertIsNotNone(window.settings_page)
        self.assertFalse(window.settings_button.isVisible())
        QTest.keyClick(window.settings_page, Qt.Key_Return)
        self.assertIsNotNone(window.settings_page)
        QTest.keyClick(window.settings_page, Qt.Key_Escape)
        self.assertIsNone(window.settings_page)
        self.assertTrue(window.isVisible())
        self.assertTrue(window.settings_button.isVisible())
        QTest.keyClick(window, Qt.Key_Escape)
        self.assertFalse(window.isVisible())

    def test_closing_leaves_settings_and_hides(self):
        self.controller.show_settings()
        window = self.controller._home
        window.close()
        self.assertFalse(window.isVisible())
        self.assertIsNone(window.settings_page)

    def test_hidden_it_runs_no_timers(self):
        window = self.open()
        window.close()
        app.processEvents()
        self.assertFalse([t for t in window.findChildren(QTimer) if t.isActive()])


class Keys(HomeCase):
    def test_the_keys_as_they_are_now(self):
        window = self.open()
        words = self.words(window)
        for text in ('Shift', 'Ctrl', 'Alt', 'Convert', 'Tools', 'Actions'):
            self.assertIn(text, words)
        page = window.show_settings()
        combo = page._combos['tools']
        combo.setCurrentIndex(3)            # Off, saved at once
        self.assertEqual(self.controller.settings.keys['tools'], 'off')
        self.assertEqual(self.controller.menu.keys['tools'], 'off')
        window.close_settings()
        app.processEvents()
        words = self.words(window)
        self.assertNotIn('Ctrl', words)
        self.assertIn('Tools has no key', words)

    def test_one_key_for_two_menus_is_not_saved(self):
        page = self.controller.show_settings() or self.controller._home.settings_page
        page._combos['tools'].setCurrentIndex(0)    # Shift, which Convert has
        self.assertEqual(self.controller.settings.keys['tools'], 'ctrl')
        self.assertIn('already opens Convert', page._key_notes['tools'].text())
        self.assertFalse(page._key_notes['tools'].isHidden())
        page._combos['convert'].setCurrentIndex(1)  # Ctrl: the two swapped, so both fit
        self.assertEqual(self.controller.settings.keys, {'convert': 'ctrl', 'tools': 'shift', 'actions': 'alt'})
        self.assertTrue(page._key_notes['tools'].isHidden())

    def test_every_change_from_every_state(self):
        # Hundreds of saves in a second: kept in memory, as this test's file can be held for a moment by
        # another program (a virus scanner). The app itself saves to the registry, not to a file.
        saving = mock.patch.object(Settings, 'saved', return_value=True)
        saving.start()
        self.addCleanup(saving.stop)
        page = self.open().show_settings()
        values = [value for _, value in dialogs.KEY_CHOICES]
        modes = list(catalog.MODES)

        def fits(keys):
            used = [k for k in keys if k != 'off']
            return len(used) == len(set(used))

        def put(saved, chosen):
            self.controller.settings.keys = dict(zip(modes, saved))
            self.controller.keys_changed()
            for mode, value in zip(modes, chosen):
                dialogs._set_quietly(page._combos[mode], values.index(value))

        todo = [(keys, keys) for keys in itertools.product(values, repeat=3) if fits(keys)]
        seen = set(todo)
        while todo:
            saved, chosen = todo.pop()
            for i, value in itertools.product(range(3), values):
                if value == chosen[i]:
                    continue
                wanted = chosen[:i] + (value,) + chosen[i + 1:]
                put(saved, chosen)
                dialogs._set_quietly(page._combos[modes[i]], values.index(value))
                page._keys_changed()        # called, not signalled, so an error fails the test
                keys = self.controller.settings.keys
                now = tuple(keys[m] for m in modes)
                where = (saved, chosen, wanted, now)
                self.assertTrue(fits(now), where)
                self.assertEqual(self.controller.menu.keys, keys, where)
                for n, mode in enumerate(modes):
                    waiting = wanted[n] != now[n]
                    self.assertEqual(not page._key_notes[mode].isHidden(), waiting, where)
                    if waiting:             # only for a key another menu has
                        self.assertIn(wanted[n], now, where)
                if (now, wanted) not in seen:
                    seen.add((now, wanted))
                    todo.append((now, wanted))

    def test_a_failed_save_opens_no_stray_window(self):
        page = self.open().show_settings()
        before = {w for w in app.topLevelWidgets() if w.isVisible()}
        with mock.patch.object(Settings, 'saved', return_value=False):
            page._combos['tools'].setCurrentIndex(3)
        self.assertEqual({w for w in app.topLevelWidgets() if w.isVisible()}, before)

    def test_leaving_drops_a_choice_that_did_not_fit(self):
        window = self.open()
        window.show_settings()._combos['tools'].setCurrentIndex(0)
        window.close_settings()
        self.assertEqual(window.show_settings()._combos['tools'].currentData(), 'ctrl')

    def test_a_save_that_fails_says_so(self):
        page = self.open().show_settings()
        with mock.patch.object(Settings, 'saved', return_value=False):
            page._combos['tools'].setCurrentIndex(3)
        self.assertEqual(self.controller.settings.keys['tools'], 'ctrl')
        self.assertEqual(page._combos['tools'].currentData(), 'ctrl')
        self.assertIn('Could not save', page._key_notes['tools'].text())


class Flower(HomeCase):
    def test_visits_to_settings_leave_no_scroll_bars_behind(self):
        window = self.open()

        def visit():
            window.show_settings()
            app.processEvents()
            window.blossom._find_words()
            window.close_settings()
            app.processEvents()
            window.blossom._find_words()
            return len(window.blossom._pages)

        first = visit()
        self.assertEqual([visit(), visit()], [first, first])
        self.assertLessEqual(first, 1)          # the latest files' own


class Saving(HomeCase):
    def test_a_folder_typed_is_saved_on_leaving(self):
        window = self.open()
        page = window.show_settings()
        page._folder.clear()
        QTest.keyClicks(page._folder, str(self.folder))
        self.assertEqual(self.controller.settings.output_folder, '')
        window.close_settings()
        self.assertEqual(self.controller.settings.output_folder, str(self.folder))

    def test_enter_saves_the_folder_and_stays(self):
        page = self.open().show_settings()
        page._folder.clear()
        QTest.keyClicks(page._folder, str(self.folder))
        QTest.keyClick(page._folder, Qt.Key_Return)
        self.assertEqual(self.controller.settings.output_folder, str(self.folder))
        self.assertTrue(page._elsewhere.isChecked())
        self.assertIsNotNone(self.controller._home.settings_page)

    def test_a_folder_that_is_not_there(self):
        page = self.open().show_settings()
        page._folder.clear()
        QTest.keyClicks(page._folder, str(self.folder / 'nowhere'))
        QTest.keyClick(page._folder, Qt.Key_Return)
        self.assertEqual(self.controller.settings.output_folder, '')
        self.assertIn('no folder there', page._folder_note.text())
        self.assertTrue(page._beside.isChecked())

    def test_switches_and_no_ok(self):
        page = self.open().show_settings()
        page._startup.click()
        self.assertTrue(self.startup)
        page._tray.click()
        self.assertFalse(self.controller.settings.tray_shown)
        texts = [b.text() for b in page.findChildren(QPushButton)]
        self.assertNotIn('OK', texts)
        self.assertNotIn('Cancel', texts)

    def test_removing_a_drop_target_asks(self):
        self.controller.settings.custom = [{'name': 'Mine', 'command': 'x', 'mode': 'tools'}]
        page = self.open().show_settings()
        with mock.patch.object(dialogs, 'ask', return_value=False):
            page._remove_custom()
        self.assertEqual(len(self.controller.settings.custom), 1)
        with mock.patch.object(dialogs, 'ask', return_value=True) as asked:
            page._remove_custom()
        self.assertEqual(asked.call_args.args[3], 'Remove')
        self.assertEqual(self.controller.settings.custom, [])


class Pausing(HomeCase):
    def test_the_window_settings_and_tray_keep_in_step(self):
        window = self.open()
        self.button(window, 'Pause').click()
        self.assertTrue(self.controller.paused)
        self.assertTrue(next(i for i in self.controller.tray.set_menu.call_args.args[0]
                             if i.get('id') == 'pause')['checked'])
        page = window.show_settings()
        self.assertIn('Resume Dropshift', [b.text() for b in page.findChildren(QPushButton)])
        self.controller._tray_clicked('pause')
        self.assertIn('Pause Dropshift', [b.text() for b in page.findChildren(QPushButton)])
        window.close_settings()
        self.assertEqual(window.pause_button.text(), 'Pause')


class LatestFiles(HomeCase):
    def finish(self, outputs, error='', op='convert.image.png', source='photo.jpg'):
        job = Job(catalog.BY_ID[op], [self.folder / source], [])
        for name in outputs:
            (self.folder / name).write_bytes(b'x')
            job.add(self.folder / name)
        self.controller._finished(job, error, mock.Mock(dismissed=False))

    def test_empty_then_newest_first_and_only_the_last_ten(self):
        window = self.open()
        self.assertIn('Nothing yet', self.words(window))
        for n in range(12):
            self.finish([f'{n}.png'])
        items = self.controller.results.items
        self.assertEqual([items[0].name, items[-1].name, len(items)], ['11.png', '2.png', 10])
        app.processEvents()
        words = self.words(window)
        self.assertNotIn('Nothing yet', words)
        self.assertIn('Converted to PNG', words)

    def test_show_in_folder_and_a_file_that_has_gone(self):
        window = self.open()
        self.finish(['a.png'])
        app.processEvents()
        with mock.patch.object(win32, 'show_in_explorer') as show:
            self.button(window, 'Show in folder').click()
            show.assert_called_once_with(self.folder / 'a.png')
            (self.folder / 'a.png').unlink()
            self.button(window, 'Show in folder').click()
            show.assert_called_once()
        self.assertIn(home.GONE, self.words(window))

    def test_the_name_opens_the_file_but_never_runs_a_program(self):
        window = self.open()
        self.finish(['a.png'])
        self.finish(['setup.exe'])
        app.processEvents()
        names = {n.full: n for n in window.findChildren(home._Name) if n.isVisibleTo(window)}
        with mock.patch.object(home.QDesktopServices, 'openUrl', return_value=True) as opened, \
                mock.patch.object(win32, 'show_in_explorer') as show:
            names['a.png'].clicked.emit()
            self.assertEqual(opened.call_count, 1)
            names['setup.exe'].clicked.emit()
            self.assertEqual(opened.call_count, 1)
            show.assert_called_once_with(self.folder / 'setup.exe')

    def test_only_known_types_open(self):
        for name in ('a.png', 'b.PDF', 'c.tar.gz', 'd.docx', 'e.mp4. '):
            self.assertTrue(home.opens(self.folder / name), name)
        for name in ('a.exe', 'a.exe.', 'a.bat . ', 'a.py', 'a.xlsm', 'a.chm', 'a.svg', 'noending'):
            self.assertFalse(home.opens(self.folder / name), name)
        self.assertTrue(home.opens(self.folder))

    def test_an_unexpected_error_from_an_action_stays_plain(self):
        op = catalog.BY_ID['actions.copy']
        for error, said in ((OSError('[WinError 5] C:/private'), 'A file could not be read or saved.'),
                            (PermissionError('C:/private'), 'Windows did not allow it.'),
                            (UserError('That folder is no longer there'), 'That folder is no longer there')):
            broken = dataclasses.replace(op, run=mock.Mock(side_effect=error))
            with mock.patch.object(self.controller.toasts, 'add'), mock.patch('traceback.print_exc'):
                self.controller._run_now(broken, [self.folder / 'a.txt'])
            self.assertEqual(self.controller.results.items[0].detail, f'{op.label} failed. {said}')

    def test_failures_in_plain_words(self):
        self.finish([], error='This video has no sound')
        self.finish([], error="KeyError: 'x'")
        newest, older = self.controller.results.items[:2]
        self.assertTrue(newest.error)
        self.assertEqual(newest.detail, 'PNG failed. Something went wrong with this file.')
        self.assertEqual(older.detail, 'PNG failed. This video has no sound')

    def test_a_web_file_leaves_no_stand_in_to_open(self):
        job = Job(catalog.BY_ID['convert.image.png'], [web.ROOT / 'abc' / 'photo.jpg'], [])
        self.controller._finished(job, 'No network', mock.Mock(dismissed=False))
        self.assertIsNone(self.controller.results.items[0].path)

    def test_nothing_is_written_down(self):
        self.finish(['secret-name.png'])
        self.controller.settings._store.sync()
        ini = self.folder / 'settings.ini'
        self.assertNotIn('secret-name', ini.read_text() if ini.exists() else '')


class Lines(HomeCase):
    def test_words_sit_centred_on_what_is_beside_them(self):
        window = self.open()
        (self.folder / 'a.png').write_bytes(b'x')
        self.controller.results.add('a.png', 'Converted to PNG', self.folder / 'a.png')
        window.resize(window.minimumSize())
        app.processEvents()
        self.assertEqual(suitesettings.misaligned(window), [])
        page = window.show_settings()
        for index in range(len(page.PAGES)):
            page.pages.setCurrentIndex(index)
            app.processEvents()
            self.assertEqual(suitesettings.misaligned(window), [], page.PAGES[index][1])

    def test_the_keys_names_stay_centred_on_boxes_of_any_height(self):
        """Windows' boxes are taller than Linux's: the names sat high beside them."""
        window = self.open()
        page = window.show_settings()
        page.pages.setCurrentIndex([name for _, name in page.PAGES].index('Keys'))
        for height in (24, 27, 31, 34, 37, 40):
            for combo in page._combos.values():
                combo.setFixedHeight(height)
            app.processEvents()
            app.processEvents()             # the rows are laid out anew a pass later
            self.assertEqual(suitesettings.misaligned(window), [], height)


class ScaledLines(unittest.TestCase):
    def test_at_125_percent(self):
        """The same checks in a process of its own: Qt reads the scale as it starts."""
        if os.environ.get('QT_SCALE_FACTOR'):
            self.skipTest('this is that process')
        run = subprocess.run([sys.executable, '-c', SCALED, __file__], capture_output=True, text=True,
                             env={**os.environ, 'QT_SCALE_FACTOR': '1.25',
                                  'PYTHONPATH': os.pathsep.join(filter(None, sys.path))}, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])


if __name__ == '__main__':
    unittest.main(verbosity=2)
