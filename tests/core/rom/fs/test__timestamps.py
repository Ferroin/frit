# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Timestamp cases derived from fatgen103, ECMA-119 9.1.5, ECMA-167 1/7.3, and ProDOS appendix B.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.core.rom.fs._timestamps', 'pytest', 'typing')

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.fs._timestamps import cpm_timestamp, fat_timestamps, iso_timestamp, prodos_timestamps, udf_timestamp

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('fine, expected', ((0, '2024-02-29T12:34:56'), (199, '2024-02-29T12:34:57.990000'), (200, None)))
def test_fat(fine: int, expected: str | None) -> None:
    '''FAT MUST retain two-second clock values, creation fractions, and access date precision.'''
    entry = bytearray(0x20)
    day = ((2024 - 1980) << 9) | (2 << 5) | 29
    clock = (12 << 11) | (34 << 5) | 28
    entry[0xd] = fine
    for offset in (0x10, 0x12, 0x18):
        entry[offset:offset + 2] = day.to_bytes(2, 'little')
    for offset in (0xe, 0x16):
        entry[offset:offset + 2] = clock.to_bytes(2, 'little')
    data = fat_timestamps(bytes(entry))
    assert data.get('created') == expected
    assert data['modified'] == '2024-02-29T12:34:56'
    assert data['accessed'] == '2024-02-29'
    assert fat_timestamps(bytes(0x20)) == {}


@pytest.mark.parametrize('offset, suffix', ((-48, '-12:00'), (0, '+00:00'), (52, '+13:00'), (53, None), (-49, None)))
def test_iso(offset: int, suffix: str | None) -> None:
    '''ISO recording times MUST retain signed quarter-hour UTC offsets and reject invalid values.'''
    data = bytes((124, 2, 29, 12, 34, 56, offset & 0xff))
    assert iso_timestamp(data) == ({} if suffix is None else {'recorded': f'2024-02-29T12:34:56{suffix}'})
    assert iso_timestamp(bytes(7)) == {}


@pytest.mark.parametrize('zone, suffix', ((0x1000, '+00:00'), (0x1fc4, '-01:00'), (0x1801, ''), (0, '')))
def test_udf(zone: int, suffix: str) -> None:
    '''UDF MUST preserve timezone signs, unknown zones, and microsecond precision.'''
    data = zone.to_bytes(2, 'little') + (2024).to_bytes(2, 'little') + bytes((2, 29, 12, 34, 56, 12, 34, 56))
    assert udf_timestamp(data) == f'2024-02-29T12:34:56.123456{suffix}'
    assert udf_timestamp(bytes(12)) is None
    assert udf_timestamp(data[:9] + b'\x64\x00\x00') is None


@pytest.mark.parametrize('year, expected', ((0, 2000), (39, 2039), (40, 1940), (99, 1999), (127, 2027)))
def test_prodos(year: int, expected: int) -> None:
    '''ProDOS MUST retain local minute precision and map years across the 1940–2039 boundary.'''
    entry = bytearray(0x27)
    day = (year << 9) | (11 << 5) | 15
    for offset in (0x18, 0x21):
        entry[offset:offset + 4] = day.to_bytes(2, 'little') + bytes((34, 12))
    assert prodos_timestamps(bytes(entry)) == dict.fromkeys(('created', 'modified'), f'{expected}-11-15T12:34:00')
    assert prodos_timestamps(bytes(0x27)) == {}


@pytest.mark.parametrize('data, expected', (
    (b'\x01\x00\x12\x34', '1978-01-01T12:34:00'), (bytes(4), None),
    (b'\x01\x00\x1a\x34', None), (b'\x01\x00\x24\x00', None),
))
def test_cpm(data: bytes, expected: str | None) -> None:
    '''CP/M Plus MUST validate BCD fields and omit unspecified or invalid stamps.'''
    assert cpm_timestamp(data) == expected
