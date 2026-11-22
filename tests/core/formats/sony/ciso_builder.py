# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic CSO and ZSO image builders.

   The CSO layout follows version 1 of the format in maxcso's README_CSO.md. ZSO images use the same layout with the
   magic `ZISO` and raw LZ4 blocks, as read by PCSX2's pcsx2/CDVD/CsoFileReader.cpp. LZ4 blocks follow the LZ4 Block
   Format Description (lz4 doc/lz4_Block_format.md).
'''

from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

if TYPE_CHECKING:
    from collections.abc import Callable


def _length(value: int) -> bytes:
    '''Encode the bytes following a token nibble of 15 for a literal or match length of `value + 15`.'''
    return b'\xff' * (value // 0xff) + bytes((value % 0xff,))


def lz4_block(data: bytes) -> bytes:
    '''Encode `data` as a raw LZ4 block, using matches with offset 1 for runs of a repeated byte.

       The last five bytes are always literals, and no match starts within the last 12 bytes, as the format
       requires.'''
    output = bytearray()
    literals = 0
    position = 0

    while position + 12 < len(data):
        run = 0
        limit = len(data) - 5 - (position + 1)
        while run < limit and data[position + 1 + run] == data[position]:
            run += 1
        if run < 4:
            position += 1
            continue

        count = position + 1 - literals
        match = run - 4
        output.append(min(count, 15) << 4 | min(match, 15))
        output += _length(count - 15) if count >= 15 else b''
        output += data[literals:position + 1]
        output += (1).to_bytes(2, 'little')
        output += _length(match - 15) if match >= 15 else b''
        position += 1 + run
        literals = position

    count = len(data) - literals
    output.append(min(count, 15) << 4)
    output += _length(count - 15) if count >= 15 else b''
    output += data[literals:]
    return bytes(output)


def _deflate(data: bytes) -> bytes:
    encoder = zlib.compressobj(wbits=-15)
    return encoder.compress(data) + encoder.flush()


def ciso(
    data: bytes, *, lz4: bool = False, version: int = 1, shift: int = 2, block_size: int = 4096,
    stored: Callable[[int], bool] = lambda index: not index % 2,
) -> bytes:
    '''Build a CSO image, or a ZSO image if `lz4` is true, storing the blocks for which `stored` is true uncompressed.

       Blocks are aligned to `1 << shift` bytes with NUL padding.'''
    count = (len(data) + block_size - 1) // block_size
    start = 0x18 + (count + 1) * 4
    offsets = []
    blocks = bytearray()
    for index in range(count):
        blocks.extend(bytes((-(start + len(blocks))) % (1 << shift)))
        offset = (start + len(blocks)) >> shift
        block = data[index * block_size:(index + 1) * block_size]
        if stored(index):
            offset |= 0x8000_0000
        else:
            block = lz4_block(block) if lz4 else _deflate(block)
        offsets.append(offset)
        blocks.extend(block)
    blocks.extend(bytes((-(start + len(blocks))) % (1 << shift)))
    offsets.append((start + len(blocks)) >> shift)
    magic = b'ZISO' if lz4 else b'CISO'
    header = struct.pack('<4sIQIBB2x', magic, 0x18, len(data), block_size, version, shift)
    return header + struct.pack(f'<{count + 1}I', *offsets) + blocks
