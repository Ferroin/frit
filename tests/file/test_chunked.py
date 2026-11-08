# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for compressed random-access storage using standard binary stream semantics.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.chunked',
    'io',
    'os',
    'pathlib',
    'pytest',
    'typing',
)

import os

from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

if TYPE_CHECKING:
    from collections.abc import Callable

import pytest

from frit.file.chunked import ChunkedFile, _CFBlockCache, _CFIndexCache


@pytest.mark.parametrize('block_size', (0x1, 0x4, 0x10, 0x100000))
@pytest.mark.parametrize('cache_size', (1, 2))
def test_random_access(tmp_path: Path, block_size: int, cache_size: int) -> None:
    '''Writes, overwrites, sparse regions, reads, and seeks MUST agree with BytesIO.'''
    with ChunkedFile(tmp_path, block_size=block_size, block_cache=cache_size, index_cache=cache_size) as file:
        expected = BytesIO()
        for offset, payload in ((0, b'abcdefghijklmno'), (0x2, b'XYZ'), (0x21, b'tail'), (0x8, b'\0' * 0x10)):
            assert file.seek(offset) == expected.seek(offset)
            assert file.write(payload) == expected.write(payload)
            assert file.tell() == expected.tell()
            assert file.seek(0) == expected.seek(0)
            assert file.read() == expected.read()
        for offset in (0, 0x1, 0x4, 0x1f, 0x25, 0x40):
            for size in (0, 1, 7, 0x100, -1, -2):
                file.seek(offset)
                expected.seek(offset)
                assert file.read(size) == expected.read(size)
                assert file.tell() == expected.tell()
        assert file.seek(-0x1, os.SEEK_END) == expected.seek(-0x1, os.SEEK_END)
        assert file.seek(-0x1, os.SEEK_CUR) == expected.seek(-0x1, os.SEEK_CUR)
        assert file.write(b'') == 0
        file.flush()
        assert file.name == tmp_path
        assert not file.closed
    assert file.closed


@pytest.mark.parametrize('size', (0, 0x4, 0x6, 0x10, 0x20))
def test_truncate(tmp_path: Path, size: int) -> None:
    '''Truncation MUST preserve the cursor, discard removed bytes, and zero-fill later extensions.'''
    with ChunkedFile(tmp_path, block_size=0x4, block_cache=1, index_cache=1) as file:
        original = b'abcdefghijklmnop'
        file.write(original)
        file.seek(0x3)
        file.truncate(size)
        assert file.tell() == 0x3
        assert file.seek(0, os.SEEK_END) == size
        file.seek(0)
        assert file.read() == original[:size].ljust(size, b'\0')
        file.truncate(0x24)
        file.seek(0)
        assert file.read() == original[:size].ljust(0x24, b'\0')
        file.seek(0x5)
        file.truncate()
        assert file.seek(0, os.SEEK_END) == 0x5


def test_invalid_stream_operations(tmp_path: Path) -> None:
    '''Invalid positions and all operations after close MUST fail clearly.'''
    file = ChunkedFile(tmp_path)
    with pytest.raises(ValueError, match='before the start'):
        file.seek(-0x1)
    with pytest.raises(OSError, match='not supported'):
        file.seek(0, 99)
    with pytest.raises(OSError, match='negative size'):
        file.truncate(-1)
    file.close()
    for operation in (file.read, file.tell, file.flush, file.truncate):
        with pytest.raises(OSError, match='closed file'):
            operation()
    with pytest.raises(OSError, match='closed file'):
        file.write(b'x')
    with pytest.raises(OSError, match='closed file'):
        file.seek(0)
    file.close()


@pytest.mark.parametrize('size', (0, -1))
def test_invalid_cache_capacity(size: int) -> None:
    '''Both internal caches MUST reject nonpositive capacities.'''
    with pytest.raises(ValueError, match='at least 1'):
        _CFBlockCache(size)
    with pytest.raises(ValueError, match='at least 1'):
        _CFIndexCache(size, 2)


