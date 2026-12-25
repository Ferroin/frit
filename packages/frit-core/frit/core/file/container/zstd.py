# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for zstandard compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import os

lazy from compression import zstd

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ..expansion import check_expanded_size, open_shared_decoder
lazy from ..sequential import SpooledSequentialFile
lazy from ...util import file_size, new_output, open_shared, refuse_existing_path, write_all

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class Zstd(
    WritableCompressedFile,
    name='Zstd compressed file',
    id='zstd',
    aliases=frozenset({
        'zst',
        'zstandard',
    }),
    file_extensions=frozenset({
        '.zst',
        '.zstd',
    }),
    preferred_extension='.zst',
    priority=PRIORITY_DIRECTORY,
):
    '''Container class for handling of Zstd compressed files.'''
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
        match mode:
            case 'r':
                size = self.recorded_size()
                if size is not None:
                    check_expanded_size(size)
                return SpooledSequentialFile(self.open_sequential(), size)
            case 'w':
                refuse_existing_path(self.path)
                return cast('WRBinaryFile', zstd.open(self.path, mode='xb'))
            case _:
                raise RuntimeError

    def open_sequential(self: Self) -> ROBinaryFile:
        return open_shared_decoder(self.path, lambda file: cast('ROBinaryFile', zstd.open(file, mode='rb')))

    def recorded_size(self: Self) -> int | None:
        '''Return the uncompressed size recorded in the headers of the Zstd frames.

           None is returned if any frame does not record its content size,
           which is optional in the Zstd format, or if the frames cannot be
           read or the file holds anything other than Zstd frames.'''
        with self.open_raw('r') as file:
            return _zstd_size(file)

    @classmethod
    def _structure_match(cls: type[Zstd], path: Path) -> bool:
        try:
            with open_shared(path) as source, zstd.open(source, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[Zstd], source: ROBinary, target: Path, name: str = '') -> Zstd:
        '''Compress the whole source into a single frame that records its content size.

           Recording the size lets recorded_size() report it without
           decompressing anything. The size of the source is pledged to
           the compressor before any data is written, so a source that
           changes size while it is read raises OSError instead of
           producing a damaged frame.'''
        size = file_size(source)
        source.seek(0)
        compressor = zstd.ZstdCompressor(level=22)
        compressor.set_pledged_input_size(size)
        written = 0

        with new_output(target) as tgt:
            while chunk := source.read(_CHUNK_SIZE):
                written += len(chunk)

                if written > size:
                    break

                write_all(tgt, compressor.compress(chunk))

            if written != size:
                raise OSError(f'Source changed size while being compressed: expected {size} bytes, read at least {written}')

            write_all(tgt, compressor.flush())

        return get_node(target, cls)


_CHUNK_SIZE: Final = 0x10_0000
'''How much of the source is compressed at a time when creating files.'''
_ZSTD_MAGIC: Final = 0xFD2F_B528
_ZSTD_SKIPPABLE_MASK: Final = 0xFFFF_FFF0
_ZSTD_SKIPPABLE_MAGIC: Final = 0x184D_2A50
_ZSTD_DICT_ID_SIZES: Final = (0, 1, 2, 4)
_ZSTD_CONTENT_SIZE_SIZES: Final = (0, 2, 4, 8)


def _zstd_frame(file: ROBinaryFile, pos: int, end: int) -> tuple[int, int] | None:
    '''Read the Zstd frame at `pos`, returning the position after it and its content size.

       Skippable frames have a content size of 0. None is returned for
       anything that is not a complete frame recording its content size.'''
    file.seek(pos)
    header = file.read(4)

    if len(header) != 4:
        return None

    magic = int.from_bytes(header, 'little')

    if magic & _ZSTD_SKIPPABLE_MASK == _ZSTD_SKIPPABLE_MAGIC:
        size = file.read(4)
        pos += 8 + int.from_bytes(size, 'little')
        return (pos, 0) if len(size) == 4 and pos <= end else None

    if magic != _ZSTD_MAGIC:
        return None

    descriptor = file.read(1)

    if not descriptor or descriptor[0] & 0x08:
        return None

    flags = descriptor[0]
    single_segment = bool(flags & 0x20)
    content_size_bytes = _ZSTD_CONTENT_SIZE_SIZES[flags >> 6] or (1 if single_segment else 0)

    if not content_size_bytes:
        return None

    file.seek(int(not single_segment) + _ZSTD_DICT_ID_SIZES[flags & 0x03], os.SEEK_CUR)
    field = file.read(content_size_bytes)

    if len(field) != content_size_bytes:
        return None

    content_size = int.from_bytes(field, 'little') + (0x100 if content_size_bytes == 2 else 0)
    pos = file.tell()

    while True:
        file.seek(pos)
        block = file.read(3)

        if len(block) != 3:
            return None

        value = int.from_bytes(block, 'little')

        match (value >> 1) & 0x03:
            case 1:
                # RLE blocks hold a single byte, however much data they decode to.
                pos += 4
            case 3:
                return None
            case _:
                pos += 3 + (value >> 3)

        if pos > end:
            return None

        if value & 0x01:
            break

    pos += 4 if flags & 0x04 else 0
    return (pos, content_size) if pos <= end else None


def _zstd_size(file: ROBinaryFile) -> int | None:
    '''Sum the content sizes recorded in the headers of every frame in a Zstd file.

       Only frame and block headers are read, so nothing is decompressed.
       None is returned for an empty file, which the zstd module fails to
       read.'''
    end = file.seek(0, os.SEEK_END)
    pos = 0

    if not end:
        return None
    total = 0

    while pos < end:
        if (frame := _zstd_frame(file, pos, end)) is None:
            return None

        pos, size = frame
        total += size

    return total


#: The formats provided by this module.
FORMATS: Final = (
    Zstd,
)
