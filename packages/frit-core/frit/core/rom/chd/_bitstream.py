# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MSB-first bit reader and MAME-compatible canonical Huffman decoding.

   The Huffman decoder follows the conventions of MAME's `huffman_decoder`
   template used by the CHD v5 map and the `huff` codec. Codes are assigned
   with longer codes taking the numerically smaller values, which differs
   from the canonical ordering used by Deflate.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final, Self


class BitReader:
    '''Read big-endian bit fields from a bytes object.

       Reads past the end of the data return zero bits, matching MAME's
       bitstream behavior, and set `overflowed` so callers can reject
       truncated input once decoding is complete.'''
    __slots__ = ('_data', '_position', '_limit')

    def __init__(self: Self, data: bytes, offset: int = 0) -> None:
        self._data = data
        self._position = offset * 8
        self._limit = len(data) * 8

    def peek(self: Self, count: int) -> int:
        '''Return the next `count` bits without consuming them.'''
        if count == 0:
            return 0
        start = self._position >> 3
        end_bit = self._position + count
        end = (end_bit + 7) >> 3
        value = int.from_bytes(self._data[start:end], 'big')
        available = max(0, min(end, len(self._data)) - start)
        value <<= (end - start - available) * 8
        return (value >> ((end << 3) - end_bit)) & ((1 << count) - 1)

    def read(self: Self, count: int) -> int:
        '''Consume and return the next `count` bits as an unsigned integer.'''
        value = self.peek(count)
        self._position += count
        return value

    def read_signed(self: Self, count: int) -> int:
        '''Consume `count` bits as a two's complement signed integer.'''
        value = self.read(count)
        return value - (1 << count) if count and value >> (count - 1) else value

    def skip(self: Self, count: int) -> None:
        self._position += count

    def unary(self: Self) -> int:
        '''Count zero bits up to and including a terminating one bit.

           Returns the number of zero bits; the one bit is consumed.'''
        count = 0
        data = self._data
        while True:
            if self._position >= self._limit:
                raise ValueError('Unterminated unary code')
            offset = self._position & 7
            byte = (data[self._position >> 3] << offset) & 0xff
            if byte:
                zeros = 8 - byte.bit_length()
                self._position += zeros + 1
                return count + zeros
            count += 8 - offset
            self._position += 8 - offset

    def align(self: Self) -> None:
        '''Advance to the next byte boundary.'''
        self._position = (self._position + 7) & ~7

    @property
    def position(self: Self) -> int:
        '''The current position in bits.'''
        return self._position

    @property
    def byte_position(self: Self) -> int:
        '''The current position in whole bytes, rounding partial bytes up.'''
        return (self._position + 7) >> 3

    @property
    def overflowed(self: Self) -> bool:
        return self._position > self._limit

    @property
    def data(self: Self) -> bytes:
        '''The data being read.'''
        return self._data


