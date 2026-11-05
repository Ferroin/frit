# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Chunked file code.'''

from __future__ import annotations

import logging
import os
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, overload

from ..types.file import RWFileBase

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

if TYPE_CHECKING:
    from types import TracebackType
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


# Cache lookups update entry ages, so these entries MUST remain mutable.
@dataclass(kw_only=True, slots=True)
class _CFIndexCacheEntry:
    path: Path
    age: int = 0


class _CFIndexCache:
    '''Simple LRU cache for ChunkedFile index conversion.

       This is used to cache mappings from file indices to block paths
       and vice-versa.

       Lookups are done via indexing, and can be done in either direction.'''
    __slots__ = (
        '__indices',
        '__mask',
        '__size',
        '__paths',
    )

    def __init__(self: Self, size: int, mask: int) -> None:
        if size < 1:
            raise ValueError('Cache size must be at least 1')

        self.__size: Final = size
        self.__indices: dict[int, _CFIndexCacheEntry] = dict()
        self.__paths: dict[Path, int] = dict()
        self.__mask: Final = mask

    def __len__(self: Self) -> int:
        return len(self.__indices)

    def __contains__(self: Self, key: int | Path) -> bool:
        match key:
            case int():
                return key >> self.__mask in self.__indices
            case Path():
                return key in self.__paths

    @overload
    def __getitem__(self: Self, key: int) -> Path: ...

    @overload
    def __getitem__(self: Self, key: Path) -> int: ...

    def __getitem__(self: Self, key: int | Path) -> Path | int:
        match key:
            case int():
                k = key >> self.__mask

                if k in self.__indices:
                    self.__age()
                    self.__indices[k].age = 0

                    return self.__indices[k].path
            case Path():
                if key in self.__paths:
                    self.__age()
                    self.__indices[self.__paths[key]].age = 0

                    return self.__paths[key] << self.__mask

        raise IndexError

    def __age(self: Self) -> None:
        '''Increase the age of each item in the cache.'''
        for entry in self.__indices.values():
            entry.age += 1

    def add(self: Self, index: int, path: Path) -> None:
        '''Add an item to the cache.'''
        idx = index >> self.__mask

        if len(self.__indices) >= self.__size:
            keep_indices = set()
            count = 0

            for key in sorted(self.__indices.keys(), key=lambda x: self.__indices[x].age):
                count += 1
                keep_indices.add(key)

                if count >= (self.__size - 1):
                    break

            keep_paths = {self.__indices[x].path for x in keep_indices}

            self.__indices = {
                k: v for k, v in self.__indices.items() if k in keep_indices
            }

            self.__paths = {
                k: v for k, v in self.__paths.items() if k in keep_paths
            }

        self.__indices[idx] = _CFIndexCacheEntry(path=path)
        self.__paths[path] = idx

    def drop(self: Self, key: int | Path) -> None:
        '''Explicitly drop an item from the cache.'''
        match key:
            case int():
                idx = key >> self.__mask
                path = self.__indices[idx].path
            case Path():
                idx = self.__paths[key]
                path = key
            case _:
                raise RuntimeError

        del self.__indices[idx]
        del self.__paths[path]


# Cache lookups update entry ages, so these entries MUST remain mutable.
@dataclass(kw_only=True, slots=True)
class _CFBlockCacheEntry:
    data: bytes
    age: int = 0


class _CFBlockCache:
    '''Simple LRU cache for ChunkedFile blocks.

       This is used to do in-memory caching of the actual block data.

       Lookups are done by indexing.'''
    __slots__ = (
        '__data',
        '__size',
    )

    def __init__(self: Self, size: int) -> None:
        if size < 1:
            raise ValueError('Cache size must be at least 1')

        self.__size: Final = size
        self.__data: dict[int, _CFBlockCacheEntry] = dict()

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __contains__(self: Self, idx: int) -> bool:
        return idx in self.__data

    def __getitem__(self: Self, idx: int) -> bytes:
        if idx in self.__data:
            self.__age()
            self.__data[idx].age = 0
            return self.__data[idx].data

        raise IndexError

    def __age(self: Self) -> None:
        '''Increase the age of each item in the cache.'''
        for entry in self.__data.values():
            entry.age += 1

    def add(self: Self, idx: int, data: bytes) -> None:
        '''Add an item to the cache.'''
        if len(self.__data) >= self.__size:
            keep_keys = set()
            count = 0

            for key in sorted(self.__data.keys(), key=lambda x: self.__data[x].age):
                count += 1
                keep_keys.add(key)

                if count >= (self.__size - 1):
                    break

            self.__data = {
                k: v for k, v in self.__data.items() if k in keep_keys
            }

        self.__data[idx] = _CFBlockCacheEntry(data=data)

    def drop(self: Self, idx: int) -> None:
        '''Explicitly drop an item from the cache.'''
        del self.__data[idx]


