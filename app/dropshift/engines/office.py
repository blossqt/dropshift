"""Documents, spreadsheets and slides, converted by Microsoft Office itself.

Word and Excel are started as a private copy (DispatchEx) that nobody sees and
that is closed again afterwards. PowerPoint only ever runs once per person, so
if it was already open the copy is the person's own: Dropshift then closes
just the file it opened and leaves PowerPoint running.

One Office job runs at a time; two Words starting together tend to trip over
each other's settings files.

A file being converted is data: it is opened with macros switched off, and not
opened at all if they cannot be. Excel's old 4.0 macros are not covered by
that switch, so workbook.py reads a workbook before Excel is started.
"""

from __future__ import annotations

import contextlib
import functools
import tempfile
import threading
from pathlib import Path

from .. import jobs, win32
from ..jobs import Job, UserError
from . import workbook

_lock = threading.Lock()

WORD_FORMATS = {'docx': 16, 'doc': 0, 'rtf': 6, 'odt': 23, 'txt': 2, 'html': 10}
EXCEL_FORMATS = {'xlsx': 51, 'xls': 56, 'ods': 60, 'csv': 62}      # 62: CSV UTF-8
POWERPOINT_FORMATS = {'pptx': 24, 'ppt': 1, 'odp': 35, 'pdf': 32}
UTF8 = 65001
FORCE_DISABLE = 3                                   # msoAutomationSecurityForceDisable


@functools.cache
@functools.cache
def available(app: str) -> bool:
    return win32.com_class_registered(f'{app}.Application')


@contextlib.contextmanager
def _com():
    import pythoncom
    with _lock:
        pythoncom.CoInitialize()
        try:
            yield
        finally:
            pythoncom.CoUninitialize()


def _describe(error: Exception) -> str:
    # COM errors carry Office's own message deep inside their arguments.
    details = getattr(error, 'excepinfo', None) or (error.args[2] if len(error.args) > 2 else None)
    if isinstance(details, tuple) and len(details) > 2 and details[2]:
        return str(details[2]).strip()
    return str(error)


@contextlib.contextmanager
def _macros_off(app, office_app: str, src: Path):
    """Open files only inside this: none of their VBA macros may run.

    Office allows macros in a file opened through automation unless told not
    to. The setting is read back, and nothing is opened unless it took. What
    was there before is put back, as PowerPoint may be the person's own.
    """
    refused = f'{office_app} could not switch macros off, so {src.name} was not opened'
    try:
        before = app.AutomationSecurity
    except Exception:  # noqa: BLE001
        raise UserError(refused) from None
    try:
        try:
            app.AutomationSecurity = FORCE_DISABLE
            off = app.AutomationSecurity == FORCE_DISABLE
        except Exception:  # noqa: BLE001
            off = False
        if not off:
            raise UserError(refused)
        yield
    finally:
        # An Office that has stopped answering must not hide the first error.
        with contextlib.suppress(Exception):
            app.AutomationSecurity = before


def word(job: Job, src: Path, target: str) -> None:
    if not available('Word'):
        raise UserError('This requires Microsoft Word')
    out = job.output_for(src, target)
    import win32com.client
    with _com():
        app = win32com.client.DispatchEx('Word.Application')
        try:
            app.Visible = False
            app.DisplayAlerts = 0
            with _macros_off(app, 'Word', src):
                try:
                    document = app.Documents.Open(str(src), ConfirmConversions=False, ReadOnly=True,
                                                  AddToRecentFiles=False, Visible=False,
                                                  NoEncodingDialog=True)
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"Word could not open {src.name}: {_describe(error)}") from None
                try:
                    job.progress(0.5)
                    if target == 'pdf':
                        document.ExportAsFixedFormat(str(out), 17)
                    elif target == 'txt':
                        document.SaveAs2(str(out), FileFormat=WORD_FORMATS['txt'], Encoding=UTF8,
                                         AddToRecentFiles=False)
                    else:
                        document.SaveAs2(str(out), FileFormat=WORD_FORMATS[target], AddToRecentFiles=False)
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"Word could not save {out.name}: {_describe(error)}") from None
                finally:
                    document.Close(SaveChanges=0)
        finally:
            if app.Documents.Count == 0:
                app.Quit(SaveChanges=0)
    job.add(out)


XL_WINDOWS_ANSI, XL_DELIMITED, XL_DOUBLE_QUOTE = 2, 1, 1


TEXT_TABLES = ('.csv', '.tsv')


def _checked(src: Path) -> bytes | None:
    """Refuse a file Excel must not be given. For one to be opened as a text copy,
    return the bytes that were checked; otherwise None, and Excel opens src itself.
    """
    try:
        # A workbook is checked where it is, not as a copy: opened from somewhere else,
        # its relative links, and formulas and headers that show its path, would change.
        with open(src, 'rb') as handle:
            if not workbook.check(handle, src.name, text_import=src.suffix.lower() in TEXT_TABLES):
                return None
            handle.seek(0)
            return handle.read()
    except OSError as error:
        raise UserError(f"Excel could not open {src.name}: {error.strerror}") from None


