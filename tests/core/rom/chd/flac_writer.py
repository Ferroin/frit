# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Write FLAC frames for tests, following RFC 9639 (Free Lossless Audio Codec).

   Sections 9.1 (frame header), 9.2 (subframes), 9.2.7 (residuals), and 9.3
   (frame footer) are followed. Bits are built as strings of 0 and 1. The
   header CRC-8 uses polynomial 0x07 and the footer CRC-16 polynomial 0x8005,
   both initialized to zero, as specified in sections 9.1.8 and 9.3.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'struct',
    'typing',
)

import struct

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final


def _crc(data: bytes, polynomial: int, width: int) -> int:
    value = 0
    for byte in data:
        for bit in range(7, -1, -1):
            feedback = ((value >> (width - 1)) ^ (byte >> bit)) & 1
            value = ((value << 1) & ((1 << width) - 1)) ^ (polynomial if feedback else 0)
    return value


def crc8(data: bytes) -> int:
    return _crc(data, 0x07, 8)


def crc16(data: bytes) -> int:
    return _crc(data, 0x8005, 16)


def utf8(value: int) -> str:
    '''Code a frame or sample number as in section 9.1.5.'''
    if value < 0x80:
        return u(value, 8)
    extra = 1
    while value >= 1 << (5 * extra + 6):
        extra += 1
    bits = '1' * (extra + 1) + '0' + u(value >> (6 * extra), 6 - extra)
    for index in range(extra - 1, -1, -1):
        bits += '10' + u(value >> (6 * index), 6)
    return bits


def u(value: int, width: int) -> str:
    return format(value & ((1 << width) - 1), f'0{width}b') if width else ''


def pack(bits: str) -> bytes:
    bits += '0' * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, 'big') if bits else b''


def header(
    *,
    block_code: int = 8,
    block_extra: str = '',
    rate_code: int = 9,
    rate_extra: str = '',
    channels: int = 1,
    size_code: int = 4,
    number: str = u(0, 8),
    sync: int = 0x3ffe,
    reserved: int = 0,
    variable: int = 0,
    size_reserved: int = 0,
    crc: int | None = None,
) -> str:
    '''A frame header (section 9.1), ending with its CRC-8 unless `crc` overrides it.'''
    bits = (
        u(sync, 14) + u(reserved, 1) + u(variable, 1) + u(block_code, 4) + u(rate_code, 4) + u(channels, 4) + u(size_code, 3)
        + u(size_reserved, 1) + number + block_extra + rate_extra
    )
    return bits + u(crc8(pack(bits)) if crc is None else crc, 8)


def footer(bits: str) -> str:
    '''Pad a frame to a byte boundary and append its CRC-16 (section 9.3).'''
    bits += '0' * (-len(bits) % 8)
    return bits + u(crc16(pack(bits)), 16)


def subframe(kind: int, body: str, *, wasted: int = 0, padding: int = 0) -> str:
    return u(padding, 1) + u(kind, 6) + ('1' + '0' * (wasted - 1) + '1' if wasted else '0') + body


def verbatim(samples: Sequence[int], size: int, *, wasted: int = 0) -> str:
    return subframe(1, ''.join(u(sample, size - wasted) for sample in samples), wasted=wasted)


def rice(values: Sequence[int], parameter: int) -> str:
    bits = ''
    for value in values:
        folded = value * 2 if value >= 0 else -value * 2 - 1
        bits += '0' * (folded >> parameter) + '1' + u(folded, parameter)
    return bits


def residual(partitions: Sequence[tuple[int, Sequence[int]]], *, method: int = 0, escape_width: int = 0) -> str:
    '''Encode partitions of (parameter, residuals); an escape parameter stores raw values.'''
    width = 4 if method == 0 else 5
    escape = (1 << width) - 1
    order = (len(partitions) - 1).bit_length()
    bits = u(method, 2) + u(order, 4)
    for parameter, values in partitions:
        bits += u(parameter, width)
        if parameter == escape:
            bits += u(escape_width, 5) + ''.join(u(value, escape_width) for value in values)
        else:
            bits += rice(values, parameter)
    return bits


def stereo(left: Sequence[int], right: Sequence[int]) -> bytes:
    return b''.join(struct.pack('<hh', a, b) for a, b in zip(left, right, strict=True))


def sample_stream(frames: int = 2, *, size_code: int = 4, channels: int = 1, offset: int = 0) -> tuple[bytes, bytes]:
    '''Frames of 256 samples with verbatim left and constant right channels.

       Returns the frames and the expected little-endian interleaved PCM data.
       `offset` is added to every sample; with a sample size other than 16
       bits the PCM data is not meaningful.'''
    size = (8, 12, 16, 16, 16, 20, 24, 32)[size_code]
    data = ''
    left_all: list[int] = []
    right_all: list[int] = []
    for number in range(frames):
        left = [(index * 37 + number) % 2000 - 1000 + offset for index in range(256)]
        right = [number * 10 + offset] * 256
        body = verbatim(left, size) if channels == 0 else verbatim(left, size) + subframe(0, u(right[0], size))
        data += footer(header(number=utf8(number), channels=channels, size_code=size_code) + body)
        left_all += left
        right_all += right
    return pack(data), stereo(left_all, right_all) if channels == 1 and size == 16 and not offset else b''
