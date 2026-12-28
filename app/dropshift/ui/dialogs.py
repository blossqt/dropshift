"""The Settings page of the home window (ui/home.py), and the "how it works" card shown on first start."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QPushButton, QRadioButton,
                               QVBoxLayout, QWidget)

from .. import __version__, locate, win32
from ..catalog import MODE_TITLES, MODES
from ..engines import office
from . import icons, suitesettings, theme
from .suitebloom import Blossom
from .suitesettings import BODY, SMALL, framed, label, section, switch
from .suitetoast import ask, tell

KEY_CHOICES = [('Shift', 'shift'), ('Ctrl', 'ctrl'), ('Alt', 'alt'), ('Off', 'off')]
MODE_BLURBS = {'convert': 'make a copy in another format',
               'tools': 'compress, rotate, split, zip...',
               'actions': 'copy, float, open a terminal there...'}


class SettingsDialog(QDialog):
    """Settings, as a page of the home window. Each change applies and is saved at once: there is
    no OK and no Cancel. A value that can't be used is not saved, and a line says why."""

    PAGES = [('gear', 'General'), ('keyboard', 'Keys'), ('save', 'Saving'), ('list', 'Drop targets'),
             ('wrench', 'Helpers')]
    NOT_SAVED = 'Could not save this. The old setting is still in use.'

    def __init__(self, settings, controller=None, parent=None):
        super().__init__(parent)
        # A page of the home window, not a window of its own: its glass and flower show behind.
        self.setWindowFlags(Qt.Widget)
        self.settings = settings
        self.controller = controller
        frame = suitesettings.SettingsFrame(self, icons.render_app_icon(28))
        self.setMinimumSize(0, 0)               # the home window's smallest size is smaller
        self.layout().setContentsMargins(12, 4, 16, 16)
        # The window under it paints the ground already: painted again, it showed twice on glass.
        theme.restyle(self, lambda: suitesettings.style() + 'QWidget#settings { background: transparent; }')
        self.setFocusProxy(frame.nav)
        self.pages = frame.pages
        pages = iter(self.PAGES)

        # ---------------------------------------------------------------- general
        layout = frame.add(*next(pages))
        self._pause = None
        if controller is not None:
            # What the tray menu offers, for when Dropshift is out of the tray.
            box_frame, box = section('')
            row = QHBoxLayout()
            row.setSpacing(8)
            self._pause = QPushButton()
            self._pause.clicked.connect(lambda: (controller.set_paused(not controller.paused), self.show_paused()))
            self.show_paused()
            row.addWidget(self._pause)
            welcome = QPushButton('How it works')
            welcome.clicked.connect(controller.show_welcome)
            row.addWidget(welcome)
            row.addStretch(1)
            quit_button = QPushButton('Quit Dropshift')
            quit_button.clicked.connect(lambda: (self.reject(), controller.quit()))
            row.addWidget(quit_button)
            box.addLayout(row)
            layout.addWidget(box_frame)

        box_frame, box = section('Starting and the tray')
        holder, self._startup = switch('Start Dropshift when I sign in to Windows', '', win32.starts_with_windows())
        self._startup.toggled.connect(self._startup_changed)
        box.addWidget(holder)
        holder, self._tray = switch('Show Dropshift in the tray',
                                    'When off, Dropshift opens from Start or from Hanami.',
                                    settings.tray_shown)
        self._tray.toggled.connect(self._tray_changed)
        box.addWidget(holder)
        self._general_note = _problem()
        box.addWidget(self._general_note)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- keys
        layout = frame.add(*next(pages))
        box_frame, box = section('While dragging a file, press')
        # A grid, not a form: a form keeps a name at the top of a taller box (Windows' are), and
        # here each name fills its row, so its letters are centred on the box.
        rows = QGridLayout()
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setHorizontalSpacing(16)
        rows.setVerticalSpacing(suitesettings.ITEMS)
        rows.setColumnStretch(1, 1)
        self._combos: dict[str, QComboBox] = {}
        self._key_notes: dict[str, QLabel] = {}
        current = settings.keys
        for at, mode in enumerate(MODES):
            combo = QComboBox()
            for title, value in KEY_CHOICES:
                combo.addItem(title, value)
            combo.setCurrentIndex([v for _, v in KEY_CHOICES].index(current[mode]))
            combo.currentIndexChanged.connect(self._keys_changed)
            self._combos[mode] = combo
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(combo)
            row.addWidget(label(MODE_BLURBS[mode], SMALL, role='dim', wrap=True), 1)
            rows.addWidget(label(MODE_TITLES[mode]), 2 * at, 0)
            rows.addLayout(row, 2 * at, 1)
            self._key_notes[mode] = _problem()
            rows.addWidget(self._key_notes[mode], 2 * at + 1, 1)
        box.addLayout(rows)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- saving
        layout = frame.add(*next(pages))
        box_frame, box = section('Output location')
        self._beside = QRadioButton('Next to the original')
        self._elsewhere = QRadioButton('In this folder')
        group = QButtonGroup(self)
        group.addButton(self._beside)
        group.addButton(self._elsewhere)
        self._folder = QLineEdit(settings.output_folder or str(win32.downloads_folder()))
        self._folder.setAccessibleName('Output folder')
        self._folder.editingFinished.connect(self._folder_typed)
        browse = QPushButton('Browse…')
        browse.clicked.connect(self._browse)
        (self._elsewhere if settings.output_folder else self._beside).setChecked(True)
        self._beside.clicked.connect(self._choose_beside)
        self._elsewhere.clicked.connect(self._save_folder)
        box.addWidget(self._beside)
        box.addWidget(self._elsewhere)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._folder, 1)
        row.addWidget(browse)
        box.addLayout(row)
        self._folder_note = _problem()
        box.addWidget(self._folder_note)
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- drop targets
        layout = frame.add(*next(pages))
        box_frame, box = section('Custom drop targets')
        self._custom = [dict(entry) for entry in settings.custom]
        self._custom_list = framed(QListWidget())
        self._custom_list.setMaximumHeight(160)
        self._custom_list.itemDoubleClicked.connect(lambda _: self._edit_custom())
        box.addWidget(self._custom_list)
        self._custom_none = suitesettings.Empty('list', 'No custom drop targets',
                                                'Add a command to drop files on.')
        box.addWidget(self._custom_none)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._custom_buttons = []
        for text, act in (('Add…', self._add_custom), ('Change…', self._edit_custom), ('Remove', self._remove_custom)):
            button = QPushButton(text)
            button.clicked.connect(act)
            row.addWidget(button)
            self._custom_buttons.append(button)
        row.addStretch(1)
        box.addLayout(row)
        self._custom_note = _problem()
        box.addWidget(self._custom_note)
        self._show_custom()
        layout.addWidget(box_frame)
        layout.addStretch(1)

        # ---------------------------------------------------------------- helpers
        layout = frame.add(*next(pages))
        box_frame, box = section('Found on this PC')
        box.addWidget(_status_grid())
        layout.addWidget(box_frame)
        layout.addStretch(1)

        bottom = QHBoxLayout()
        bottom.addWidget(label(f'Dropshift {__version__}', 9, role='dim'))
        bottom.addStretch(1)
        frame.footer(bottom)

    # ------------------------------------------------------------------ leaving

    def keyPressEvent(self, event):
        # Enter must not close Settings, nor press a button that isn't the one with the keyboard.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
        else:
            super().keyPressEvent(event)        # Esc: reject

    def commit(self) -> None:
        """Save the box being typed in."""
        self._folder_typed()

    def reject(self) -> None:
        self.commit()
        super().reject()

    def show_paused(self) -> None:
        if self._pause is not None:
            self._pause.setText('Resume Dropshift' if self.controller.paused else 'Pause Dropshift')

    # ------------------------------------------------------------------ saving

    def _save(self, name: str, value, note=None) -> bool:
        """Keep one setting, if it changed. False, with a line saying so, if it could not be saved."""
        old = getattr(self.settings, name)
        if value == old:
            _say(note, '')
            return True
        try:
            setattr(self.settings, name, value)
            saved = self.settings.saved()
        except OSError:
            saved = False
        if not saved:
            try:
                setattr(self.settings, name, old)
            except OSError:
                pass
            _say(note, self.NOT_SAVED)
            return False
        _say(note, '')
        return True

    def _startup_changed(self, on: bool) -> None:
        try:
            win32.set_start_with_windows(on)
            done = win32.starts_with_windows() == on
        except Exception:  # noqa: BLE001 - said on the page
            done = False
        if not done:
            _set_quietly(self._startup, not on)
        _say(self._general_note, '' if done else 'Windows did not let this change.')

    def _tray_changed(self, on: bool) -> None:
        if self.controller is not None:
            self.controller.set_tray_shown(on)
            if not self.settings.saved():
                self.controller.set_tray_shown(not on)
                _set_quietly(self._tray, not on)
                _say(self._general_note, self.NOT_SAVED)
            else:
                _say(self._general_note, '')
        elif not self._save('tray_shown', on, self._general_note):
            _set_quietly(self._tray, not on)

    def _keys_changed(self) -> None:
        """Every choice that fits is saved. One that would give two menus the same key waits."""
        chosen = {mode: combo.currentData() for mode, combo in self._combos.items()}
        keys = self.settings.keys
        if _distinct(chosen):
            keys = chosen
        else:
            before = None
            while keys != before:               # a key freed in one pass goes to whoever waits for it
                before = keys
                for mode in MODES:
                    trial = {**keys, mode: chosen[mode]}
                    if _distinct(trial):
                        keys = trial
        changed = keys != self.settings.keys
        saved = self._save('keys', keys)
        if saved and changed and self.controller is not None:
            self.controller.keys_changed()
        for mode, note in self._key_notes.items():
            if not saved and chosen[mode] != self.settings.keys[mode]:
                _say(note, self.NOT_SAVED)
                _set_quietly(self._combos[mode], [v for _, v in KEY_CHOICES].index(self.settings.keys[mode]))
            elif chosen[mode] != keys[mode]:
                other = next((m for m in MODES if m != mode and keys[m] == chosen[mode]), None)
                _say(note, f'{win32.KEY_LABELS[chosen[mode]]} already opens {MODE_TITLES[other]}. Not saved.'
                     if other else '')
            else:
                _say(note, '')

    def _choose_beside(self) -> None:
        if not self._save('output_folder', '', self._folder_note):
            self._elsewhere.setChecked(True)

    def _folder_typed(self) -> None:
        if self._folder.isModified():
            self._folder.setModified(False)
            self._save_folder()

    def _save_folder(self) -> None:
        """The folder in the box, chosen for results, if it is one."""
        text = self._folder.text().strip().strip('"')
        path = Path(text)
        if not text:
            why = 'Type a folder, or choose Next to the original.'
        elif not (path.is_absolute() and path.is_dir()):
            why = 'There is no folder there. Not saved.'
        else:
            why = ''
        if not why and self._save('output_folder', text, self._folder_note):
            self._elsewhere.setChecked(True)
            return
        if why:
            _say(self._folder_note, why)
        if not self.settings.output_folder:     # nothing was chosen before: results stay beside the original
            self._beside.setChecked(True)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, 'Save in', self._folder.text())
        if folder:
            self._folder.setText(folder)
            self._save_folder()

    # ------------------------------------------------------------------ drop targets

    def _show_custom(self, select: int = -1) -> None:
        self._custom_list.setVisible(bool(self._custom))
        self._custom_none.setVisible(not self._custom)
        for button in self._custom_buttons[1:]:         # Change and Remove: only with something to change
            button.setVisible(bool(self._custom))
        self._custom_list.clear()
        for entry in self._custom:
            self._custom_list.addItem(f"{entry['name']}  ·  {MODE_TITLES[entry.get('mode', 'tools')]}")
        if self._custom:
            self._custom_list.setCurrentRow(select if 0 <= select < len(self._custom) else len(self._custom) - 1)

    def _keep_custom(self, entries: list[dict], select: int = -1) -> None:
        if self._save('custom', entries, self._custom_note):
            if self.controller is not None:
                self.controller.custom_changed()
        self._custom = [dict(entry) for entry in self.settings.custom]
        self._show_custom(select)

    def _add_custom(self) -> None:
        dialog = CustomDialog({}, self)
        if dialog.exec():
            self._keep_custom(self._custom + [dialog.entry()], len(self._custom))

    def _edit_custom(self) -> None:
        row = self._custom_list.currentRow()
        if not 0 <= row < len(self._custom):
            return
        dialog = CustomDialog(self._custom[row], self)
        if dialog.exec():
            self._keep_custom(self._custom[:row] + [dialog.entry()] + self._custom[row + 1:], row)

    def _remove_custom(self) -> None:
        row = self._custom_list.currentRow()
        if not 0 <= row < len(self._custom):
            return
        if ask(self, f"Remove the drop target {self._custom[row]['name']}?",
               'It leaves the drop menu, and its command is forgotten.', 'Remove'):
            self._keep_custom(self._custom[:row] + self._custom[row + 1:], row)


