"""The few Win32 calls Dropshift needs, made through ctypes."""

from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import subprocess
import winreg
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL('user32', use_last_error=True)
shell32 = ctypes.WinDLL('shell32', use_last_error=True)

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12      # Alt
VK_ESCAPE = 0x1B

SM_SWAPBUTTON = 23
SM_CXDRAG = 68
SM_CYDRAG = 69

# The keys a person can choose as triggers, by the name settings store.
TRIGGER_KEYS = {'shift': VK_SHIFT, 'ctrl': VK_CONTROL, 'alt': VK_MENU}
KEY_LABELS = {'shift': 'Shift', 'ctrl': 'Ctrl', 'alt': 'Alt', 'off': ''}

CREATE_NO_WINDOW = 0x08000000


def key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class _LastInput(ctypes.Structure):
    _fields_ = [('size', wintypes.UINT), ('time', wintypes.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInput)]
_kernel32 = ctypes.WinDLL('kernel32')
_kernel32.GetTickCount.restype = wintypes.DWORD


_kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


@contextlib.contextmanager
def held_unchanged(path: Path):
    """While this lasts others may read the file, but not write to it or delete it.

    Where that cannot be had, as when someone has it open for writing, it goes on without.
    """
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    handle = _kernel32.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0, None)
    try:
        yield
    finally:
        if handle != wintypes.HANDLE(-1).value:
            _kernel32.CloseHandle(handle)


def idle_seconds() -> float:
    """Seconds since the last key or mouse input anywhere (0 when Windows won't say)."""
    info = _LastInput()
    info.size = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((_kernel32.GetTickCount() - info.time) & 0xFFFFFFFF) / 1000


def primary_button() -> int:
    # GetAsyncKeyState reads the physical buttons, so a left-handed mouse with
    # its buttons swapped drags with what Windows calls the right one.
    return VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON


def drag_threshold() -> int:
    return max(user32.GetSystemMetrics(SM_CXDRAG), user32.GetSystemMetrics(SM_CYDRAG), 4)


def nudge_cursor() -> None:
    """Move the cursor a pixel and back.

    Windows' drag loop only looks for a new drop target when the mouse moves.
    A window that appears under a still cursor is not seen until then, and a
    drop made before that would land on whatever was underneath it.
    """
    point = wintypes.POINT()
    if user32.GetCursorPos(ctypes.byref(point)):
        user32.SetCursorPos(point.x + 1, point.y)
        user32.SetCursorPos(point.x, point.y)


# ---------------------------------------------------------------- a game in front

# Holding the button down and pressing Ctrl, Shift or Alt is also how games are played: fire while
# crouching (VALORANT, Aim Lab). The menu that came up over the game, and the cursor it nudged, cost
# the user fights (2026-12-12). A file drag needs a visible, free cursor and a window to drag from
# that is not a full-screen game, so with a game in front no key opens the menu.

class _CursorInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('flags', wintypes.DWORD), ('hCursor', wintypes.HANDLE),
                ('ptScreenPos', wintypes.POINT)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                ('dwFlags', wintypes.DWORD)]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CursorInfo)]
user32.GetCursorInfo.restype = wintypes.BOOL
user32.GetClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
user32.GetClipCursor.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

CURSOR_SHOWING = 0x1
CURSOR_SUPPRESSED = 0x2         # touch or pen in use: no cursor drawn, but a drag is still possible
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
MONITOR_DEFAULTTONEAREST = 2
FULL_SLACK = 2      # px a full-screen window may fall short of an edge (VALORANT unfocused is 1920x1079)
# The desktop and Windows' own Start, Search and taskbar: never a game, however big.
NOT_GAMES = {'Progman', 'WorkerW', 'Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'Windows.UI.Core.CoreWindow',
             'XamlExplorerHostIslandWindow', 'ShellUXFrameWindowClass'}


def covers_display(style: int, zoomed: bool, rect, whole, work) -> bool:
    """Whether a window (its style, maximised or not, its rect) fills its display (whole, and its work
    area; each left, top, right, bottom) as a game or a full-screen video does. From Dockline."""
    if style & WS_CAPTION == WS_CAPTION:
        return False                    # a title bar: an ordinary window
    if zoomed and tuple(work) == tuple(whole):
        return False                    # maximised with nothing keeping screen space: an ordinary window
    s = FULL_SLACK
    return rect[0] <= whole[0] + s and rect[1] <= whole[1] + s and rect[2] >= whole[2] - s \
        and rect[3] >= whole[3] - s


def clip_is_tight(clip, screen) -> bool:
    """Whether the cursor is held inside less than the whole desktop (each left, top, right, bottom):
    a game keeping it in its window."""
    s = FULL_SLACK
    return clip[0] > screen[0] + s or clip[1] > screen[1] + s or clip[2] < screen[2] - s \
        or clip[3] < screen[3] - s


def _box(r) -> tuple[int, int, int, int]:
    return r.left, r.top, r.right, r.bottom


