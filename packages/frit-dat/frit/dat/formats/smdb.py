# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Hardware Target Game Database and EverDrive SMDB files.

   SMDB files describe the layout of a ROM pack, with one line for each
   file in it. Each line holds up to six tab-separated fields: the SHA-256
   hash of the file, its path in the pack with `/` between directories,
   and its SHA-1, MD5, and CRC32 hashes and its size in bytes. Only the
   first two fields are required, and the size is missing from most
   files. There is no header, and no comment syntax.'''

import re

from typing import TYPE_CHECKING
lazy from pathlib import PurePosixPath

from frit.dat.base import FileDatabase
from frit.dat.types import DatabaseEntry, DatabaseMetadata, EntryItem, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.types.file import ROBinary

_HASH_FIELDS: Final = (('sha256', 64), ('sha1', 40), ('md5', 32), ('crc32', 8))
'''The names of the hashes in the fields of a line, other than the path, with their lengths in hexadecimal digits.'''

_FIELDS: Final = 6
'''The largest number of fields in a line.'''

_BOM: Final = '﻿'
_HEX: Final = re.compile(r'[0-9a-fA-F]*')
_PROBE: Final = re.compile(
    rb'\A(?:\xef\xbb\xbf)?[0-9a-fA-F]{64}\t[^\t\r\n]+'
    rb'(?:\t(?:[0-9a-fA-F]{40})?(?:\t(?:[0-9a-fA-F]{32})?(?:\t(?:[0-9a-fA-F]{8})?(?:\t[0-9]*)?)?)?)?'
    rb'(?:\r?\n|\Z)',
)


def _decode(data: bytes) -> str:
    '''Decode an SMDB file as UTF-8, or as Latin-1 if it is not valid UTF-8, without any byte order mark.'''
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        text = data.decode('latin-1')

    return text.removeprefix(_BOM)


def _hash(name: str, length: int, value: str, number: int) -> str:
    if (value or name == 'sha256') and (len(value) != length or not _HEX.fullmatch(value)):
        raise InvalidFormat(f'Invalid {name} hash {value!r} on line {number}')

    return value


def _entry(line: str, number: int) -> DatabaseEntry:
    '''Parse one line of an SMDB file into an entry with one file, as described for SMDB.'''
    fields = line.split('\t')

    if not 2 <= len(fields) <= _FIELDS:
        raise InvalidFormat(f'Expected 2 to {_FIELDS} fields on line {number}, found {len(fields)}')

    path = fields.pop(1)
    size = fields.pop() if len(fields) == _FIELDS - 1 else ''

    if not path:
        raise InvalidFormat(f'Missing path on line {number}')

    if size and not (size.isascii() and size.isdigit()):
        raise InvalidFormat(f'Invalid size {size!r} on line {number}')

    hashes = {name: _hash(name, length, value, number) for (name, length), value in zip(_HASH_FIELDS, fields, strict=False)}
    parent = PurePosixPath(path).parent

    return DatabaseEntry(
        name=PurePosixPath(path).stem,
        category=None if parent == PurePosixPath('.') else str(parent),
        items=(EntryItem(name=path, size=int(size) if size else None, hashes=normalize_hashes(hashes)),),
    )


class SMDB(
    FileDatabase,
    name='Hardware Target Game Database SMDB',
    id='htgdb-smdb',
    aliases=frozenset({'everdrive-smdb'}),
    file_extensions=frozenset({'.txt'}),
):
    '''An SMDB file from the Hardware Target Game Database, as described for the module.

       Each line is one entry with one file. The entry is named after the
       file name without its extension, and its category is the directory
       holding the file, if any. The file is named after its full path.
       Empty lines are ignored, and lines may end with a carriage return.
       SMDB files have no metadata, so the database is named after the
       file.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[SMDB], head: bytes) -> bool:
        '''Return True if the file starts with a complete line in the format.

           A first line without a line ending is only complete if it is the
           whole file, which it cannot be if it fills `head`.'''
        match = _PROBE.match(head)

        return match is not None and (match.group().endswith(b'\n') or len(head) < cls.PROBE_SIZE)

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        return DatabaseMetadata()

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        return tuple(
            _entry(line.removesuffix('\r'), number)
            for number, line in enumerate(_decode(file.read()).split('\n'), 1)
            if line.removesuffix('\r')
        )


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    SMDB,
)

__all__: Final = (
    'SMDB',
)
