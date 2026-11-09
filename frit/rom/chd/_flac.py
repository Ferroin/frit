# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal FLAC frame decoder for CHD hunks.

   CHD stores bare FLAC frames without a stream header. MAME synthesizes a
   STREAMINFO block describing 16-bit stereo audio at 44.1 kHz, so frame
   headers that defer the sample size or sample rate to STREAMINFO use those
   values. Only the subset of FLAC (RFC 9639) needed to decode such frames is
   implemented: every subframe type, both Rice residual coding methods, and
   all stereo decorrelation modes. Frame CRCs are not verified, as the CHD
   hunk checksums already cover the decoded data.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'array',
    'frit.rom.chd._bitstream',
    'sys',
    'typing',
)

import sys

from array import array
from typing import TYPE_CHECKING

from ._bitstream import BitReader

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_SYNC: Final = 0x3ffe
_SAMPLE_SIZES: Final = (16, 8, 12, None, 16, 20, 24, 32)
_FIXED: Final = (
    (),
    (1,),
    (2, -1),
    (3, -3, 1),
    (4, -6, 4, -1),
)


def _block_size(code: int, bits: BitReader) -> int:
    if code == 1:
        return 192
    if 2 <= code <= 5:
        return 576 << (code - 2)
    if code == 6:
        return bits.read(8) + 1
    if code == 7:
        return bits.read(16) + 1
    if code >= 8:
        return 256 << (code - 8)
    raise ValueError('Reserved FLAC block size')


def _skip_utf8(bits: BitReader) -> None:
    first = bits.read(8)
    extra = 0
    while first & (0x80 >> extra):
        extra += 1
    if extra == 1 or extra > 7:
        raise ValueError('Invalid FLAC frame number')
    bits.skip(8 * max(0, extra - 1))


def _residual(bits: BitReader, block_size: int, order: int, samples: list[int]) -> None:
    method = bits.read(2)
    if method > 1:
        raise ValueError('Reserved FLAC residual coding method')
    parameter_bits, escape = (4, 15) if method == 0 else (5, 31)
    partition_order = bits.read(4)
    partitions = 1 << partition_order
    if block_size % partitions or (block_size >> partition_order) < order:
        raise ValueError('Invalid FLAC partition order')
    for partition in range(partitions):
        count = (block_size >> partition_order) - (order if partition == 0 else 0)
        parameter = bits.read(parameter_bits)
        if parameter == escape:
            width = bits.read(5)
            samples.extend(bits.read_signed(width) for _ in range(count))
            continue
        read, unary = bits.read, bits.unary
        for _ in range(count):
            value = (unary() << parameter) | read(parameter)
            samples.append((value >> 1) ^ -(value & 1))


def _predict(samples: list[int], coefficients: Sequence[int], shift: int) -> None:
    order = len(coefficients)
    reverse = tuple(reversed(coefficients))
    for index in range(order, len(samples)):
        prediction = sum(c * s for c, s in zip(reverse, samples[index - order:index], strict=True))
        samples[index] += prediction >> shift


def _subframe(bits: BitReader, block_size: int, sample_size: int) -> list[int]:
    if bits.read(1):
        raise ValueError('Invalid FLAC subframe padding')
    kind = bits.read(6)
    wasted = bits.unary() + 1 if bits.read(1) else 0
    sample_size -= wasted
    if sample_size <= 0:
        raise ValueError('Invalid FLAC wasted bits')
    if kind == 0:
        samples = [bits.read_signed(sample_size)] * block_size
    elif kind == 1:
        samples = [bits.read_signed(sample_size) for _ in range(block_size)]
    elif 8 <= kind <= 12:
        order = kind - 8
        samples = [bits.read_signed(sample_size) for _ in range(order)]
        _residual(bits, block_size, order, samples)
        _predict(samples, _FIXED[order], 0)
    elif kind >= 32:
        order = kind - 31
        samples = [bits.read_signed(sample_size) for _ in range(order)]
        precision = bits.read(4) + 1
        if precision == 16:
            raise ValueError('Invalid FLAC coefficient precision')
        shift = bits.read_signed(5)
        if shift < 0:
            raise ValueError('Negative FLAC LPC shift')
        coefficients = [bits.read_signed(precision) for _ in range(order)]
        _residual(bits, block_size, order, samples)
        _predict(samples, coefficients, shift)
    else:
        raise ValueError('Reserved FLAC subframe type')
    if wasted:
        samples = list(map(lambda sample: sample << wasted, samples))
    return samples


def _frame(bits: BitReader) -> tuple[list[int], list[int]]:
    if bits.read(14) != _SYNC or bits.read(1):
        raise ValueError('Invalid FLAC frame header')
    bits.skip(1)
    size_code = bits.read(4)
    rate_code = bits.read(4)
    channels = bits.read(4)
    sample_size = _SAMPLE_SIZES[bits.read(3)]
    if sample_size is None or bits.read(1):
        raise ValueError('Reserved FLAC sample size')
    _skip_utf8(bits)
    block_size = _block_size(size_code, bits)
    if rate_code == 12:
        bits.skip(8)
    elif rate_code in (13, 14):
        bits.skip(16)
    elif rate_code == 15:
        raise ValueError('Invalid FLAC sample rate')
    bits.skip(8)
    if channels == 1:
        left = _subframe(bits, block_size, sample_size)
        right = _subframe(bits, block_size, sample_size)
    elif channels == 8:
        left = _subframe(bits, block_size, sample_size)
        side = _subframe(bits, block_size, sample_size + 1)
        right = [a - b for a, b in zip(left, side, strict=True)]
    elif channels == 9:
        side = _subframe(bits, block_size, sample_size + 1)
        right = _subframe(bits, block_size, sample_size)
        left = [a + b for a, b in zip(side, right, strict=True)]
    elif channels == 10:
        mid = _subframe(bits, block_size, sample_size)
        side = _subframe(bits, block_size, sample_size + 1)
        left = []
        right = []
        for m, s in zip(mid, side, strict=True):
            m = (m << 1) | (s & 1)
            left.append((m + s) >> 1)
            right.append((m - s) >> 1)
    else:
        raise ValueError('CHD FLAC data must be stereo')
    bits.align()
    bits.skip(16)
    return left, right


def decode(data: bytes, samples: int, *, big_endian: bool) -> tuple[bytes, int]:
    '''Decode `samples` interleaved 16-bit stereo sample pairs.

       Returns the decoded PCM data in the requested byte order and the
       number of bytes of `data` consumed by the frames that were decoded.'''
    bits = BitReader(data)
    output = array('h')
    while len(output) < samples * 2:
        left, right = _frame(bits)
        frame = array('h', bytes(len(left) * 4))
        try:
            frame[0::2] = array('h', left)
            frame[1::2] = array('h', right)
        except OverflowError as exc:
            raise ValueError('FLAC samples exceed 16 bits') from exc
        output.extend(frame)
        if bits.overflowed:
            raise ValueError('Truncated FLAC data')
    if len(output) != samples * 2:
        raise ValueError('FLAC data does not match hunk size')
    if big_endian != (sys.byteorder == 'big'):
        output.byteswap()
    return output.tobytes(), bits.byte_position