def _problem() -> QLabel:
    """A line saying why something was not saved, hidden until there is one."""
    line = label('', SMALL, role='error', wrap=True)
    line.setTextFormat(Qt.PlainText)
    line.hide()
    return line


def _say(line: QLabel | None, text: str) -> None:
    if line is None:
        return
    line.setText(text)
    line.setVisible(bool(text))


def _set_quietly(widget, value) -> None:
    """Put a switch or a box back without it counting as a change."""
    widget.blockSignals(True)
    if isinstance(widget, QComboBox):
        widget.setCurrentIndex(value)
    else:
        widget.setChecked(value)
    widget.blockSignals(False)


def _distinct(keys: dict[str, str]) -> bool:
    used = [key for key in keys.values() if key != 'off']
    return len(used) == len(set(used))


class CustomDialog(QDialog):
    """One drop target of the person's own: a name, a command line, where it shows and for what."""

    def __init__(self, entry: dict, parent=None):
        super().__init__(parent)
        theme.frost(self)
        self.setWindowTitle('Drop target')
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._name = QLineEdit(entry.get('name', ''))
        self._name.setPlaceholderText('Half size with ImageMagick')
        form.addRow('Name', self._name)
        self._command = QLineEdit(entry.get('command', ''))
        self._command.setPlaceholderText('magick "{file}" -resize 50% "{folder}\\{stem} half.{ext}"')
        form.addRow('Command', self._command)
        note = theme.Label('{file} is the file’s path, {folder} its folder, {name} its name, {stem} its name without '
                      'the extension and {ext} the extension. Put them in quotes. {files} is every file, '
                      'each in quotes. With none of these, the file goes on the end.')
        note.setWordWrap(True)
        note.setEnabled(False)
        form.addRow('', note)
        self._mode = QComboBox()
        for mode in ('tools', 'actions'):
            self._mode.addItem(MODE_TITLES[mode], mode)
        self._mode.setCurrentIndex(1 if entry.get('mode') == 'actions' else 0)
        form.addRow('Shows in', self._mode)
        self._exts = QLineEdit(entry.get('exts', ''))
        self._exts.setPlaceholderText('png, jpg (empty for any file)')
        form.addRow('For', self._exts)
        self._each = QComboBox()
        self._each.addItem('Once for each file', True)
        self._each.addItem('Once for all of them', False)
        self._each.setCurrentIndex(0 if entry.get('each', True) else 1)
        form.addRow('Runs', self._each)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def entry(self) -> dict:
        return {'name': self._name.text().strip(), 'command': self._command.text().strip(),
                'mode': self._mode.currentData(), 'exts': self._exts.text().strip(), 'each': self._each.currentData()}

    def _ok(self) -> None:
        if not self._name.text().strip() or not self._command.text().strip():
            tell(self, 'Something is missing', 'A name and a command are required.')
            return
        self.accept()


