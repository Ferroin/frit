# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared Compressed Square Wave (CSW) helpers.'''

import struct
import zlib

from io import BytesIO

import pytest

from frit.core.rom.header.exceptions import BadHeader
from frit.core.rom.magnetic.tape.csw import CSW_HEADER_MIN_SIZE, CSW_MAGIC, CSW_V2_HEADER_SIZE, CSWHeader, csw, decode_csw_pulses, read_csw_pulses


def _csw_v1(
    sample_rate: int = 44_100,
    compression: int = 1,
    flags: int = 0,
    payload: bytes = b'\x10\x20',
) -> bytes:
    return CSW_MAGIC + struct.pack('<BBHBB3x', 1, 1, sample_rate, compression, flags) + payload


def _csw_v2(
    sample_rate: int = 44_100,
    pulse_count: int = 2,
    compression: int = 1,
    flags: int = 1,
    ext: bytes = b'',
    payload: bytes = b'\x10\x20',
) -> bytes:
    header = CSW_MAGIC + struct.pack('<BBIIBBB16s', 2, 0, sample_rate, pulse_count, compression, flags, len(ext), b'frit-test'.ljust(16, b'\x00'))
    return header + ext + payload


def test_decode_csw_pulses_short_long_and_truncated() -> None:
    raw = bytes((0x05, 0x00)) + struct.pack('<I', 0x0001_0203) + bytes((0x07, 0x00, 0x01))
    assert decode_csw_pulses(raw) == (5, 0x0001_0203, 7)


def test_csw_header_v1_valid() -> None:
    data = _csw_v1(sample_rate=44_100, compression=1, flags=1, payload=b'\x0a\x0b\x0c')
    header = CSWHeader(BytesIO(data))
    assert header.version == '1.1'
    assert header.sample_rate == 44_100
    assert header.compression == 1
    assert header.compression_name == 'RLE'
    assert header.initial_high is True
    assert header.pulse_count is None
    assert header.data_offset == CSW_HEADER_MIN_SIZE
    assert header.encoded_bytes == 3
    assert header.info['data'] == {
        'Version': {'value': '1.1'},
        'Sample Rate': {'value': 44_100},
        'Compression': {'value': 'RLE'},
        'Initial High': {'value': True},
    }


def test_csw_header_v2_zrle_with_extension() -> None:
    compressed = zlib.compress(b'\x12\x34')
    data = _csw_v2(sample_rate=48_000, pulse_count=2, compression=2, flags=0, ext=b'EXT!', payload=compressed)
    stream = BytesIO(data)
    header = CSWHeader(stream)
    assert header.version == '2.0'
    assert header.sample_rate == 48_000
    assert header.compression == 2
    assert header.compression_name == 'Z-RLE'
    assert header.initial_high is False
    assert header.pulse_count == 2
    assert header.data_offset == CSW_V2_HEADER_SIZE + 4
    assert header.encoded_bytes == len(compressed)
    assert read_csw_pulses(stream, header.data_offset, header.encoded_bytes, header.compression) == (0x12, 0x34)
    assert read_csw_pulses(stream, header.data_offset, header.encoded_bytes, header.compression, limit=None) == (0x12, 0x34)


def test_read_csw_pulses_rle_and_bad_zrle() -> None:
    stream = BytesIO(_csw_v1(payload=b'\x04\x08'))
    assert read_csw_pulses(stream, CSW_HEADER_MIN_SIZE, 2, 1, limit=None) == (4, 8)

    bad_stream = BytesIO(_csw_v2(compression=2, payload=b'\xff\xff\xff'))
    assert read_csw_pulses(bad_stream, CSW_V2_HEADER_SIZE, 3, 2) is None


@pytest.mark.parametrize(
    'payload',
    [
        CSW_MAGIC + b'\x01\x01\x00\x00',  # truncated v1 body
        _csw_v1(compression=2),  # unsupported v1 compression
        _csw_v1(sample_rate=0),  # zero sample rate
        CSW_MAGIC + b'\x02\x00\x00\x00',  # truncated v2 body
        CSW_MAGIC + struct.pack('<BBIIBBB16s', 2, 0, 44_100, 1, 1, 0, 10, b'') + b'short',  # truncated v2 ext
        _csw_v2(compression=3),  # unsupported v2 compression
        _csw_v2(sample_rate=0),  # zero v2 sample rate
        CSW_MAGIC + struct.pack('<BBHBB3x', 3, 0, 44_100, 1, 0),  # unsupported major version
    ],
)
def test_csw_header_rejects_invalid_headers(payload: bytes) -> None:
    with pytest.raises(BadHeader):
        CSWHeader(BytesIO(payload))


def test_csw_metadata_rejects_missing_signature() -> None:
    with pytest.raises(ValueError, match='Missing CSW signature'):
        csw(BytesIO(b'X' * 23), 23)
