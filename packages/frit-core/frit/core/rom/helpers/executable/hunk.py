# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read AmigaOS Hunk executable headers.'''

from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Final

from ....types.exceptions import FRITException
lazy from ....util import read_exact, stream_lock

if TYPE_CHECKING:
    from ....types.file import ROBinary

#: Big-endian `HUNK_HEADER` magic word (`0x000003F3`).
HUNK_HEADER_MAGIC: Final = b'\x00\x00\x03\xf3'

_U32_BE: Final = Struct('>I')
_HUNK_TABLE_HDR: Final = Struct('>III')

_HUNK_BLOCK_TYPES: Final = frozenset({
    0x03e9,  # HUNK_CODE
    0x03ea,  # HUNK_DATA
    0x03eb,  # HUNK_BSS
    0x03f5,  # HUNK_OVERLAY
})


class InvalidHunk(FRITException, ValueError):
    '''Raised when an Amiga Hunk executable header is invalid.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class HunkEntry:
    '''An entry in the Amiga Hunk header size table.'''
    size: int
    memory_type: str


@dataclass(kw_only=True, frozen=True, slots=True)
class HunkHeader:
    '''Parsed AmigaOS `HUNK_HEADER` metadata.'''
    resident_libraries: tuple[str, ...]
    table_size: int
    first_hunk: int
    last_hunk: int
    hunks: tuple[HunkEntry, ...]


def _decode_memory_type(word: int) -> str:
    mem_bits = (word >> 30) & 0x03
    if mem_bits == 1:
        return 'Chip'
    if mem_bits == 2:
        return 'Fast'
    if mem_bits == 3:
        return 'Extended'
    return 'Any'


def parse_hunk(file: ROBinary) -> HunkHeader:
    '''Read an AmigaOS Hunk executable header from offset zero and preserve the stream position.'''
    with stream_lock(file):
        position = file.tell()
        try:
            file.seek(0)
            file_size = file.seek(0, 2)
            if file_size < 20:
                raise InvalidHunk('File too small for Amiga Hunk header')
            file.seek(0)
            if read_exact(file, 4) != HUNK_HEADER_MAGIC:
                raise InvalidHunk('Invalid Amiga Hunk magic')

            libraries: list[str] = []
            while True:
                name_longs, = _U32_BE.unpack(read_exact(file, 4))
                if name_longs == 0:
                    break
                if name_longs > 0x100 or file.tell() + name_longs * 4 > file_size:
                    raise InvalidHunk('Invalid resident library name in Hunk header')
                raw_name = read_exact(file, name_longs * 4)
                libraries.append(raw_name.split(b'\x00', 1)[0].decode('latin-1'))

            table_size, first_hunk, last_hunk = _HUNK_TABLE_HDR.unpack(read_exact(file, _HUNK_TABLE_HDR.size))
            if table_size == 0 or first_hunk > last_hunk or last_hunk >= table_size:
                raise InvalidHunk('Invalid Hunk table range')
            hunk_count = last_hunk - first_hunk + 1
            if file.tell() + hunk_count * 4 + 4 > file_size:
                raise InvalidHunk('Hunk size table extends past end of file')

            hunks: list[HunkEntry] = []
            for _ in range(hunk_count):
                word, = _U32_BE.unpack(read_exact(file, 4))
                mem_type = _decode_memory_type(word)
                if mem_type == 'Extended':
                    _U32_BE.unpack(read_exact(file, 4))
                hunks.append(HunkEntry(size=(word & 0x3fff_ffff) * 4, memory_type=mem_type))

            first_block_id, = _U32_BE.unpack(read_exact(file, 4))
            if (first_block_id & 0x3fff_ffff) not in _HUNK_BLOCK_TYPES:
                raise InvalidHunk('First hunk block is not a valid executable hunk type')
        except OSError as error:
            raise InvalidHunk('Could not read Amiga Hunk header') from error
        finally:
            file.seek(position)

    return HunkHeader(
        resident_libraries=tuple(libraries),
        table_size=table_size,
        first_hunk=first_hunk,
        last_hunk=last_hunk,
        hunks=tuple(hunks),
    )
