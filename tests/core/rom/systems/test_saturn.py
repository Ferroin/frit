# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared Saturn disc identification.'''

import pytest

from frit.core.rom.systems.saturn import libretro_serial
from tests.core.formats.sega.conftest import SaturnSystemID, raw_sector, saturn_boot_sector


def _scan(fields: SaturnSystemID) -> bytes:
    '''The start of a raw track 1 with the given system ID, as RetroArch reads it.'''
    return raw_sector(0, saturn_boot_sector(fields))


@pytest.mark.parametrize('product_number, areas, name, expected', (
    (b'T-99901G', b'U', 'Game', 'T-99901G'),
    (b'T-99901G', b'J', 'Game (Disc 2)', 'T-99901G-1'),
    (b'T-99901G', b'X', 'Game (Disc 2)', 'T-99901G'),
    (b'MK-81019', b'UT', 'Game (Disc 2)', '81019-1'),
    (b'MK-081019', b'B', 'Game', '81019'),
    (b'MK-000', b'K', 'Game', '0'),
    (b'MK-', b'A', 'Game', ''),
    (b'MK-81019', b'J', 'Game', 'MK-81019'),
    (b'GS-9099', b'T', 'Game', 'GS-9099'),
    (b'MK-81019', b'E', 'Game (Disc 3)', 'MK-81019-50-2'),
    (b'MK-810150', b'E', 'Game', 'MK-8101-50'),
    (b'T-12345-5', b'EU', 'Game', 'T-12345-50'),
    (b'A50', b'E', 'Game', 'A50-50'),
    (b'50', b'E', 'Game', '50-50'),
    (b'A', b'E', 'Game (Disc 2)', 'A'),
))
def test_libretro_serial(product_number: bytes, areas: bytes, name: str, expected: str) -> None:
    '''detect_sat_game() reads 9 bytes of the product number from offset 0x30 and the first area symbol from 0x50.'''
    data = _scan(SaturnSystemID(product_number=product_number, area_symbols=areas))

    assert libretro_serial(data, name) == expected


def test_libretro_serial_raw_bytes() -> None:
    '''The product number is read as a C string, discs whose product number starts with a space or NUL byte are not
       identified by serial number, and only space, tab, and line breaks count as trailing whitespace.'''
    data = bytearray(_scan(SaturnSystemID()))
    data[0x30:0x39] = b'T-12\0XXXX'
    assert libretro_serial(bytes(data), 'Game') == 'T-12'
    data[0x30:0x39] = b'\fT-12\v\t\r '
    assert libretro_serial(bytes(data), 'Game') == 'T-12\v'

    for start in (b' ', b'\0'):
        data[0x30:0x39] = start + b'T-123456'
        assert libretro_serial(bytes(data), 'Game') is None


def test_libretro_serial_requires_magic() -> None:
    data = _scan(SaturnSystemID())

    assert libretro_serial(saturn_boot_sector(), 'Game') is None
    assert libretro_serial(data[:0x50], 'Game') is None
    assert libretro_serial(b'', 'Game') is None
