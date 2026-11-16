# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for TIC-80 cartridges.

   A cartridge for the TIC-80 fantasy computer is a sequence of
   chunks, each of which holds one of the assets of a game. The format
   is described at https://github.com/nesbox/TIC-80/wiki/.tic-File-Format
   and has no signature or header for the cartridge as a whole.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'os',
    'typing',
)

import os

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The size of the header of a chunk: a byte holding the bank in its upper
# three bits and the type in its lower five, the size of the data as a
# little-endian 16-bit integer, and a reserved byte.
_CHUNK_HEADER_SIZE: Final = 4

# The bits of the first byte of a chunk header that hold the chunk type.
_CHUNK_TYPE_MASK: Final = 0x1f

# The chunk types that are defined, including the deprecated ones: tiles,
# sprites, cover image, map, code, flags, samples, waveforms, palette,
# old music patterns, music tracks, music patterns, compressed code,
# default, screen, binary, and language.
_CHUNK_TYPES: Final = frozenset({1, 2, 3, 4, 5, 6, 9, 10, 12, 13, 14, 15, 16, 17, 18, 19, 20})

# The chunk types that hold the program of a cartridge: code, compressed
# code, and binary.
_PROGRAM_CHUNK_TYPES: Final = frozenset({5, 16, 19})

# The chunk types for which a size of zero means a full bank of data, as
# the size of one does not fit the size field: code and binary.
_FULL_BANK_CHUNK_TYPES: Final = frozenset({5, 19})

_BANK_SIZE: Final = 0x1_0000

# The most chunks that are examined. Every type of chunk can exist in
# at most eight banks, so cartridges hold far fewer.
_MAX_CHUNKS: Final = 256


def _looks_like_tic80(file: ROBinary, size: int) -> bool:
    '''Heuristically check whether a file looks like a TIC-80 cartridge.

       This walks the chunks of the file without reading their data,
       and checks that every chunk is of a defined type, that the
       chunks end exactly at the end of the file, and that one of
       them holds a program.

       The limit on the number of chunks and the requirement of a
       program are not documented properties of the format.'''
    pos = 0
    has_program = False

    for _ in range(_MAX_CHUNKS):
        if pos >= size:
            break

        file.seek(pos, os.SEEK_SET)
        header = file.read(_CHUNK_HEADER_SIZE)

        if len(header) < _CHUNK_HEADER_SIZE:
            return False

        chunk_type = header[0] & _CHUNK_TYPE_MASK

        if chunk_type not in _CHUNK_TYPES:
            return False

        chunk_size = int.from_bytes(header[1:3], 'little')

        if chunk_size == 0 and chunk_type in _FULL_BANK_CHUNK_TYPES:
            chunk_size = _BANK_SIZE

        has_program = has_program or chunk_type in _PROGRAM_CHUNK_TYPES
        pos += _CHUNK_HEADER_SIZE + chunk_size

    return pos == size and has_program


class TIC80(
    FlatROM,
    name='TIC-80 Cartridge',
    id='tic80-tic80',
    aliases=frozenset({
        'tic',
        'tic-80',
        'tic80',
    }),
    file_extensions=frozenset({
        '.tic',
    }),
    platform=Platform.TIC_80,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=_CHUNK_HEADER_SIZE + 1,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for TIC-80 cartridges.

       These consist of nothing but chunks, each of which starts with
       a four byte header giving its bank, type, and size, and there
       is no signature that identifies the cartridge as a whole.

       Files with a matching extension are therefore checked
       heuristically for consisting of a sequence of chunks of defined
       types that ends exactly at the end of the file and includes a
       program, reporting FormatMatch.HEURISTIC_MATCH if the check
       passes.

       Cartridges in PNG format and projects in the text formats of
       the paid version of TIC-80 are not supported.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[TIC80], file: ROBinary, size: int) -> bool:
        return _looks_like_tic80(file, size)
