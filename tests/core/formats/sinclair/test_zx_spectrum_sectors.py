# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for TeleDisk sectors and UDI tracks based on the format references.'''

from io import BytesIO
from struct import pack
from zlib import compress

import pytest

lazy from frit.core.formats.sinclair.zx_spectrum import _mfm_sectors, _mount, _td0_sector, td0, udi
lazy from frit.core.rom.fs.filesystem import _Extent


@pytest.mark.parametrize(('encoded', 'decoded'), (
    (b'\x00' + b'DATA' * 32, b'DATA' * 32),
    (b'\x01\x40\x00AB', b'AB' * 64),
    (b'\x02\x00\x04DATA\x02\x1fABCD', b'DATA' + b'ABCD' * 31),
))
def test_td0_sector(encoded: bytes, decoded: bytes) -> None:
    '''Decode raw, repeated word and mixed literal and repeated pattern sectors.'''
    assert _td0_sector(encoded, 128) == decoded


@pytest.mark.parametrize(('encoded', 'message'), (
    (b'\x00short', 'Wrong TeleDisk sector length'),
    (b'\x01\x3f\x00AB', 'Invalid TeleDisk repeated sector'),
    (b'\x02\x00', 'Truncated TeleDisk sector run'),
    (b'\x02\x0e\x01', 'Invalid TeleDisk pattern size'),
    (b'\x02\x02\x01ABC', 'Invalid TeleDisk sector run'),
    (b'\x02\x01\x41AB', 'Invalid TeleDisk sector run'),
    (b'\x03', 'Unsupported TeleDisk sector encoding'),
))
def test_td0_invalid_sector(encoded: bytes, message: str) -> None:
    '''Reject invalid sector encodings before returning incomplete or oversized data.'''
    with pytest.raises(ValueError, match=message):
        _td0_sector(encoded, 128)


@pytest.mark.parametrize(('track_type', 'body', 'message'), (
    (1, compress(bytes(9)), 'Unsupported UDI track encoding'),
    (0, b'not zlib', 'Invalid UDI compressed track'),
    (0, compress(bytes(8)), 'Wrong UDI decompressed track length'),
    (0, compress(bytes(10)), 'Wrong UDI decompressed track length'),
    (0, compress(bytes(9))[:-1], 'Wrong UDI decompressed track length'),
))
def test_udi_rejects_unusable_compressed_track(track_type: int, body: bytes, message: str) -> None:
    # UDI 1.1 compressed track containing eight data bytes and one clock-mask byte.
    track = pack('<BHBH', 0xf0, len(body) - 1, track_type, 8) + body
    header = pack('<4sIBBBBI', b'UDI!', 16 + len(track), 1, 0, 0, 0, 0)
    with pytest.raises(ValueError, match=message):
        udi(BytesIO(header + track))


def test_mount_edge_cases() -> None:
    # Unsupported floppy geometry (cylinders > 86)
    with pytest.raises(ValueError, match='Unsupported floppy geometry'):
        _mount(BytesIO(b''), {(86, 0, 1): _Extent(start=0, size=256)})

    # Missing sector in 16-sector layout -> skipped -> no recognized filesystem
    with pytest.raises(ValueError, match='No recognized filesystem'):
        _mount(BytesIO(bytes(256)), {(0, 0, 1): _Extent(start=0, size=256)})

    # Complete 18-sector 256-byte track with invalid Opus data -> calls fs.opus(fallback=False), catches ValueError
    opus_sectors = {(0, 0, n): _Extent(start=0, size=256) for n in range(1, 19)}
    with pytest.raises(ValueError, match='No recognized filesystem'):
        _mount(BytesIO(bytes(256)), opus_sectors)


def test_td0_edge_cases() -> None:
    # Unsupported compression / volume
    with pytest.raises(ValueError, match='Unsupported TeleDisk compression or volume'):
        td0(BytesIO(b'td\x00' + bytes(9)))

    # Comment block (header[7] & 0x80) + skipped records (record[3] > 6, record[4] & 2) -> no readable sectors
    header = bytearray(12)
    header[:2] = b'TD'
    header[7] = 0x80  # has comment
    comment = pack('<HH6B', 0, 4, 0, 0, 0, 0, 0, 0) + b'note'
    # Track with 2 sectors:
    # 1. record[3] = 7 (> 6) -> skipped before reading length
    # 2. record[4] = 2 (CRC error flag) -> skipped after reading length
    track = (
        bytes([2, 0, 0, 0])
        + bytes([0, 0, 1, 7, 0, 0])
        + bytes([0, 0, 2, 0, 2, 0]) + pack('<H', 2) + b'\x00\x00'
        + bytes([255])
    )
    with pytest.raises(ValueError, match='No readable sectors'):
        td0(BytesIO(bytes(header) + comment + track))


def test_mfm_sectors_edge_cases() -> None:
    # Sync without clock bits set -> skipped; sync with clock bits and unknown tag 0xaa -> skipped
    track = b'\xa1\xa1\xa1\xfe' + bytes(6) + b'\xa1\xa1\xa1\xaa'
    # Clock bits: 0 for bytes 0..9, 1 for bytes 10, 11, 12 (0x04 | 0x08 | 0x10 = 0x1c in byte 1)
    clocks = bytes([0x00, 0x1c])
    assert list(_mfm_sectors(track, clocks)) == []
