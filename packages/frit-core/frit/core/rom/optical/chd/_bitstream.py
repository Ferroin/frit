# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MSB-first bit reader and MAME-compatible canonical Huffman decoding.

   The Huffman decoder follows the conventions of MAME's `huffman_decoder`
   template used by the CHD v5 map and the `huff` codec. Codes are assigned
   with longer codes taking the numerically smaller values, which differs
   from the canonical ordering used by Deflate.
'''

from typing import TYPE_CHECKING
lazy from array import array

if TYPE_CHECKING:
    from typing import Self


class BitReader:
    '''Read big-endian bit fields from a bytes object.

       Reads past the end of the data return zero bits, matching MAME's
       bitstream behavior, and set `overflowed` so callers can reject
       truncated input once decoding is complete.'''
    __slots__ = ('_data', '_position', '_limit', '_text')

    def __init__(self: Self, data: bytes, offset: int = 0) -> None:
        self._data = data
        self._position = offset * 8
        self._limit = len(data) * 8
        self._text: str | None = None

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
    def text(self: Self) -> str:
        '''The data as a string of '0' and '1' characters, indexed by bit position.

           The string is padded with 64 zero bits, so fields read from it past the end of the data read as zero as
           with read(). It is built on first use.'''
        if self._text is None:
            self._text = (format(int.from_bytes(self._data, 'big'), f'0{self._limit}b') if self._data else '') + '0' * 64
        return self._text

    @property
    def data(self: Self) -> bytes:
        '''The data being read.'''
        return self._data


class HuffmanDecoder:
    '''Decoder for MAME's canonical Huffman trees.

       `num_codes` is the alphabet size, at most 272, and `max_bits` the
       maximum code length, at most 16. A tree must be imported with one of the
       `import_tree_*` methods before symbols can be decoded.

       Decoding uses two tables indexed by the next `max_bits` bits of input,
       holding the symbol and the code length (zero for unassigned codes).
       Each code fills a contiguous run of entries, so the tables are built
       with slice assignments rather than per-entry loops.'''
    __slots__ = ('_num_codes', '_max_bits', '_lengths', '_symbol_table', '_length_table')

    def __init__(self: Self, num_codes: int, max_bits: int) -> None:
        if not 0 < num_codes <= 0x110 or not 0 < max_bits <= 16:
            raise ValueError('Unsupported Huffman alphabet or code length')
        self._num_codes = num_codes
        self._max_bits = max_bits
        self._lengths = [0] * num_codes
        self._symbol_table = self._make_symbol_table()
        self._length_table = bytearray(1 << max_bits)

    def _make_symbol_table(self: Self) -> bytearray | array[int]:
        size = 1 << self._max_bits
        return bytearray(size) if self._num_codes <= 256 else array('H', [0]) * size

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
        symbols = self._make_symbol_table()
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
            if isinstance(symbols, bytearray):
                symbols[first:first + count] = bytes((symbol,)) * count
            else:
                symbols[first:first + count] = array('H', [symbol]) * count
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


class BitWriter:
    '''Write big-endian bit fields to an internal buffer.'''
    __slots__ = ('_data', '_buffer', '_count')

    def __init__(self: Self) -> None:
        self._data = bytearray()
        self._buffer = 0
        self._count = 0

    def write(self: Self, value: int, count: int) -> None:
        '''Append the low `count` bits of `value`.'''
        if count == 0:
            return
        self._buffer = (self._buffer << count) | (value & ((1 << count) - 1))
        self._count += count
        while self._count >= 8:
            self._count -= 8
            self._data.append((self._buffer >> self._count) & 0xff)
        self._buffer &= (1 << self._count) - 1

    def tobytes(self: Self) -> bytes:
        '''Flush any remaining bits with zero padding and return the written bytes.'''
        if self._count:
            return bytes(self._data) + bytes((((self._buffer << (8 - self._count)) & 0xff),))
        return bytes(self._data)


def _huffman_lengths(freqs: list[int], max_bits: int) -> list[int]:
    '''Compute length-limited canonical Huffman code lengths for `freqs`.'''
    import heapq

    num_codes = len(freqs)
    cur = list(freqs)
    while True:
        active = [(freq, sym) for sym, freq in enumerate(cur) if freq > 0]
        if not active:
            lengths = [0] * num_codes
            lengths[0] = 1
            return lengths
        if len(active) == 1:
            lengths = [0] * num_codes
            lengths[active[0][1]] = 1
            return lengths
        heap: list[tuple[int, int, tuple[int, ...]]] = [(freq, sym, (sym,)) for freq, sym in active]
        heapq.heapify(heap)
        depths = [0] * num_codes
        next_id = num_codes
        while len(heap) > 1:
            f1, _, syms1 = heapq.heappop(heap)
            f2, _, syms2 = heapq.heappop(heap)
            combined = syms1 + syms2
            for sym in combined:
                depths[sym] += 1
            heapq.heappush(heap, (f1 + f2, next_id, combined))
            next_id += 1
        if max(depths) <= max_bits:
            return depths
        cur = [(freq + 1) >> 1 if freq > 1 else freq for freq in cur]


def _canonical_codes(lengths: list[int]) -> list[int]:
    '''Assign MAME canonical Huffman codes (longer codes get numerically smaller values).'''
    histogram = [0] * 33
    for length in lengths:
        histogram[length] += 1
    start = 0
    for length in range(32, 0, -1):
        total = start + histogram[length]
        following = total >> 1
        histogram[length] = start
        start = following
    codes = [0] * len(lengths)
    for sym, length in enumerate(lengths):
        if length:
            codes[sym] = histogram[length]
            histogram[length] += 1
    return codes


class HuffmanEncoder:
    '''Encoder for MAME canonical Huffman trees.'''
    __slots__ = ('_num_codes', '_max_bits', '_lengths', '_codes')

    def __init__(self: Self, freqs: list[int], max_bits: int) -> None:
        self._num_codes = len(freqs)
        self._max_bits = max_bits
        self._lengths = _huffman_lengths(freqs, max_bits)
        self._codes = _canonical_codes(self._lengths)

    @property
    def lengths(self: Self) -> list[int]:
        return self._lengths

    def encode(self: Self, bits: BitWriter, symbol: int) -> None:
        bits.write(self._codes[symbol], self._lengths[symbol])

    def export_tree_rle(self: Self, bits: BitWriter) -> None:
        '''Export code lengths using simple run-length encoding.'''
        width = 5 if self._max_bits >= 16 else 4 if self._max_bits >= 8 else 3
        lengths = self._lengths
        num_codes = self._num_codes
        index = 0
        while index < num_codes:
            length = lengths[index]
            run = 1
            while index + run < num_codes and lengths[index + run] == length and run < (1 << width) + 2:
                run += 1
            if length != 1 and run >= 3:
                bits.write(1, width)
                bits.write(length, width)
                bits.write(run - 3, width)
                index += run
            elif length == 1:
                bits.write(1, width)
                bits.write(1, width)
                index += 1
            else:
                bits.write(length, width)
                index += 1

    def export_tree_huffman(self: Self, bits: BitWriter) -> None:
        '''Export code lengths using MAME's Huffman-encoded RLE format.'''
        lengths = self._lengths
        num_codes = self._num_codes
        rle_bits = (num_codes - 9).bit_length()
        max_run = 9 + (1 << rle_bits) - 1
        tokens: list[tuple[int, int, int]] = []
        small_freqs = [0] * 24
        last = 0
        index = 0
        while index < num_codes:
            if lengths[index] == last:
                run = 1
                while index + run < num_codes and lengths[index + run] == last and run < max_run:
                    run += 1
                if run >= 2:
                    if run < 9:
                        tokens.append((0, run - 2, 3))
                    else:
                        tokens.append((0, (7 << rle_bits) | (run - 9), 3 + rle_bits))
                    small_freqs[0] += 1
                    index += run
                    continue
            last = lengths[index]
            token = last + 1
            tokens.append((token, 0, 0))
            small_freqs[token] += 1
            index += 1

        small = HuffmanEncoder(small_freqs, 6)
        small_lengths = small.lengths
        non_zero = [idx for idx in range(1, 24) if small_lengths[idx]]
        start = min(non_zero[0], 8) if non_zero else 1
        end = non_zero[-1] if non_zero else 0

        bits.write(small_lengths[0], 3)
        bits.write(start - 1, 3)
        for idx in range(start, end + 1):
            bits.write(small_lengths[idx], 3)
        if end < 23:
            bits.write(7, 3)

        for token, extra_val, extra_bits in tokens:
            small.encode(bits, token)
            if extra_bits:
                bits.write(extra_val, extra_bits)

    def encode_bytes(self: Self, bits: BitWriter, data: bytes) -> None:
        codes = self._codes
        lengths = self._lengths
        for byte in data:
            bits.write(codes[byte], lengths[byte])


def encode_huff(data: bytes) -> bytes:
    '''Encode `data` using MAME's canonical Huffman codec (`huff`).'''
    freqs = [0] * 256
    for byte in data:
        freqs[byte] += 1
    encoder = HuffmanEncoder(freqs, 16)
    bits = BitWriter()
    encoder.export_tree_huffman(bits)
    encoder.encode_bytes(bits, data)
    return bits.tobytes()
