# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for extent reads and decoded block images.'''

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

lazy from frit.core.rom.optical.block import BlockImage, read_extents

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

BLOCK: Final = 4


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
