"""Whether a workbook may be given to Excel: none with an Excel 4.0 macro sheet.

Switching macros off (office.py) does not reach those old macros, so the file is
read before Excel is started. What it is goes by its content, never its name,
and one that cannot be read well enough to say is not opened. Standard library
only.
"""

from __future__ import annotations

import functools
import html
import io
import itertools
import re
import struct
import zipfile
from typing import BinaryIO
from xml.parsers import expat

from ..jobs import UserError

ZIP_STARTS = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')
OLE_START = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
UTF16_STARTS = (b'\xff\xfe', b'\xfe\xff')
HEAD = 8192                 # a file with no NUL byte this far in is text
BIFF_STARTS = (b'\x09\x00', b'\x09\x02', b'\x09\x04', b'\x09\x08')   # a workbook stream on its own
BINARY_STARTS = (*ZIP_STARTS, OLE_START, *BIFF_STARTS, b'MZ')
MAX_TEXT = 128 * 1024 * 1024

# Text that is more than a table: MHTML, and markup that can name a kind of sheet,
# be a set of frames, or take its sheets from other files.
MHTML = re.compile(r'^(mime-version:|content-type:\s*multipart/)', re.I | re.M)
MARKUP = re.compile(r'<\s*(?:[\w.-]+:)?(?:excelworksheettype|frameset|worksheetsource)\b', re.I)

# Far above what a real workbook's lists of parts need.
MAX_PARTS = 20_000
MAX_PART = 64 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
MAX_ENTRIES = 100_000       # in a compound file's directory
MAX_BOOKS = 16              # workbook streams in one, embedded workbooks included

END_OF_CHAIN = 0xFFFFFFFE
LAST_SECTOR = 0xFFFFFFFA

# BIFF records, and the kinds of sheet that matter
BOF, EOF, FILEPASS, BOUNDSHEET = 0x0809, 0x000A, 0x002F, 0x0085
GLOBALS, MACRO_BOF, MACRO_SHEET = 0x0005, 0x0040, 0x01


class _Unreadable(Exception):
    pass


class _Macros(Exception):
    pass


class _Locked(Exception):
    pass


def check(handle: BinaryIO, name: str, text_import: bool = False) -> bool:
    """Raise UserError unless Excel may be given this open file or bytes in memory.

    text_import: it is a text table, which the caller opens as a text copy.
    True if Excel must be given such a copy and never the file itself: a text
    table, or text that starts with "ID".
    """
    try:
        handle.seek(0)
        head = handle.read(HEAD)
        if text_import:
            # Read as text, so only what Excel would take for a binary file matters.
            if b'\0' in head and head.startswith(BINARY_STARTS):
                raise _Unreadable
            return True
        if head.startswith(ZIP_STARTS):
            _check_zip(handle)
        elif head.startswith(OLE_START):
            _check_compound(handle)
        elif head.startswith(b'ID;'):
            # SYLK, which Excel knows by these letters whatever the file is called.
            raise UserError(f'{name} is a SYLK file, which can carry Excel macros, so it was not opened')
        elif head.startswith(UTF16_STARTS):
            _check_text(handle, 'utf-16')
        elif b'\0' in head:
            raise _Unreadable
        else:
            _check_text(handle, 'latin-1')
            return head.startswith(b'ID')       # "ID<tab>Name" and the like: ordinary text
        return False
    except UserError:
        raise
    except _Macros:
        raise UserError(f'{name} has old-style Excel macros, so it was not opened') from None
    except _Locked:
        raise UserError(f'{name} is encrypted, so it could not be checked for macros '
                        'and was not opened') from None
    except Exception:  # noqa: BLE001 - whatever went wrong, the answer is unknown
        raise UserError(_unreadable(name)) from None


def _unreadable(name: str) -> str:
    return f'{name} could not be checked for Excel macros, so it was not opened'