class ChunkedFile(RWFileBase):
    '''Store a temporary file as a directory of zstd compressed blocks.

       This class is intended for providing reasonably fast random access
       to large temporary files while also not using an absurd amount of
       disk space.  It achieves this by splitting the file into chunks
       and storing each of those chunks as a zstd-compressed file in a
       directory-hashed tree.

       As the ‘file’ is read, the required blocks are decompressed
       into memory to be read from.

       Writes only rewrite the blocks that actually contain changes,
       but must rewrite entire blocks at once, so write performance is
       less than ideal for small writes.

       Two internal LRU caches are used, one which caches uncompressed
       blocks to speed up access to recently read/written blocks, and
       one which caches mappings between file offsets and block paths.

       The `dir` parameter controls the root directory path of the
       chunked file.

       The `block_cache` parameter controls the size of the LRU cache
       of recently used blocks.

       The `index_cache` parameter controls the size of the LRU cache
       used for caching mappings between file offsets and block paths.

       The `block_size` parameter controls the actual chunk size used for
       splitting files. The default of 1 MiB provides a reasonable balance
       between performance and storage efficiency for most usage.

       The `leaf_characters`, `hash_characters`, and `hash_levels`
       parameters control the specifics of the directory hashing
       structure. The default settings allow storing 16777215 blocks,
       translating to a 16 TiB file size limit with the default 1 MiB
       block size, and provide good lookup performance for blocks on
       essentially all systems.

       The `compression_level` parameter controls the zstd compression
       level used for compression.'''
    __slots__ = (
        '__blk_sz',
        '__block_cache',
        '__empty_block',
        '__hash_bits',
        '__hash_levels',
        '__hash_mask',
        '__idx_bits',
        '__idx_mask',
        '__index_cache',
        '__leaf_bits',
        '__leaf_mask',
        '__max_sz',
        '__offset',
        '__root',
        '__root_path',
        '__size',
        '__zstd_level',
    )

    def __init__(
        self: Self,
        dir: Path,
        block_cache: int = 128,
        index_cache: int = 1024,
        block_size: int = 0x100000,
        leaf_characters: int = 2,
        hash_characters: int = 2,
        hash_levels: int = 2,
        compression_level: int = 3,
    ) -> None:
        self.__root_path: Final = dir

        self.__blk_sz: Final = block_size
        self.__idx_mask: Final = block_size - 1
        self.__idx_bits: Final = self.__idx_mask.bit_length()
        self.__leaf_mask: Final = int(f'0x{"f" * leaf_characters}', base=16)
        self.__leaf_bits: Final = self.__leaf_mask.bit_length()
        self.__hash_mask: Final = int(f'0x{"f" * hash_characters}', base=16)
        self.__hash_bits: Final = self.__hash_mask.bit_length()
        self.__hash_levels: Final = hash_levels
        self.__max_sz: Final = (2 ** (self.__idx_bits + self.__leaf_bits + (self.__hash_bits * self.__hash_levels))) - 1
        self.__zstd_level: Final = compression_level

        self.__block_cache: Final = _CFBlockCache(block_cache)
        self.__index_cache: Final = _CFIndexCache(index_cache, self.__idx_bits)

        self.__offset = 0
        self.__size = 0

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    def __index_to_path(self: Self, idx: int) -> Path:
        if idx not in range(0, self.__max_sz):
            raise ValueError

        try:
            return self.__root_path / self.__index_cache[idx]
        except IndexError:
            pass

        _LOGGER.debug(f'{self.name}: Converting index {idx} to path')

        v = idx >> self.__idx_bits
        p = Path(f'{v & self.__leaf_mask:02X}')
        v = v >> self.__leaf_bits
        p = Path(f'{v & self.__hash_mask:02X}') / p

        for i in range(0, self.__hash_levels - 1):
            v = v >> self.__hash_bits
            p = Path(f'{v & self.__hash_mask:02X}') / p

        self.__index_cache.add(idx, p)

        return self.__root_path / p

    def __path_to_index(self: Self, path: Path) -> int:
        try:
            return self.__index_cache[path]
        except IndexError:
            pass

        _LOGGER.debug(f'{self.name}: Converting {path} to index')

        p = path.relative_to(self.__root_path)

        if len(p.parts) != self.__hash_levels + 1:
            raise ValueError

        ret = int(p.parts[self.__hash_levels], base=16) << self.__idx_bits
        ret += int(p.parts[self.__hash_levels - 1], base=16) << self.__idx_bits + self.__leaf_bits

        for c, i in enumerate(range(self.__hash_levels - 2, -1)):
            ret += int(p.parts[i], base=16) << self.__idx_bits + self.__leaf_bits + (self.__hash_bits * c)

        self.__index_cache.add(ret, path)

        return ret

    def __prep_block(self: Self, idx: int) -> None:
        self.__index_to_path(idx).parent.mkdir(parents=True, exist_ok=True)

    @property
    def __blocks(self: Self) -> map[int]:
        return map(
            lambda x: self.__path_to_index(x),
            self.__root_path.glob('/'.join(('*',) * (self.__hash_levels + 1))),
        )

    def __read_block(self: Self, idx: int) -> bytes:
        try:
            return self.__block_cache[idx]
        except IndexError:
            pass

        if idx >= self.__size:
            return b''

        _LOGGER.debug(f'{self.name}: Reading block at index {idx}')

        path = self.__index_to_path(idx)

        if not path.exists():
            _LOGGER.debug(f'{self.name}: Block is empty, returning null data')
            return b'\0' * self.__blk_sz

        data = zstd.decompress(path.read_bytes())

        self.__block_cache.add(idx >> self.__idx_bits, data)
        return data

    def __write_block(self: Self, idx: int, data: bytes) -> None:
        _LOGGER.debug(f'{self.name}: Writing block at index {idx}')
        if data == (b'\0' * self.__blk_sz):
            _LOGGER.debug(f'{self.name}: Block to write is empty, dropping existing data')
            self.__del_block(idx)
        else:
            path = self.__index_to_path(idx)

            if not path.parent.exists():
                self.__prep_block(idx)

            path.write_bytes(zstd.compress(data, self.__zstd_level))
            self.__block_cache.add(idx >> self.__idx_bits, data)

    def __del_block(self: Self, idx: int) -> None:
        _LOGGER.debug(f'{self.name}: Dropping block at index {idx}')
        self.__block_cache.drop(idx >> self.__idx_bits)
        self.__index_to_path(idx).unlink()

    def close(self: Self) -> None:
        self.__offset = -1

    @property
    def name(self: Self) -> Path:
        return self.__root_path

    @property
    def closed(self: Self) -> bool:
        return self.__offset < 0

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET) -> int:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        _LOGGER.debug(f'{self.name}: Seeking to offset ({offset}, {whence})')

        match whence:
            case os.SEEK_SET:
                new = offset
            case os.SEEK_CUR:
                new = self.__offset + offset
            case os.SEEK_END:
                new = self.__size + offset
            case _:
                raise OSError(f'Seek type {whence} not supported for ChunkedFile instances.')

        if new < 0:
            raise ValueError('Cannot seek before the start of a file.')

        self.__offset = new

        return new

    def tell(self: Self) -> int:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        return self.__offset

    def truncate(self: Self, size: int | None = None) -> None:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        if size is None:
            _LOGGER.debug('{self.name}: Truncating to current file offset')
            size = self.__offset
        else:
            if size < 0:
                raise OSError('Cannot create file with negative size.')

            _LOGGER.debug(f'{self.name}: Truncating to {size} bytes')

            self.__size == size

        for block in tuple(filter(lambda x: (x > self.__size), self.__blocks)):
            self.__del_block(block)

    def read(self: Self, size: int = -1) -> bytes:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        _LOGGER.debug(f'{self.name}: Reading {size} bytes from offset {self.__offset}')

        if size == -1:
            size = self.__size - self.__offset

        if size == 0:
            return b''

        block_idx = (self.__offset >> self.__idx_bits) << self.__idx_bits
        next_idx = block_idx + self.__blk_sz

        block = self.__read_block(block_idx)
        data_start = self.__offset - block_idx

        if size <= (next_idx - data_start):
            self.__offset += size
            return block[data_start:data_start + size]

        ret = block[data_start:]
        remaining = size - len(ret)

        while remaining > 0:
            block_idx = next_idx
            next_idx = block_idx + self.__blk_sz
            block = self.__read_block(block_idx)

            if remaining <= self.__blk_sz:
                ret += block[:remaining]
                remaining = 0
            else:
                ret += block
                remaining -= self.__blk_sz

        self.__offset += size

        return ret

    def write(self: Self, data: bytes) -> int:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        _LOGGER.debug(f'{self.name}: Writing {len(data)} bytes at offset {self.__offset}')

        if data == b'':
            return 0

        data_sz = len(data)
        block_idx = (self.__offset >> self.__idx_bits) << self.__idx_bits
        block = bytearray(self.__read_block(block_idx))
        data_start = self.__offset - block_idx
        overwrite_size = (block_idx + self.__blk_sz) - data_start

        if data_sz + self.__offset > self.__size:
            self.__size = data_sz + self.__offset

        if len(data) <= overwrite_size:
            block[data_start:len(data)] = data
            self.__write_block(block_idx, bytes(block))
            self.__offset += data_sz
            return data_sz

        block[data_start:] = data[0x0:overwrite_size]
        self.__write_block(block_idx, bytes(block))
        data = data[overwrite_size:]

        while data:
            block_idx += self.__blk_sz

            if len(data) <= self.__blk_sz:
                block = bytearray(self.__read_block(block_idx))
                block[0x0:len(data)] = data
                self.__write_block(block_idx, bytes(block))
                self.__offset += data_sz
                return data_sz

            self.__write_block(block_idx, data[:self.__blk_sz])
            data = data[self.__blk_sz:]

        self.__offset += data_sz

        return data_sz

    def flush(self: Self) -> None:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')