def game_in_front() -> str:
    """Why no drag of files can be under way, because a game has the mouse or the screen -
    'hidden cursor', 'cursor held' or 'full screen' - or '' if one can be. On any display."""
    info = _CursorInfo()
    info.cbSize = ctypes.sizeof(info)
    if user32.GetCursorInfo(ctypes.byref(info)) and not info.flags & (CURSOR_SHOWING | CURSOR_SUPPRESSED):
        return 'hidden cursor'
    clip = wintypes.RECT()
    if user32.GetClipCursor(ctypes.byref(clip)):
        x, y = user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        screen = (x, y, x + user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
                  y + user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if clip_is_tight(_box(clip), screen):
            return 'cursor held'
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ''
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, name, 256)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if name.value in NOT_GAMES or pid.value == os.getpid():
        return ''
    monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    display = _MonitorInfo()
    display.cbSize = ctypes.sizeof(display)
    rect = wintypes.RECT()
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(display)) \
            or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return ''
    if covers_display(user32.GetWindowLongPtrW(hwnd, GWL_STYLE), bool(user32.IsZoomed(hwnd)), _box(rect),
                      _box(display.rcMonitor), _box(display.rcWork)):
        return 'full screen'
    return ''


def run_hidden(args: list, **kwargs) -> subprocess.CompletedProcess:
    """Run a command-line tool without a console window flashing up."""
    kwargs.setdefault('creationflags', CREATE_NO_WINDOW)
    return subprocess.run([str(a) for a in args], **kwargs)


def popen_hidden(args: list, **kwargs) -> subprocess.Popen:
    kwargs.setdefault('creationflags', CREATE_NO_WINDOW)
    return subprocess.Popen([str(a) for a in args], **kwargs)


# --------------------------------------------------------------------------- shell


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ('cbSize', wintypes.DWORD),
        ('fMask', ctypes.c_ulong),
        ('hwnd', wintypes.HWND),
        ('lpVerb', wintypes.LPCWSTR),
        ('lpFile', wintypes.LPCWSTR),
        ('lpParameters', wintypes.LPCWSTR),
        ('lpDirectory', wintypes.LPCWSTR),
        ('nShow', ctypes.c_int),
        ('hInstApp', wintypes.HINSTANCE),
        ('lpIDList', ctypes.c_void_p),
        ('lpClass', wintypes.LPCWSTR),
        ('hkeyClass', wintypes.HKEY),
        ('dwHotKey', wintypes.DWORD),
        ('hIconOrMonitor', wintypes.HANDLE),
        ('hProcess', wintypes.HANDLE),
    ]


shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
shell32.ShellExecuteExW.restype = wintypes.BOOL

SEE_MASK_INVOKEIDLIST = 0x0000000C
SW_SHOWNORMAL = 1


def shell_verb(verb: str, path: Path) -> bool:
    """Ask Explorer to do `verb` to a file, as its right-click menu would."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_INVOKEIDLIST
    info.lpVerb = verb
    info.lpFile = str(path)
    info.nShow = SW_SHOWNORMAL
    return bool(shell32.ShellExecuteExW(ctypes.byref(info)))


def show_in_explorer(path: Path) -> None:
    # One string, not a list: explorer wants /select,"path" with no space,
    # which subprocess's own quoting would not produce.
    subprocess.Popen(f'explorer.exe /select,"{path}"')


def open_with(path: Path) -> None:
    if not shell_verb('openas', path):
        subprocess.Popen(f'rundll32.exe shell32.dll,OpenAs_RunDLL {path}')


def show_properties(path: Path) -> None:
    shell_verb('properties', path)


def open_terminal(folder: Path) -> None:
    wt = shutil.which('wt')
    if wt:
        subprocess.Popen([wt, '-d', str(folder)])
        return
    subprocess.Popen(['powershell.exe', '-NoExit', '-Command',
                      f"Set-Location -LiteralPath '{str(folder).replace(chr(39), chr(39) * 2)}'"],
                     creationflags=subprocess.CREATE_NEW_CONSOLE)


# --------------------------------------------------------------------------- start with Windows

# Through suitestart: a sign-in task, which Windows starts at once, not the Run key's slow queue.
_ARGS = ('--startup',)     # started quietly, with no window (app.py)


def starts_with_windows() -> bool:
    from . import suitestart
    return suitestart.is_on('Dropshift')


def set_start_with_windows(enabled: bool) -> None:
    from . import suitestart
    suitestart.set_on('Dropshift', enabled, _ARGS)


def refresh_start_with_windows() -> None:
    """At each start, on a thread of its own: an old Run entry of this copy (or of a copy that is gone)
    becomes a sign-in task, pointing here."""
    import threading

    from . import suitestart

    def refresh():
        try:
            suitestart.refresh('Dropshift', _ARGS)
        except Exception:  # noqa: BLE001 - the entry it was still starts it
            import traceback
            traceback.print_exc()
    threading.Thread(target=refresh, name='dropshift-sign-in', daemon=True).start()


def com_class_registered(prog_id: str) -> bool:
    """Whether an app such as Word.Application can be automated here."""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r'\CLSID'):
            return True
    except OSError:
        return False


def process_running(image_name: str) -> bool:
    result = run_hidden(['tasklist', '/FI', f'IMAGENAME eq {image_name}', '/NH', '/FO', 'CSV'],
                        capture_output=True, text=True)
    return image_name.lower() in (result.stdout or '').lower()


def downloads_folder() -> Path:
    return Path(os.environ.get('USERPROFILE', str(Path.home()))) / 'Downloads'
