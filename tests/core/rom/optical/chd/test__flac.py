# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the CHD FLAC frame decoder and encoder.

   Frames for the decoder tests are written by the flac_writer helper
   following RFC 9639. Encoder output is checked by decoding it with both
   the pure Python decoder and, where it is available, libFLAC.
'''

import math
import random

from typing import TYPE_CHECKING
lazy import struct

lazy from types import SimpleNamespace

import pytest

from frit.core.rom.optical.chd import _flac
lazy from frit.core.rom.optical.chd._bitstream import BitReader
lazy from frit.core.rom.optical.chd._flac import STREAM_HEADER, _crc16, block_size, decode, decode_mono, encode

from .flac_writer import footer, header, pack, residual, stereo, subframe, u, utf8, verbatim
from .libflac import requires_libflac

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self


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


@pytest.mark.parametrize('coefficients', [(1, 1, -1), (1, 0, 0, 0, 0, 0, 0, 0, 1, -1)], ids=['unrolled', 'generic'])
def test_lpc_orders(coefficients: tuple[int, ...]) -> None:
    '''LPC subframes MUST decode for orders handled by the unrolled loop and for higher orders.'''
    order = len(coefficients)
    warmup = list(range(1, order + 1))
    residuals = [1, -1] * ((32 - order) // 2) + [0] * ((32 - order) % 2)
    body = ''.join(u(sample, 16) for sample in warmup) + u(3, 4) + u(0, 5) + ''.join(u(c, 4) for c in coefficients)
    lpc = subframe(31 + order, body + residual([(2, residuals)]))
    data = pack(footer(header(block_code=6, block_extra=u(31, 8)) + lpc + subframe(0, u(0, 16))))
    expected = list(warmup)
    for value in residuals:
        expected.append(value + sum(c * expected[-1 - lag] for lag, c in enumerate(coefficients)))
    assert decode(data, 32, big_endian=False)[0] == stereo(expected, [0] * 32)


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


def test_decode_mono_rejects_invalid_frames() -> None:
    stereo_frame = header() + subframe(0, u(1, 16)) * 2
    with pytest.raises(ValueError, match='must be mono'):
        decode_mono(pack(footer(stereo_frame)), 256)

    mono_frame = header(channels=0) + subframe(0, u(-2, 16))
    with pytest.raises(ValueError, match='Truncated FLAC data'):
        decode_mono(pack(mono_frame), 256)
    encoded = pack(footer(mono_frame))
    with pytest.raises(ValueError, match='channel size'):
        decode_mono(encoded, 255)
    with pytest.raises(ValueError, match='channel size'):
        decode_mono(encoded + b'\0', 256)

    wide = header(size_code=6, channels=0) + subframe(0, u(1 << 20, 24))
    with pytest.raises(ValueError, match='samples exceed 16 bits'):
        decode_mono(pack(footer(wide)), 256)


def test_decode_mono_big_endian_host(monkeypatch: pytest.MonkeyPatch) -> None:
    class BigEndianSamples(list[int]):
        __slots__ = ()

        def tobytes(self: Self) -> bytes:
            return struct.pack(f'>{len(self)}h', *self)

    def big_endian_array(typecode: str) -> BigEndianSamples:
        assert typecode == 'h'
        return BigEndianSamples()

    # A native signed-short array on a big-endian host already returns big-endian PCM.
    monkeypatch.setattr(_flac, 'sys', SimpleNamespace(byteorder='big'))
    monkeypatch.setattr(_flac, 'array', big_endian_array)
    frame = pack(footer(header(channels=0) + subframe(0, u(-2, 16))))
    assert decode_mono(frame, 256) == b'\xff\xfe' * 256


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


def _pcm(left: list[int], right: list[int]) -> bytes:
    return stereo(left, right)


def _signals() -> dict[str, Callable[[int], tuple[list[int], list[int]]]]:
    noise = random.Random(1234)

    def sine(count: int) -> tuple[list[int], list[int]]:
        left = [round(12000 * math.sin(index / 9) + 3000 * math.sin(index / 2.3)) for index in range(count)]
        return left, [round(value * 0.8) + 5 for value in left]

    def walk(count: int) -> tuple[list[int], list[int]]:
        left, right, a, b = [], [], 0, 0
        for _ in range(count):
            a = max(-32768, min(32767, a + noise.randint(-400, 400)))
            b = max(-32768, min(32767, b + noise.randint(-60, 60)))
            left.append(a)
            right.append(b)
        return left, right

    return {
        'silence': lambda count: ([0] * count, [0] * count),
        'constant': lambda count: ([-7] * count, [12345] * count),
        'identical': lambda count: (sine(count)[0], sine(count)[0]),
        'sine': sine,
        'walk': walk,
        'noise': lambda count: ([noise.randint(-32768, 32767) for _ in range(count)], [noise.randint(-32768, 32767) for _ in range(count)]),
        'extremes': lambda count: ([-32768 if index % 3 else 32767 for index in range(count)],
                                   [32767 if index % 5 else -32768 for index in range(count)]),
        'ramp': lambda count: ([(index * 37) % 65536 - 32768 for index in range(count)], [index - count for index in range(count)]),
    }


@pytest.mark.parametrize('signal', list(_signals()))
@pytest.mark.parametrize('samples', [1, 2, 3, 5, 17, 588 * 8, 4097])
@pytest.mark.parametrize('big_endian', [False, True])
def test_encode_roundtrip(signal: str, samples: int, big_endian: bool) -> None:
    '''Encoded PCM MUST decode to the original data, using every byte of the output.'''
    left, right = _signals()[signal](samples)
    pcm = _pcm(left, right)
    if big_endian:
        pcm = b''.join(pcm[index + 1:index + 2] + pcm[index:index + 1] for index in range(0, len(pcm), 2))
    encoded = encode(pcm, big_endian=big_endian, block_limit=2352)
    assert decode(encoded, samples, big_endian=big_endian) == (pcm, len(encoded))


@requires_libflac
@pytest.mark.parametrize('signal', list(_signals()))
def test_encode_libflac(signal: str) -> None:
    '''libFLAC, which MAME uses, MUST decode encoded frames to the original data.'''
    from frit.core.rom.optical.chd._flac_libflac import decode as libflac_decode
    left, right = _signals()[signal](4704)
    pcm = _pcm(left, right)
    encoded = encode(pcm, big_endian=False, block_limit=2352)
    assert libflac_decode(encoded, 4704, big_endian=False) == (pcm, len(encoded))


def _assignments(encoded: bytes) -> list[int]:
    bits = BitReader(encoded)
    assignments = []
    while bits.byte_position < len(encoded):
        start = bits.position
        header = _flac._header(BitReader(encoded, start >> 3))
        assignments.append(encoded[(start >> 3) + 3] >> 4)
        bits = BitReader(encoded, start >> 3)
        _flac._frame(bits)
        assert header.number == len(assignments) - 1
    return assignments


def test_encode_compresses() -> None:
    '''Predictable audio MUST compress, and correlated channels MUST use stereo decorrelation.'''
    left, right = _signals()['sine'](4704)
    pcm = _pcm(left, right)
    encoded = encode(pcm, big_endian=False, block_limit=2352)
    assert len(encoded) < len(pcm) // 2
    assert set(_assignments(encoded)) <= {8, 9, 10}
    silence = encode(bytes(4704 * 4), big_endian=False, block_limit=2352)
    assert len(silence) < 40


@pytest.mark.parametrize('samples, limit, expected', [
    (4704, 2352, 2352),
    (4704, 2048, 1176),
    (1024, 2048, 1024),
    (8192, 2048, 2048),
    (0, 2048, 1),
])
def test_block_size(samples: int, limit: int, expected: int) -> None:
    assert block_size(samples, limit) == expected


def test_encode_block_sizes() -> None:
    '''Frames MUST use MAME's block size, with a shorter final frame if needed.'''
    encoded = encode(bytes(range(256)) * (4097 * 4 // 256) + bytes(4), big_endian=False)
    bits = BitReader(encoded)
    sizes = []
    while bits.byte_position < len(encoded):
        sizes.append(len(_flac._frame(bits)[0]))
    assert sizes == [2048, 2048, 1]


def test_encode_invalid() -> None:
    assert encode(b'', big_endian=False) == b''
    with pytest.raises(ValueError, match='stereo'):
        encode(b'\x00\x00\x00', big_endian=False)


@pytest.mark.parametrize('parameter', [0, 3, 12, 20])
def test_rice_roundtrip(parameter: int) -> None:
    '''Residuals MUST round-trip with each Rice coding method and both Rice suffix paths.'''
    values = [(1 << parameter) * 3 + 5, 0, 1, -(1 << parameter), 7, -1, 2, 1 << parameter]
    zigzag = _flac._zigzag(values)
    plan = _flac._Residual(partition_order=1, parameters=(parameter, parameter), bits=0)
    out: list[str] = []
    _flac._write_residual(out, zigzag, 8, 0, plan)
    text = ''.join(out)
    bits = BitReader(pack(text))
    decoded: list[int] = []
    _flac._residual(bits, 8, 0, decoded)
    assert decoded == values
    assert bits.position == len(text)


def test_rice_parameter() -> None:
    assert _flac._rice_parameter(0, 0) == 0
    assert _flac._rice_parameter(3, 10) == 0
    assert _flac._rice_parameter(1 << 40, 1) == 30
    assert _flac._rice_parameter(1000, 10) == 6


def test_plan_residual() -> None:
    '''Partitions MUST be split when their statistics differ, and never be shorter than the predictor order.'''
    values = [0] * 64 + [5000] * 64
    plan = _flac._plan_residual(values, 128, 0)
    assert plan.partition_order >= 1
    assert plan.parameters[0] < plan.parameters[-1]
    assert _flac._plan_residual([1] * 6, 8, 2).partition_order <= 1
    assert _flac._plan_residual([1] * 7, 7, 0).partition_order == 0


def test_lpc_helpers() -> None:
    assert _flac._window(3) == (1.0, 1.0, 1.0)
    assert _flac._lpc_candidates([0] * 32, 8) == []
    assert len(_flac._lpc_candidates(list(range(64)), 8)) == 8
    assert _flac._quantize([0.0, 0.0]) is None
    assert _flac._quantize([1e9]) is None
    result = _flac._quantize([1.5, -0.5])
    assert result is not None
    quantized, shift = result
    assert quantized == [round(1.5 * (1 << shift)), round(-0.5 * (1 << shift))]
    samples = [random.Random(5).randint(-30000, 30000) for _ in range(64)]
    coefficients, shift = [700, -300, 0, 25], 9
    expected = [samples[index] - (sum(c * samples[index - lag] for lag, c in enumerate(coefficients, 1)) >> shift) for index in range(4, 64)]
    assert _flac._lpc_residual(samples, coefficients, shift) == expected


def test_encode_frame_numbers() -> None:
    '''Frame numbers of 128 and above MUST use the multi-byte UTF-8 style coding.'''
    pcm = bytes(range(256)) * (3000 * 16 * 4 // 256)
    encoded = encode(pcm, big_endian=False, block_limit=16)
    assert decode(encoded, 3000 * 16, big_endian=False) == (pcm, len(encoded))
    assert _flac._utf8_encode(2999) == bytes((0xe0, 0xae, 0xb7))


def test_encode_unquantizable_lpc(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Subframes MUST fall back to fixed predictors when the LPC coefficients cannot be quantized.'''
    monkeypatch.setattr(_flac, '_quantize', lambda coefficients: None)
    left, right = _signals()['sine'](2352)
    pcm = _pcm(left, right)
    encoded = encode(pcm, big_endian=False, block_limit=2352)
    assert decode(encoded, 2352, big_endian=False) == (pcm, len(encoded))


@pytest.mark.parametrize('parameter', [0, 4])
def test_unterminated_rice(parameter: int) -> None:
    with pytest.raises(ValueError, match='Unterminated'):
        _flac._residual(BitReader(pack('00' + '0000' + u(parameter, 4) + '0' * 8)), 4, 0, [])
