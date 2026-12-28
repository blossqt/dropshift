"""Dropshift's home window: its keys, the latest files it worked on, and Pause. Settings opens as
a page inside it.

It runs no timers: hidden, it costs nothing. The latest files are kept in memory only, never
written to disk or logs, and are forgotten on quit.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QFontMetrics
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, win32
from ..catalog import MODE_TITLES, MODES
from . import icons, suitesettings, theme
from .dialogs import MODE_BLURBS, SettingsDialog
from .suitebloom import Blossom

KEPT = 10       # results kept for "Latest files"
# What a click on a name opens: the kinds of file Dropshift makes. Anything else might run, so it is
# shown in its folder instead.
OPENS = frozenset(
    '.png .jpg .jpeg .jpe .jfif .webp .bmp .gif .tif .tiff .ico .heic .heif .avif .jxl .tga .psd .dds .pcx '
    '.ppm .qoi .mp4 .mov .mkv .webm .avi .m4v .wmv .flv .mpg .mpeg .3gp .ts .mts .m2ts .ogv .vob .mp3 .wav '
    '.flac .m4a .aac .ogg .oga .opus .wma .aiff .aif .amr .mka .ac3 .pdf .doc .docx .odt .rtf .html .xls '
    '.xlsx .ods .csv .tsv .ppt .pptx .odp .txt .md .markdown .log .json .srt .vtt .ass .ssa .zip .7z .rar '
    '.tar .gz .tgz .bz2 .tbz2 .xz .txz'.split())
GONE = 'This file is not there any more.'


@dataclass(eq=False)
class Result:
    name: str
    detail: str                     # what was done, or why it failed
    path: Path | None = None        # the file to open and show, when there is one
    error: bool = False
    note: str = ''                  # why opening it did not work


class Results(QObject):
    """The latest results, newest first."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[Result] = []

    def add(self, name: str, detail: str, path: Path | None = None, error: bool = False) -> None:
        self.items.insert(0, Result(name, detail, path, error))
        del self.items[KEPT:]
        self.changed.emit()


def plain_reason(error: str) -> str:
    """A failure in words for a person: an unexpected one arrives as "TypeError: ..."."""
    found = re.match(r'(\w*(?:Error|Exception|Expired)): ', error)
    if not found:
        return error
    reasons = {'PermissionError': 'Windows did not allow it.',
               'FileNotFoundError': 'A file was not there any more.',
               'OSError': 'A file could not be read or saved.'}
    return reasons.get(found.group(1), 'Something went wrong with this file.')


def opens(path: Path) -> bool:
    """Whether a click on its name may open it. Windows drops dots and spaces at a name's end."""
    return path.is_dir() or Path(path.name.rstrip('. ')).suffix.lower() in OPENS


