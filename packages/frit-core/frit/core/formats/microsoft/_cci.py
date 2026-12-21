# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reading and writing of CCI (Cerbios Compressed Image) Xbox disc images.

   The layout follows the reader and writer in Team Resurgent's XboxToolkit (https://github.com/Team-Resurgent/XboxToolkit,
   XboxToolkit/CCIContainerReader.cs, XboxToolkit/Internal/Decoders/CCISectorDecoder.cs, and
   XboxToolkit/ContainerUtility.cs). All integers are little-endian.

   - A 32-byte header holds the magic `CCIM`, the header size (32), the decoded size of the image in bytes, the offset
     of the index, the block size (2048), the version (1), and the index alignment (2), followed by two reserved bytes.
   - The index holds one 32-bit entry per block and a final entry marking the end of the last block. The low 31 bits of
     each entry are the offset of the block shifted right by the index alignment, and the top bit marks the block as
     LZ4-compressed.
   - A block that is not marked as compressed and is exactly 2048 bytes long is stored as is. Any other block holds a
     byte giving the number of padding bytes at its end, a raw LZ4 block, and the padding.

   Images may be split into several files, named with `.1`, `.2`, and so on before the extension, each with its own
   header and index, whose decoded data is joined in order of the numbers.
'''

import re
import struct
import sys

from typing import TYPE_CHECKING, cast
lazy from array import array
lazy from bisect import bisect_right

lazy from lz4.block import LZ4BlockError, compress as lz4_compress, decompress as lz4_decompress

lazy from ...file.expansion import check_expanded_size
lazy from ...rom.optical.block import BlockImage, read_extents
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import BinaryIO, Final

    from ...types.file import ROBinary

CCI_MAGIC: Final = b'CCIM'
BLOCK_SIZE: Final = 0x800

_HEADER: Final = struct.Struct('<4sIQQIBBH')
_ALIGNMENT: Final = 2
_VERSION: Final = 1
_COMPRESSED: Final = 0x8000_0000
_OFFSET: Final = 0x7fff_ffff
# XboxToolkit keeps a compressed block only if it is shorter than this, leaving room for the padding byte and padding.
_MAX_COMPRESSED: Final = BLOCK_SIZE - (4 + (1 << _ALIGNMENT))
_ZERO_BLOCK: Final = bytes(BLOCK_SIZE)
_SPLIT_NAME: Final = re.compile(r'(?s)(.*)\.([0-9]+)(\.[^.]*)')


def split_part_name(name: str) -> tuple[str, int, str] | None:
    '''Split the name of a file of a split image into the name before its part number, the number, and its extension.

       None is returned for names without a part number before the extension.'''
    match = _SPLIT_NAME.fullmatch(name)
    return None if match is None else (match[1], int(match[2]), match[3])


class _Part:
    '''The header and index of one file of a CCI image.'''
    __slots__ = ('blocks', 'index', 'stream')

    def __init__(self: _Part, stream: ROBinary) -> None:
        self.stream = stream
        with stream_lock(stream):
            file_size = stream.seek(0, 2)
            stream.seek(0)
            header = stream.read(_HEADER.size)

        if len(header) != _HEADER.size:
            raise ValueError('Truncated CCI header')

        magic, header_size, size, index_offset, block_size, version, alignment, _ = _HEADER.unpack(header)

        if (magic != CCI_MAGIC or header_size != _HEADER.size or block_size != BLOCK_SIZE or version != _VERSION
                or alignment != _ALIGNMENT or not size or size % BLOCK_SIZE):
            raise ValueError('Invalid or unsupported CCI header')

        self.blocks = size // BLOCK_SIZE
        table_size = (self.blocks + 1) * 4

        if index_offset < _HEADER.size or index_offset + table_size > file_size:
            raise ValueError('CCI index outside file')

        with stream_lock(stream):
            stream.seek(index_offset)
            table = stream.read(table_size)

        self.index = array('I', table)

        if self.index.itemsize != 4:  # pragma: no cover - all supported platforms have 32-bit unsigned ints.
            raise ValueError('Unsupported platform integer size')

        if sys.byteorder == 'big':  # pragma: no cover - the test platforms are little-endian.
            self.index.byteswap()

        if (self.index[0] & _OFFSET) << _ALIGNMENT < _HEADER.size or (self.index[-1] & _OFFSET) << _ALIGNMENT > index_offset:
            raise ValueError('Invalid CCI block offsets')

    def read_blocks(self: _Part, first: int, count: int) -> Iterator[bytes]:
        indices = range(first, first + count)
        offsets = tuple((entry & _OFFSET) << _ALIGNMENT for entry in self.index[first:first + count + 1])
        extents = ((start, max(0, end - start)) for start, end in zip(offsets, offsets[1:]))
        for index, data in zip(indices, read_extents(self.stream, extents, truncated='Truncated CCI block'), strict=True):
            yield self._decode_block(self.index[index], data)

    def _decode_block(self: _Part, entry: int, data: bytes) -> bytes:
        if not data:
            raise ValueError('Invalid CCI block offsets')
        if not entry & _COMPRESSED and len(data) == BLOCK_SIZE:
            return data

        padding = data[0]

        if padding + 1 >= len(data):
            raise ValueError('Invalid CCI block padding')

        try:
            output = cast('bytes', lz4_decompress(memoryview(data)[1:len(data) - padding], uncompressed_size=BLOCK_SIZE))
        except LZ4BlockError as exc:
            raise ValueError('Invalid CCI LZ4 block') from exc

        if len(output) != BLOCK_SIZE:
            raise ValueError('Invalid decoded CCI block size')

        return output


def open_cci(streams: Sequence[ROBinary], *, name: str, max_size: int) -> BlockImage:
    '''Decode a CCI image from the streams of its files, in order, of at most `max_size` decoded bytes.

       Raises ValueError for invalid headers and indexes when opening, and for invalid blocks when they are read.'''
    parts = tuple(map(_Part, streams))
    starts = [0]

    for part in parts:
        starts.append(starts[-1] + part.blocks)

    if starts[-1] * BLOCK_SIZE > max_size:
        raise ValueError('CCI image exceeds disc capacity')

    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        stop = first + count
        part = bisect_right(starts, first) - 1
        while first < stop:
            end = min(stop, starts[part + 1])
            yield from parts[part].read_blocks(first - starts[part], end - first)
            first = end
            part += 1

    check_expanded_size(starts[-1] * BLOCK_SIZE)
    return BlockImage(read_blocks, block_size=BLOCK_SIZE, size=starts[-1] * BLOCK_SIZE, name=name)


def _compress(block: bytes) -> bytes:
    return cast('bytes', lz4_compress(block, mode='high_compression', compression=12, store_size=False))


def write_cci(source: ROBinary, output: BinaryIO) -> None:
    '''Write the data of a stream as a single-file CCI image, compressing blocks as XboxToolkit does.

       Each block is compressed with LZ4 at the highest compression level, and is stored compressed only if that saves
       at least 9 bytes. Raises ValueError if the data is empty, is not a whole number of 2048-byte blocks, or would
       place blocks beyond the offsets the index can hold.'''
    size = source.seek(0, 2)

    if not size or size % BLOCK_SIZE:
        raise ValueError('CCI images must hold a positive whole number of 2048-byte blocks')

    index = array('I')
    position = _HEADER.size
    output.write(bytes(_HEADER.size))
    source.seek(0)
    pending = bytearray()
    zero: bytes | None = None

    for _ in range(size // BLOCK_SIZE):
        block = source.read(BLOCK_SIZE)

        if len(block) != BLOCK_SIZE:
            raise ValueError('Truncated CCI source data')

        # Unused sectors are commonly zero, so their encoding is reused rather than compressed again.
        if block == _ZERO_BLOCK:
            if zero is None:
                zero = _compress(block)
            compressed = zero
        else:
            compressed = _compress(block)

        if position >> _ALIGNMENT >= _COMPRESSED:
            raise ValueError('CCI image too large for its index')

        if len(compressed) < _MAX_COMPRESSED:
            padding = -(len(compressed) + 1) % (1 << _ALIGNMENT)
            index.append(position >> _ALIGNMENT | _COMPRESSED)
            pending += bytes((padding,)) + compressed + bytes(padding)
            position += 1 + len(compressed) + padding
        else:
            index.append(position >> _ALIGNMENT)
            pending += block
            position += BLOCK_SIZE

        if len(pending) >= 0x10_0000:
            output.write(pending)
            pending.clear()

    if position >> _ALIGNMENT >= _COMPRESSED:
        raise ValueError('CCI image too large for its index')

    index.append(position >> _ALIGNMENT)

    if sys.byteorder == 'big':  # pragma: no cover - the test platforms are little-endian.
        index.byteswap()

    output.write(pending)
    output.write(index.tobytes())
    output.seek(0)
    output.write(_HEADER.pack(CCI_MAGIC, _HEADER.size, size, position, BLOCK_SIZE, _VERSION, _ALIGNMENT, 0))
