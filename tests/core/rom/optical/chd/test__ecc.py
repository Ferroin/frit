# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CD sector sync and P/Q parity regeneration.

   The reference sectors are the raw Mode 1 sectors of the CHD fixtures, whose
   parity was generated as described in ECMA-130 Annex A and was confirmed
   valid by chdman, which strips parity only from sectors that verify. Mode 2
   Form 1 parity is computed with the header treated as zero (System
   Description CD-ROM XA), unlike Mode 1 parity, which covers the header.
'''

from typing import TYPE_CHECKING

lazy from frit.core.rom.optical.chd._ecc import SYNC, regenerate, regenerate_many, strip_cd_ecc
lazy from frit.core.rom.optical.chd.cd import CHDCD
lazy from frit.core.rom.optical.chd.file import CHDFile

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO


def test_zero_sector() -> None:
    # P/Q parity is a linear code, so all-zero data has all-zero parity.
    sector = bytearray(b'\xaa' * 12 + bytes(2340))
    regenerate(sector)
    assert sector == SYNC + bytes(2340)


def test_reference_sectors(chd_fixture: Callable[[str], BinaryIO]) -> None:
    track = CHDCD(CHDFile(chd_fixture('raw-cdzl'))).tracks[0]
    for index in range(1, 5):
        track.seek(index * 2352)
        original = track.read(2352)
        damaged = bytearray(original)
        damaged[0:12] = bytes(12)
        damaged[0x81c:0x930] = bytes(0x114)
        regenerate(damaged)
        assert damaged == original


def test_mode2_header_excluded_from_parity() -> None:
    # With the header treated as zero, a Mode 2 sector with all-zero data has all-zero parity.
    header = bytes((0x00, 0x02, 0x16, 0x02))
    sector = bytearray(bytes(12) + header + bytes(2336))
    regenerate(sector)
    assert sector == SYNC + header + bytes(2336)


def test_mode1_header_included_in_parity() -> None:
    header = bytes((0x00, 0x02, 0x16, 0x01))
    sector = bytearray(bytes(12) + header + bytes(2336))
    regenerate(sector)
    assert sector[:0x10] == SYNC + header
    assert sector[0x81c:0x930] != bytes(0x114)


def test_regenerate_many(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''Sectors regenerated together are restored exactly as when regenerated individually.'''
    track = CHDCD(CHDFile(chd_fixture('raw-cdzl'))).tracks[0]
    track.seek(0)
    originals = [track.read(2352) for _ in range(5)]
    mode2 = bytearray(bytes(12) + bytes((0x00, 0x02, 0x16, 0x02)) + bytes(2336))
    damaged = []

    for original in originals:
        sector = bytearray(original)
        sector[0:12] = bytes(12)
        sector[0x81c:0x930] = bytes(0x114)
        damaged.append(sector)

    regenerate_many([*damaged, mode2])

    assert damaged[1:] == originals[1:]
    assert mode2 == SYNC + bytes((0x00, 0x02, 0x16, 0x02)) + bytes(2336)
    regenerate_many([])


def test_strip_cd_ecc_preserves_invalid_parity() -> None:
    '''strip_cd_ecc MUST leave sectors with valid sync and mode 1/2 untouched when P/Q parity does not verify.'''
    sector = bytearray(SYNC + bytes((0x00, 0x02, 0x16, 0x01)) + bytes(2336))
    sector[0x81c] = 0xFF
    output, bitmap = strip_cd_ecc(bytes(sector))
    assert output == bytes(sector)
    assert bitmap == bytes(1)