class _Name(theme.Label):
    """A file's name that opens it when clicked, cut in the middle when there is no room."""

    clicked = Signal()

    def __init__(self, name: str, opens: bool):
        super().__init__()
        self.full, self.opens = name, opens
        self.setTextFormat(Qt.PlainText)
        self.setFont(theme.font(suitesettings.BODY, QFont.Medium))
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(name)
        self.setAccessibleName(name)
        if opens:
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.TabFocus)
            self.setToolTip(f'Open {name}')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = QFontMetrics(self.font()).elidedText(self.full, Qt.ElideMiddle, self.width())
        if shown != self.text():
            self.setText(shown)

    def _underline(self, on: bool) -> None:
        font = self.font()
        font.setUnderline(on and self.opens)
        self.setFont(font)

    def enterEvent(self, event):
        self._underline(True)

    def leaveEvent(self, event):
        self._underline(self.hasFocus())

    def focusInEvent(self, event):
        self._underline(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._underline(False)
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        if self.opens and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if self.opens and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


class HomeWindow(QWidget):
    def __init__(self, controller):
        super().__init__()
        theme.frost(self)
        self.controller = controller
        self.settings_page: SettingsDialog | None = None
        self.setObjectName('home')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.app_icon())
        self.setFont(theme.font(suitesettings.BODY))
        self.blossom = Blossom(self, theme.BLOSSOM, corner=(1, 0), strength=(0.95, 0.62))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._top_bar())
        self.body = QStackedWidget()
        self.body.addWidget(self._home_page())
        outer.addWidget(self.body, 1)
        theme.restyle(self, self._style)
        controller.results.changed.connect(self._results_changed)
        self.setFocusPolicy(Qt.StrongFocus)         # no button ringed as the window opens
        self.setMinimumSize(720, 540)
        self.resize(740, 660)
        self.refresh()

    def hasHeightForWidth(self) -> bool:
        """No: its least size is the one set above. Its wrapped lines would have Qt make it taller while
        Windows gives it its size, and it came back from the taskbar above the screen (as Keyglow did)."""
        return False

    @staticmethod
    def _style() -> str:
        c = theme.colors()
        return suitesettings.style() + f"""
            QWidget#home {{ background: {theme.css(c.card)}; }}
            QStackedWidget, QStackedWidget > QWidget {{ background: transparent; }}
        """

    def _top_bar(self) -> QWidget:
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 12, 20, 8)
        row.setSpacing(12)
        row.addStrut(34)                            # its buttons' height, shown or not
        self.back_button = QPushButton('‹  Back')
        self.back_button.setToolTip('Back (Esc)')
        self.back_button.setAccessibleName('Back')
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.clicked.connect(lambda: self.close_settings())
        self.back_button.hide()
        row.addWidget(self.back_button)
        logo = QLabel()
        logo.setPixmap(icons.render_app_icon(30))
        row.addWidget(logo)
        row.addWidget(suitesettings.heading(APP_NAME, 17), 1)
        self.settings_button = QPushButton('Settings')
        self.settings_button.setCursor(Qt.PointingHandCursor)
        self.settings_button.clicked.connect(lambda: self.show_settings())
        row.addWidget(self.settings_button)
        return bar

    def _home_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 4, 16, 16)
        layout.setSpacing(suitesettings.ITEMS)

        keys_frame, box = suitesettings.section('')
        row = QHBoxLayout()
        row.setSpacing(12)
        self._keys_title = theme.Label('')
        self._keys_title.setFont(theme.text('heading'))
        row.addWidget(self._keys_title, 1)
        self.pause_button = QPushButton()
        self.pause_button.setCursor(Qt.PointingHandCursor)
        self.pause_button.clicked.connect(lambda: self.controller.set_paused(not self.controller.paused))
        row.addWidget(self.pause_button)
        box.addLayout(row)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        self._key_holders: dict[str, QHBoxLayout] = {}
        self._key_lines: dict[str, QLabel] = {}
        for n, mode in enumerate(MODES):
            holder = QHBoxLayout()
            grid.addLayout(holder, n, 0, Qt.AlignLeft | Qt.AlignVCenter)
            grid.addWidget(suitesettings.label(MODE_TITLES[mode], weight=QFont.Medium), n, 1)
            line = suitesettings.label('', suitesettings.SMALL, role='dim', wrap=True)
            grid.addWidget(line, n, 2)
            self._key_holders[mode], self._key_lines[mode] = holder, line
        grid.setColumnMinimumWidth(0, 56)
        grid.setColumnStretch(2, 1)
        box.addLayout(grid)
        layout.addWidget(keys_frame)

        files_frame, box = suitesettings.section('Latest files')
        self._empty = suitesettings.label('', role='dim', wrap=True)
        box.addWidget(self._empty)
        rows = QWidget()
        rows.setObjectName('scrolled')
        self._rows = QVBoxLayout(rows)
        self._rows.setContentsMargins(0, 0, 8, 0)
        self._rows.setSpacing(suitesettings.ITEMS)
        self._rows.addStretch(1)
        self._list = suitesettings.scrolled(rows)
        box.addWidget(self._list, 1)
        box.addStretch(0)
        layout.addWidget(files_frame, 1)
        return page

    # ------------------------------------------------------------------ keeping up to date

    def refresh(self) -> None:
        self.show_keys()
        self.show_paused()
        self.show_results()

    def show_keys(self) -> None:
        keys = self.controller.settings.keys
        for mode in MODES:
            key = keys.get(mode, 'off')
            holder = self._key_holders[mode]
            while holder.count():
                old = holder.takeAt(0).widget()
                old.hide()
                old.deleteLater()
            if key == 'off':
                holder.addWidget(suitesettings.label('No key', suitesettings.SMALL, role='dim'))
                self._key_lines[mode].setText(f'{MODE_TITLES[mode]} has no key. Choose one in Settings.')
            else:
                holder.addWidget(suitesettings.keycaps(win32.KEY_LABELS[key]), 0, Qt.AlignLeft)
                self._key_lines[mode].setText(MODE_BLURBS[mode].rstrip('.').capitalize())
        self._show_empty()

    def show_paused(self) -> None:
        paused = self.controller.paused
        self.pause_button.setText('Resume' if paused else 'Pause')
        self._keys_title.setText('Paused. Keys do nothing.' if paused else 'Drag a file, then press')
        if self.settings_page is not None:
            self.settings_page.show_paused()

    def _show_empty(self) -> None:
        keys = self.controller.settings.keys
        used = [win32.KEY_LABELS[keys[m]] for m in MODES if keys.get(m, 'off') != 'off']
        self._empty.setText(f'Nothing yet. Start dragging a file and press {used[0]}.' if used else
                            'Nothing yet. Give a menu a key in Settings to start.')

    def _results_changed(self) -> None:
        if self.isVisible():                        # hidden, it is drawn when next shown
            self.show_results()

    def show_results(self) -> None:
        items = self.controller.results.items
        while self._rows.count() > 1:
            old = self._rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for index, result in enumerate(items):
            self._rows.insertWidget(index, self._row(result))
        self._empty.setVisible(not items)
        self._list.setVisible(bool(items))

    def _row(self, result: Result) -> QWidget:
        row = QFrame()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(16)
        holder = QWidget()                          # the two lines as one, the button level with the pair
        words = QVBoxLayout(holder)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(suitesettings.PAIR + 2)
        name = _Name(result.name, result.path is not None and not result.error)
        words.addWidget(name)
        detail = suitesettings.label('', suitesettings.SMALL, role='error' if result.error else 'dim', wrap=True)
        detail.setTextFormat(Qt.PlainText)
        detail.setText(result.detail)
        words.addWidget(detail)
        note = suitesettings.label('', suitesettings.SMALL, role='error', wrap=True)
        note.setTextFormat(Qt.PlainText)
        note.setText(result.note)
        note.setVisible(bool(result.note))
        words.addWidget(note)
        line.addWidget(holder, 1, Qt.AlignVCenter)
        name.clicked.connect(lambda: self._open(result, note))
        if result.path is not None:
            show = QPushButton('Show in folder')
            show.setCursor(Qt.PointingHandCursor)
            show.clicked.connect(lambda: self._show_in_folder(result, note))
            line.addWidget(show, 0, Qt.AlignVCenter)
        return row

    def _say(self, result: Result, note: QLabel, text: str) -> None:
        result.note = text
        note.setText(text)
        note.setVisible(bool(text))

    def _show_in_folder(self, result: Result, note: QLabel) -> None:
        if not os.path.exists(result.path):
            self._say(result, note, GONE)
            return
        try:
            win32.show_in_explorer(result.path)
        except OSError:
            self._say(result, note, 'Windows could not open the folder.')
            return
        self._say(result, note, '')

    def _open(self, result: Result, note: QLabel) -> None:
        if not os.path.exists(result.path):
            self._say(result, note, GONE)
        elif not opens(result.path):
            self._show_in_folder(result, note)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.path))):
            self._say(result, note, 'Windows could not open this file.')
        else:
            self._say(result, note, '')

    # ------------------------------------------------------------------ Settings, as a page

    def show_settings(self) -> SettingsDialog:
        """Shown already, it is left as it is."""
        if self.settings_page is None:
            page = self.settings_page = SettingsDialog(self.controller.settings, self.controller, self)
            page.finished.connect(lambda _: self._settings_closed())
            page.pages.currentChanged.connect(self.blossom.turned)
            self.body.addWidget(page)
            self.body.setCurrentWidget(page)
            self.back_button.show()
            self.settings_button.hide()
            self.blossom.turned()
        self.settings_page.setFocus()
        return self.settings_page

    def close_settings(self) -> None:
        """Back to the home page. The box being typed in is saved first (SettingsDialog.reject)."""
        if self.settings_page is not None:
            self.settings_page.reject()

    def _settings_closed(self) -> None:
        page, self.settings_page = self.settings_page, None
        if page is None:
            return
        self.body.setCurrentIndex(0)
        self.body.removeWidget(page)
        page.hide()
        # The flower listens to each page's scroll bar and would keep them, dead, after every visit.
        for area in page.findChildren(QScrollArea):
            self.blossom._pages.discard(area.verticalScrollBar())
        page.setParent(None)                        # or it could find them again before the page is gone
        page.deleteLater()
        self.back_button.hide()
        self.settings_button.show()
        self.setFocus()
        self.refresh()
        self.blossom.turned()

    # ------------------------------------------------------------------ window

    def showEvent(self, event):
        if not event.spontaneous():
            self.refresh()                          # the settings and results as they are now
        super().showEvent(event)
        if not event.spontaneous() and self.settings_page is None:
            self.setFocus()

    def closeEvent(self, event):
        self.close_settings()
        super().closeEvent(event)                   # hidden: Dropshift keeps running

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and not event.modifiers():
            if self.settings_page is not None:
                self.close_settings()
            else:
                self.close()
            return
        super().keyPressEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(740, 660)
