# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decoding of raw LZ4 blocks, following the LZ4 Block Format Description in the lz4 project's doc/lz4_Block_format.md.'''


def decompress_lz4_block(data: bytes, size: int) -> bytes:
    '''Decode the first `size` bytes of the raw LZ4 block in `data`.

       Like LZ4_decompress_safe_partial() in liblz4, decoding stops as soon as `size` bytes have been produced, so
       trailing padding after the block and any further output of the block are ignored. Raises ValueError if the
       block ends before producing `size` bytes or is malformed.'''
    output = bytearray()
    position = 0
    end = len(data)

    def length_bytes(length: int) -> int:
        nonlocal position
        while True:
            if position >= end:
                raise ValueError('Truncated LZ4 block')
            extra = data[position]
            position += 1
            length += extra
            if extra != 0xff:
                return length

    while len(output) < size:
        if position >= end:
            raise ValueError('Truncated LZ4 block')
        token = data[position]
        position += 1
        length = token >> 4
        if length == 0xf:
            length = length_bytes(length)
        if position + length > end:
            raise ValueError('Truncated LZ4 literals')
        output += data[position:position + length]
        position += length
        if len(output) >= size:
            break

        if position + 2 > end:
            raise ValueError('Truncated LZ4 block')
        offset = data[position] | data[position + 1] << 8
        position += 2
        if not 0 < offset <= len(output):
            raise ValueError('Invalid LZ4 match offset')
        length = token & 0xf
        length = (length_bytes(length) if length == 0xf else length) + 4
        length = min(length, size - len(output))
        start = len(output) - offset

        if length <= offset:
            output += output[start:start + length]
        else:
            # Overlapping matches repeat the last `offset` bytes.
            pattern = output[start:]
            repeats, rest = divmod(length, offset)
            output += pattern * repeats + pattern[:rest]

    return bytes(output[:size])