def _ansi_text(raw: bytes) -> str:
    try:
        return raw.decode('mbcs', 'replace')        # the system code page
    except LookupError:                             # not Windows
        return raw.decode('cp1252', 'replace')


def _open_book(app, src: Path, scratch: Path, raw: bytes | None):
    """Open a workbook - or a CSV, saying how it is encoded.

    Left to guess, Excel reads a CSV without a byte-order mark in the old
    Windows code page, and UTF-8 'Zürich' comes back as 'ZÃ¼rich'. OpenText
    can be told the encoding, but ignores what it is told for a file named
    .csv - so it is given a .txt copy of the same name instead. raw is what
    _checked read, when the file is to be opened as text.

    Excel takes a file that starts with "ID" for SYLK, which can hold macros.
    Such a copy starts with a byte-order mark, so that it is read as text.
    """
    if raw is None:
        return app.Workbooks.Open(str(src), UpdateLinks=0, ReadOnly=True, AddToMru=False)
    try:
        raw.decode('utf-8')
        origin = UTF8
    except UnicodeDecodeError:
        origin = XL_WINDOWS_ANSI
    sample = raw[:8192].decode('utf-8', 'replace')
    tab = src.suffix.lower() == '.tsv' or sample.count('\t') > sample.count(',')
    semicolon = not tab and sample.count(';') > sample.count(',')
    copy = scratch / f'{src.stem}.txt'
    if raw.startswith(b'ID'):
        text = raw.decode('utf-8') if origin == UTF8 else _ansi_text(raw)
        copy.write_bytes(text.encode('utf-8-sig'))
        origin = UTF8
    else:
        copy.write_bytes(raw)
    # Every delimiter is said, wanted or not: with some left out, Excel overlooks Comma and
    # Semicolon and puts each line in one cell.
    app.Workbooks.OpenText(str(copy), Origin=origin, StartRow=1, DataType=XL_DELIMITED,
                           TextQualifier=XL_DOUBLE_QUOTE, ConsecutiveDelimiter=False,
                           Tab=tab, Semicolon=semicolon, Comma=not tab and not semicolon,
                           Space=False, Other=False, Local=False)
    return app.ActiveWorkbook


def excel(job: Job, src: Path, target: str) -> None:
    if not available('Excel'):
        raise UserError('This requires Microsoft Excel')
    out = job.output_for(src, target)
    import win32com.client
    with _com(), tempfile.TemporaryDirectory(prefix='dropshift-') as scratch, win32.held_unchanged(src):
        raw = _checked(src)     # here, so that no other job comes between check and open
        app = win32com.client.DispatchEx('Excel.Application')
        try:
            app.Visible = False
            app.DisplayAlerts = False
            app.AskToUpdateLinks = False
            app.EnableEvents = False
            with _macros_off(app, 'Excel', src):
                try:
                    book = _open_book(app, src, Path(scratch), raw)
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"Excel could not open {src.name}: {_describe(error)}") from None
                try:
                    job.progress(0.5)
                    if target == 'pdf':
                        book.ExportAsFixedFormat(0, str(out))
                    else:
                        if target == 'csv' and book.Worksheets.Count > 1:
                            job.notes.append(f'{src.name}: CSV holds one sheet. Only the first sheet was saved.')
                            book.Worksheets(1).Activate()
                        book.SaveAs(str(out), FileFormat=EXCEL_FORMATS[target])
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"Excel could not save {out.name}: {_describe(error)}") from None
                finally:
                    book.Close(SaveChanges=False)
        finally:
            if app.Workbooks.Count == 0:
                app.Quit()
    job.add(out)


def powerpoint(job: Job, src: Path, target: str) -> None:
    if not available('PowerPoint'):
        raise UserError('This requires Microsoft PowerPoint')
    stem, _ = jobs.split_name(src)
    if target == 'png':
        out = job.output_folder(src, f'{stem} slides')
    else:
        out = job.output_for(src, target)
    import win32com.client
    with _com():
        # Checked inside the lock, so another Dropshift job's PowerPoint
        # isn't mistaken for one the person opened.
        already_open = win32.process_running('POWERPNT.EXE')
        app = win32com.client.DispatchEx('PowerPoint.Application')
        try:
            with _macros_off(app, 'PowerPoint', src):
                try:
                    deck = app.Presentations.Open(str(src), ReadOnly=True, Untitled=False, WithWindow=False)
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"PowerPoint could not open {src.name}: {_describe(error)}") from None
                try:
                    if target == 'png':
                        slides = deck.Slides.Count
                        width = 1920
                        height = round(width * deck.PageSetup.SlideHeight / deck.PageSetup.SlideWidth)
                        digits = len(str(slides))
                        for n in range(1, slides + 1):
                            deck.Slides(n).Export(str(out / f'{stem} {n:0{digits}d}.png'), 'PNG', width, height)
                            job.progress(n / slides)
                    else:
                        job.progress(0.5)
                        deck.SaveAs(str(out), POWERPOINT_FORMATS[target])
                except Exception as error:  # noqa: BLE001
                    raise UserError(f"PowerPoint could not save {out.name}: {_describe(error)}") from None
                finally:
                    deck.Close()
        finally:
            if not already_open and app.Presentations.Count == 0:
                app.Quit()
    job.add(out)
