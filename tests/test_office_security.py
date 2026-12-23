"""The rules kept when Office converts a file: its macros may not run, and Excel
is never started on a workbook that has, or may have, an old 4.0 macro sheet.

    python -m unittest tests.test_office_security -v

Word, Excel and PowerPoint are stand-ins here, so this needs neither Office nor
Windows. What it checks is what Office is told, and when. The workbooks are
built here, byte by byte.
"""

from __future__ import annotations

import contextlib
import io
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import dropshift  # noqa: E402

try:
    from dropshift import win32  # noqa: E402, F401
    from dropshift.engines import office, workbook  # noqa: E402
except (ImportError, AttributeError, OSError):
    # Not Windows: stand in for the Windows calls while office is imported, and no longer.
    sys.modules['dropshift.win32'] = dropshift.win32 = types.ModuleType('dropshift.win32')
    try:
        from dropshift.engines import office, workbook  # noqa: E402
    finally:
        del sys.modules['dropshift.win32'], dropshift.win32

from dropshift.jobs import Job, UserError  # noqa: E402

BEFORE = 1          # msoAutomationSecurityLow, what Office starts with
OFF = 3             # msoAutomationSecurityForceDisable


class Document:
    """A document, workbook or deck: saving and closing are all it does."""

    def __init__(self, app):
        self.app = app
        self.Worksheets = types.SimpleNamespace(Count=1)

    def _save(self, *args, **kwargs):
        if self.app.fail_save:
            raise RuntimeError('no room')

    SaveAs = SaveAs2 = ExportAsFixedFormat = _save

    def Close(self, *args, **kwargs):
        self.app.open_count -= 1


class Files:
    """Documents, Workbooks or Presentations."""

    def __init__(self, app):
        self.app = app

    @property
    def Count(self):
        return self.app.open_count

    def _open(self, how):
        self.app.opened.append((how, self.app.AutomationSecurity, self.app.EnableEvents))
        self.app.args, self.app.kwargs = self._given
        self.app.held = self.app.holding()
        if how == 'OpenText':
            self.app.copy = Path(self.app.args[0]).read_bytes()
        if self.app.fail_open:
            raise RuntimeError('damaged')
        self.app.open_count += 1
        self.app.ActiveWorkbook = Document(self.app)
        return self.app.ActiveWorkbook

    def Open(self, *args, **kwargs):
        self._given = args, kwargs
        return self._open('Open')

    def OpenText(self, *args, **kwargs):
        self._given = args, kwargs
        self._open('OpenText')


class App:
    """An Office application that notes how things stood each time it opened a file.

    refuse: 'read' or 'write' make AutomationSecurity raise; 'ignore' takes the new value
    without keeping it.
    """

    def __init__(self, refuse='', fail_open=False, fail_save=False, open_count=0):
        self.refuse, self.fail_open, self.fail_save = refuse, fail_open, fail_save
        self.open_count = open_count
        self.holding = lambda: None
        self.opened: list = []
        self.quits = 0
        self.EnableEvents = True
        self._security = BEFORE
        self.Documents = self.Workbooks = self.Presentations = Files(self)

    @property
    def AutomationSecurity(self):
        if self.refuse == 'read':
            raise RuntimeError('not available')
        return self._security

    @AutomationSecurity.setter
    def AutomationSecurity(self, value):
        if self.refuse == 'write':
            raise RuntimeError('not available')
        if self.refuse != 'ignore':
            self._security = value

    def Quit(self, *args, **kwargs):
        self.quits += 1


# ----------------------------------------------------------------- workbooks built here

END, FREE = 0xFFFFFFFE, 0xFFFFFFFF
MAIN = 'application/vnd.openxmlformats-officedocument.spreadsheetml'


def record(kind: int, body: bytes = b'') -> bytes:
    return struct.pack('<HH', kind, len(body)) + body


def bof(kind: int) -> bytes:
    return record(0x0809, struct.pack('<HH', 0x0600, kind) + bytes(12))


