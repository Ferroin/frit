# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the CHD FLAC frame decoder.

   Frames are written by the flac_writer helper following RFC 9639.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._flac',
    'pytest',
    'tests.core.rom.chd.flac_writer',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.chd._flac import STREAM_HEADER, _crc16, decode, locate_end

from .flac_writer import footer, header, pack, residual, stereo, subframe, u, utf8, verbatim

if TYPE_CHECKING:
    from typing import Final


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
    pytest.param(header(number=u(0xc2, 8) + u(0x00, 8)), id='utf8-bad-continuation'),
    pytest.param(header(number=utf8(0x10_0000)), id='utf8-large-number'),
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


def test_stream_header() -> None:
    # Section 8.1 and 8.2: marker, then a last-block STREAMINFO header of length 34.
    assert STREAM_HEADER[:8] == b'fLaC\x80\x00\x00\x22'
    info = int.from_bytes(STREAM_HEADER[8:], 'big')
    assert len(STREAM_HEADER) == 42
    assert (info >> 256) & 0xffff == 16
    assert (info >> 240) & 0xffff == 65535
    assert (info >> 172) & 0xfffff == 44100
    assert (info >> 169) & 0x7 == 1
    assert (info >> 164) & 0x1f == 15


def constant_frame(number: int, value: int, *, variable: int = 0) -> str:
    # The verbatim sample -8 (0xfff8) in the left channel mimics a frame sync code.
    return footer(header(number=utf8(number), variable=variable) + verbatim([-8] + [value] * 255, 16) + subframe(0, u(value, 16)))


@pytest.mark.parametrize('variable, numbers', [(0, (0, 1, 2)), (1, (0, 256, 512))])
def test_locate_end(variable: int, numbers: tuple[int, ...]) -> None:
    frames = pack(''.join(constant_frame(number, index, variable=variable) for index, number in enumerate(numbers)))
    data = frames + b'TAIL'
    assert locate_end(data, [256] * 3, lambda rest: rest == b'TAIL') == len(frames)
    with pytest.raises(ValueError, match='end'):
        locate_end(data, [256] * 3, lambda rest: False)
    with pytest.raises(ValueError, match='boundaries'):
        locate_end(data, [256] * 4, lambda rest: rest == b'TAIL')


def test_locate_end_rejects_false_sync() -> None:
    # A header with the wrong frame number, a truncated header, and a lone 0xff are skipped.
    first = pack(constant_frame(0, 1))
    wrong = pack(header(number=u(5, 8)))
    second = pack(constant_frame(1, 2))
    data = first + second + wrong + b'\xff\xf8\x00' + b'\xff'
    assert locate_end(first + wrong + second, [256, 256], lambda rest: rest == b'') == len(first + wrong + second)
    with pytest.raises(ValueError, match='boundaries'):
        locate_end(data, [256, 256, 256], lambda rest: True)


def _bitwise_crc16(data: bytes) -> int:
    '''CRC-16 with polynomial x^16 + x^15 + x^2 + 1 and a zero initial value, as specified for FLAC frames.'''
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x8005 if value & 0x8000 else value << 1) & 0xffff
    return value


def test_crc16() -> None:
    # The CRC RevEng catalogue gives 0xFEE8 as the check value of CRC-16/UMTS, which uses these parameters.
    assert _crc16(b'123456789') == 0xfee8
    assert _crc16(b'') == 0
    data = bytes(range(256)) * 3
    for length in (1, 2, 3, 255, 256, 767):
        assert _crc16(data[:length]) == _bitwise_crc16(data[:length])
        assert _crc16(memoryview(data)[:length]) == _bitwise_crc16(data[:length])