def _check_text(handle: BinaryIO, encoding: str) -> None:
    handle.seek(0)
    data = handle.read(MAX_TEXT + 1)
    if len(data) > MAX_TEXT:
        raise _Unreadable
    text = data.decode(encoding, 'replace').replace('\0', '')
    if MHTML.search(text[:HEAD].removeprefix('\xef\xbb\xbf')) or MARKUP.search(html.unescape(text)):
        raise _Unreadable


# --------------------------------------------------------------------------- zip (xlsx, xlsm, xlsb, ods)

def _check_zip(handle: BinaryIO) -> None:
    handle.seek(0)
    with zipfile.ZipFile(handle) as archive:
        parts = archive.infolist()
        if len(parts) > MAX_PARTS:
            raise _Unreadable
        unpacked = 0
        for part in parts:
            path = part.filename.replace('\\', '/').lower()
            if 'macrosheets' in path.split('/')[:-1]:
                raise _Macros
            if path.lstrip('/') != '[content_types].xml' and not path.endswith('.rels'):
                continue
            # Other packings can unfold without limit before the size is looked at.
            if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise _Unreadable
            with archive.open(part) as stream:
                unpacked += _check_part_list(stream, min(MAX_PART, MAX_UNPACKED - unpacked))


def _check_part_list(stream: BinaryIO, limit: int) -> int:
    """Content types and relationships: what kind each part is said to be. Returns its size."""
    def element(_name, attributes):
        for key, value in attributes.items():
            if key.rsplit(':', 1)[-1] in ('Type', 'ContentType') and 'macrosheet' in value.lower():
                raise _Macros

    def doctype(*_):
        raise _Unreadable       # these files have none

    parser = expat.ParserCreate()
    parser.StartElementHandler = element
    parser.StartDoctypeDeclHandler = doctype
    size = 0
    while chunk := stream.read(65536):
        size += len(chunk)
        if size > limit:
            raise _Unreadable
        parser.Parse(chunk, False)
    parser.Parse(b'', True)
    return size


# --------------------------------------------------------------------------- compound file (xls)

