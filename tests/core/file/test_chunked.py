# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for compressed random-access storage using standard binary stream semantics.'''

from typing import TYPE_CHECKING, cast
lazy import os

lazy from io import BytesIO
lazy from pathlib import Path

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Self

import pytest

lazy import frit.core.file.chunked as chunked_module

lazy from frit.core.file.chunked import ChunkedFile, _CFBlockCache, _CFIndexCache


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


class _Compressions:
    '''Counts block compressions by ChunkedFile.'''
    __slots__ = ('count',)

    def __init__(self: Self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        original = chunked_module.zstd.compress

        def compress(data: bytes, *args: Any) -> bytes:
            self.count += 1
            return original(data, *args)

        monkeypatch.setattr(chunked_module.zstd, 'compress', compress)


def _block_files(root: Path) -> list[Path]:
    return [path for path in root.rglob('*') if path.is_file()]


def test_writes_within_block_coalesce(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Writes within one block MUST be stored with a single compression, when flushed.'''
    compressions = _Compressions(monkeypatch)
    with ChunkedFile(tmp_path, block_size=0x1000) as file:
        for index in range(0x3e8):
            file.write(bytes((index & 0xff,)))
        assert compressions.count == 0
        assert not _block_files(tmp_path)
        file.seek(0)
        assert file.read(0x3) == b'\0\1\2'
        assert compressions.count == 0
        file.flush()
        assert compressions.count == 1
        file.flush()
        assert compressions.count == 1


def test_new_block_stores_previous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Writing to another block MUST store the previously written block exactly once.'''
    compressions = _Compressions(monkeypatch)
    file = ChunkedFile(tmp_path, block_size=0x10, block_cache=1)
    try:
        file.write(b'first')
        file.seek(0x20)
        file.write(b'third')
        assert compressions.count == 1
        assert len(_block_files(tmp_path)) == 1
        file.seek(0x10)
        assert file.read(0x10) == bytes(0x10)
        file.seek(0)
        assert file.read(0x5) == b'first'
        file.seek(0xe)
        file.write(b'span')
        assert compressions.count == 3
        file.seek(0)
        assert file.read() == b'first' + bytes(0x9) + b'span' + bytes(0xe) + b'third'
    finally:
        file.close()
    assert compressions.count == 4
    reopened = ChunkedFile(tmp_path, block_size=0x10)
    reopened.truncate(0x25)
    assert reopened.read() == b'first' + bytes(0x9) + b'span' + bytes(0xe) + b'third'


def test_zero_pending_block_removed(tmp_path: Path) -> None:
    '''A pending block that is entirely zero MUST leave no block file once stored.'''
    with ChunkedFile(tmp_path, block_size=0x10) as file:
        file.write(b'data')
        file.flush()
        assert _block_files(tmp_path)
        file.seek(0)
        file.write(bytes(0x4))
        file.flush()
        assert not _block_files(tmp_path)


def test_truncate_pending_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Truncation MUST discard a pending block past the end, and trim one containing the end.'''
    compressions = _Compressions(monkeypatch)
    with ChunkedFile(tmp_path, block_size=0x10) as file:
        file.write(b'a' * 0x10)
        file.flush()
        file.seek(0x18)
        file.write(b'pending')
        file.truncate(0x10)
        assert compressions.count == 1
        assert file.read() == b''
        file.seek(0)
        assert file.read() == b'a' * 0x10
        file.seek(0)
        file.write(b'bbbbbbbb')
        file.truncate(0x4)
        assert compressions.count == 1
        file.truncate(0x10)
        file.seek(0)
        assert file.read() == b'bbbb' + bytes(0xc)
        file.truncate(0)
        assert file.read() == b''
        assert compressions.count == 1
    assert not _block_files(tmp_path)


def test_close_stores_pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Closing MUST store the pending block, and only once.'''
    compressions = _Compressions(monkeypatch)
    file = ChunkedFile(tmp_path, block_size=0x10)
    file.write(b'data')
    file.close()
    file.close()
    assert compressions.count == 1
    assert len(_block_files(tmp_path)) == 1


@pytest.mark.parametrize('leaf, hashed, offset, parts', (
    (1, 3, 0x2a, ('002', 'A')),
    (3, 1, 0x2a0b, ('2', 'A0B')),
    (2, 2, 0x2a0b, ('2A', '0B')),
))
def test_chunk_path(tmp_path: Path, leaf: int, hashed: int, offset: int, parts: tuple[str, ...]) -> None:
    '''The stored path uses the configured number of digits for each component.'''
    with ChunkedFile(tmp_path, block_size=1, leaf_characters=leaf, hash_characters=hashed, hash_levels=1) as file:
        file.seek(offset)
        assert file.write(b'a') == 1
        file.flush()
        assert tmp_path.joinpath(*parts).is_file()
        file.seek(offset)
        assert file.read() == b'a'


def test_chunk_capacity(tmp_path: Path) -> None:
    '''The last block is writable even with a one-byte block size.'''
    with ChunkedFile(tmp_path, block_size=1, leaf_characters=1, hash_characters=1, hash_levels=1) as file:
        assert file.seek(0xff) == 0xff
        assert file.write(b'a') == 1
        file.flush()
        assert (tmp_path / 'F' / 'F').is_file()
        with pytest.raises(ValueError):
            file.write(b'b')
        with pytest.raises(ValueError):
            file.truncate(0x101)
        file.truncate(0x100)
        file.seek(0xff)
        assert file.read() == b'a'
