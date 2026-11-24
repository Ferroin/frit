# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DOSCenter text DAT files.'''

import re

from typing import TYPE_CHECKING

from frit.dat.base import FileDatabase
lazy from frit.core.types.format import InvalidFormat

lazy from .clrmamepro import _decode, _entry, _metadata, _parse, _tokens

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import ClassVar, Final, Self

    from frit.core.types.file import ROBinary
    from frit.dat.types import DatabaseEntry, DatabaseMetadata

    from .clrmamepro import _Block

_HEADER: Final = 'doscenter'
_LINE_VALUES: Final = re.compile(
    r'"[^"]*"|(?P<comment>^[ \t]*[#;][^\r\n]*)'
    r'|^[ \t]*(?P<key>[\w-]+:|name|description)[ \t]+(?P<line>[^"\r\n]+?)[ \t]*(?=\r?$)'
    r'|\b(?P<file_start>(?:file|rom)[ \t]*\([ \t]*name)[ \t]+(?P<filename>[^"\r\n]+?)(?=[ \t]+(?:size|date|crc|sha1)[ \t]+)'
    r'|\b(?P<date>[0-9]{8}[ \t]+[0-9]{6})\b',
    re.IGNORECASE | re.MULTILINE,
)
_PROBE: Final = re.compile(rb'\A(?:\xef\xbb\xbf)?(?:\s*+[#;][^\r\n]*\r?\n)*\s*+DOSCenter\s*\(', re.IGNORECASE)


def _dos_tokens(text: str) -> Iterator[tuple[str, bool]]:
    '''Read DOSCenter's unquoted line values, file names, and timestamps as single values.'''
    end = 0

    for match in _LINE_VALUES.finditer(text):
        yield from _tokens(text[end:match.start()])
        end = match.end()

        if match['comment'] is not None:
            continue

        if match['key'] is not None:
            yield match['key'].removesuffix(':').lower(), False
            yield match['line'], True
        elif match['file_start'] is not None:
            yield from _tokens(match['file_start'])
            yield match['filename'].strip(), True
        elif match['date'] is not None:
            yield match['date'], True
        else:
            yield match.group()[1:-1], True

    yield from _tokens(text[end:])


def _normalize(block: _Block) -> _Block:
    '''Normalize keys without changing unquoted values.'''
    normalized: _Block = []

    for key, value in block:
        key = key.removesuffix(':').lower()
        normalized.append(('rom' if key == 'file' else key, value if isinstance(value, str) else _normalize(value)))

    return normalized


class DOSCenterDAT(
    FileDatabase,
    name='DOSCenter DAT file',
    id='doscenter',
    file_extensions=frozenset({'.dat', '.txt'}),
):
    '''A DOSCenter DAT file with a DOSCenter header and game and file blocks.

       Header keys may end in a colon. Header and game lines may hold
       unquoted text, and the date in a file block is kept as extra data.
       File blocks may also be spelled rom, as in ClrMamePro DAT files.'''
    __slots__ = ()

    HEADER_READ_SIZE: ClassVar[int] = 0x10000
    '''The number of bytes read to find the header before reading the whole file.'''

    @classmethod
    def _probe(cls: type[DOSCenterDAT], head: bytes) -> bool:
        return _PROBE.match(head) is not None

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        data = file.read(self.HEADER_READ_SIZE)

        try:
            block = _parse(_dos_tokens(_decode(data, partial=True).removeprefix('\ufeff')), top=True, first=True)
        except InvalidFormat:
            block = _parse(_dos_tokens(_decode(data + file.read()).removeprefix('\ufeff')), top=True, first=True)

        if not block or block[0][0].lower() != _HEADER or not isinstance(block[0][1], list):
            raise InvalidFormat('Missing DOSCenter header')

        return _metadata(_normalize(block[0][1]))

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        blocks = _parse(_dos_tokens(_decode(file.read()).removeprefix('\ufeff')), top=True)

        return tuple(_entry(key, block) for key, block in _normalize(blocks) if key == 'game' and isinstance(block, list))


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    DOSCenterDAT,
)

__all__: Final = (
    'DOSCenterDAT',
)