def biff(sheets=((0, 0x0010),), locked=False, padding=0) -> bytes:
    """A workbook stream. sheets: (type in the sheet list, type in the sheet's own start)."""
    def bound(offset, listed):
        return record(0x0085, struct.pack('<IBB', offset, 0, listed) + b'\x01\x00S')

    head = bof(0x0005) + (record(0x002F, bytes(6)) if locked else b'')
    if padding:
        head += record(0x00FC, bytes(padding))
    length = len(head) + len(sheets) * len(bound(0, 0)) + len(record(0x000A))
    body, bounds = b'', b''
    for listed, own in sheets:
        bounds += bound(length + len(body), listed)
        body += bof(own) + record(0x000A)
    return head + bounds + record(0x000A) + body


def compound(data: bytes, name: str = 'Workbook', fragmented: bool = False, again: int = 0) -> bytes:
    """An OLE compound file holding one stream: in the mini stream if it is short.

    fragmented: the stream's sectors lie in the file in reverse order.
    again: that many more directory entries (two at most) for the same stream.
    """
    short = len(data) < 4096
    unit = 64 if short else 512
    pieces = [data[i:i + unit].ljust(unit, b'\0') for i in range(0, len(data), unit)]
    order = list(range(len(pieces)))
    if fragmented:
        order.reverse()
    placed = [b''] * len(pieces)
    for piece, place in zip(pieces, order):
        placed[place] = piece
    content = b''.join(placed)
    content += bytes(-len(content) % 512)
    used = len(content) // 512
    # sector 0: the FAT; 1: the directory; 2: the mini FAT; 3 onwards: the stream's sectors
    first = 3
    fat = [FREE] * 128
    fat[0], fat[1], fat[2] = 0xFFFFFFFD, END, END
    mini = [FREE] * 128
    if short:
        for n in range(used):
            fat[first + n] = first + n + 1 if n + 1 < used else END
        for here, after in zip(order, order[1:] + [END]):
            mini[here] = after
        root = (first, len(content))
        start = order[0]
    else:
        for here, after in zip(order, order[1:] + [END]):
            fat[first + here] = first + after if after != END else END
        root = (END, 0)
        start = first + order[0]

    def entry(label, kind, start, size, child=FREE):
        raw = label.encode('utf-16-le')
        return (raw.ljust(64, b'\0') + struct.pack('<HBBIII', len(raw) + 2, kind, 1, FREE, FREE, child)
                + bytes(36) + struct.pack('<IQ', start, size))

    directory = (entry('Root Entry', 5, *root, child=1)
                 + entry(name, 2, start, len(data)) * (1 + again)).ljust(512, b'\0')
    header = (workbook.OLE_START + bytes(16) + struct.pack('<HHHHH', 0x3E, 3, 0xFFFE, 9, 6) + bytes(6)
              + struct.pack('<IIIIIIIII', 0, 1, 1, 0, 4096, 2 if short else END, 1 if short else 0, END, 0)
              + struct.pack('<109I', 0, *[FREE] * 108))
    return header + struct.pack('<128I', *fat) + directory + struct.pack('<128I', *mini) + content


