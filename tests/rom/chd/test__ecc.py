# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CD sector sync and P/Q parity regeneration.

   The reference sectors are the raw Mode 1 sectors of the CHD fixtures, whose
   parity was generated as described in ECMA-130 Annex A and was confirmed
   valid by chdman, which strips parity only from sectors that verify.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.chd._ecc',
    'frit.rom.chd.cd',
    'frit.rom.chd.file',
    'typing',
)

from typing import TYPE_CHECKING

from frit.rom.chd._ecc import SYNC, regenerate
from frit.rom.chd.cd import CHDCD
from frit.rom.chd.file import CHDFile

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final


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
