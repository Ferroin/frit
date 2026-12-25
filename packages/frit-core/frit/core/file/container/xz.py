# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for xz-compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import lzma
lazy import os
lazy import zlib

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ..expansion import check_expanded_size, open_shared_decoder
lazy from ..sequential import SpooledSequentialFile
lazy from ...util import copy_file_data, new_output, open_shared, refuse_existing_path

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class XZ(
    WritableCompressedFile,
    name='XZ/LZMA compressed file',
    id='xz',
    aliases=frozenset({
        'lzma',
        'lzma2',
    }),
    file_extensions=frozenset({
        '.xz',
        '.lzma',
    }),
    preferred_extension='.xz',
    priority=PRIORITY_DIRECTORY,
):
    '''Container class for handling of XZ/LZMA compressed files.

       Both XZ and legacy LZMA files are read, but files are always
       written in the XZ format, whatever their extension.'''
    __slots__ = ()

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Data opened for reading is decompressed only once, however it is
           read, as described for SpooledSequentialFile, using the size
           recorded_size() reports when there is one. Opening for writing
           creates a new file, raising FileExistsError if the path already
           exists.'''
        if mode == 'w':
            refuse_existing_path(self.path)
            return cast('WRBinaryFile', lzma.open(self.path, 'xb', format=lzma.FORMAT_XZ))

        size = self.recorded_size()
        if size is not None:
            check_expanded_size(size)
        return SpooledSequentialFile(self.open_sequential(), size)

    def open_sequential(self: Self) -> ROBinaryFile:
        return open_shared_decoder(self.path, lambda file: cast('ROBinaryFile', lzma.open(file, 'rb')))

    def recorded_size(self: Self) -> int | None:
        '''Return the uncompressed size recorded in the indexes of the XZ streams.

           None is returned for legacy LZMA files, whose header does not
           show where the data ends, and for files whose stream footers or
           indexes cannot be read or are damaged.'''
        with self.open_raw('r') as file:
            return _xz_size(file)

    @classmethod
    def _structure_match(cls: type[XZ], path: Path) -> bool:
        try:
            with open_shared(path) as source, lzma.open(source, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[XZ], source: ROBinary, target: Path, name: str = '') -> XZ:
        with new_output(target) as output, lzma.open(output, 'wb', format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME) as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)


_XZ_MAGIC: Final = b'\xfd7zXZ\x00'
_XZ_FOOTER_MAGIC: Final = b'YZ'
_XZ_HEADER_SIZE: Final = 12
_XZ_MAX_INDEX: Final = 0x0100_0000
'''The largest index read, in bytes, so that damaged files cannot make reading the size use too much memory.'''


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    '''Decode an XZ variable-length integer, returning its value and the position after it.'''
    value = 0

    for shift in range(0, 63, 7):
        if pos >= len(data):
            raise ValueError('Truncated integer')

        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift

        if not byte & 0x80:
            if byte == 0 and shift:
                raise ValueError('Integer is not minimally encoded')

            return value, pos

    raise ValueError('Integer is too long')


def _xz_index_size(file: ROBinaryFile, end: int) -> tuple[int, int] | None:
    '''Read the stream ending at `end`, returning its start and uncompressed size.'''
    if end < _XZ_HEADER_SIZE * 2:
        return None

    file.seek(end - _XZ_HEADER_SIZE)
    footer = file.read(_XZ_HEADER_SIZE)

    if len(footer) != _XZ_HEADER_SIZE or footer[0xA:] != _XZ_FOOTER_MAGIC or zlib.crc32(footer[4:0xA]) != int.from_bytes(footer[:4], 'little'):
        return None

    index_size = (int.from_bytes(footer[4:8], 'little') + 1) * 4
    index_start = end - _XZ_HEADER_SIZE - index_size

    if index_size > _XZ_MAX_INDEX or index_start < _XZ_HEADER_SIZE:
        return None

    file.seek(index_start)
    index = file.read(index_size)

    if len(index) != index_size or index[0] != 0 or zlib.crc32(index[:-4]) != int.from_bytes(index[-4:], 'little'):
        return None

    # The CRC32 is left out so that records cannot extend into it.
    records = index[:-4]

    try:
        count, pos = _varint(records, 1)
        blocks = 0
        size = 0

        for _ in range(count):
            unpadded, pos = _varint(records, pos)
            uncompressed, pos = _varint(records, pos)
            blocks += (unpadded + 3) & ~3
            size += uncompressed
    except ValueError:
        return None

    # The records are followed by up to three bytes of zero padding and the CRC32.
    if (pos + 3) & ~3 != len(records) or any(records[pos:]):
        return None

    start = index_start - blocks - _XZ_HEADER_SIZE

    if start < 0:
        return None

    file.seek(start)
    header = file.read(_XZ_HEADER_SIZE)

    if header[:6] != _XZ_MAGIC or header[6:8] != footer[8:0xA] or zlib.crc32(header[6:8]) != int.from_bytes(header[8:], 'little'):
        return None

    return start, size


def _xz_size(file: ROBinaryFile) -> int | None:
    '''Sum the uncompressed sizes recorded in the indexes of every stream in an XZ file.

       Streams are read backwards from the end of the file until the
       first stream is reached. None is returned if the file is not made
       up only of concatenated XZ streams. This includes files with the
       stream padding the XZ format allows, as the lzma module fails to
       read padding at the end of a file, and stops reading at padding
       between streams, ignoring the streams that follow.'''
    if file.read(6) != _XZ_MAGIC:
        return None

    end = file.seek(0, os.SEEK_END)
    total = 0

    while end:
        if (stream := _xz_index_size(file, end)) is None:
            return None

        end, size = stream
        total += size

    return total


#: The formats provided by this module.
FORMATS: Final = (
    XZ,
)
