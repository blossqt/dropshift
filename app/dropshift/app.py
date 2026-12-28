"""Dropshift's start-up, its tray icon, and the wiring between the drag watcher,
the drop menu and the jobs that do the work."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import traceback
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog

from . import APP_NAME, __version__, catalog, suitelog, suiteocr, web, win32
from .catalog import Op
from .engines import media
from .jobs import Job, JobRunner, UserError
from .menu import DropMenu
from .settings import Settings
from .suitetray import SuiteTray
from .ui import icons, theme, ukon
from .ui.burst import PetalBurst
from .ui.dialogs import WelcomeDialog
from .ui.floater import FloatShelf
from .ui.home import HomeWindow, Results, plain_reason
from .ui.info_window import InfoWindow
from .ui.suitetoast import ToastStack
from .ui.toast import Toast
from .ui.media_editor import MediaEditor
from .watcher import DragWatcher

# Tests run a second copy beside a real one under a name of their own.
SERVER_NAME = os.environ.get('DROPSHIFT_INSTANCE') or f'dropshift-{os.environ.get("USERNAME", "user")}'
ASKED_TOO_LONG = 2000       # ms a connection to Dropshift's socket gets to say what it wants
APP_ID = 'Suite.Dropshift'
STARTUP = '--startup'       # how a start in the background is asked for (win32's sign-in task)


def _name(paths: list[Path]) -> str:
    return paths[0].name if len(paths) == 1 else f'{len(paths)} files'


class Controller(QObject):
    def __init__(self, startup: bool = True):
        """startup: started in the background, at sign-in, so no window is shown."""
        super().__init__()
        self.settings = Settings()
        catalog.set_custom(self.settings.custom)
        keys = self.settings.keys
        self.watcher = DragWatcher(keys, self)
        self.menu = DropMenu(keys)
        self.runner = JobRunner(self)
        self.toasts = ToastStack(icons.logo(20))
        self.petals = PetalBurst()
        self.shelves: list[FloatShelf] = []
        self.windows: list = []
        self.paused = False
        self.results = Results(self)        # the latest files, in memory only
        self._home: HomeWindow | None = None
        self._quitting = False

        self.watcher.triggered.connect(self._triggered)
        self.watcher.moved.connect(self.menu.track)
        self.watcher.released.connect(self.menu.released)
        self.watcher.escaped.connect(self.menu.dismiss)
        self.menu.chosen.connect(self._dropped)

        self._make_tray()
        self.tray.toasts = self.toasts
        self._listen()
        self.watcher.start()
        # The menu's flower read once start-up has settled, rather than as the first drag arrives.
        QTimer.singleShot(1500, self.menu, self.menu.prepare)
        # Windows' text readers made now, off the UI thread: the drop menu asks whether there are
        # any (for Copy text) mid-drag, where making them would hold the menu up.
        threading.Thread(target=suiteocr.available, daemon=True).start()
        if os.environ.get('DROPSHIFT_DEV') != '1':
            self._first_show(startup)

    def _first_show(self, startup: bool) -> None:
        """A start at sign-in shows nothing: the welcome waits for the first time Dropshift is
        opened by hand."""
        if not startup:
            self.open_by_hand()

    def open_by_hand(self) -> None:
        """The home window. The first time, how it works comes first and the window once that is
        closed: never both at once."""
        if self.settings.welcomed or os.environ.get('DROPSHIFT_DEV') == '1':
            self.show_home()
            return
        self.settings.welcomed = True
        welcome = self.show_welcome()
        # Quitting closes the welcome too: no home window for a moment then.
        welcome.finished.connect(lambda _: None if self._quitting else self.show_home())

    # ------------------------------------------------------------------ drag to menu

    def _triggered(self, mode: str) -> None:
        if not self.paused:
            self.menu.open(mode, QCursor.pos())

    def _dropped(self, op: Op, paths: list[Path]) -> None:
        # Petals where it was let go: asked for first, as a choice that opens a dialog only returns once
        # that is closed, and thrown from the event loop, so that the job does not wait for them.
        spot = QCursor.pos()
        if not op.gui_thread:       # that work holds the event loop, and the petals would hang in the air
            QTimer.singleShot(0, self, lambda: self._throw_petals(spot))
        self.perform(op, paths)

    def _throw_petals(self, spot) -> None:
        try:
            self.petals.throw(spot)
        except Exception:  # noqa: BLE001 - only petals
            traceback.print_exc()

    def perform(self, op: Op, paths: list[Path]) -> None:
        taken, skipped = catalog.split(op, paths)
        if not taken:
            self.results.add(_name(paths), f'{op.label}: no supported files', error=True)
            self._job_card(op.label, 'No supported files').finish(op.label, 'No supported files', error=True)
            return
        windows = {'actions.float': self._float, 'tools.info': self._show_info,
                   'tools.edit': self._edit_media}
        if op.id in windows:
            windows[op.id](taken)
            return
        if op.gui:
            self._run_now(op, taken)
            return
        if web.dragged(taken):
            self._perform_web(op, taken, skipped)
            return

        destination = None
        if op.ask_folder:
            folder = QFileDialog.getExistingDirectory(None, op.ask_folder,
                                                      self.settings.last_folder or str(taken[0].parent))
            if not folder:
                return
            self.settings.last_folder = folder
            destination = Path(folder)

        if op.mode == 'convert':
            title = f'Converting {_name(taken)} to {op.label}'
        else:
            title = f'{op.verb} {_name(taken)}'
        self.start_job(op, taken, skipped, title, destination)

    def _perform_web(self, op: Op, taken: list[Path], skipped: list[Path]) -> None:
        """Something from a web page: downloaded first, then whatever was chosen
        (web.py). With no folder of its own, its results go to Downloads unless
        Settings names a folder for them."""
        if op.id != 'web.download':
            op = replace(op, run=web.after_download(op.run))
        if op.mode == 'convert' and op.id != 'web.download':
            title = f'Converting {_name(taken)} to {op.label}'
        else:
            title = f'{op.verb} {_name(taken)}'
        self.start_job(op, taken, skipped, title,
                       output_folder=self.settings.output_folder or str(win32.downloads_folder()))

    def start_job(self, op: Op, files: list[Path], skipped: list[Path], title: str,
                  destination: Path | None = None, output_folder: str | None = None) -> None:
        job = Job(op, files, skipped,
                  self.settings.output_folder if output_folder is None else output_folder, destination)
        toast = self._job_card(title, 'Starting…')
        self.runner.start(job, toast.set_progress, lambda job, error: self._finished(job, error, toast))

    def _job_card(self, title: str, detail: str = '') -> Toast:
        return self.toasts.add(Toast(title, detail))

    def _run_now(self, op: Op, paths: list[Path]) -> None:
        try:
            op.run(paths)
        except Exception as error:  # noqa: BLE001
            traceback.print_exc()
            self._record_failure(op, paths, str(error) if isinstance(error, UserError)
                                 else f'{type(error).__name__}: {error}')
            self._job_card(op.label).finish(f'{op.label} failed', str(error), error=True)
            return
        done = {'actions.copy': f'Copied {_name(paths)}',
                'actions.copy_path': 'Copied the path' if len(paths) == 1 else f'Copied {len(paths)} paths',
                'web.grabbit': 'Sent to Grabbit'}
        if op.id in done:
            self.results.add(_name(paths), done[op.id] if op.id == 'web.grabbit' else
                             'Copied' if op.id == 'actions.copy' else 'Copied the path', _source(paths))
            self._job_card(done[op.id]).finish(done[op.id])

    def _finished(self, job: Job, error: str, toast) -> None:
        op = job.op
        if toast.dismissed:                     # put away while it ran: the end is still said
            toast = self._job_card(op.label)
        if error:
            self._record_failure(op, job.files, error)
            toast.finish(f'{op.label} failed', error, error=True)
            return
        if job.text:                            # Copy text: what was read, ready to paste
            QGuiApplication.clipboard().setText(job.text)
            self.results.add(_name(job.files), 'Copied the text', _source(job.files))
            first = ' '.join(job.text.split())
            toast.finish('Copied the text', first if len(first) <= 90 else first[:88] + '…')
            return
        outputs = job.outputs
        notes = list(job.notes)
        if job.skipped:
            notes.append(f'{len(job.skipped)} skipped. {op.label} does not support '
                         f'{"that file" if len(job.skipped) == 1 else "those files"}.')
        if op.id in ('actions.move_to', 'actions.copy_to'):
            verb = 'Moved' if op.id == 'actions.move_to' else 'Copied'
            title = f'{verb} {_name(outputs)}' if outputs else 'Nothing was moved'
            notes.insert(0, f'to {job.destination}')
        elif not outputs:
            title = 'Nothing new was made'
        elif len(outputs) == 1:
            title = f'Saved {outputs[0].name}'
        else:
            title = f'Saved {len(outputs)} files'
        self._record(job)
        toast.finish(title, ' · '.join(notes), outputs)

    def _record(self, job: Job) -> None:
        """A finished job, for Latest files: one line, however many files it made."""
        op, outputs = job.op, job.outputs
        if not outputs:
            self.results.add(_name(job.files), f'{op.label}: nothing new was made', _source(job.files))
            return
        name = outputs[0].name if len(outputs) == 1 else f'{outputs[0].name} and {len(outputs) - 1} more'
        if op.id in ('actions.move_to', 'actions.copy_to'):
            verb = 'Moved' if op.id == 'actions.move_to' else 'Copied'
            detail = f'{verb} to {job.destination}'
        elif op.id == 'web.download':
            detail = 'Downloaded'
        elif op.id == 'tools.edit.export':
            detail = 'Exported'
        elif op.mode == 'convert':
            detail = f'Converted to {op.label}'
        else:
            detail = f'{op.label}: saved'
        self.results.add(name, detail, outputs[0])

    def _record_failure(self, op: Op, files: list[Path], error: str) -> None:
        self.results.add(_name(files), f'{op.label} failed. {plain_reason(error)}', _source(files), error=True)

    def _keep(self, window) -> None:
        # Held here until closed, or Qt's window would vanish with its last reference.
        self.windows.append(window)
        window.closed.connect(lambda w: self.windows.remove(w) if w in self.windows else None)
        window.show()
        window.raise_()
        window.activateWindow()

    def _show_info(self, paths: list[Path]) -> None:
        strip = catalog.BY_ID['tools.strip']
        self._keep(InfoWindow(paths[:50], lambda files: self.perform(strip, files)))

    def _edit_media(self, paths: list[Path]) -> None:
        for path in paths[:4]:
            self._keep(MediaEditor(path, self._export_media))

    def _export_media(self, path: Path, edit) -> None:
        op = Op(id='tools.edit.export', label='Export', mode='tools', kinds=frozenset({'video', 'audio'}),
                run=lambda job: media.edit_media(job, job.files[0], edit), verb='Exporting')
        self.start_job(op, [path], [], f'Exporting {path.name}')

    def _float(self, paths: list[Path]) -> None:
        shelf = FloatShelf(paths)
        area = self.menu.screen().availableGeometry() if self.menu.screen() else \
            QApplication.primaryScreen().availableGeometry()
        offset = 30 * len(self.shelves)
        shelf.move(area.right() - shelf.width() - 20 - offset, area.top() + 60 + offset)
        shelf.closed.connect(lambda s: self.shelves.remove(s) if s in self.shelves else None)
        self.shelves.append(shelf)
        shelf.show()

    # ------------------------------------------------------------------ tray and windows

    def _make_tray(self) -> None:
        # In Hanami's cherry-blossom icon while Hanami runs, else an icon of its own.
        self.tray = SuiteTray(APP_NAME, icons.app_icon(), self)
        self.tray.clicked.connect(self._tray_clicked)
        self.tray.set_shown(self.settings.tray_shown)
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        if self.paused:
            tip = 'Dropshift - paused'
        else:
            keys = [k for k in self.settings.keys.values() if k != 'off']
            names = ', '.join(win32.KEY_LABELS[k] for k in keys)
            tip = f'Dropshift - drag a file, then press {names}' if names else 'Dropshift - its keys are off'
        self.tray.set_menu([
            {'id': 'open', 'text': 'Open Dropshift', 'default': True},
            {'id': 'settings', 'text': 'Settings…'},
            {'id': 'welcome', 'text': 'How it works'},
            {'id': 'pause', 'text': 'Pause', 'checkable': True, 'checked': self.paused},
            {'separator': True},
            {'id': 'quit', 'text': 'Quit Dropshift'},
        ], tip)

    def _tray_clicked(self, item: str) -> None:
        actions = {'open': self.open_by_hand, 'settings': self.show_settings, 'welcome': self.show_welcome,
                   'pause': lambda: self.set_paused(not self.paused), 'quit': self.quit}
        if item in actions:
            actions[item]()

    def set_tray_shown(self, shown: bool) -> None:
        self.settings.tray_shown = shown
        self.tray.set_shown(shown)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused:
            self.menu.dismiss()
            self.watcher.stop()
        else:
            self.watcher.start()
        self._update_tooltip()
        if self._home is not None:
            self._home.show_paused()

    def show_home(self) -> None:
        if self._home is None:
            self._home = HomeWindow(self)
        if self._home.isMinimized():
            self._home.showNormal()
        self._home.show()
        self._home.raise_()
        self._home.activateWindow()

    def show_settings(self) -> None:
        """The home window, on its Settings page."""
        self.show_home()
        self._home.show_settings()

    def commit_settings(self) -> None:
        """The box being typed in on the Settings page, saved: for quitting."""
        if self._home is not None and self._home.settings_page is not None:
            self._home.settings_page.commit()

    def keys_changed(self) -> None:
        keys = self.settings.keys
        self.watcher.set_keys(keys)
        self.menu.keys = keys
        self._update_tooltip()
        if self._home is not None:
            self._home.show_keys()

    def custom_changed(self) -> None:
        catalog.set_custom(self.settings.custom)

    def show_welcome(self) -> WelcomeDialog:
        dialog = WelcomeDialog(self.settings.keys, self.settings.output_folder,
                               in_suite=bool(self.tray.in_suite), in_tray=self.settings.tray_shown)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        # Hanami is found a moment after a start, and can come or go while this is open.
        self.tray.in_suite_changed.connect(dialog.set_in_suite)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._welcome = dialog
        return dialog

    def quit(self) -> None:
        self._quitting = True
        self.commit_settings()
        self.watcher.stop()
        self.petals.stop()
        self.tray.stop()
        QApplication.quit()

    # ------------------------------------------------------------------ one copy at a time

    def _listen(self) -> None:
        QLocalServer.removeServer(SERVER_NAME)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._connection)
        self._server.listen(SERVER_NAME)

    def _connection(self) -> None:
        """Someone at Dropshift's socket - a second start of it, or Hanami: what it says is read
        once it has arrived. Waited for here, one that took its time froze Dropshift."""
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.readyRead.connect(lambda s=socket: self._asked(s))
            socket.disconnected.connect(socket.deleteLater)
            QTimer.singleShot(ASKED_TOO_LONG, socket, lambda s=socket: s.property('asked') or s.abort())
            if socket.bytesAvailable():
                self._asked(socket)

    def _asked(self, socket) -> None:
        if socket.property('asked'):
            return
        socket.setProperty('asked', True)
        message = bytes(socket.readAll()).decode('utf-8', 'replace').strip()
        reply = self.command(message)
        if reply:
            socket.write(reply.encode('utf-8'))
        socket.disconnectFromServer()               # once what was written has gone

    def command(self, message: str) -> str:
        words = message.split()
        if not words or words[0] == 'show':
            # Opening Dropshift again - the way back in when it is out of the tray.
            self.open_by_hand()
        elif words[0] == 'settings':
            self.show_settings()
        elif words[0] == 'quit':
            self.quit()
        elif words[0] == 'pid' and os.environ.get('DROPSHIFT_DEV') == '1':
            return str(os.getpid())
        elif words[0] == 'paused' and os.environ.get('DROPSHIFT_DEV') == '1':
            return str(self.paused)
        elif words[0] == 'perform' and os.environ.get('DROPSHIFT_DEV') == '1':
            # Development only: as if a file had been dropped on a choice.
            op_id, _, path = message.split(' ', 1)[1].partition(' ')
            self.perform(catalog.BY_ID[op_id], [Path(path)])
        elif words[0] == 'windows' and os.environ.get('DROPSHIFT_DEV') == '1':
            return '; '.join(self._describe_window(w) for w in self.windows) or 'none'
        elif words[0] == 'rect' and os.environ.get('DROPSHIFT_DEV') == '1':
            import win32gui
            return ' '.join(map(str, win32gui.GetWindowRect(int(self.menu.winId()))))
        elif words[0] == 'where' and os.environ.get('DROPSHIFT_DEV') == '1':
            # Development only (tests/drag_test.py): where a choice in the
            # open menu is, in screen pixels.
            point = self.menu.screen_point_of(words[1])
            return f'{point[0]} {point[1]}' if point else 'none'
        return ''


    @staticmethod
    def _describe_window(window) -> str:
        return window.describe() if isinstance(window, MediaEditor) else type(window).__name__


def _source(files: list[Path]) -> Path | None:
    """The first of the files worked on, unless it was only a stand-in for something on the web."""
    first = files[0] if files else None
    return None if first is None or first.parent.parent == web.ROOT else first


def server_pid(socket: QLocalSocket) -> int:
    """The process at the other end of a connected local socket (a named pipe on Windows), or 0."""
    if sys.platform != 'win32':
        return 0
    pid = ctypes.c_ulong(0)
    handle = ctypes.c_void_p(int(socket.socketDescriptor()))
    if ctypes.windll.kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
        return pid.value
    return 0


def let_forward(pid: int) -> None:
    """Pass this start's right to bring a window to the front on to the copy running, which could
    not come forward without it: its window showed, but stayed behind."""
    if sys.platform == 'win32':
        ASFW_ANY = -1
        ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_long(pid or ASFW_ANY))


def send(message: str) -> bool:
    """Hand a message to the copy of Dropshift already running, if there is one."""
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(400):
        return False
    let_forward(server_pid(socket))
    socket.write(message.encode('utf-8'))
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


def self_test(argv: list[str]) -> int:
    """Load what a real start loads and answer with the version - the build's check."""
    target = argv[argv.index('--self-test') + 1] if len(argv) > argv.index('--self-test') + 1 else ''
    app = QApplication(argv[:1])
    theme.install(app)
    icons.render_app_icon(32)
    DropMenu({'convert': 'shift', 'tools': 'ctrl', 'actions': 'alt'})
    assert catalog.OPS
    for art in ('menu', 'progress', 'petals'):          # the blossom's drawings came along
        ukon.drawings(art).image(next(iter(ukon.drawings(art).clips)), 0, True)
    # The video editor's player: no decodable formats means its plugin didn't load.
    from PySide6.QtMultimedia import QMediaFormat
    if not QMediaFormat().supportedFileFormats(QMediaFormat.Decode):
        return 1
    # Qt falls back to Windows' own player, with fewer formats, when its FFmpeg one can't load.
    if getattr(sys, 'frozen', False) and not ctypes.windll.kernel32.GetModuleHandleW('ffmpegmediaplugin.dll'):
        return 1
    # Windows' text recognition came along, for Copy text.
    from winrt.windows.graphics.imaging import SoftwareBitmap  # noqa: F401
    from winrt.windows.media.ocr import OcrEngine  # noqa: F401
    answer = __version__
    if target:
        Path(target).write_text(answer, encoding='utf-8')
    else:
        print(answer)
    app.quit()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    suitelog.start(APP_NAME)
    # Qt's video player narrates every file it opens; keep the log for our own problems.
    os.environ.setdefault('QT_LOGGING_RULES', 'qt.multimedia*=false')
    if '--self-test' in argv:
        return self_test(argv)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass

    app = QApplication(argv[:1])
    theme.install(app)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(icons.app_icon())

    startup = STARTUP in argv
    # A second start in the background says nothing to the copy running: 'startup' is no command.
    message = argv[argv.index('--send') + 1] if '--send' in argv and len(argv) > argv.index('--send') + 1 \
        else 'startup' if startup else 'show'
    if send(message):
        return 0
    if '--send' in argv:
        print('Dropshift is not running', file=sys.stderr)
        return 1

    controller = Controller(startup)
    app.aboutToQuit.connect(controller.commit_settings)
    win32.refresh_start_with_windows()          # an old Run entry becomes a sign-in task (its own thread)
    app.styleHints().colorSchemeChanged.connect(lambda *_: icons.clear_cache())
    return theme.leave(app.exec())   # Windows' text readers crashed in Python's own exit (0.1.27)
