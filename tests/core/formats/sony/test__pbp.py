# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared PBP hashes.

   PBP headers follow PPSSPP's Core/ELF/PBPReader.cpp: the magic, a version, and the offsets of eight sections.
'''

import struct

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

lazy from frit.core.formats.sony._pbp import LibRetroPBP, RAPSPPBPHash

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self

    from frit.core.rom.base import ROM

class FakeROM:
    '''A ROM providing only its raw data and path.'''

    __slots__ = ('path', 'raw')

    def __init__(self: Self, raw: BytesIO, path: Path) -> None:
        self.raw = raw
        self.path = path

    def __getitem__(self: Self, key: str) -> BytesIO:
        assert key == 'raw'
        return self.raw


class ShortStream(BytesIO):
    '''A stream reporting `extra` more bytes than it can read.'''

    __slots__ = ('extra',)

    def __init__(self: Self, data: bytes, extra: int) -> None:
        super().__init__(data)
        self.extra = extra

    @property
    def size(self: Self) -> int:
        return len(self.getvalue()) + self.extra


def _pbp(sfo: bytes) -> bytes:
    offset = 0x28 + len(sfo)
    return struct.pack('<4s9I', b'\0PBP', 0x10000, 0x28, *((offset,) * 7)) + sfo


def test_ra_hash_truncated(tmp_path: Path) -> None:
    '''The RetroAchievements hash MUST report a PBP shorter than its recorded size.'''
    raw = ShortStream(_pbp(b''), 0x10)
    digest = RAPSPPBPHash()
    digest.update(cast('ROM', FakeROM(raw, tmp_path / 'game.pbp')))
    assert digest.value == 'Hashing failed: truncated PBP'


@pytest.mark.parametrize('sfo', (b'', b'\0PSF' + bytes(16)), ids=('empty', 'invalid'))
def test_libretro_without_sfo(tmp_path: Path, sfo: bytes) -> None:
    '''A PARAM.SFO that is empty or cannot be parsed MUST fall back to the CRC32 of the PBP.'''
    import zlib

    data = _pbp(sfo)
    digest = LibRetroPBP()
    digest.update(cast('ROM', FakeROM(BytesIO(data), tmp_path / 'game.pbp')))
    assert digest.value == f'{zlib.crc32(data):08X}|crc'
