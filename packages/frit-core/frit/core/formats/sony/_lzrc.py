# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Bounded decoder for the LZRC blocks in NPUMDIMG images.

   The bitstream layout follows the decoder in PPSSPP Core/FileSystems/tlzrc.cpp.
'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Self


class _RangeDecoder:
    __slots__ = ('data', 'offset', 'code', 'width')

    def __init__(self: Self, data: bytes) -> None:
        self.data = data
        self.offset = 5
        self.code = int.from_bytes(data[1:5], 'big')
        self.width = 0xffff_ffff

    def normalize(self: Self) -> None:
        if self.width < 0x0100_0000:
            if self.offset == len(self.data):
                raise ValueError('Truncated LZRC stream')
            self.width <<= 8
            self.code = ((self.code << 8) | self.data[self.offset]) & 0xffff_ffff
            self.offset += 1

    def bit(self: Self, model: bytearray, index: int) -> int:
        self.normalize()
        probability = model[index]
        split = (self.width >> 8) * probability
        probability -= probability >> 3
        if self.code < split:
            self.width = split
            model[index] = probability + 31
            return 1
        self.width -= split
        self.code -= split
        model[index] = probability
        return 0

    def tree(self: Self, model: bytearray, start: int, limit: int) -> int:
        node = 1
        while node < limit:
            node = 2 * node + self.bit(model, start + node)
        return node - limit

    def number(self: Self, model: bytearray, start: int, bits: int) -> int:
        value = 1
        for _ in range(min(2, max(0, bits - 3))):
            value = 2 * value + self.bit(model, start + 3)

        if bits > 5:
            self.normalize()
            for _ in range(bits - 5):
                self.width >>= 1
                value <<= 1
                if self.code < self.width:
                    value += 1
                else:
                    self.code -= self.width

        for index in range(min(bits, 3)):
            value = 2 * value + self.bit(model, start + index)
        return value


def decompress_lzrc(data: bytes, size: int) -> bytes:
    if len(data) < 5:
        raise ValueError('Truncated LZRC header')
    decoder = _RangeDecoder(data)
    context_shift = data[0]
    if context_shift & 0x80:
        if decoder.code != size or len(data) < size + 5:
            raise ValueError('Invalid stored LZRC block size')
        return data[5:size + 5]

    output = bytearray()
    literals = bytearray(b'\x80' * (8 * 256))
    match_flags = bytearray(b'\x80' * (8 * 8))
    lengths = bytearray(b'\x80' * (8 * 31))
    distance_bits = bytearray(b'\x80' * (7 * 39 + 51))
    distances = bytearray(b'\x80' * (44 * 8))
    state = 0
    previous = 0

    while True:
        if not decoder.bit(match_flags, state * 8):
            if len(output) == size:
                raise ValueError('LZRC block exceeds decoded size')
            state = max(0, state - 1)
            previous = decoder.tree(literals, ((previous >> context_shift) & 7) * 256, 256)
            output.append(previous)
            continue

        bits = 0
        while bits < 7 and decoder.bit(match_flags, state * 8 + bits + 1):
            bits += 1
        length = decoder.number(lengths, state * 31 + 4 * (bits - 1) + ((len(output) << (bits - 1)) & 3), bits) if bits else 1
        if length == 255:
            if len(output) != size:
                raise ValueError('Incorrect decoded LZRC block size')
            return bytes(output)

        start = bits * 39
        distance_width = decoder.tree(distance_bits, start + 7, 44) if length > 2 else decoder.tree(distance_bits, start, 8)
        distance = decoder.number(distances, distance_width * 8, distance_width)
        count = length + 1
        if distance > len(output) or len(output) + count > size:
            raise ValueError('Invalid LZRC back reference')

        pattern = output[-distance:][:count]
        output.extend((pattern * ((count + len(pattern) - 1) // len(pattern)))[:count])
        previous = output[-1]
        state = 6 + ((len(output) + 1) & 1)
