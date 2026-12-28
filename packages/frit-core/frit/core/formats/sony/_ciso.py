# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of compressed CSO (CISO) and ZSO (ZISO) disc images.

   The CSO layout follows version 1 of the format as described in maxcso's README_CSO.md
   (https://github.com/unknownbrackets/maxcso). ZSO images use the same layout with the magic `ZISO` and raw LZ4
   blocks in place of raw Deflate blocks, as read by PCSX2's pcsx2/CDVD/CsoFileReader.cpp
   (https://github.com/PCSX2/pcsx2). Version 2 CSO images are not supported.
   PlayStation CBN uses CISO with 2352-byte sectors, as read by PCSX ReARMed's libpcsxcore/cdriso.c
   (https://github.com/libretro/pcsx_rearmed).
'''

import struct

from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from itertools import pairwise

lazy from lz4.block import LZ4BlockError, decompress as lz4_decompress

lazy from ...file.expansion import check_expanded_size
lazy from ...rom.optical.block import BlockImage, block_disc_source, read_at, read_extents
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.optical.base import DiscSource
    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('<4sIQIBB2x')
_INDEX: Final = struct.Struct('<I')
_STORED: Final = 0x8000_0000
_MAX_BLOCK: Final = 16 * 1024 * 1024
_DEFLATE_READ_SIZE: Final = 0x1_0000


def _inflate(stream: ROBinary, data: bytes, start: int, end: int, block_size: int) -> bytes:
    # Alignment padding may be large. Feed the inflater incrementally and stop at the end of the stream.
    check_expanded_size(block_size)
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    output = bytearray()
    try:
        while True:
            output += inflater.decompress(data, block_size + 1 - len(output))
            if len(output) > block_size:
                raise ValueError('Oversized decoded CSO block')
            if inflater.eof:
                return bytes(output)
            if start == end:
                raise ValueError('Truncated CSO deflate stream')
            length = min(end - start, _DEFLATE_READ_SIZE)
            data = read_at(stream, start, length)
            start += length
    except zlib.error as exc:
        raise ValueError('Invalid CSO deflate stream') from exc


def _unpack_lz4(data: bytes, expected: int, block_size: int) -> bytes:
    # LZ4 blocks may be followed by NUL alignment padding, which PCSX2 ignores by decoding them with
    check_expanded_size(block_size)
    # LZ4_decompress_safe_partial(). That is not available here, and decoding a raw LZ4 block requires its exact
    # length, because its last literals MUST end exactly at the end of the input. The block therefore ends after the
    # last non-NUL byte, or after one of the NUL bytes that follow it if its last literals are NUL bytes. Only the
    # exact end of a valid block decodes successfully, so each possible end is tried in turn, starting from the
    # shortest. LZ4 encoders keep only the last few bytes of a block as literals, so this usually takes few attempts.
    view = memoryview(data)
    for end in range(len(data.rstrip(b'\0')), len(data) + 1):
        try:
            output = cast('bytes', lz4_decompress(view[:end], uncompressed_size=block_size))
        except LZ4BlockError:
            continue
        if len(output) in (expected, block_size):
            return output[:expected]
    raise ValueError('Invalid ZSO LZ4 block')


def load_ciso(file: FileObjectInfo, *, max_size: int, lz4: bool = False) -> DiscSource:
    '''Load a CSO image, or a ZSO image if `lz4` is true, of at most `max_size` decoded bytes.

       The decoded image is a single track of cooked 2048-byte sectors. Block sizes must be powers of two from 2 KiB
       through 16 MiB. Raises ValueError for invalid headers and block indexes when loading, and for invalid blocks
       when they are read.'''
    return block_disc_source(file, load_ciso_image(file, max_size=max_size, lz4=lz4), exact=True)


def load_ciso_image(file: FileObjectInfo, *, max_size: int, lz4: bool = False, cbn: bool = False) -> BlockImage:
    '''Decode an indexed CISO or ZISO image into a seekable view.'''
    stream = file.file
    magic, header_size, size, block_size, version, shift = _HEADER.unpack(read_at(stream, 0, _HEADER.size))
    sector_size = 2352 if cbn else 2048
    valid_block = block_size % sector_size == 0 if cbn else block_size & (block_size - 1) == 0
    index_start = (header_size or _HEADER.size) if cbn else _HEADER.size
    if (magic != (b'ZISO' if lz4 else b'CISO') or version not in (0, 1) or shift > 31 or not 0 < size <= max_size
            or size % sector_size or not sector_size <= block_size <= _MAX_BLOCK or not valid_block
            or index_start < _HEADER.size):
        format_name = 'CBN' if cbn else ('ZSO' if lz4 else 'CSO')
        raise ValueError(f'Invalid or unsupported {format_name} header')

    check_expanded_size(size)
    count = (size + block_size - 1) // block_size
    table_size = (count + 1) * _INDEX.size
    table_end = index_start + table_size
    source_size = file_size(stream)
    if table_end > source_size:
        raise ValueError('Truncated CSO index')
    table = read_at(stream, index_start, table_size)
    entries = tuple(entry for entry, in _INDEX.iter_unpack(table))
    offsets = tuple((entry & (_STORED - 1)) << shift for entry in entries)
    if offsets[0] < table_end or offsets[-1] > source_size or any(a >= b for a, b in pairwise(offsets)):
        raise ValueError('Invalid CSO block offsets')
    # The largest possible LZ4 encoding of a block, as given by LZ4_COMPRESSBOUND() in liblz4.
    lz4_bound = block_size + block_size // 255 + 16
    compressed_read_size = lz4_bound if lz4 else _DEFLATE_READ_SIZE

    def extent(index: int) -> tuple[int, int]:
        start = offsets[index]
        limit = min(block_size, size - index * block_size) if entries[index] & _STORED else compressed_read_size
        return start, min(offsets[index + 1] - start, limit)

    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        indices = range(first, first + count)
        for index, data in zip(indices, read_extents(stream, map(extent, indices)), strict=True):
            expected = min(block_size, size - index * block_size)
            if entries[index] & _STORED:
                if len(data) != expected:
                    raise ValueError('Truncated stored CSO block')
                yield data
            elif lz4:
                yield _unpack_lz4(data, expected, block_size)
            else:
                output = _inflate(stream, data, offsets[index] + len(data), offsets[index + 1], block_size)
                if len(output) not in (expected, block_size):
                    raise ValueError('Invalid decoded CSO block size')
                yield output

    return BlockImage(read_blocks, block_size=block_size, size=size, name=file.path.name)