@pytest.mark.parametrize('capacity', (1, 2, 3))
def test_block_cache(capacity: int) -> None:
    '''Block caches MUST remain bounded and retain recently accessed values.'''
    cache = _CFBlockCache(capacity)
    for index in range(capacity):
        cache.add(index, bytes((index,)))
    assert len(cache) == capacity
    assert cache[0] == b'\0'
    cache.add(0, b'replaced')
    assert len(cache) == capacity
    cache.add(capacity, b'new')
    assert len(cache) == capacity
    assert capacity in cache
    assert cache[capacity] == b'new'
    cache.drop(capacity)
    assert capacity not in cache
    with pytest.raises(IndexError):
        cache[capacity]
    if capacity > 1:
        assert cache[0] == b'replaced'


@pytest.mark.parametrize('capacity', (1, 2, 3))
def test_index_cache(capacity: int) -> None:
    '''Index caches MUST resolve both directions, align offsets, and remain bounded.'''
    cache = _CFIndexCache(capacity, 2)
    for index in range(capacity):
        cache.add(index << 2, Path(str(index)))
    assert len(cache) == capacity
    assert cache[0x1] == Path('0')
    assert cache[Path('0')] == 0
    cache.add(0, Path('replacement'))
    assert Path('0') not in cache
    cache.add(capacity << 2, Path('new'))
    assert len(cache) == capacity
    assert cache[Path('new')] == capacity << 2
    cache.drop(Path('new'))
    assert Path('new') not in cache
    assert capacity << 2 not in cache
    with pytest.raises(IndexError):
        cache[Path('new')]
    with pytest.raises(IndexError):
        cache[capacity << 2]
    if capacity > 1:
        assert cache[0] == Path('replacement')


def test_storage_path_validation(tmp_path: Path) -> None:
    '''Internal path conversion MUST reject out-of-range offsets and malformed block paths.'''
    file = ChunkedFile(tmp_path)
    try:
        file.seek(0x100000000000)
        with pytest.raises(ValueError):
            file.write(b'x')
        mapper = cast('Callable[[Path], int]', getattr(file, '_ChunkedFile__path_to_index'))
        with pytest.raises(ValueError):
            mapper(tmp_path / 'malformed')
    finally:
        file.close()


def test_unsupported_index_cache_keys() -> None:
    '''Index cache lookups MUST reject keys outside their supported domains.'''
    cache = _CFIndexCache(1, 2)
    key = cast(int, object())
    assert not cache.__contains__(key)
    with pytest.raises(IndexError):
        cache[key]


@pytest.mark.parametrize('block_size', (0, -1, 3, 1000))
def test_invalid_block_size(tmp_path: Path, block_size: int) -> None:
    '''Block sizes that are not positive powers of two MUST be rejected.'''
    with pytest.raises(ValueError, match='power of two'):
        ChunkedFile(tmp_path, block_size=block_size)


@pytest.mark.parametrize('parameter', ('leaf_characters', 'hash_characters', 'hash_levels'))
def test_invalid_hashing_parameters(tmp_path: Path, parameter: str) -> None:
    '''Directory hashing parameters below 1 MUST be rejected.'''
    with pytest.raises(ValueError, match='at least 1'):
        ChunkedFile(tmp_path, **{parameter: 0})


def test_block_cache_eviction_order() -> None:
    '''Block caches MUST evict the least recently used entry, counting both lookups and additions.'''
    cache = _CFBlockCache(3)
    for index in range(3):
        cache.add(index, bytes((index,)))
    assert cache[0] == b'\0'
    cache.add(1, b'refreshed')
    cache.add(3, b'new')
    assert 2 not in cache
    assert all(index in cache for index in (0, 1, 3))
    cache.add(4, b'newer')
    assert 0 not in cache
    assert cache[1] == b'refreshed'


def test_index_cache_eviction_order() -> None:
    '''Index caches MUST evict the least recently used entry, counting lookups in either direction.'''
    cache = _CFIndexCache(3, 2)
    for index in range(3):
        cache.add(index << 2, Path(str(index)))
    assert cache[Path('0')] == 0
    assert cache[0x6] == Path('1')
    cache.add(3 << 2, Path('3'))
    assert Path('2') not in cache
    assert 2 << 2 not in cache
    cache.add(4 << 2, Path('4'))
    assert Path('0') not in cache
    assert cache[Path('1')] == 1 << 2
