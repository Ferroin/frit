# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of compressed CSO (CISO) and ZSO (ZISO) disc images.

   The CSO layout follows version 1 of the format as described in maxcso's README_CSO.md
   (https://github.com/unknownbrackets/maxcso). ZSO images use the same layout with the magic `ZISO` and raw LZ4
   blocks in place of raw Deflate blocks, as read by PCSX2's pcsx2/CDVD/CsoFileReader.cpp
   (https://github.com/PCSX2/pcsx2). Version 2 CSO images are not supported.
'''

import struct

from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from itertools import pairwise

lazy from lz4.block import LZ4BlockError, decompress as lz4_decompress

lazy from ._pbp import BlockImage, block_disc_source, read_at

if TYPE_CHECKING:
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.optical.base import DiscSource
    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('<4sIQIBB2x')
_INDEX: Final = struct.Struct('<I')
_STORED: Final = 0x8000_0000
_MAX_BLOCK: Final = 16 * 1024 * 1024


def _inflate(stream: ROBinary, start: int, end: int, block_size: int) -> bytes:
    # Alignment padding may be large. Feed the inflater incrementally and stop at the end of the stream.
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    output = bytearray()
    try:
        while start < end and not inflater.eof:
            length = min(end - start, 0x1_0000)
            output += inflater.decompress(read_at(stream, start, length), block_size + 1 - len(output))
            if len(output) > block_size:
                raise ValueError('Oversized decoded CSO block')
            start += length
    except zlib.error as exc:
        raise ValueError('Invalid CSO deflate stream') from exc
    if not inflater.eof:
        raise ValueError('Truncated CSO deflate stream')
    return bytes(output)


def _unpack_lz4(data: bytes, expected: int, block_size: int) -> bytes:
    # LZ4 blocks may be followed by NUL alignment padding, which PCSX2 ignores by decoding them with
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
    stream = file.file
    magic, _, size, block_size, version, shift = _HEADER.unpack(read_at(stream, 0, _HEADER.size))
    if (magic != (b'ZISO' if lz4 else b'CISO') or version not in (0, 1) or shift > 31 or not 0 < size <= max_size
            or size % 2048 or not 2048 <= block_size <= _MAX_BLOCK or block_size & (block_size - 1)):
        raise ValueError(f'Invalid or unsupported {"ZSO" if lz4 else "CSO"} header')

    count = (size + block_size - 1) // block_size
    table_size = (count + 1) * _INDEX.size
    table_end = _HEADER.size + table_size
    file_size = stream.seek(0, 2)
    if table_end > file_size:
        raise ValueError('Truncated CSO index')
    table = read_at(stream, _HEADER.size, table_size)
    entries = tuple(entry for entry, in _INDEX.iter_unpack(table))
    offsets = tuple((entry & (_STORED - 1)) << shift for entry in entries)
    if offsets[0] < table_end or offsets[-1] > file_size or any(a >= b for a, b in pairwise(offsets)):
        raise ValueError('Invalid CSO block offsets')
    # The largest possible LZ4 encoding of a block, as given by LZ4_COMPRESSBOUND() in liblz4.
    lz4_bound = block_size + block_size // 255 + 16

    def read_block(index: int) -> bytes:
        start, end = offsets[index:index + 2]
        expected = min(block_size, size - index * block_size)
        if entries[index] & _STORED:
            if end - start < expected:
                raise ValueError('Truncated stored CSO block')
            return read_at(stream, start, expected)
        if lz4:
            return _unpack_lz4(read_at(stream, start, min(end - start, lz4_bound)), expected, block_size)
        output = _inflate(stream, start, end, block_size)
        if len(output) not in (expected, block_size):
            raise ValueError('Invalid decoded CSO block size')
        return output

    return block_disc_source(file, BlockImage(read_block, block_size=block_size, size=size, name=file.path.name))
