# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Chunked file code.'''

import logging
import os

from typing import TYPE_CHECKING, Final, Self, overload
lazy from collections import OrderedDict
lazy from compression import zstd
lazy from pathlib import Path

from ..types.file import RWFileBase
lazy from ..util import is_power_of_two, read_shared_bytes

if TYPE_CHECKING:
    from types import TracebackType

_LOGGER: Final = logging.getLogger(__name__)


class _CFIndexCache:
    '''Simple LRU cache for ChunkedFile index conversion.

       This is used to cache mappings from file indices to block paths
       and vice-versa.

       Lookups are done via indexing, and can be done in either direction.
       Entries are kept in least recently used order, so every operation
       takes constant time.'''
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
        self.__indices: OrderedDict[int, Path] = OrderedDict()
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
                    self.__indices.move_to_end(k)
                    return self.__indices[k]
            case Path():
                if key in self.__paths:
                    self.__indices.move_to_end(self.__paths[key])
                    return self.__paths[key] << self.__mask

        raise IndexError

    def add(self: Self, index: int, path: Path) -> None:
        '''Add an item to the cache.'''
        idx = index >> self.__mask

        if idx in self.__indices:
            self.drop(index)

        if len(self.__indices) >= self.__size:
            oldest = next(iter(self.__indices))
            self.drop(oldest << self.__mask)

        self.__indices[idx] = path
        self.__paths[path] = idx

    def drop(self: Self, key: int | Path) -> None:
        '''Explicitly drop an item from the cache.'''
        match key:
            case int():
                idx = key >> self.__mask
                path = self.__indices[idx]
            case Path():
                idx = self.__paths[key]
                path = key
            case _:
                raise RuntimeError

        del self.__indices[idx]
        del self.__paths[path]


