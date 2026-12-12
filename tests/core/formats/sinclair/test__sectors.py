# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for TeleDisk sectors and UDI tracks based on the format references.'''

from io import BytesIO
from struct import pack
from zlib import compress

import pytest

lazy from frit.core.formats.sinclair._sectors import _td0_sector, udi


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
