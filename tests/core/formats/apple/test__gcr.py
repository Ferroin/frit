# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for 6-and-2 GCR track decoding, using the encoding documented in helpers.py.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.apple._gcr',
    'pytest',
    'tests.core.formats.apple.helpers',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.apple._gcr import bits_to_nibbles, decode_data_field, decode_disk, decode_track

from .helpers import SECTOR, TRACK, address_field, encode_sector, encode_track, to_bits

if TYPE_CHECKING:
    from typing import Final


def _image(tracks: int = 2) -> bytes:
    return b''.join(bytes([(track * 16 + sector) & 0xff]) * SECTOR for track in range(tracks) for sector in range(16))


def test_data_field_round_trip() -> None:
    '''Every byte value MUST survive 6-and-2 encoding and decoding.'''
    data = bytes(range(0x100))
    assert decode_data_field(encode_sector(data)) == data


@pytest.mark.parametrize('mutate', (
    lambda d: d[:-1],
    lambda d: b'\x00' + d[1:],
    lambda d: d[:-1] + (b'\x96' if d[-1] != 0x96 else b'\x97'),
))
def test_data_field_invalid(mutate: object) -> None:
    '''Short fields, invalid nibbles, and bad checksums MUST be rejected.'''
    assert callable(mutate)
    assert decode_data_field(mutate(encode_sector(bytes(range(0x100))))) is None


def test_track_interleave() -> None:
    '''Physical sectors MUST be placed at their DOS 3.3 logical sector numbers.'''
    image = _image()
    sectors = decode_track(encode_track(image, 1), 1)
    assert sorted(sectors) == list(range(16))
    assert all(sectors[s] == image[TRACK + s * SECTOR:TRACK + (s + 1) * SECTOR] for s in range(16))


def test_track_wraps() -> None:
    '''Sectors split across the end of the track MUST be decoded.'''
    image = _image()
    nibbles = encode_track(image, 0)
    rotated = nibbles[0x200:] + nibbles[:0x200]
    assert len(decode_track(rotated, 0)) == 16


def test_track_ignores_bad_address_fields() -> None:
    '''Address fields with bad checksums, the wrong track, or out-of-range sectors MUST be ignored.'''
    field = encode_sector(bytes(SECTOR))
    nibbles = b''.join(
        address + b'\xff' * 4 + b'\xd5\xaa\xad' + field
        for address in (address_field(254, 0, 0, checksum=1), address_field(254, 1, 0), address_field(254, 0, 16))
    )
    assert decode_track(nibbles + b'\xff' * 0x20, 0) == {}


def test_track_without_data_field() -> None:
    '''Address fields without a nearby data field MUST be ignored.'''
    assert decode_track(address_field(254, 0, 0) + b'\xff' * 0x80, 0) == {}


def test_track_truncated_address() -> None:
    '''A truncated address field at the end of a track MUST be ignored.'''
    assert decode_track(b'\xd5\xaa\x96\xff', 0) == {}


def test_track_bad_data_field() -> None:
    '''Sectors whose data fields fail to decode MUST be ignored.'''
    assert decode_track(address_field(254, 0, 0) + b'\xd5\xaa\xad' + bytes(0x157), 0) == {}


def test_disk_missing_sectors() -> None:
    '''Undecodable sectors MUST be counted and filled with zeros.'''
    image = _image()
    tracks = (encode_track(image, 0, skip=frozenset({3})), None)
    decoded = decode_disk(tracks)
    assert decoded is not None
    data, missing = decoded
    assert missing == 17
    assert data[3 * SECTOR:4 * SECTOR] == bytes(SECTOR)
    assert data[:SECTOR] == image[:SECTOR]


def test_disk_nothing_decoded() -> None:
    '''Disks with no decodable sector MUST be rejected.'''
    assert decode_disk((b'\xff' * 0x100, None)) is None


def test_bits_to_nibbles() -> None:
    '''Self-sync bytes and nibbles MUST be read from bit streams, including across the end of the stream.'''
    nibbles = b'\xff\xff\xd5\xaa\x96\xab\xcd'
    data, count = to_bits(nibbles)
    assert bits_to_nibbles(data, count).endswith(b'\xd5\xaa\x96\xab\xcd')
    rotated = int.from_bytes(data, 'big') >> (len(data) * 8 - count)
    rotated = ((rotated << 5) | (rotated >> (count - 5))) & ((1 << count) - 1)
    rotated_data = (rotated << (len(data) * 8 - count)).to_bytes(len(data), 'big')
    assert b'\xd5\xaa\x96\xab\xcd' in bits_to_nibbles(rotated_data, count)


def test_bits_to_nibbles_empty() -> None:
    '''Empty bit streams MUST produce no nibbles.'''
    assert bits_to_nibbles(b'', 0) == b''
