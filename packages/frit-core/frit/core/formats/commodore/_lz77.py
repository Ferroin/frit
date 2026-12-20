# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The LZ77 coding of the Basic Compression Library, which nibtools uses to compress NBZ images.

   A stream starts with a marker byte, chosen by the encoder as the least
   common byte of the data. Every other byte is copied to the output as is,
   except the marker, which is followed either by a 0 byte, standing for the
   marker byte itself, or by the length and the offset back from the end of
   the output of a string to copy from the output written so far. The length
   and offset are big-endian variable-length integers made of 7-bit groups,
   in which every byte except the last has bit 7 set. The copied string may
   overlap the bytes it produces. A stream holding only the marker decodes to
   nothing.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

#: Largest offset of the strings copied by the encoder, as in the Basic Compression Library.
_MAX_OFFSET: Final = 100000

#: Smallest length of a copied string worth coding for each offset size, as in the Basic Compression Library.
_MIN_LENGTHS: Final = ((0x7f, 4), (0x3fff, 5), (0x1fffff, 6), (0xfffffff, 7))
_ANY_OFFSET_LENGTH: Final = 8
_KEY_SIZE: Final = 4


def _read_number(data: bytes, position: int) -> tuple[int, int]:
    '''Read a variable-length integer at `position`, returning it and the position after it.'''
    value = 0
    while True:
        if position >= len(data):
            raise ValueError('Truncated LZ77 stream')
        byte = data[position]
        position += 1
        value = (value << 7) | (byte & 0x7f)
        if not byte & 0x80:
            return value, position


def _write_number(value: int) -> bytes:
    '''Encode a variable-length integer.'''
    groups = [value & 0x7f]
    value >>= 7
    while value:
        groups.append((value & 0x7f) | 0x80)
        value >>= 7
    return bytes(reversed(groups))


def decompress(data: bytes, limit: int | None = None) -> bytes:
    '''Decode an LZ77 stream, stopping early once at least `limit` bytes have been decoded if given.

       Raises ValueError for empty or truncated streams and for strings
       copied from before the start of the output.'''
    if not data:
        raise ValueError('Empty LZ77 stream')
    marker = data[0]
    out = bytearray()
    position = 1
    while position < len(data) and (limit is None or len(out) < limit):
        symbol = data[position]
        position += 1
        if symbol != marker:
            out.append(symbol)
            continue
        if position >= len(data):
            raise ValueError('Truncated LZ77 stream')
        if not data[position]:
            out.append(marker)
            position += 1
            continue
        length, position = _read_number(data, position)
        offset, position = _read_number(data, position)
        if not 0 < offset <= len(out):
            raise ValueError(f'LZ77 string at offset {offset} starts before the {len(out)} bytes decoded so far')
        pattern = out[-offset:]
        out += (pattern * (length // offset + 1))[:length]
    return bytes(out)


def _match_length(data: bytes, start: int, source: int, limit: int) -> int:
    '''Return the length of the longest string of at most `limit` bytes at `start` that equals the one at `source`.'''
    low, high = 0, 1
    while high <= limit and data[start:start + high] == data[source:source + high]:
        low, high = high, high * 2
    high = min(high, limit + 1)
    while high - low > 1:
        middle = (low + high) // 2
        if data[start:start + middle] == data[source:source + middle]:
            low = middle
        else:
            high = middle
    return low


def compress(data: bytes) -> bytes:
    '''Encode data as an LZ77 stream.

       Strings are matched greedily against the last earlier occurrence of
       their first 4 bytes within the largest offset of the Basic Compression
       Library, and coded under the same rules for their minimum lengths.'''
    if not data:
        return b''
    counts = [0] * 0x100
    for byte in data:
        counts[byte] += 1
    marker = counts.index(min(counts))
    escaped = bytes((marker, 0))
    out = bytearray((marker,))
    last: dict[bytes, int] = {}
    position = 0
    while position < len(data):
        key = data[position:position + _KEY_SIZE]
        source = last.get(key) if len(key) == _KEY_SIZE else None
        last[key] = position
        if source is not None and position - source <= _MAX_OFFSET:
            offset = position - source
            length = _match_length(data, position, source, len(data) - position)
            minimum = next((size for largest, size in _MIN_LENGTHS if offset <= largest), _ANY_OFFSET_LENGTH)
            if length >= min(minimum, _ANY_OFFSET_LENGTH):
                out.append(marker)
                out += _write_number(length)
                out += _write_number(offset)
                position += length
                continue
        byte = data[position]
        out += escaped if byte == marker else bytes((byte,))
        position += 1
    return bytes(out)
