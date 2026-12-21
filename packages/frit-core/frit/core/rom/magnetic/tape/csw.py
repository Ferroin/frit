# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared Compressed Square Wave (CSW) cassette header and pulse-stream helpers.'''

import re
import struct

from functools import reduce
from operator import xor
from typing import TYPE_CHECKING, cast
lazy import zlib

from ...header.core import FixedHeader
from ...header.data import HeaderDataMeta
from ...header.exceptions import BadHeader
from ...header.fields import FieldType, HeaderFieldMeta
from ....util import le_int, read_bounded, skip_bounded
lazy from ....util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...header.core import BaseHeader
    from ....types.file import ROBinary
    from ....types.info import InfoDict

#: 23-byte Compressed Square Wave file signature.
CSW_MAGIC: Final = b'Compressed Square Wave\x1a'

#: Minimum size in bytes of a valid CSW file header (version 1.01).
CSW_HEADER_MIN_SIZE: Final = 0x20

#: Size in bytes of the fixed portion of a CSW v2 header before any extension bytes.
CSW_V2_HEADER_SIZE: Final = 0x34

#: Default cap on encoded or decompressed pulse bytes inspected during format detection.
CSW_INSPECT_LIMIT: Final = 262_144

#: Maximum decompressed pulse bytes read when decoding an entire CSW stream.
CSW_DECODE_LIMIT: Final = 16 * 1024 * 1024

_CSW_PREFIX_SIZE: Final = 0x19
_CSW_V1_BODY_STRUCT: Final = struct.Struct('<HBB3x')
_CSW_V2_BODY_STRUCT: Final = struct.Struct('<IIBBB16x')


def decode_csw_pulses(raw: bytes) -> tuple[int, ...]:
    '''Decode CSW RLE pulse durations (in samples) from raw RLE-encoded bytes.'''
    pulses: list[int] = []
    pos = 0
    limit = len(raw)
    while pos < limit:
        value = raw[pos]
        pos += 1
        if value:
            pulses.append(value)
        elif pos + 4 <= limit:
            pulses.append(int.from_bytes(raw[pos:pos + 4], 'little'))
            pos += 4
        else:
            break
    return tuple(pulses)


def read_csw_pulses(
    source: ROBinary,
    data_offset: int,
    encoded_bytes: int,
    compression: int,
    *,
    limit: int | None = CSW_INSPECT_LIMIT,
) -> tuple[int, ...] | None:
    '''Read and decode pulse durations from a CSW file.

       Returns ``None`` if a Z-RLE stream is malformed.'''
    read_len = encoded_bytes if limit is None else min(encoded_bytes, limit)
    with stream_lock(source):
        source.seek(data_offset)
        raw = source.read(read_len)
    if compression == 2:
        decomp_limit = CSW_DECODE_LIMIT if limit is None else limit
        try:
            raw = zlib.decompressobj().decompress(raw, decomp_limit)
        except zlib.error:
            return None
    return decode_csw_pulses(raw)


def _csw_version(header: BaseHeader) -> str:
    return cast(CSWHeader, header).version


def _csw_sample_rate(header: BaseHeader) -> int:
    return cast(CSWHeader, header).sample_rate


def _csw_compression(header: BaseHeader) -> str:
    return cast(CSWHeader, header).compression_name


def _csw_initial_high(header: BaseHeader) -> bool:
    return cast(CSWHeader, header).initial_high


class CSWHeader(
    FixedHeader,
    name='Compressed Square Wave header',
    regex=re.compile(re.escape(CSW_MAGIC) + rb'..', re.DOTALL),
    fields=(HeaderFieldMeta(name='CSW prefix', type=FieldType.FIXED_STRING, size=_CSW_PREFIX_SIZE),),
    data=(
        HeaderDataMeta(name='Version', parser=_csw_version),
        HeaderDataMeta(name='Sample Rate', parser=_csw_sample_rate),
        HeaderDataMeta(name='Compression', parser=_csw_compression),
        HeaderDataMeta(name='Initial High', parser=_csw_initial_high),
    ),
):
    '''Validated CSW v1 or v2 cassette image header.'''
    __slots__ = (
        '_version',
        '_sample_rate',
        '_compression',
        '_initial_high',
        '_pulse_count',
        '_data_offset',
        '_encoded_bytes',
    )

    @property
    def version(self: Self) -> str:
        '''CSW format version string (for example ``'1.1'`` or ``'2.0'``).'''
        return self._version

    @property
    def sample_rate(self: Self) -> int:
        '''Sample rate in Hz.'''
        return self._sample_rate

    @property
    def compression(self: Self) -> int:
        '''Numeric CSW compression type (1 for RLE, 2 for Z-RLE).'''
        return self._compression

    @property
    def compression_name(self: Self) -> str:
        '''Human-readable CSW compression name (``'RLE'`` or ``'Z-RLE'``).'''
        return 'RLE' if self._compression == 1 else 'Z-RLE'

    @property
    def initial_high(self: Self) -> bool:
        '''Whether the initial signal polarity is high.'''
        return self._initial_high

    @property
    def pulse_count(self: Self) -> int | None:
        '''Total pulse count recorded in v2 headers, or ``None`` for v1.'''
        return self._pulse_count

    @property
    def data_offset(self: Self) -> int:
        '''Byte offset where the encoded pulse stream begins.'''
        return self._data_offset

    @property
    def encoded_bytes(self: Self) -> int:
        '''Number of encoded pulse bytes remaining in the file.'''
        return self._encoded_bytes

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
            raw_prefix = cast(bytes, self.fields['CSW prefix'])
            major = int(raw_prefix[0x17])
            minor = int(raw_prefix[0x18])
            file.seek(_CSW_PREFIX_SIZE)
            if major == 1:
                body = file.read(_CSW_V1_BODY_STRUCT.size)
                if len(body) < _CSW_V1_BODY_STRUCT.size:
                    raise BadHeader('Truncated CSW v1 header')
                sample_rate, compression, flags = _CSW_V1_BODY_STRUCT.unpack(body)
                if compression != 1:
                    raise BadHeader('Unsupported CSW v1 compression')
                pulse_count: int | None = None
                data_offset = CSW_HEADER_MIN_SIZE
            elif major == 2:
                body = file.read(_CSW_V2_BODY_STRUCT.size)
                if len(body) < _CSW_V2_BODY_STRUCT.size:
                    raise BadHeader('Truncated CSW v2 header')
                sample_rate, raw_pulses, compression, flags, ext_len = _CSW_V2_BODY_STRUCT.unpack(body)
                pulse_count = int(raw_pulses)
                data_offset = CSW_V2_HEADER_SIZE + int(ext_len)
                if data_offset > total:
                    raise BadHeader('Truncated CSW v2 header extension')
            else:
                raise BadHeader('Unsupported CSW version')
        if not sample_rate or compression not in (1, 2):
            raise BadHeader('Invalid CSW sample rate or compression')
        self._version = f'{major}.{minor}'
        self._sample_rate = int(sample_rate)
        self._compression = int(compression)
        self._initial_high = bool(flags & 1)
        self._pulse_count = pulse_count
        self._data_offset = data_offset
        self._encoded_bytes = total - data_offset


