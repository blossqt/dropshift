"""Closing the media editor: it never freezes, and lets go of the file. Needs no FFmpeg program."""

from __future__ import annotations

import faulthandler
import math
import struct
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dropshift.engines import media  # noqa: E402
from dropshift.ui.media_editor import MediaEditor  # noqa: E402

APP = QApplication.instance() or QApplication([])
INFO = {'format': {'duration': '1.0'}, 'streams': [{'codec_type': 'audio'}]}


def tone(path: Path) -> Path:
    with wave.open(str(path), 'wb') as out:
        out.setparams((1, 2, 22050, 0, 'NONE', ''))
        out.writeframes(b''.join(struct.pack('<h', int(600 * math.sin(i / 8))) for i in range(22050)))
    return path


class Closing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='dropshift-closing-')
        self.addCleanup(folder.cleanup)
        self.path = tone(Path(folder.name) / 'tone.wav')
        for patch in (mock.patch.object(media, 'probe', lambda path: INFO),
                      mock.patch.object(MediaEditor, '_load_pictures', lambda editor: None)):
            patch.start()
            self.addCleanup(patch.stop)
        # A freeze can't be caught from inside: it ends the run, with every thread's stack.
        self.addCleanup(faulthandler.cancel_dump_traceback_later)

    def open(self) -> MediaEditor:
        faulthandler.dump_traceback_later(30, exit=True, file=sys.__stderr__)
        return MediaEditor(self.path, lambda path, edit: None)

    def loaded(self) -> MediaEditor:
        editor = self.open()
        end = time.monotonic() + 10
        while editor._player.mediaStatus() == QMediaPlayer.LoadingMedia and time.monotonic() < end:
            APP.processEvents()
        self.assertEqual(editor._player.playbackState(), QMediaPlayer.PausedState)
        return editor

    def close(self, editor: MediaEditor) -> None:
        editor.close()
        end = time.monotonic() + 5
        while True:             # not held open - once Qt has handled its events, if it was still loading
            try:
                moved = self.path.rename(self.path.with_suffix('.moved'))
                break
            except PermissionError:
                if time.monotonic() > end:
                    raise
                APP.processEvents()
                time.sleep(0.02)
        moved.rename(self.path)
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)       # as app.exec() does: the window goes

    def test_closing_never_freezes(self):
        # The window's thread held Python's lock and waited for Qt's sound thread, which wanted that
        # lock. Up to 0.1.73 this froze mostly within 100 rounds.
        for _ in range(250):
            self.close(self.loaded())

    def test_closing_while_playing_or_right_after_a_seek(self):
        for turn in range(40):
            editor = self.loaded()
            editor.toggle_play()
            if turn % 2:
                editor._seek(500)
            APP.processEvents()
            self.close(editor)

    def test_closing_while_it_still_loads(self):
        for _ in range(40):
            self.close(self.open())


if __name__ == '__main__':
    unittest.main()
