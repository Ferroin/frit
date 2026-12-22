# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pure Python FLAC frame decoder and encoder for CHD hunks.

   CHD stores bare FLAC frames without a stream header. MAME synthesizes a
   STREAMINFO block describing 16-bit stereo audio at 44.1 kHz, so frame
   headers that defer the sample size or sample rate to STREAMINFO use those
   values. Only the subset of FLAC (RFC 9639) needed to decode such frames is
   implemented: every subframe type, both Rice residual coding methods, and
   all stereo decorrelation modes. Frame CRCs are not verified, as the CHD
   hunk checksums already cover the decoded data.

   The encoder only writes what CHD needs: 16-bit stereo frames using MAME's
   block sizes, with constant, verbatim, fixed and LPC subframes. Its hot
   loops avoid per-sample Python work where they can: Rice codes are built
   and parsed as strings of bit characters, fixed predictors are undone with
   cumulative sums, and LPC residuals are computed with big integer
   arithmetic over packed samples.

   `STREAM_HEADER` provides the synthesized stream header for decoders that
   require one.
'''

import functools
import math
import struct

from dataclasses import dataclass
from itertools import accumulate
from operator import mul, sub
from typing import TYPE_CHECKING
lazy import sys

lazy from array import array

lazy from ._bitstream import BitReader

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import Final

# STREAMINFO: block sizes 16-65535, unknown frame sizes, 44.1 kHz, 2 channels, 16 bits, unknown length and MD5.
STREAMINFO: Final = struct.pack('>HH', 16, 0xffff) + bytes(6) + ((44_100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, 'big') + bytes(16)
STREAM_HEADER: Final = b'fLaC' + bytes((0x80, 0, 0, len(STREAMINFO))) + STREAMINFO

_SYNC: Final = 0x3ffe
_SAMPLE_SIZES: Final = (16, 8, 12, None, 16, 20, 24, 32)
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


def _utf8(bits: BitReader) -> int:
    first = bits.read(8)
    extra = 0
    while first & (0x80 >> extra):
        extra += 1
    if extra == 1 or extra > 7:
        raise ValueError('Invalid FLAC frame number')
    if not extra:
        return first
    value = first & (0x7f >> extra)
    for _ in range(extra - 1):
        following = bits.read(8)
        if following & 0xc0 != 0x80:
            raise ValueError('Invalid FLAC frame number')
        value = (value << 6) | (following & 0x3f)
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class _Header:
    block_size: int
    sample_size: int
    channels: int
    number: int
    variable: bool


def _header(bits: BitReader) -> _Header:
    if bits.read(14) != _SYNC or bits.read(1):
        raise ValueError('Invalid FLAC frame header')
    variable = bool(bits.read(1))
    size_code = bits.read(4)
    rate_code = bits.read(4)
    channels = bits.read(4)
    sample_size = _SAMPLE_SIZES[bits.read(3)]
    if sample_size is None or bits.read(1):
        raise ValueError('Reserved FLAC sample size')
    number = _utf8(bits)
    block_size = _block_size(size_code, bits)
    if rate_code == 12:
        bits.skip(8)
    elif rate_code in (13, 14):
        bits.skip(16)
    elif rate_code == 15:
        raise ValueError('Invalid FLAC sample rate')
    bits.skip(8)
    return _Header(block_size=block_size, sample_size=sample_size, channels=channels, number=number, variable=variable)


def _residual(bits: BitReader, block_size: int, order: int, samples: list[int]) -> None:
    method = bits.read(2)
    if method > 1:
        raise ValueError('Reserved FLAC residual coding method')
    parameter_bits, escape = (4, 15) if method == 0 else (5, 31)
    partition_order = bits.read(4)
    partitions = 1 << partition_order
    if block_size % partitions or (block_size >> partition_order) < order:
        raise ValueError('Invalid FLAC partition order')
    # Rice codes are decoded from the frame data as a string of bit characters, so that the unary prefixes are
    # found with str.find() and the remainders converted with int() rather than with per-bit Python operations.
    text = bits.text
    position = bits.position
    for partition in range(partitions):
        count = (block_size >> partition_order) - (order if partition == 0 else 0)
        parameter = int(text[position:position + parameter_bits], 2)
        position += parameter_bits
        if parameter == escape:
            width = int(text[position:position + 5], 2)
            bits.skip(position + 5 - bits.position)
            samples.extend(bits.read_signed(width) for _ in range(count))
            position = bits.position
            continue
        find = text.find
        append = samples.append
        if parameter:
            for _ in range(count):
                end = find('1', position)
                if end < 0:
                    raise ValueError('Unterminated unary code')
                value = ((end - position) << parameter) | int(text[end + 1:end + 1 + parameter], 2)
                position = end + 1 + parameter
                append((value >> 1) ^ -(value & 1))
        else:
            for _ in range(count):
                end = find('1', position)
                if end < 0:
                    raise ValueError('Unterminated unary code')
                value = end - position
                position = end + 1
                append((value >> 1) ^ -(value & 1))
    bits.skip(position - bits.position)


def _differences(samples: Sequence[int]) -> list[int]:
    return [b - a for a, b in zip(samples, samples[1:])]


def _integrate(samples: list[int], order: int) -> list[int]:
    '''Undo a fixed predictor of `order`, given the warm-up samples followed by the residuals.

       A fixed predictor's residual is the `order`-th difference of the signal, so the signal is recovered by
       taking `order` cumulative sums, each seeded with the matching difference of the warm-up samples.'''
    warmup = [samples[:order]]
    for _ in range(order - 1):
        warmup.append(_differences(warmup[-1]))
    values = samples[order:]
    for level in range(order - 1, -1, -1):
        values = list(accumulate(values, initial=warmup[level][-1]))[1:]
    return samples[:order] + values


def _predict(samples: list[int], coefficients: Sequence[int], shift: int) -> None:
    '''Undo an LPC predictor in place, given the warm-up samples followed by the residuals.

       Orders up to 8, which covers everything libFLAC writes by default, use an unrolled loop over local
       variables with unused taps zeroed; this avoids slicing and summing the history for every sample.'''
    order = len(coefficients)
    if order > 8:
        reverse = tuple(reversed(coefficients))
        for index in range(order, len(samples)):
            samples[index] += sum(map(mul, reverse, samples[index - order:index])) >> shift
        return
    c1, c2, c3, c4, c5, c6, c7, c8 = (*coefficients, *([0] * (8 - order)))
    history = [0] * (8 - order) + samples[:order]
    s8, s7, s6, s5, s4, s3, s2, s1 = history
    for index in range(order, len(samples)):
        value = samples[index] + ((c1 * s1 + c2 * s2 + c3 * s3 + c4 * s4 + c5 * s5 + c6 * s6 + c7 * s7 + c8 * s8) >> shift)
        samples[index] = value
        s8, s7, s6, s5, s4, s3, s2, s1 = s7, s6, s5, s4, s3, s2, s1, value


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
        if order:
            samples = _integrate(samples, order)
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


def _frame(bits: BitReader, *, mono: bool = False) -> tuple[list[int], list[int]]:
    header = _header(bits)
    block_size, sample_size, channels = header.block_size, header.sample_size, header.channels
    if mono:
        if channels != 0:
            raise ValueError('Laserdisc FLAC data must be mono')
        left = _subframe(bits, block_size, sample_size)
        right = []
    elif channels == 1:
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


def decode_mono(data: bytes, samples: int) -> bytes:
    '''Decode a laserdisc audio channel into big-endian 16-bit PCM.'''
    bits = BitReader(data)
    output = array('h')
    while len(output) < samples:
        channel, _ = _frame(bits, mono=True)
        try:
            output.extend(channel)
        except OverflowError as exc:
            raise ValueError('FLAC samples exceed 16 bits') from exc
        if bits.overflowed:
            raise ValueError('Truncated FLAC data')
    if len(output) != samples or bits.byte_position != len(data):
        raise ValueError('FLAC data does not match laserdisc audio channel size')
    if sys.byteorder != 'big':
        output.byteswap()
    return output.tobytes()


def _crc_table(polynomial: int, width: int) -> tuple[int, ...]:
    top = 1 << (width - 1)
    mask = (1 << width) - 1
    table = []
    for byte in range(0x100):
        value = byte << (width - 8)
        for _ in range(8):
            value = ((value << 1) ^ polynomial if value & top else value << 1) & mask
        table.append(value)
    return tuple(table)


_CRC8: Final = _crc_table(0x07, 8)
_CRC16: Final = _crc_table(0x8005, 16)


def _crc8(data: bytes | bytearray | memoryview) -> int:
    value = 0
    for byte in data:
        value = _CRC8[value ^ byte]
    return value


@functools.cache
def _crc16_pairs() -> tuple[int, ...]:
    '''CRC-16 register updates for two bytes at a time, indexed by the register XORed with the two bytes.

       With a 16-bit register, both register bytes are shifted out after two input bytes, so the new register
       depends only on the old register XORed with the two input bytes, taken as a big-endian 16-bit value.'''
    return tuple(((_CRC16[high] << 8) & 0xffff) ^ _CRC16[(_CRC16[high] >> 8) ^ low] for high in range(0x100) for low in range(0x100))


def _crc16(data: bytes | memoryview) -> int:
    pairs = _crc16_pairs()
    value = 0
    count = len(data) // 2
    for word in struct.unpack_from(f'>{count}H', data):
        value = pairs[value ^ word]
    if len(data) % 2:
        value = ((value << 8) & 0xffff) ^ _CRC16[(value >> 8) ^ data[-1]]
    return value


def _utf8_encode(value: int) -> bytes:
    if value < 0x80:
        return bytes((value,))
    extra = 1
    while value >= 1 << (5 * extra + 6):
        extra += 1
    first = ((0xff << (7 - extra)) & 0xff) | (value >> (6 * extra))
    rest = [0x80 | ((value >> (6 * i)) & 0x3f) for i in range(extra - 1, -1, -1)]
    return bytes((first, *rest))


_BLOCK_CODES: Final = frozendict({
    192: 1,
    576: 2,
    1152: 3,
    2304: 4,
    4608: 5,
    256: 8,
    512: 9,
    1024: 10,
    2048: 11,
    4096: 12,
})

# Channel assignments for independent, left/side, side/right and mid/side coding.
_INDEPENDENT: Final = 1
_LEFT_SIDE: Final = 8
_SIDE_RIGHT: Final = 9
_MID_SIDE: Final = 10

_MAX_FIXED_ORDER: Final = 4
_MAX_LPC_ORDER: Final = 8
_LPC_PRECISION: Final = 12
_LANE: Final = 64
_LANE_OFFSET: Final = 1 << 17
_MAX_PARTITION_ORDER: Final = 8
_MAX_RICE_PARAMETER: Final = 30


def block_size(samples: int, limit: int) -> int:
    '''The FLAC block size MAME uses for a hunk of `samples` stereo samples.

       MAME halves the hunk until the block size is at most `limit` samples, which is 2048 for the `flac` codec
       and 2352 for `cdfl`, and declares that block size as both the minimum and maximum in the stream header
       it gives libFLAC. Frames written for CHD files MUST use exactly this block size, other than a shorter
       final frame, or MAME cannot decode them.'''
    size = samples
    while size > limit:
        size //= 2
    return max(size, 1)


def _zigzag(values: Sequence[int]) -> list[int]:
    return [value << 1 if value >= 0 else ((-value) << 1) - 1 for value in values]


def _rice_parameter(total: int, count: int) -> int:
    '''The Rice parameter minimizing the approximate size of `count` codes whose values sum to `total`.

       The approximate size, count * (k + 1) + total / 2**k, is smallest at k = log2(mean * ln 2), and of the
       integers around that, floor(log2(mean)) is never worse than its neighbours.'''
    if count == 0 or total < count:
        return 0
    return min((total // count).bit_length() - 1, _MAX_RICE_PARAMETER)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Residual:
    partition_order: int
    parameters: tuple[int, ...]
    bits: int


def _plan_residual(values: list[int], size: int, order: int) -> _Residual:
    '''Choose the partition order and Rice parameters for the zigzag encoded residual `values`.

       Partition sums are computed once at the finest usable partition order and merged pairwise for coarser
       orders, so every candidate order costs only its parameter estimates.'''
    max_order = 0
    while max_order < _MAX_PARTITION_ORDER and not size % (2 << max_order) and (size >> (max_order + 1)) >= order + 1:
        max_order += 1
    partition = size >> max_order
    bounds = [0, partition - order]
    bounds.extend(range(partition * 2 - order, size - order + 1, partition))
    sums = [sum(values[a:b]) for a, b in zip(bounds, bounds[1:])]
    counts = [b - a for a, b in zip(bounds, bounds[1:])]
    best: _Residual | None = None
    for partition_order in range(max_order, -1, -1):
        parameters = tuple(map(_rice_parameter, sums, counts))
        parameter_bits = 4 if max(parameters) < 15 else 5
        bits = 6 + parameter_bits * len(parameters) + sum(
            count * (parameter + 1) + (total >> parameter) for total, count, parameter in zip(sums, counts, parameters)
        )
        if best is None or bits < best.bits:
            best = _Residual(partition_order=partition_order, parameters=parameters, bits=bits)
        sums = [a + b for a, b in zip(sums[::2], sums[1::2])]
        counts = [a + b for a, b in zip(counts[::2], counts[1::2])]
    assert best is not None
    return best


def _write_residual(out: list[str], values: list[int], size: int, order: int, plan: _Residual) -> None:
    method = 0 if max(plan.parameters) < 15 else 1
    parameter_width = 4 if method == 0 else 5
    out.append(format((method << 4) | plan.partition_order, '06b'))
    partition = size >> plan.partition_order
    start = 0
    for index, parameter in enumerate(plan.parameters):
        end = (index + 1) * partition - order
        out.append(format(parameter, f'0{parameter_width}b'))
        chunk = values[start:end]
        start = end
        if parameter == 0:
            out.extend(['0' * value + '1' for value in chunk])
            continue
        top = 1 << parameter
        mask = top - 1
        if parameter <= 10:
            suffixes = [format(top | low, 'b') for low in range(top)]
            out.extend(['0' * (value >> parameter) + suffixes[value & mask] for value in chunk])
        else:
            out.extend(['0' * (value >> parameter) + format(top | (value & mask), 'b') for value in chunk])


@functools.cache
def _window(size: int) -> tuple[float, ...]:
    '''The Tukey(0.5) window, as libFLAC applies by default before LPC analysis.'''
    taper = size // 4
    if taper < 1:
        return (1.0,) * size
    ramp = [0.5 - 0.5 * math.cos(math.pi * index / taper) for index in range(taper)]
    return (*ramp, *([1.0] * (size - 2 * taper)), *reversed(ramp))


def _pack(values: Iterable[int]) -> int:
    return int.from_bytes(array('Q', values).tobytes(), 'little')


def _lpc_candidates(samples: list[int], max_order: int) -> list[tuple[int, list[float]]]:
    '''LPC coefficients from Levinson-Durbin recursion for each order up to `max_order`.

       Returns (estimated bits, coefficients) pairs, or nothing for silence. The estimate uses the prediction
       error of each order, as libFLAC does when it is not searching exhaustively.'''
    size = len(samples)
    windowed = list(map(mul, samples, _window(size)))
    autoc = [sum(map(mul, windowed, windowed[lag:])) for lag in range(max_order + 1)]
    if autoc[0] <= 0:
        return []
    error = autoc[0]
    coefficients: list[float] = []
    candidates = []
    for order in range(1, max_order + 1):
        reflection = -(autoc[order] + sum(map(mul, coefficients, reversed(autoc[1:order])))) / error
        coefficients = [c + reflection * r for c, r in zip(coefficients, reversed(coefficients), strict=True)] + [reflection]
        # The error cannot go negative except through rounding, which only happens for near perfect prediction.
        error = max(error * (1 - reflection * reflection), 0.0)
        # Bits per residual for a Laplacian distribution with the given variance, plus the warm-up and coefficients.
        variance = error / size * 0.5 * math.log(2) ** 2
        per_sample = max(0.5 * math.log2(variance), 0) if variance > 0 else 0
        candidates.append((int(per_sample * (size - order)) + order * (16 + _LPC_PRECISION), [-c for c in coefficients]))
    return candidates


def _quantize(coefficients: list[float]) -> tuple[list[int], int] | None:
    '''Quantize LPC coefficients to _LPC_PRECISION bits with error feedback, returning them and the shift.'''
    largest = max(map(abs, coefficients))
    if largest <= 0:
        return None
    shift = min(_LPC_PRECISION - 1 - math.frexp(largest)[1], 15)
    if shift < 0:
        return None
    limit = 1 << (_LPC_PRECISION - 1)
    quantized = []
    error = 0.0
    for coefficient in coefficients:
        error += coefficient * (1 << shift)
        value = min(max(round(error), -limit), limit - 1)
        quantized.append(value)
        error -= value
    return quantized, shift


def _lpc_residual(samples: list[int], quantized: list[int], shift: int) -> list[int]:
    '''The residual of an LPC predictor, computed with one big integer multiply per coefficient.

       The samples, offset to be non-negative, are packed into 64-bit lanes of one integer, so a lag is a shift
       and scaling every sample by a coefficient is a single multiplication. Positive and negative coefficients
       are accumulated separately so that no lane ever goes negative or carries into its neighbour.'''
    order = len(quantized)
    size = len(samples)
    packed = _pack([sample + _LANE_OFFSET for sample in samples[:size - 1]])
    positive = negative = 0
    for lag, coefficient in enumerate(quantized, 1):
        if coefficient > 0:
            positive += coefficient * (packed << (_LANE * lag))
        elif coefficient < 0:
            negative -= coefficient * (packed << (_LANE * lag))
    start = order * 8
    end = size * 8
    plus = array('Q', positive.to_bytes(end + start + 8, 'little')[start:end])
    minus = array('Q', negative.to_bytes(end + start + 8, 'little')[start:end])
    bias = _LANE_OFFSET * sum(quantized)
    return [sample - ((a - b - bias) >> shift) for sample, a, b in zip(samples[order:], plus, minus, strict=True)]


def _write_subframe(out: list[str], samples: list[int], width: int) -> int:
    '''Append the smallest of the constant, verbatim, fixed predictor and LPC subframes for `samples`.

       Returns the number of bits appended. The fixed predictor order is chosen by the sum of absolute residuals
       and the LPC order by its estimated size, as libFLAC does, so only one order of each is planned exactly.
       Trying further LPC orders exactly gains under 0.1% on CD audio for a fifth more encoding time.'''
    size = len(samples)
    mask = (1 << width) - 1
    first = samples[0]
    if samples.count(first) == size:
        out.append('00000000' + format(first & mask, f'0{width}b'))
        return 8 + width
    verbatim = 8 + size * width
    residuals: list[int] = samples
    order = 0
    best = sum(map(abs, samples))
    current = samples
    for candidate in range(1, min(_MAX_FIXED_ORDER, size - 1) + 1):
        current = _differences(current)
        total = sum(map(abs, current))
        if total < best:
            best, order, residuals = total, candidate, current
    values = _zigzag(residuals)
    plan = _plan_residual(values, size, order)
    bits = 8 + order * width + plan.bits
    lpc: tuple[int, list[int], int, list[int], _Residual] | None = None
    candidates = _lpc_candidates(samples, min(_MAX_LPC_ORDER, size // 4))
    if candidates:
        _estimate, coefficients = min(candidates, key=lambda candidate: candidate[0])
        quantized = _quantize(coefficients)
        if quantized is not None:
            lpc_order = len(coefficients)
            lpc_values = _zigzag(_lpc_residual(samples, *quantized))
            lpc_plan = _plan_residual(lpc_values, size, lpc_order)
            lpc_bits = 8 + lpc_order * width + 9 + lpc_order * _LPC_PRECISION + lpc_plan.bits
            if lpc_bits < bits:
                bits = lpc_bits
                lpc = (lpc_order, quantized[0], quantized[1], lpc_values, lpc_plan)
    if bits >= verbatim:
        out.append('00000010')
        out.extend([format(sample & mask, f'0{width}b') for sample in samples])
        return verbatim
    if lpc is not None:
        order, quantized_coefficients, shift, values, plan = lpc
        out.append(format(31 + order, '07b') + '0')
        out.extend([format(sample & mask, f'0{width}b') for sample in samples[:order]])
        coefficient_mask = (1 << _LPC_PRECISION) - 1
        out.append(format(_LPC_PRECISION - 1, '04b') + format(shift, '05b'))
        out.extend([format(value & coefficient_mask, f'0{_LPC_PRECISION}b') for value in quantized_coefficients])
    else:
        out.append(format(8 + order, '07b') + '0')
        out.extend([format(sample & mask, f'0{width}b') for sample in samples[:order]])
    _write_residual(out, values, size, order, plan)
    return bits


def _estimate(samples: list[int]) -> int:
    '''Sum of the absolute second order fixed predictor residuals, which tracks the size a channel will encode to.'''
    return sum(map(abs, map(sub, map(sub, samples[2:], samples[1:]), map(sub, samples[1:], samples))))


def _frame_bits(left: list[int], right: list[int]) -> tuple[int, list[str]]:
    '''Choose the stereo decorrelation for a frame and encode its two subframes.

       As in libFLAC, the decorrelation is chosen from residual estimates for each candidate channel, so only the
       two channels that are written are fully encoded.'''
    side = list(map(sub, left, right))
    mid = [(a + b) >> 1 for a, b in zip(left, right)]
    left_cost, right_cost, side_cost, mid_cost = map(_estimate, (left, right, side, mid))
    assignment, first, second = min(
        (left_cost + right_cost, _INDEPENDENT, (left, 16), (right, 16)),
        (left_cost + side_cost, _LEFT_SIDE, (left, 16), (side, 17)),
        (side_cost + right_cost, _SIDE_RIGHT, (side, 17), (right, 16)),
        (mid_cost + side_cost, _MID_SIDE, (mid, 16), (side, 17)),
        key=lambda choice: choice[0],
    )[1:]
    out: list[str] = []
    _write_subframe(out, *first)
    _write_subframe(out, *second)
    return assignment, out


def encode(data: bytes, *, big_endian: bool, block_limit: int = 2048) -> bytes:
    '''Encode 16-bit stereo PCM `data` as bare FLAC frames, as stored in CHD hunks.

       Frames use the block size MAME uses for the hunk, as given by block_size() with `block_limit`, so MAME
       and chdman can decode them. Each frame picks its stereo decorrelation from residual estimates, and each
       subframe the smallest of the constant, verbatim, fixed predictor and LPC encodings, with the Rice
       partitioning chosen per subframe. On CD audio the output is within about 2% of the size chdman produces.'''
    if len(data) % 4:
        raise ValueError('FLAC PCM data must be a whole number of 16-bit stereo samples')
    if not data:
        return b''
    samples = array('h', data)
    if big_endian != (sys.byteorder == 'big'):
        samples.byteswap()
    total = len(samples) // 2
    size = block_size(total, block_limit)
    out = bytearray()
    for number, start in enumerate(range(0, total, size)):
        count = min(size, total - start)
        if count in _BLOCK_CODES:
            size_code = _BLOCK_CODES[count]
            size_extra = b''
        elif count <= 256:
            size_code = 6
            size_extra = bytes((count - 1,))
        else:
            size_code = 7
            size_extra = struct.pack('>H', count - 1)
        left = samples[start * 2:(start + count) * 2:2].tolist()
        right = samples[start * 2 + 1:(start + count) * 2:2].tolist()
        assignment, pieces = _frame_bits(left, right)
        header = struct.pack('>HBB', 0xfff8, (size_code << 4) | 9, (assignment << 4) | (4 << 1)) + _utf8_encode(number) + size_extra
        frame = bytearray(header)
        frame.append(_crc8(frame))
        text = ''.join(pieces)
        length = (len(text) + 7) >> 3
        frame += int(text.ljust(length * 8, '0'), 2).to_bytes(length, 'big')
        frame += struct.pack('>H', _crc16(memoryview(frame)))
        out += frame
    return bytes(out)