class _CFBlockCache:
    '''Simple LRU cache for ChunkedFile blocks.

       This is used to do in-memory caching of the actual block data.

       Lookups are done by indexing. Entries are kept in least recently
       used order, so every operation takes constant time.'''
    __slots__ = (
        '__data',
        '__size',
    )

    def __init__(self: Self, size: int) -> None:
        if size < 1:
            raise ValueError('Cache size must be at least 1')

        self.__size: Final = size
        self.__data: OrderedDict[int, bytes] = OrderedDict()

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __contains__(self: Self, idx: int) -> bool:
        return idx in self.__data

    def __getitem__(self: Self, idx: int) -> bytes:
        if idx in self.__data:
            self.__data.move_to_end(idx)
            return self.__data[idx]

        raise IndexError

    def add(self: Self, idx: int, data: bytes) -> None:
        '''Add an item to the cache.'''
        if idx in self.__data:
            self.drop(idx)

        if len(self.__data) >= self.__size:
            self.__data.popitem(last=False)

        self.__data[idx] = data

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

       Writes are collected in memory for the most recently written
       block, which is compressed and stored when a write moves on to
       another block, and on flush(), truncate(), and close(). Small
       writes within one block therefore cost a single compression,
       but an error storing a block may be reported by one of those
       later operations rather than by the write that changed it.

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
       splitting files. It must be a power of two. The default of 1 MiB
       provides a reasonable balance between performance and storage
       efficiency for most usage.

       The `leaf_characters`, `hash_characters`, and `hash_levels`
       parameters control the specifics of the directory hashing
       structure. The default settings allow storing 16777216 blocks,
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
        '__hash_characters',
        '__hash_levels',
        '__hash_mask',
        '__idx_bits',
        '__idx_mask',
        '__index_cache',
        '__leaf_bits',
        '__leaf_characters',
        '__leaf_mask',
        '__capacity',
        '__offset',
        '__pending',
        '__pending_index',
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
        # Block offsets are computed with masks and shifts, which require a power of two.
        if not is_power_of_two(block_size):
            raise ValueError('Block size must be a positive power of two')

        if min(leaf_characters, hash_characters, hash_levels) < 1:
            raise ValueError('Directory hashing parameters must be at least 1')

        self.__root_path: Final = dir

        self.__blk_sz: Final = block_size
        self.__idx_mask: Final = block_size - 1
        self.__idx_bits: Final = self.__idx_mask.bit_length()
        self.__leaf_characters: Final = leaf_characters
        self.__leaf_mask: Final = int(f'0x{"f" * leaf_characters}', base=16)
        self.__leaf_bits: Final = self.__leaf_mask.bit_length()
        self.__hash_characters: Final = hash_characters
        self.__hash_mask: Final = int(f'0x{"f" * hash_characters}', base=16)
        self.__hash_bits: Final = self.__hash_mask.bit_length()
        self.__hash_levels: Final = hash_levels
        self.__capacity: Final = 1 << (self.__idx_bits + self.__leaf_bits + self.__hash_bits * self.__hash_levels)
        self.__zstd_level: Final = compression_level

        self.__block_cache: Final = _CFBlockCache(block_cache)
        self.__index_cache: Final = _CFIndexCache(index_cache, self.__idx_bits)
        self.__empty_block: Final = b'\0' * block_size

        self.__offset = 0
        self.__size = 0
        # The most recently written block, not yet stored, and its index.
        self.__pending: bytearray | None = None
        self.__pending_index: int | None = None

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    def __index_to_path(self: Self, idx: int) -> Path:
        if not 0 <= idx < self.__capacity:
            raise ValueError

        try:
            return self.__root_path / self.__index_cache[idx]
        except IndexError:
            pass

        _LOGGER.debug(f'{self.name}: Converting index {idx} to path')

        v = idx >> self.__idx_bits
        p = Path(f'{v & self.__leaf_mask:0{self.__leaf_characters}X}')
        v >>= self.__leaf_bits

        for _ in range(self.__hash_levels):
            p = Path(f'{v & self.__hash_mask:0{self.__hash_characters}X}') / p
            v >>= self.__hash_bits

        self.__index_cache.add(idx, p)

        return self.__root_path / p

    def __path_to_index(self: Self, path: Path) -> int:
        relative = path.relative_to(self.__root_path)

        try:
            return self.__index_cache[relative]
        except IndexError:
            pass

        if len(relative.parts) != self.__hash_levels + 1:
            raise ValueError

        block = 0

        for part in relative.parts[:-1]:
            block = (block << self.__hash_bits) | int(part, base=16)

        block = (block << self.__leaf_bits) | int(relative.parts[-1], base=16)
        index = block << self.__idx_bits
        self.__index_cache.add(index, relative)
        return index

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
            return self.__block_cache[idx >> self.__idx_bits]
        except IndexError:
            pass

        if idx >= self.__size:
            return b''

        _LOGGER.debug(f'{self.name}: Reading block at index {idx}')

        path = self.__index_to_path(idx)

        if not path.exists():
            _LOGGER.debug(f'{self.name}: Block is empty, returning null data')
            return self.__empty_block

        data = zstd.decompress(read_shared_bytes(path))

        self.__block_cache.add(idx >> self.__idx_bits, data)
        return data

    def __write_block(self: Self, idx: int, data: bytes) -> None:
        _LOGGER.debug(f'{self.name}: Writing block at index {idx}')
        if data == self.__empty_block:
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
        block = idx >> self.__idx_bits

        if block in self.__block_cache:
            self.__block_cache.drop(block)

        self.__index_to_path(idx).unlink(missing_ok=True)

    def __store_pending(self: Self) -> None:
        '''Compress and store the pending block, if any.'''
        if self.__pending is not None and self.__pending_index is not None:
            self.__write_block(self.__pending_index, bytes(self.__pending))

        self.__discard_pending()

    def __discard_pending(self: Self) -> None:
        self.__pending = None
        self.__pending_index = None

    def close(self: Self) -> None:
        if self.closed:
            return

        try:
            self.__store_pending()
        finally:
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

        size = self.__offset if size is None else size

        if size < 0:
            raise OSError('Cannot create file with negative size.')

        if size > self.__capacity:
            raise ValueError('Size exceeds the ChunkedFile capacity.')

        if size < self.__size:
            boundary = (size >> self.__idx_bits) << self.__idx_bits
            pending = self.__pending_index

            if pending is not None and (pending > boundary or (pending == boundary and size == boundary)):
                self.__discard_pending()

            for block in tuple(self.__blocks):
                if block > boundary or (block == boundary and size == boundary):
                    self.__del_block(block)

            if size != boundary:
                if self.__pending is not None and self.__pending_index == boundary:
                    self.__pending[size - boundary:] = bytes(self.__blk_sz - (size - boundary))
                else:
                    data = self.__read_block(boundary)[:size - boundary]
                    self.__write_block(boundary, data.ljust(self.__blk_sz, b'\0'))

        self.__size = size

    def read(self: Self, size: int = -1) -> bytes:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        remaining = max(0, self.__size - self.__offset)
        size = remaining if size < 0 else min(size, remaining)
        result = bytearray()

        while size:
            block_idx = (self.__offset >> self.__idx_bits) << self.__idx_bits
            start = self.__offset - block_idx
            count = min(size, self.__blk_sz - start)
            if block_idx == self.__pending_index and self.__pending is not None:
                result.extend(self.__pending[start:start + count])
            else:
                result.extend(self.__read_block(block_idx).ljust(self.__blk_sz, b'\0')[start:start + count])
            self.__offset += count
            size -= count

        return bytes(result)

    def write(self: Self, data: bytes) -> int:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        written = 0

        while written < len(data):
            block_idx = (self.__offset >> self.__idx_bits) << self.__idx_bits

            if block_idx != self.__pending_index or self.__pending is None:
                self.__store_pending()
                # Validate the index before taking on the block.
                self.__index_to_path(block_idx)
                block = bytearray(self.__read_block(block_idx).ljust(self.__blk_sz, b'\0'))

                if block_idx >> self.__idx_bits in self.__block_cache:
                    self.__block_cache.drop(block_idx >> self.__idx_bits)

                self.__pending = block
                self.__pending_index = block_idx

            start = self.__offset - block_idx
            count = min(len(data) - written, self.__blk_sz - start)
            self.__pending[start:start + count] = data[written:written + count]
            self.__offset += count
            written += count
            self.__size = max(self.__size, self.__offset)

        return written

    def flush(self: Self) -> None:
        if self.closed:
            raise OSError('Attempting to operate on closed file.')

        self.__store_pending()