def _has_spectrum_csw_block(pulses: tuple[int, ...], sample_rate: int) -> bool:
    '''Report whether a CSW pulse stream contains a standard ZX Spectrum ROM tape block.'''
    scale = 3_500_000 / sample_rate
    total = len(pulses)
    pos = 0
    while pos < total:
        pilot_start = pos
        while pos < total and 1500 <= pulses[pos] * scale <= 2900:
            pos += 1
        if pos - pilot_start < 64 or pos + 2 > total:
            pos = max(pos, pilot_start + 1)
            continue
        if not (400 <= pulses[pos] * scale <= 1100 and 400 <= pulses[pos + 1] * scale <= 1100):
            continue
        pos += 2
        block = bytearray()
        byte = 0
        bits = 0
        while pos + 1 < total:
            first = pulses[pos] * scale
            second = pulses[pos + 1] * scale
            if 500 <= first <= 1280 and 500 <= second <= 1280:
                bit = 0
            elif 1280 < first <= 2400 and 1280 < second <= 2400:
                bit = 1
            else:
                break
            byte = (byte << 1) | bit
            bits += 1
            if bits == 8:
                block.append(byte)
                byte = 0
                bits = 0
            pos += 2
        if len(block) == 19 and block[0] == 0 and block[1] <= 3 and not reduce(xor, block, 0):
            return True
        if len(block) >= 3 and block[0] == 0xff and not reduce(xor, block, 0):
            return True
    return False


def read_csw(source: ROBinary, size: int) -> tuple[InfoDict, int, tuple[int, ...]]:
    '''Read CSW v1/v2 metadata, the sample rate, and the pulse lengths in samples from the start of the pulse stream.

       The pulse lengths are empty if Z-RLE data cannot be decompressed.'''
    if read_bounded(source, len(CSW_MAGIC)) != CSW_MAGIC:
        raise ValueError('Missing CSW signature')
    major, minor = read_bounded(source, 2)
    metadata: InfoDict = {'version': f'{major}.{minor}'}
    if major == 1:
        header = read_bounded(source, 7)
        sample_rate = le_int(header, 0)
        compression = header[2]
        flags = header[3]
        if compression != 1:
            raise ValueError('Unsupported CSW v1 compression')
    elif major == 2:
        header = read_bounded(source, 27)
        sample_rate = le_int(header, 0, 4)
        metadata['pulse_count'] = le_int(header, 4, 4)
        compression = header[8]
        flags = header[9]
        skip_bounded(source, header[10], size)
    else:
        raise ValueError('Unsupported CSW version')
    if not sample_rate or compression not in (1, 2):
        raise ValueError('Invalid CSW sample rate or compression')
    encoded_bytes = size - source.tell()
    info = metadata | {
        'sample_rate': sample_rate,
        'compression': 'RLE' if compression == 1 else 'Z-RLE',
        'initial_high': bool(flags & 1),
        'encoded_bytes': encoded_bytes,
    }
    pulses = read_csw_pulses(source, source.tell(), encoded_bytes, compression, limit=CSW_INSPECT_LIMIT)
    return info, sample_rate, () if pulses is None else pulses


def inspect_csw(source: ROBinary, size: int) -> tuple[InfoDict, bool]:
    '''Read CSW v1/v2 metadata and report whether the pulse stream holds a ZX Spectrum tape block.'''
    info, sample_rate, pulses = read_csw(source, size)
    return info, _has_spectrum_csw_block(pulses, sample_rate)


def csw(source: ROBinary, size: int) -> InfoDict:
    '''Read CSW v1 RLE or v2 RLE/Z-RLE pulse metadata.'''
    return inspect_csw(source, size)[0]