def package(parts: dict, method=zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', method) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def xlsx(extra_type: str = '', relation: str = 'worksheet', extra_parts=None, encoding='utf-8') -> bytes:
    override = f'<Override PartName="/xl/x.xml" ContentType="{extra_type}"/>' if extra_type else ''
    types_xml = f'<Types><Default Extension="xml" ContentType="{MAIN}.sheet.main+xml"/>{override}</Types>'
    rels = (f'<Relationships><Relationship Id="rId1" Type="http://example/relationships/{relation}" '
            'Target="x.xml"/></Relationships>')
    return package({'[Content_Types].xml': types_xml.encode(encoding), 'xl/workbook.xml': '<workbook/>',
                    'xl/_rels/workbook.xml.rels': rels.encode(encoding), **(extra_parts or {})})


MACROS = 'has old-style Excel macros'
LOCKED = 'is encrypted'
UNKNOWN = 'could not be checked'
SYLK = 'SYLK'

ALLOWED = {
    'xlsx': xlsx(),
    'utf-16 part list': xlsx(encoding='utf-16'),
    'a link that only mentions it': xlsx(extra_parts={
        'xl/worksheets/_rels/sheet1.xml.rels':
            '<Relationships><Relationship Type="hyperlink" Target="http://example/macrosheet"/></Relationships>'}),
    'ods': package({'mimetype': 'application/vnd.oasis.opendocument.spreadsheet', 'content.xml': '<x/>'}),
    'xls in the mini stream': compound(biff()),
    'xls in the mini stream, fragmented': compound(biff(((0, 0x10), (2, 0x20)), padding=600), fragmented=True),
    'large xls': compound(biff(padding=6000)),
    'large xls, fragmented': compound(biff(padding=6000), fragmented=True),
    'Excel 5 stream name': compound(biff(), name='Book'),
    'csv': b'name,town\nA,B\n',
    'html saved as xls': b'<html><table><tr><td>1</td></tr></table></html>',
    'xml saved as xls': b'<?xml version="1.0"?><Workbook/>',
    'utf-16 text': 'a\tb\n'.encode('utf-16'),
    'XML Spreadsheet 2003': b'<?xml version="1.0"?><ss:Workbook xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
                            b'<ss:Worksheet ss:Name="a"><ss:Table/></ss:Worksheet></ss:Workbook>',
    'web page from Excel': b'<html xmlns:x="urn:schemas-microsoft-com:office:excel"><!--[if gte mso 9]><xml>'
                           b'<x:ExcelWorkbook><x:ExcelWorksheets><x:ExcelWorksheet><x:Name>a</x:Name>'
                           b'</x:ExcelWorksheet></x:ExcelWorksheets></x:ExcelWorkbook></xml><![endif]--></html>',
    'mentions MIME in a cell': b'name,note\nA,MIME-Version: 1.0\n',
    'short last sector': compound(biff(padding=6000))[:-50],
    'short last sector, mini stream': compound(biff())[:-50],
    'many relationships': xlsx(extra_parts={'xl/worksheets/_rels/sheet1.xml.rels': '<Relationships>' + ''.join(
        f'<Relationship Id="rId{n}" Type="http://example/relationships/hyperlink" '
        f'Target="http://example/{"a" * 100}/{n}" TargetMode="External"/>' for n in range(45_000))
        + '</Relationships>'}),
}

SHEET_TYPE = '<x:ExcelWorksheetType>Macro</x:ExcelWorksheetType>'
MARKED_UP = {
    'MHTML': 'MIME-Version: 1.0\nContent-Type: multipart/related; boundary="b"\n',
    'MHTML, type first': 'Content-Type: multipart/related; boundary="b"\n',
    'sheet type': f'<html><xml>{SHEET_TYPE}</xml></html>',
    'sheet type, far in': '<html>' + ' ' * 20_000 + SHEET_TYPE,
    'another prefix and case': '<?xml version="1.0"?><q:EXCELWORKSHEETTYPE>Macro</q:EXCELWORKSHEETTYPE>',
    'no prefix': '<ExcelWorksheetType/>',
    'as character references': '<html>&#60;x:Excel&#x57;orksheetType>Macro',
    'frameset': '<html><frameset><frame src="a.htm"></frameset></html>',
    'separate sheet files': '<html><x:WorksheetSource HRef="a_files/sheet001.htm"/></html>',
}

REFUSED = {
    'macro sheet content type': (xlsx('application/vnd.ms-excel.macrosheet+xml'), MACROS),
    'international macro sheet': (xlsx('application/vnd.ms-excel.intlMacrosheet+xml'), MACROS),
    'macro sheet relationship': (xlsx(relation='xlMacrosheet'), MACROS),
    'written as character references': (xlsx(relation='xlM&#97;crosheet'), MACROS),
    'utf-16 part list': (xlsx(relation='xlMacrosheet', encoding='utf-16'), MACROS),
    'macro sheet folder': (xlsx(extra_parts={'xl/MacroSheets/sheet1.xml': '<x/>'}), MACROS),
    'cut-off zip': (xlsx()[:-30], UNKNOWN),
    'part list that is not XML': (package({'[Content_Types].xml': '<Types'}), UNKNOWN),
    'part list with a doctype': (package({'[Content_Types].xml': '<!DOCTYPE t><Types/>'}), UNKNOWN),
    'part list too large': (package({'[Content_Types].xml': b' ' * (workbook.MAX_PART + 1)}), UNKNOWN),
    'part list packed another way': (package({'[Content_Types].xml': '<Types/>'}, zipfile.ZIP_BZIP2), UNKNOWN),
    **{label: (text.encode(), UNKNOWN) for label, text in MARKED_UP.items()},
    'utf-16 web page': (SHEET_TYPE.encode('utf-16'), UNKNOWN),
    'UTF-8 mark, then MHTML': (b'\xef\xbb\xbfMIME-Version: 1.0\n', UNKNOWN),
    'mini stream cutoff changed': (compound(biff())[:56] + bytes(4) + compound(biff())[60:], UNKNOWN),
    'listed as a macro sheet': (compound(biff(((0, 0x10), (1, 0x40)))), MACROS),
    'listed as one, long stream': (compound(biff(((1, 0x10),), padding=6000), fragmented=True), MACROS),
    'listed as one, Excel 5': (compound(biff(((1, 0x40),)), name='Book'), MACROS),
    'only its own start says so': (compound(biff(((0, 0x40),))), MACROS),
    'encrypted xls': (compound(biff(locked=True)), LOCKED),
    'encrypted xlsx': (compound(bytes(5000), name='EncryptedPackage'), LOCKED),
    'no workbook inside': (compound(biff(), name='WordDocument'), UNKNOWN),
    'globals never end': (compound(bof(0x0005)), UNKNOWN),
    'cut-off compound file': (compound(biff(padding=6000))[:3000], UNKNOWN),
    'bare header': (workbook.OLE_START, UNKNOWN),
    'raw BIFF': (biff(), UNKNOWN),
    'other binary': (b'\x00\x01\x02', UNKNOWN),
    'SYLK': (b'ID;PWXL;N;E\nE\n', SYLK),
}


class WorkbooksWithMacroSheets(unittest.TestCase):
    def error(self, data: bytes) -> str:
        try:
            workbook.check(io.BytesIO(data), 'a.xls')
        except UserError as error:
            return str(error)
        return ''

    def test_ordinary_workbooks_pass(self):
        for label, data in ALLOWED.items():
            with self.subTest(label):
                self.assertEqual('', self.error(data))

    def test_the_rest_are_refused(self):
        for label, (data, why) in REFUSED.items():
            with self.subTest(label):
                self.assertIn(why, self.error(data))

    def test_a_chain_that_goes_round_ends(self):
        data = bytearray(compound(biff(padding=6000)))
        struct.pack_into('<I', data, 512 + 4 * 4, 3)        # the second sector leads back to the first
        self.assertIn(UNKNOWN, self.error(bytes(data)))

    def test_no_further_along_a_chain_than_the_stream_is_long(self):
        # table: where the FAT or mini FAT starts in the file; first: the stream's first entry in it
        for stream, table, first in ((biff(padding=6000), 512, 3), (biff(), 1536, 0)):
            unit = 512 if len(stream) >= 4096 else 64
            last = first + (len(stream) - 1) // unit
            data = bytearray(compound(stream))
            struct.pack_into('<I', data, table + 4 * last, first)
            with self.subTest(unit=unit):
                self.assertEqual('', self.error(bytes(data)))

    def test_only_so_many_workbook_streams(self):
        data = compound(biff(), again=2)
        self.assertEqual('', self.error(data))
        with mock.patch.object(workbook, 'MAX_BOOKS', 2):
            self.assertIn(UNKNOWN, self.error(data))

    def test_text_past_the_size_limit(self):
        with mock.patch.object(workbook, 'MAX_TEXT', 10):
            self.assertIn(UNKNOWN, self.error(b'name,town\nA,B\n'))

    def test_part_lists_together_past_the_limit(self):
        with mock.patch.object(workbook, 'MAX_UNPACKED', 200):
            self.assertIn(UNKNOWN, self.error(xlsx()))

    def test_text_that_starts_with_id_needs_a_text_copy(self):
        self.assertTrue(workbook.check(io.BytesIO(b'ID\tName\n'), 'a.xls'))
        self.assertFalse(workbook.check(io.BytesIO(b'name\tID\n'), 'a.xls'))


@unittest.skipUnless(sys.platform == 'win32', 'the hold is made of Windows calls')
class HeldUnchanged(unittest.TestCase):
    def test_readable_but_not_writable_while_held(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.xlsx'
            path.write_bytes(b'x')
            with office.win32.held_unchanged(path):
                self.assertEqual(b'x', path.read_bytes())
                self.assertRaises(OSError, path.write_bytes, b'y')
                self.assertRaises(OSError, path.unlink)
            path.write_bytes(b'y')

    def test_goes_on_when_someone_is_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.xlsx'
            with open(path, 'wb'), office.win32.held_unchanged(path):
                pass


class GeneratedWorkbooks(unittest.TestCase):
    """Files from other writers, where they are installed."""

    def check(self, save):
        buffer = io.BytesIO()
        save(buffer)
        workbook.check(buffer, 'made')

    def test_openpyxl(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest('openpyxl is not installed')
        book = openpyxl.Workbook()
        book.active['A1'] = '=1+1'
        book.create_sheet('second')
        self.check(book.save)

    def test_xlwt(self):
        try:
            import xlwt
        except ImportError:
            self.skipTest('xlwt is not installed')
        for rows in (1, 2000):          # short enough for the mini stream, and not
            book = xlwt.Workbook()
            sheet = book.add_sheet('one')
            for row in range(rows):
                sheet.write(row, 0, f'row {row}')
            book.add_sheet('two')
            self.check(book.save)


# (engine, the file it is given, what it makes, how the file is opened)
ROUTES = (
    (office.word, 'letter.docm', 'pdf', 'Open'),
    (office.word, 'letter.docm', 'docx', 'Open'),
    (office.excel, 'sums.xlsm', 'pdf', 'Open'),
    (office.excel, 'sums.xlsm', 'xlsx', 'Open'),
    (office.excel, 'table.csv', 'xlsx', 'OpenText'),
    (office.excel, 'table.tsv', 'xlsx', 'OpenText'),
    (office.powerpoint, 'talk.pptm', 'pdf', 'Open'),
)


class MacrosStayOff(unittest.TestCase):
    held = False

    @contextlib.contextmanager
    def hold(self, path):
        self.held = True
        try:
            yield
        finally:
            self.held = False

    def convert(self, engine, name, target, app, already_open=False, content=None, started=None):
        """Run engine on a file of that name with app as Office; returns the error, or None."""
        client = types.ModuleType('win32com.client')
        client.DispatchEx = lambda prog_id: (started.append((prog_id, self.held))
                                             if started is not None else None) or app
        win32com = types.ModuleType('win32com')
        win32com.client = client
        pythoncom = types.ModuleType('pythoncom')
        pythoncom.CoInitialize = pythoncom.CoUninitialize = lambda: None
        stubs = {'win32com': win32com, 'win32com.client': client, 'pythoncom': pythoncom}
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(sys.modules, stubs), \
                mock.patch.object(office, 'available', lambda _: True), \
                mock.patch.object(office.win32, 'process_running', lambda _: already_open, create=True), \
                mock.patch.object(office.win32, 'held_unchanged', self.hold, create=True):
            src = Path(folder) / name
            if content is None:
                content = b'a\tb\n' if src.suffix == '.tsv' else b'a,b\n'
            src.write_bytes(content)
            try:
                engine(Job(None, [src], []), src, target)
            except UserError as error:
                return error
        return None

    def test_off_when_the_file_is_opened(self):
        for engine, name, target, how in ROUTES:
            with self.subTest(name=name, target=target):
                app = App()
                self.assertIsNone(self.convert(engine, name, target, app))
                self.assertEqual([(how, OFF)], [seen[:2] for seen in app.opened])
                self.assertEqual(BEFORE, app.AutomationSecurity)
                self.assertEqual(1, app.quits)

    def test_excel_is_not_started_for_a_refused_workbook(self):
        macro_book = REFUSED['listed as a macro sheet'][0]
        for name, data in (('a.xls', macro_book), ('a.xlsx', macro_book), ('a.csv', macro_book),
                           ('a.ods', xlsx(relation='xlMacrosheet')), ('a.xls', REFUSED['SYLK'][0])):
            with self.subTest(name=name):
                app, started = App(), []
                self.assertIsNotNone(self.convert(office.excel, name, 'pdf', app, content=data, started=started))
                self.assertEqual(([], []), (started, app.opened))

    def test_held_from_before_excel_starts_until_it_has_the_file(self):
        app, started = App(), []
        app.holding = lambda: self.held
        self.assertIsNone(self.convert(office.excel, 'a.xlsx', 'pdf', app, content=xlsx(), started=started))
        self.assertEqual([('Excel.Application', True)], started)
        self.assertTrue(app.held)
        self.assertFalse(self.held)

    def test_the_workbook_itself_is_opened(self):
        app = App()
        self.assertIsNone(self.convert(office.excel, 'a.xlsx', 'pdf', app, content=xlsx()))
        self.assertEqual('a.xlsx', Path(app.args[0]).name)
        self.assertNotIn('dropshift-', app.args[0])

    def test_a_csv_that_starts_like_sylk_is_read_as_text(self):
        for name, data, text in (('a.csv', 'ID,town\n1,Zürich\n'.encode('utf-8'), 'ID,town\n1,Zürich\n'),
                                 ('a.csv', 'ID;town\n1;Zürich\n'.encode('cp1252'), 'ID;town\n1;Zürich\n'),
                                 ('a.tsv', b'ID\tn\n', 'ID\tn\n'),
                                 ('a.xls', b'ID\tName\n', 'ID\tName\n')):
            with self.subTest(data=data), mock.patch.object(office, '_ansi_text', lambda raw: raw.decode('cp1252')):
                app = App()
                self.assertIsNone(self.convert(office.excel, name, 'xlsx', app, content=data))
                self.assertEqual(b'\xef\xbb\xbf' + text.encode('utf-8'), app.copy)
                self.assertEqual(65001, app.kwargs['Origin'])

    def test_a_text_table_with_a_nul_byte(self):
        app = App()
        self.assertIsNone(self.convert(office.excel, 'a.csv', 'xlsx', app, content=b'a,b\n1,\0\n'))
        self.assertEqual(b'a,b\n1,\0\n', app.copy)
        for start in (b'PK\x03\x04', workbook.OLE_START, b'\x09\x08', b'\x09\x00', b'MZ'):
            with self.subTest(start=start):
                app, started = App(), []
                self.assertIsNotNone(self.convert(office.excel, 'a.csv', 'xlsx', app,
                                                  content=start + bytes(8), started=started))
                self.assertEqual([], started)

    def test_other_text_tables_are_copied_as_they_are(self):
        for data, origin in ((b'name,town\n', 65001), ('a,Zürich\n'.encode('cp1252'), 2)):
            with self.subTest(data=data):
                app = App()
                self.assertIsNone(self.convert(office.excel, 'a.csv', 'xlsx', app, content=data))
                self.assertEqual((data, origin), (app.copy, app.kwargs['Origin']))

    def test_excel_events_are_off(self):
        for name in ('sums.xlsm', 'table.csv'):
            with self.subTest(name=name):
                app = App()
                self.convert(office.excel, name, 'pdf', app)
                self.assertIs(False, app.opened[0][2])

    def test_put_back_after_a_failed_open_or_save(self):
        for engine, name, target, _ in ROUTES:
            for failure in ('fail_open', 'fail_save'):
                with self.subTest(name=name, target=target, failure=failure):
                    app = App(**{failure: True})
                    self.assertIsNotNone(self.convert(engine, name, target, app))
                    self.assertEqual(OFF, app.opened[0][1])
                    self.assertEqual(BEFORE, app.AutomationSecurity)
                    self.assertEqual(1, app.quits)

    def test_nothing_is_opened_if_it_cannot_be_switched_off(self):
        for engine, name, target, _ in ROUTES:
            for refuse in ('read', 'write', 'ignore'):
                with self.subTest(name=name, target=target, refuse=refuse):
                    app = App(refuse=refuse)
                    error = self.convert(engine, name, target, app)
                    self.assertIn('could not switch macros off', str(error))
                    self.assertEqual([], app.opened)
                    self.assertEqual(1, app.quits)

    def test_a_powerpoint_already_open_is_left_as_it_was(self):
        for case in ({}, {'fail_open': True}, {'fail_save': True}, {'refuse': 'ignore'}):
            with self.subTest(case=case):
                app = App(open_count=1, **case)
                app._security = 2               # msoAutomationSecurityByUI, the person's own
                self.convert(office.powerpoint, 'talk.pptm', 'pdf', app, already_open=True)
                self.assertEqual(2, app.AutomationSecurity)
                self.assertIs(True, app.EnableEvents)
                self.assertEqual(1, app.open_count)
                self.assertEqual(0, app.quits)


if __name__ == '__main__':
    unittest.main()
