# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the CHD FLAC frame decoder.

   Frames are written here following RFC 9639 (Free Lossless Audio Codec),
   sections 9.1 (frame header), 9.2 (subframes), and 9.2.7 (residuals).
   Frame header and footer CRCs are written as zero, since CHD hunk checksums
   make verifying them unnecessary and the decoder does not check them.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.chd._flac',
    'pytest',
    'struct',
    'typing',
)

import struct

from typing import TYPE_CHECKING

import pytest

from frit.rom.chd._flac import decode

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final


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
    size_reserved: int = 0,
) -> str:
    return (
        u(sync, 14) + u(reserved, 1) + '0' + u(block_code, 4) + u(rate_code, 4) + u(channels, 4) + u(size_code, 3)
        + u(size_reserved, 1) + number + block_extra + rate_extra + u(0, 8)
    )


def footer(bits: str) -> str:
    return bits + '0' * (-len(bits) % 8) + u(0, 16)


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


def test_independent_verbatim_and_constant() -> None:
    left = [1, -2, 3, -32768] + [0] * 252
    data = pack(footer(header() + verbatim(left, 16) + subframe(0, u(-5, 16))))
    pcm, used = decode(data, 256, big_endian=False)
    assert pcm == stereo(left, [-5] * 256)
    assert used == len(data)
    big, _ = decode(data, 256, big_endian=True)
    assert big[:4] == b'\x00\x01\xff\xfb'


def test_fixed_predictors() -> None:
    # Order 2 warm-up 1, 3 with zero residuals continues a line: 5, 7, ...
    order2 = subframe(10, u(1, 16) + u(3, 16) + residual([(0, [0] * 14)]))
    # Order 4 with all-zero warm-up and a single residual of 1 at the start.
    residuals = [1] + [0] * 11
    order4 = subframe(12, u(0, 64) + residual([(2, residuals)]))
    data = pack(footer(header(block_code=6, block_extra=u(15, 8)) + order2 + order4))
    pcm, _ = decode(data, 16, big_endian=False)
    expected = [0, 0, 0, 0]
    for value in residuals:
        expected.append(4 * expected[-1] - 6 * expected[-2] + 4 * expected[-3] - expected[-4] + value)
    assert pcm == stereo([1 + 2 * i for i in range(16)], expected)


def test_lpc_and_partitions() -> None:
    # LPC order 1, precision 4, shift 1, coefficient 2: s[n] = s[n-1] + residual.
    lpc = subframe(32, u(10, 16) + u(3, 4) + u(1, 5) + u(2, 4) + residual([(1, [1] * 15), (15, [-1] * 16)], escape_width=3))
    # Order 0 fixed predictor using the five-bit Rice method with an escape partition.
    rice2 = subframe(8, residual([(31, [2] * 32)], method=1, escape_width=4))
    data = pack(footer(header(block_code=6, block_extra=u(31, 8), rate_code=12, rate_extra=u(44, 8)) + lpc + rice2))
    pcm, _ = decode(data, 32, big_endian=False)
    left = [10]
    for value in [1] * 15 + [-1] * 16:
        left.append(left[-1] + value)
    assert pcm == stereo(left, [2] * 32)


def test_decorrelation_and_wasted_bits() -> None:
    left = [100, -100, 7, 0]
    right = [50, 50, -9, 1]
    side = [a - b for a, b in zip(left, right, strict=True)]
    mid = [(a + b) >> 1 for a, b in zip(left, right, strict=True)]
    frames = [
        header(block_code=7, block_extra=u(3, 16), channels=8) + verbatim(left, 16) + verbatim(side, 17),
        header(block_code=7, block_extra=u(3, 16), channels=9, rate_code=13, rate_extra=u(44100, 16)) + verbatim(side, 17)
        + verbatim(right, 16),
        header(block_code=7, block_extra=u(3, 16), channels=10, rate_code=14, rate_extra=u(4410, 16), size_code=0) + verbatim(mid, 16)
        + verbatim(side, 17),
    ]
    data = pack(''.join(footer(frame) for frame in frames))
    pcm, used = decode(data, 12, big_endian=False)
    assert pcm == stereo(left, right) * 3
    assert used == len(data)
    shifted = [8, -16, 24, 0]
    wasted = pack(footer(header(block_code=7, block_extra=u(3, 16), number=u(0xc2, 8) + u(0x80, 8)) + verbatim([1, -2, 3, 0], 16, wasted=3)
                         + subframe(0, u(1, 13), wasted=3)))
    assert decode(wasted, 4, big_endian=False)[0] == stereo(shifted, [8] * 4)


@pytest.mark.parametrize('code, size', [(2, 576), (5, 4608), (15, 32768)])
def test_block_size_codes(code: int, size: int) -> None:
    data = pack(footer(header(block_code=code) + subframe(0, u(1, 16)) + subframe(0, u(2, 16))))
    assert decode(data, size, big_endian=False)[0] == stereo([1] * size, [2] * size)


@pytest.mark.parametrize('bits', [
    pytest.param(header(sync=0x3ffd), id='sync'),
    pytest.param(header(reserved=1), id='reserved-bit'),
    pytest.param(header(size_code=3), id='reserved-sample-size'),
    pytest.param(header(size_reserved=1), id='reserved-size-bit'),
    pytest.param(header(number=u(0x80, 8)), id='utf8-continuation'),
    pytest.param(header(number=u(0xff, 8)), id='utf8-too-long'),
    pytest.param(header(block_code=0), id='reserved-block-size'),
    pytest.param(header(rate_code=15), id='invalid-rate'),
    pytest.param(header(channels=0), id='mono'),
    pytest.param(header() + subframe(0, u(0, 16), padding=1), id='subframe-padding'),
    pytest.param(header(size_code=1) + subframe(0, '', wasted=8), id='wasted-all-bits'),
    pytest.param(header() + subframe(2, ''), id='reserved-subframe'),
    pytest.param(header() + subframe(13, ''), id='fixed-order-5'),
    pytest.param(header() + subframe(32, u(0, 16) + u(15, 4)), id='lpc-precision'),
    pytest.param(header() + subframe(32, u(0, 16) + u(3, 4) + u(-1, 5)), id='lpc-negative-shift'),
    pytest.param(header() + subframe(8, u(2, 2)), id='reserved-residual'),
    pytest.param(header() + subframe(12, u(0, 64) + u(0, 2) + u(7, 4)), id='partition-order'),
    pytest.param(header(block_code=1) + subframe(8, u(0, 2) + u(7, 4)), id='partition-divisibility'),
])
def test_invalid_frames(bits: str) -> None:
    with pytest.raises(ValueError):
        decode(pack(footer(bits)), 256, big_endian=False)


def test_overflow_and_length() -> None:
    frame = header() + subframe(0, u(1, 16)) + subframe(0, u(1, 16))
    with pytest.raises(ValueError, match='Truncated'):
        decode(pack(frame), 256, big_endian=False)
    with pytest.raises(ValueError, match='hunk size'):
        decode(pack(footer(frame)), 255, big_endian=False)
    wide = header(size_code=6) + subframe(0, u(1 << 20, 24)) + subframe(0, u(0, 24))
    with pytest.raises(ValueError, match='16 bits'):
        decode(pack(footer(wide)), 256, big_endian=False)
