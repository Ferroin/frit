# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared PBP helpers: extent reads, decoded block images, and PBP hashes.

   PBP headers follow PPSSPP's Core/ELF/PBPReader.cpp: the magic, a version, and the offsets of eight sections.
'''

import struct

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

lazy from frit.core.formats.sony._pbp import BlockImage, LibRetroPBP, RAPSPPBPHash, read_extents

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Final, Self

    from frit.core.rom.base import ROM

BLOCK: Final = 4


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


def _image(data: bytes, *, short: bool = False) -> BlockImage:
    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        for index in range(first, first + count):
            block = data[index * BLOCK:(index + 1) * BLOCK]
            yield block[:-1] if short else block

    return BlockImage(read_blocks, block_size=BLOCK, size=len(data), name='image.bin')


def test_read_extents_groups() -> None:
    '''Nearby extents MUST be read together, and empty extents MUST be yielded without reading.'''
    source = BytesIO(bytes(range(16)))
    assert list(read_extents(source, ((0, 2), (4, 2), (0, 0), (8, 3)))) == [b'\0\1', b'\4\5', b'', b'\x08\x09\x0a']
    assert list(read_extents(source, ())) == []


def test_read_extents_truncated() -> None:
    '''An extent of a group that ends early MUST be read again on its own and reported as truncated.'''
    with pytest.raises(ValueError, match='Truncated test data'):
        list(read_extents(BytesIO(b'abcdef'), ((0, 2), (2, 10)), truncated='Truncated test data'))


def test_block_image_seek_and_read() -> None:
    data = bytes(range(10))
    image = _image(data)
    assert image.name == 'image.bin'
    assert image.size == 10
    assert image.seek(2) == 2
    assert image.seek(3, 1) == 5
    assert image.read(3) == data[5:8]
    assert image.seek(-1, 2) == 9
    assert image.read() == data[9:]
    assert image.tell() == 10
    with pytest.raises(ValueError, match='Invalid seek mode'):
        image.seek(0, 3)
    with pytest.raises(ValueError, match='Negative seek position'):
        image.seek(-11, 2)


def test_block_image_truncated_block() -> None:
    with pytest.raises(ValueError, match='Truncated decoded disc block'):
        _image(bytes(10), short=True).read()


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