class _Compound:
    """Just enough of the OLE compound file format to read a stream out of one."""

    def __init__(self, handle: BinaryIO):
        self.handle = handle
        self.length = handle.seek(0, io.SEEK_END)
        handle.seek(0)
        header = handle.read(512)
        shift, mini_shift = struct.unpack_from('<HH', header, 30)
        if shift not in (9, 12) or mini_shift != 6:
            raise _Unreadable
        self.size = 1 << shift
        self.count = (self.length - 1) // self.size     # sectors after the header, a short last one too
        fat_count, first_dir = struct.unpack_from('<II', header, 44)
        self.cutoff, first_mini_fat, _, next_difat = struct.unpack_from('<IIII', header, 56)
        if fat_count > self.count or self.cutoff != 4096:
            raise _Unreadable
        # Where the FAT is: 109 places in the header, the rest in a chain of sectors.
        places = list(struct.unpack_from('<109I', header, 76))
        seen: set[int] = set()
        while len(places) < fat_count:
            if next_difat in seen:
                raise _Unreadable
            seen.add(next_difat)
            *more, next_difat = self._numbers(self._sector(next_difat))
            places += more
        self.fat: list[int] = []
        for place in places[:fat_count]:
            self.fat += self._numbers(self._sector(place))
        directory = b''.join(map(self._sector, self._chain(first_dir, self.fat)))
        if len(directory) // 128 > MAX_ENTRIES:
            raise _Unreadable
        self.entries = []       # (name, type, first sector, size)
        for at in range(0, len(directory) - 127, 128):
            entry = directory[at:at + 128]
            name = entry[:64].decode('utf-16-le', 'replace').split('\0')[0]
            start, size = struct.unpack_from('<IQ', entry, 116)
            if shift == 9:
                size &= 0xFFFFFFFF
            self.entries.append((name, entry[66], start, size))
        if not self.entries or self.entries[0][1] != 5:
            raise _Unreadable
        self.first_mini_fat = first_mini_fat

    @staticmethod
    def _numbers(data: bytes) -> tuple[int, ...]:
        return struct.unpack(f'<{len(data) // 4}I', data)

    def _sector(self, number: int) -> bytes:
        if number > LAST_SECTOR or number >= self.count:
            raise _Unreadable
        self.handle.seek((number + 1) * self.size)
        return self.handle.read(self.size).ljust(self.size, b'\0')    # only the last can be short

    @staticmethod
    def _chain(start: int, table: list[int]):
        seen: set[int] = set()
        while start != END_OF_CHAIN:
            if start >= len(table) or start in seen:    # off the end, or going round
                raise _Unreadable
            seen.add(start)
            yield start
            start = table[start]

    def _long(self, start: int, size: int) -> bytes:
        if size > self.length:
            raise _Unreadable
        needed = itertools.islice(self._chain(start, self.fat), -(-size // self.size))
        data = b''.join(map(self._sector, needed))
        if len(data) < size:
            raise _Unreadable
        return data[:size]

    @functools.cached_property
    def _mini(self) -> tuple[bytes, list[int]]:
        """Short streams live in 64-byte pieces inside the root entry's stream."""
        table: list[int] = []
        for number in self._chain(self.first_mini_fat, self.fat):
            table += self._numbers(self._sector(number))
        return self._long(self.entries[0][2], self.entries[0][3]), table

    def stream(self, start: int, size: int) -> bytes:
        if size >= self.cutoff:
            return self._long(start, size)
        mini, table = self._mini
        needed = itertools.islice(self._chain(start, table), -(-size // 64))
        data = b''.join(mini[n * 64:(n + 1) * 64] for n in needed)
        if len(data) < size:
            raise _Unreadable
        return data[:size]


def _check_compound(handle: BinaryIO) -> None:
    compound = _Compound(handle)
    streams = [(name.upper(), start, size) for name, kind, start, size in compound.entries if kind == 2]
    if any(name == 'ENCRYPTEDPACKAGE' for name, _, _ in streams):
        raise _Locked
    # Every one by that name, so that a second one cannot stand in front of the first.
    books = [(start, size) for name, start, size in streams if name in ('WORKBOOK', 'BOOK')]
    if not books or len(books) > MAX_BOOKS:
        raise _Unreadable
    for start, size in books:
        _check_biff(compound.stream(start, size))


def _record(data: bytes, at: int) -> tuple[int, bytes] | None:
    if at + 4 > len(data):
        return None
    kind, length = struct.unpack_from('<HH', data, at)
    body = data[at + 4:at + 4 + length]
    return (kind, body) if len(body) == length else None


def _bof_kind(record: tuple[int, bytes] | None) -> int | None:
    if record is None or record[0] != BOF or len(record[1]) < 4:
        return None
    return struct.unpack_from('<H', record[1], 2)[0]


def _check_biff(data: bytes) -> None:
    """A workbook stream: the list of sheets in its globals, then every sheet's own start."""
    if _bof_kind(_record(data, 0)) != GLOBALS:
        raise _Unreadable
    sheets: list[int] = []
    at = 0
    while True:
        record = _record(data, at)
        if record is None:
            raise _Unreadable       # the globals never ended
        kind, body = record
        at += 4 + len(body)
        if kind == EOF:
            break
        if kind == FILEPASS:
            raise _Locked
        if kind == BOUNDSHEET:
            if len(body) < 6:
                raise _Unreadable
            if body[5] == MACRO_SHEET:
                raise _Macros
            sheets.append(struct.unpack_from('<I', body)[0])
    if not sheets:
        raise _Unreadable
    # What a sheet says it is itself counts too, whatever the list calls it.
    for start in sheets:
        kind_found = _bof_kind(_record(data, start))
        if kind_found is None:
            raise _Unreadable
        if kind_found == MACRO_BOF:
            raise _Macros
    while (record := _record(data, at)) is not None:
        if _bof_kind(record) == MACRO_BOF:
            raise _Macros
        at += 4 + len(record[1])
