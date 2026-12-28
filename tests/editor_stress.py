r"""Open, play or seek, and close the media editor some hundreds of times: does it ever freeze?

    %LOCALAPPDATA%\DropshiftBuild\venv\Scripts\python.exe tests\editor_stress.py [rounds] [--bare]

A freeze prints every Python thread's stack and ends with exit code 1. --bare leaves Dropshift out:
Qt's player alone, closed with stop() as the editor did up to 0.1.72. That one is expected to
freeze, mostly within a few hundred rounds, which shows that this machine can. Look for a second thread with
"no Python frame" in its stacks: Qt's sound thread, waiting for Python's lock.
Plays short quiet tones. Not part of the unit tests; run it by hand.
"""

from __future__ import annotations

import faulthandler
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault('QT_LOGGING_RULES', 'qt.multimedia*=false')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6.QtCore import QEvent, QUrl  # noqa: E402
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dropshift import locate  # noqa: E402
from dropshift.engines import media  # noqa: E402
from dropshift.ui.media_editor import MediaEditor  # noqa: E402

FROZEN_AFTER = 30       # seconds for one round


def make(folder: Path) -> list[Path]:
    """A quiet tone, and a video with sound if there is an FFmpeg to make it."""
    files = [folder / 'stress.wav']
    with wave.open(str(files[0]), 'wb') as out:
        out.setparams((1, 2, 22050, 0, 'NONE', ''))
        out.writeframes(b''.join(struct.pack('<h', int(600 * math.sin(i / 8))) for i in range(22050)))
    ffmpeg = locate.ffmpeg() or shutil.which('ffmpeg')
    if ffmpeg:
        files.append(folder / 'stress.mp4')
        subprocess.run([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc=duration=1:size=320x240:rate=24', '-i', str(files[0]), '-pix_fmt', 'yuv420p',
                        str(files[1])], check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return files


def spin(app: QApplication, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()


def loaded(app: QApplication, player: QMediaPlayer) -> None:
    end = time.monotonic() + 10
    while player.mediaStatus() == QMediaPlayer.LoadingMedia and time.monotonic() < end:
        app.processEvents()


def use(app: QApplication, player: QMediaPlayer, turn: int) -> None:
    """Closed as soon as it is loaded, while playing, right after a seek, or played to its end."""
    kind = turn % 8
    if kind in (2, 3, 6):
        player.play()
        spin(app, 0.05)
    if kind in (3, 4):
        player.setPosition(300)
    if kind == 6:
        player.setPosition(950)
        spin(app, 0.3)
    if kind == 5:
        spin(app, 0.02)


def bare(app: QApplication, path: Path, turn: int) -> None:
    player, output = QMediaPlayer(), QAudioOutput()
    player.setAudioOutput(output)
    player.setSource(QUrl.fromLocalFile(str(path)))
    player.pause()
    loaded(app, player)
    use(app, player, turn)
    player.stop()
    player.setSource(QUrl())
    player.deleteLater()
    output.deleteLater()


def editor(app: QApplication, path: Path, turn: int) -> None:
    window = MediaEditor(path, lambda *_: None)
    window.show()
    if turn % 8 != 7:                       # 7: closed while still loading
        loaded(app, window._player)
        use(app, window._player, turn)
    window.close()


def main() -> int:
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    numbers = [a for a in sys.argv[1:] if a.isdigit()]
    rounds = int(numbers[0]) if numbers else 400
    one = bare if '--bare' in sys.argv else editor
    slowest = 0.0
    with tempfile.TemporaryDirectory(prefix='dropshift-stress-') as folder:
        files = make(Path(folder))
        # FFmpeg's own programs stay out of it: they would hold the files too.
        known = {path: media.probe(path) for path in files}
        media.probe = known.get
        MediaEditor._load_pictures = lambda window: None
        for turn in range(rounds):
            if turn % 20 == 0:
                print(f'round {turn} of {rounds}', flush=True)
            faulthandler.dump_traceback_later(FROZEN_AFTER, exit=True)
            path = files[turn // 8 % len(files)]
            one(app, path, turn)
            started = time.monotonic()
            app.processEvents()
            app.sendPostedEvents(None, QEvent.DeferredDelete)       # as app.exec() does
            slowest = max(slowest, time.monotonic() - started)
            path.rename(path.with_suffix('.moved')).rename(path)     # let go of
        faulthandler.cancel_dump_traceback_later()
    print(f'no freeze in {rounds} rounds; slowest clean-up {slowest * 1000:.0f} ms')
    return 0


if __name__ == '__main__':
    sys.exit(main())
