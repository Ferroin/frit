# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD content detection by metadata tag.

   Tags are those defined in MAME's src/lib/util/cdrom.h, harddisk.h, and
   avhuff.h: CHT2, CHTR, and CHCD for CDs, CHGD and CHGT for GD-ROMs, `DVD `
   for DVDs, GDDD for hard disks, and AVAV for A/V media.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.content',
    'frit.core.rom.chd.dvd',
    'io',
    'pytest',
    'tests.core.rom.chd.builder',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.chd.cd import CHDCD
from frit.core.rom.chd.content import open_chd
from frit.core.rom.chd.dvd import CHDDVD

from .builder import LegacyHunk, build_legacy, chgd, cht2

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final


def chd_with(tag: bytes, data: bytes = b'\0', hunk: int = 0x1000) -> BytesIO:
    return BytesIO(build_legacy(4, hunk_bytes=hunk, hunks=[LegacyHunk(kind=2, data=bytes(hunk), no_crc=True)], metadata=[(tag, data)],
                                compression=0))


def test_dispatch(chd_fixture: Callable[[str], BinaryIO]) -> None:
    assert isinstance(open_chd(chd_fixture('cd')), CHDCD)
    dvd = open_chd(chd_fixture('dvd-zlib'), name='dvd.chd')
    assert isinstance(dvd, CHDDVD)
    assert dvd.name == 'dvd.chd'
    assert isinstance(open_chd(chd_with(*cht2(1, 'MODE1', 1), hunk=0x2640)), CHDCD)

    for tag in (b'CHGD', b'CHGT'):
        gd_rom = open_chd(chd_with(*chgd(1, 'MODE1', 1, tag=tag), hunk=0x2640))
        assert isinstance(gd_rom, CHDCD)
        assert gd_rom.gd_rom


@pytest.mark.parametrize('tag', [b'GDDD', b'AVAV'])
def test_unsupported(tag: bytes) -> None:
    with pytest.raises(NotImplementedError):
        open_chd(chd_with(tag))


def test_unrecognized() -> None:
    with pytest.raises(ValueError, match='Unrecognized'):
        open_chd(chd_with(b'NOPE'))
