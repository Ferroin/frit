# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic CSO and ZSO image builders.

   The CSO layout follows version 1 of the format in maxcso's README_CSO.md. ZSO images use the same layout with the
   magic `ZISO` and raw LZ4 blocks, as read by PCSX2's pcsx2/CDVD/CsoFileReader.cpp.
'''

from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

lazy from lz4.block import compress as lz4_compress

if TYPE_CHECKING:
    from collections.abc import Callable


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
            block = lz4_compress(block, store_size=False) if lz4 else _deflate(block)
        offsets.append(offset)
        blocks.extend(block)
    blocks.extend(bytes((-(start + len(blocks))) % (1 << shift)))
    offsets.append((start + len(blocks)) >> shift)
    magic = b'ZISO' if lz4 else b'CISO'
    header = struct.pack('<4sIQIBB2x', magic, 0x18, len(data), block_size, version, shift)
    return header + struct.pack(f'<{count + 1}I', *offsets) + blocks
