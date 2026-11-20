# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Minimal FLAC frame decoder for CHD hunks, and helpers shared by other FLAC backends.

   CHD stores bare FLAC frames without a stream header. MAME synthesizes a
   STREAMINFO block describing 16-bit stereo audio at 44.1 kHz, so frame
   headers that defer the sample size or sample rate to STREAMINFO use those
   values. Only the subset of FLAC (RFC 9639) needed to decode such frames is
   implemented: every subframe type, both Rice residual coding methods, and
   all stereo decorrelation modes. Frame CRCs are not verified, as the CHD
   hunk checksums already cover the decoded data.

   `STREAMINFO` and `STREAM_HEADER` provide the synthesized stream header for
   decoders that require one. `locate_end()` finds where the FLAC frames of a
   hunk end, for decoders that cannot report how much input they consumed.
'''

import functools
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import sys

lazy from array import array

lazy from ._bitstream import BitReader

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final

# STREAMINFO: block sizes 16-65535, unknown frame sizes, 44.1 kHz, 2 channels, 16 bits, unknown length and MD5.
STREAMINFO: Final = struct.pack('>HH', 16, 0xffff) + bytes(6) + ((44_100 << 44) | (1 << 41) | (15 << 36)).to_bytes(8, 'big') + bytes(16)
STREAM_HEADER: Final = b'fLaC' + bytes((0x80, 0, 0, len(STREAMINFO))) + STREAMINFO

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
    header = _header(bits)
    block_size, sample_size, channels = header.block_size, header.sample_size, header.channels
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


def decode(data: bytes, samples: int, *, big_endian: bool, trailer: Callable[[bytes], bool] | None = None) -> tuple[bytes, int]:
    '''Decode `samples` interleaved 16-bit stereo sample pairs.

       Returns the decoded PCM data in the requested byte order and the
       number of bytes of `data` consumed by the frames that were decoded.
       `trailer` is accepted for compatibility with other backends and is
       unused, since this decoder tracks its position exactly.'''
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


def _crc8(data: bytes | memoryview) -> int:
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


def _is_frame_start(data: bytes, offset: int, number: int) -> bool:
    '''Whether a valid frame header with the expected frame or sample number starts at `offset`.'''
    bits = BitReader(data, offset)
    try:
        header = _header(bits)
    except ValueError:
        return False
    end = bits.position >> 3
    return not bits.overflowed and header.number == number and _crc8(memoryview(data)[offset:end]) == 0


def locate_end(data: bytes, block_sizes: Sequence[int], trailer: Callable[[bytes], bool]) -> int:
    '''Find the offset just past the frames with the given block sizes.

       Each following frame is found by its sync code, header CRC-8, and its
       frame number (or sample number for variable block size streams). The
       end of the final frame is the last offset whose remaining bytes are
       accepted by `trailer` and at which the frame's CRC-16 verifies.'''
    start = 0
    position = 0
    for index, size in enumerate(block_sizes[:-1], 1):
        position += size
        candidate = start + 1
        while True:
            candidate = data.find(b'\xff', candidate)
            if candidate < 0:
                raise ValueError('Unable to locate FLAC frame boundaries')
            if data[candidate + 1:candidate + 2] in (b'\xf8', b'\xf9'):
                variable = bool(data[candidate + 1] & 1)
                if _is_frame_start(data, candidate, position if variable else index):
                    break
            candidate += 1
        start = candidate
    view = memoryview(data)
    for end in range(len(data), start, -1):
        if trailer(data[end:]) and _crc16(view[start:end]) == 0:
            return end
    raise ValueError('Unable to locate the end of the FLAC data')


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


def encode(data: bytes, *, big_endian: bool) -> bytes:
    '''Encode 16-bit stereo PCM `data` as bare FLAC frames in pure Python.'''
    if len(data) % 4:
        raise ValueError('FLAC PCM data must be a whole number of 16-bit stereo samples')
    if not data:
        return b''
    order = '>' if big_endian else '<'
    samples = array('h', data)
    if (order == '>') != (sys.byteorder == 'big'):
        samples.byteswap()
    total = len(samples) // 2
    out = bytearray()
    frame_num = 0
    for start in range(0, total, 4608):
        count = min(4608, total - start)
        if count in _BLOCK_CODES:
            size_code = _BLOCK_CODES[count]
            size_extra = b''
        elif count <= 256:
            size_code = 6
            size_extra = bytes((count - 1,))
        else:
            size_code = 7
            size_extra = struct.pack('>H', count - 1)
        header = (
            struct.pack('>HBB', 0xfff8, (size_code << 4) | 9, (1 << 4) | (4 << 1))
            + _utf8_encode(frame_num)
            + size_extra
        )
        header += bytes((_crc8(header),))
        frame = bytearray(header)
        left = samples[start * 2:(start + count) * 2:2]
        right = samples[start * 2 + 1:(start + count) * 2:2]
        # Subframe header: 1 bit pad (0), 6 bits kind (0=constant, 1=verbatim), 1 bit wasted (0).
        # Both kinds are byte-aligned!
        for channel in (left, right):
            first = channel[0]
            if all(s == first for s in channel):
                frame.append(0x00)
                frame.extend(struct.pack('>h', first))
            else:
                frame.append(0x02)
                if sys.byteorder != 'big':
                    be = array('h', channel)
                    be.byteswap()
                    frame.extend(be.tobytes())
                else:
                    frame.extend(channel.tobytes())
        frame.extend(struct.pack('>H', _crc16(memoryview(frame))))
        out.extend(frame)
        frame_num += 1
    return bytes(out)