class HuffmanDecoder:
    '''Decoder for MAME's canonical Huffman trees.

       `num_codes` is the alphabet size, at most 256, and `max_bits` the
       maximum code length, at most 16. A tree must be imported with one of the
       `import_tree_*` methods before symbols can be decoded.

       Decoding uses two tables indexed by the next `max_bits` bits of input,
       holding the symbol and the code length (zero for unassigned codes).
       Each code fills a contiguous run of entries, so the tables are built
       with slice assignments rather than per-entry loops.'''
    __slots__ = ('_num_codes', '_max_bits', '_lengths', '_symbol_table', '_length_table')

    def __init__(self: Self, num_codes: int, max_bits: int) -> None:
        if not 0 < num_codes <= 0x100 or not 0 < max_bits <= 16:
            raise ValueError('Unsupported Huffman alphabet or code length')
        self._num_codes = num_codes
        self._max_bits = max_bits
        self._lengths = [0] * num_codes
        self._symbol_table = bytearray(1 << max_bits)
        self._length_table = bytearray(1 << max_bits)

    def import_tree_rle(self: Self, bits: BitReader) -> None:
        '''Import code lengths stored with simple run-length encoding.'''
        width = 5 if self._max_bits >= 16 else 4 if self._max_bits >= 8 else 3
        index = 0
        while index < self._num_codes:
            length = bits.read(width)
            if length != 1:
                self._lengths[index] = length
                index += 1
                continue
            length = bits.read(width)
            if length == 1:
                self._lengths[index] = 1
                index += 1
                continue
            repeat = bits.read(width) + 3
            if index + repeat > self._num_codes:
                raise ValueError('Huffman tree run exceeds alphabet')
            self._lengths[index:index + repeat] = [length] * repeat
            index += repeat
        self._build()

    def import_tree_huffman(self: Self, bits: BitReader) -> None:
        '''Import code lengths that are themselves Huffman encoded.'''
        small = HuffmanDecoder(24, 6)
        small._lengths[0] = bits.read(3)
        start = bits.read(3) + 1
        count = 0
        for index in range(1, 24):
            if index < start or count == 7:
                small._lengths[index] = 0
            else:
                count = bits.read(3)
                small._lengths[index] = 0 if count == 7 else count
        small._build()
        rle_bits = (self._num_codes - 9).bit_length()
        last = 0
        index = 0
        while index < self._num_codes:
            value = small.decode(bits)
            if value:
                last = value - 1
                self._lengths[index] = last
                index += 1
                continue
            count = bits.read(3) + 2
            if count == 9:
                count += bits.read(rle_bits)
            count = min(count, self._num_codes - index)
            self._lengths[index:index + count] = [last] * count
            index += count
        self._build()

    def _build(self: Self) -> None:
        histogram = [0] * 33
        for length in self._lengths:
            if length > self._max_bits:
                raise ValueError('Huffman code length exceeds maximum')
            histogram[length] += 1
        start = 0
        for length in range(32, 0, -1):
            total = start + histogram[length]
            following = total >> 1
            if length != 1 and following * 2 != total:
                raise ValueError('Invalid Huffman tree')
            histogram[length] = start
            start = following
        size = 1 << self._max_bits
        symbols = bytearray(size)
        lengths = bytearray(size)
        for symbol, length in enumerate(self._lengths):
            if not length:
                continue
            code = histogram[length]
            histogram[length] += 1
            count = 1 << (self._max_bits - length)
            first = code * count
            if first + count > size:
                raise ValueError('Invalid Huffman tree')
            symbols[first:first + count] = bytes((symbol,)) * count
            lengths[first:first + count] = bytes((length,)) * count
        self._symbol_table = symbols
        self._length_table = lengths

    def decode(self: Self, bits: BitReader) -> int:
        '''Decode a single symbol.'''
        index = bits.peek(self._max_bits)
        length = self._length_table[index]
        if not length:
            raise ValueError('Invalid Huffman code')
        bits.skip(length)
        return self._symbol_table[index]

    def decode_bytes(self: Self, bits: BitReader, count: int) -> bytes:
        '''Decode `count` symbols, returning them as bytes.

           Equivalent to calling decode() `count` times, but reads each code
           from a precomputed 24-bit window starting at the byte holding its
           first bit, which covers any code of up to 16 bits at any bit offset.
           As with BitReader, bits past the end of the data read as zero and
           set `bits.overflowed`; decoding beyond that padding raises ValueError.'''
        padded = bits.data + bytes(3)
        windows = [(a << 16) | (b << 8) | c for a, b, c in zip(padded, padded[1:], padded[2:])]
        base = 24 - self._max_bits
        mask = (1 << self._max_bits) - 1
        symbols = self._symbol_table
        lengths = self._length_table
        output = bytearray(count)
        start = position = bits.position
        try:
            for index in range(count):
                entry = (windows[position >> 3] >> (base - (position & 7))) & mask
                length = lengths[entry]
                if not length:
                    raise ValueError('Invalid Huffman code')
                output[index] = symbols[entry]
                position += length
        except IndexError as exc:
            raise ValueError('Truncated Huffman data') from exc
        bits.skip(position - start)
        return bytes(output)