def _status_grid() -> QWidget:
    rows = [('FFmpeg', locate.ffmpeg() is not None, 'video, audio and subtitles'),
            ('Microsoft Word', office.available('Word'), 'documents, PDF to Word'),
            ('Microsoft Excel', office.available('Excel'), 'spreadsheets'),
            ('Microsoft PowerPoint', office.available('PowerPoint'), 'slides'),
            ('7-Zip', locate.seven_zip() is not None, '7Z, RAR and ISO archives')]
    widget = QWidget()
    grid = QGridLayout(widget)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(8)
    for row, (name, found, what) in enumerate(rows):
        mark = QLabel()                             # a check, or a dim cross where it is missing
        mark.setPixmap(icons.glyph('check' if found else 'cross', theme.ink() if found else theme.colors().dim, 16))
        grid.addWidget(mark, row, 0, Qt.AlignVCenter)
        grid.addWidget(label(name), row, 1)
        grid.addWidget(label(what if found else f'Not installed. Required for {what}.', SMALL, role='dim',
                             wrap=True), row, 2)
    grid.setColumnStretch(2, 1)
    return widget


class WelcomeDialog(QDialog):
    def __init__(self, keys: dict[str, str], output_folder: str = '', parent=None, *,
                 in_suite: bool = False, in_tray: bool = True):
        """in_suite: folded into Hanami's tray icon. in_tray: shown in the tray at all."""
        super().__init__(parent)
        theme.frost(self)
        theme.restyle(self, theme.card_style)
        self._in_tray = in_tray
        self.blossom = Blossom(self, theme.BLOSSOM, corner=(1, 0), strength=(0.95, 0.62))
        self.setWindowTitle('Dropshift')
        self.setWindowIcon(icons.app_icon())
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)         # as the suite's question box
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        logo = theme.Label()
        logo.setPixmap(icons.logo(48))
        top.addWidget(logo, 0, Qt.AlignTop)
        title = suitesettings.titled('Dropshift is running', ' ')
        self._where = title.layout().itemAt(1).widget()
        self.set_in_suite(in_suite)
        top.addWidget(title, 1)
        layout.addLayout(top)
        lines = [f'<b>{win32.KEY_LABELS[keys[m]]}</b> to {MODE_BLURBS[m].rstrip(".")}'
                 for m in MODES if keys.get(m, 'off') != 'off']
        saved = 'in the folder chosen in Settings' if output_folder else 'next to the original'
        if lines:
            steps = ['<b>1.</b> Start dragging any file.',
                     '<b>2.</b> While it is still held, press ' + '; '.join(lines) + '.',
                     f'<b>3.</b> Drop it on what you want. The result is saved {saved}.']
        else:
            steps = ['All of its keys are off. Choose one in Settings, under Keys, to use Dropshift.']
        text = theme.Label('<br><br>'.join(steps))
        text.setWordWrap(True)
        text.setTextFormat(Qt.RichText)
        layout.addWidget(text)
        layout.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        button = QPushButton('OK')
        button.setCursor(Qt.PointingHandCursor)
        button.setProperty('role', 'primary')
        button.setDefault(True)
        button.clicked.connect(self.accept)
        row.addWidget(button)
        layout.addLayout(row)
        button.setFocus()

    def set_in_suite(self, in_suite: bool) -> None:
        if not self._in_tray:
            where = 'It opens from Start or from Hanami.'
        elif in_suite:
            where = "It is in Hanami's tray icon."
        else:
            where = 'It runs in the tray.'
        self._where.setText(where)
