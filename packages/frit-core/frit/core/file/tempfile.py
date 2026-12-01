# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom tempfile types for frit.'''

import logging

from typing import TYPE_CHECKING
lazy import os

lazy from io import BytesIO
lazy from operator import index
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

from ..types.file import RWFileBase
lazy from .chunked import ChunkedFile
lazy from ..util import copy_file_data

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)

DEFAULT_COMPRESSION_LEVEL: Final = -16
'''The default zstd compression level of temporary files, set by set_compression_level().'''

DEFAULT_MAX_MEMORY_SIZE: Final = 128 << 20
'''The default rollover threshold of spooled temporary files, set by set_max_memory_size().'''

# These are only rebound as a whole, and read once by each temporary
# file that uses them, so they need no lock.
_compression_level = DEFAULT_COMPRESSION_LEVEL
_max_memory_size = DEFAULT_MAX_MEMORY_SIZE


def set_compression_level(level: int) -> None:
    '''Set the zstd compression level used by temporary files that are not given one.

       `level` MUST be an integer within the bounds of
       `compression.zstd.CompressionParameter.compression_level`, where
       `0` selects the default level of zstd. The default is
       DEFAULT_COMPRESSION_LEVEL. Files that already exist keep the
       level they were created with.'''
    global _compression_level

    from compression.zstd import CompressionParameter

    low, high = CompressionParameter.compression_level.bounds()

    if isinstance(level, bool) or not isinstance(level, int) or not low <= level <= high:
        raise ValueError(f'compression level must be an integer from {low} to {high}: {level!r}')

    _compression_level = level


def get_compression_level() -> int:
    '''Return the compression level set by set_compression_level().'''
    return _compression_level


def set_max_memory_size(size: int) -> None:
    '''Set how many bytes spooled temporary files that are not given a limit keep in memory.

       A SpooledCompressedTempFile rolls over to disk once its size
       exceeds `size`, which MUST be a nonnegative integer. `0` stores
       all data on disk. The default is DEFAULT_MAX_MEMORY_SIZE. Files
       that already exist keep the limit they were created with.'''
    global _max_memory_size

    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise ValueError(f'maximum memory size must be a nonnegative integer: {size!r}')

    _max_memory_size = size


def get_max_memory_size() -> int:
    '''Return the rollover threshold set by set_max_memory_size().'''
    return _max_memory_size


class CompressedTempFile(RWFileBase):
    '''Class for compressed temporary files.

       Internally this uses a frit.core.file.chunked.ChunkedFile() instance
       for the data storage. `compression_level` defaults to the level set
       by set_compression_level().'''
    __slots__ = (
        '__dir',
        '__file',
    )

    def __init__(
        self: Self,
        /, *,
        suffix: str | None = None,
        prefix: str | None = None,
        dir: str | None = None,
        block_cache: int = 128,
        index_cache: int = 1024,
        block_size: int = 0x100000,
        leaf_characters: int = 2,
        hash_characters: int = 2,
        hash_levels: int = 2,
        compression_level: int | None = None,
    ) -> None:
        if compression_level is None:
            compression_level = _compression_level

        self.__dir = TemporaryDirectory(
            suffix=suffix,
            prefix=prefix,
            dir=dir,
            ignore_cleanup_errors=True,
            delete=True,
        )

        try:
            self.__file = ChunkedFile(
                dir=Path(self.__dir.name),
                block_cache=block_cache,
                index_cache=index_cache,
                block_size=block_size,
                leaf_characters=leaf_characters,
                hash_characters=hash_characters,
                hash_levels=hash_levels,
                compression_level=compression_level,
            )
        except BaseException:
            self.__dir.cleanup()
            raise

    def read(self: Self, size: int = -1) -> bytes:
        return self.__file.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.__file.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.__file.tell()

    def truncate(self: Self, size: int | None = None) -> None:
        self.__file.truncate(size)

    def write(self: Self, data: bytes) -> int:
        return self.__file.write(data)

    def flush(self: Self) -> None:
        self.__file.flush()

    def close(self: Self) -> None:
        self.__file.close()
        self.__dir.cleanup()

    @property
    def name(self: Self) -> str | Path:
        return self.__file.name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed


class SpooledCompressedTempFile(RWFileBase):
    '''Class for spooled compressed temporary files.

       This functions like the standard library’s
       tempfile.SpooledTemporaryFile class, except:

       - It uses a CompressedTempFile instance for the on-disk storage.
       - It does not provide a fileno() method.
       - It has no way to force rollover.
       - Relative seeks before the start clamp to zero, even after rollover.
       - Truncating to a size larger than the in-memory buffer extends
         the file with zero bytes. While the file is in memory, those
         bytes are not stored, and rollover is deferred until data is
         written to a file larger than the rollover threshold.

       The CompressedTempFile stores on-disk data using ChunkedFile. It,
       and the temporary directory holding it, is only created once the
       file rolls over, or its name is requested, so that files that stay
       in memory create nothing on disk, and leave nothing behind for
       garbage collection to clean up if they are not closed.

       `max_size` is the number of bytes kept in memory before rolling
       over, and `compression_level` is the zstd compression level of the
       on-disk storage. They default to the values set by
       set_max_memory_size() and set_compression_level() when the file is
       created.

       Like other file-like objects, instances are not synchronized, and
       MUST NOT be used from several threads at once.'''
    __slots__ = (
        '__compression_level',
        '__dir',
        '__disk',
        '__max_size',
        '__mem',
        '__prefix',
        '__size',
        '__suffix',
        # Patch storage locks are associated with instances through a WeakKeyDictionary.
        '__weakref__',
    )

    def __init__(
        self: Self,
        /, *,
        suffix: str | None = None,
        prefix: str | None = 'frit-',
        dir: str | None = None,
        max_size: int | None = None,
        compression_level: int | None = None,
    ) -> None:
        self.__compression_level = _compression_level if compression_level is None else compression_level
        self.__suffix = suffix
        self.__prefix = prefix
        self.__dir = dir
        self.__disk: CompressedTempFile | None = None
        self.__mem = BytesIO(b'')
        self.__max_size = _max_memory_size if max_size is None else max_size
        # The logical size of the in-memory file. Bytes past the end of
        # the buffer up to this size are zero and not stored.
        self.__size = 0

    def __check_open(self: Self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')

    def __storage(self: Self) -> CompressedTempFile:
        '''Return the on-disk storage, creating it if it does not exist yet.

           ValueError is raised if the file was closed before it was
           created.'''
        disk = self.__disk

        if disk is None:
            if self.__mem.closed:
                raise ValueError('I/O operation on closed file')

            disk = self.__disk = CompressedTempFile(
                suffix=self.__suffix,
                prefix=self.__prefix,
                dir=self.__dir,
                compression_level=self.__compression_level,
            )

        return disk

    def __rollover(self: Self) -> None:
        if self.__mem.closed:
            return

        _LOGGER.debug(f'Tempfile size exceeded {self.__max_size} bytes, rolling over to disk')

        disk = self.__storage()
        cur = self.__mem.tell()
        self.__mem.seek(0, os.SEEK_SET)
        disk.seek(0, os.SEEK_SET)
        copy_file_data(self.__mem, disk, buffer_size=1024 * 1024)
        disk.truncate(self.__size)
        disk.seek(cur)
        self.__mem.close()

    def read(self: Self, size: int = -1) -> bytes:
        self.__check_open()
        if not self.__mem.closed:
            pos = self.__mem.tell()
            available = max(self.__size - pos, 0)
            count = available if size < 0 else min(size, available)
            data = self.__mem.read(count)
            self.__mem.seek(pos + count)
            return data.ljust(count, b'\0')

        return self.__storage().read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        self.__check_open()
        whence = index(whence)
        if whence not in (os.SEEK_SET, os.SEEK_CUR, os.SEEK_END):
            raise ValueError(f'Invalid whence: {whence}')
        offset = index(offset)

        if not self.__mem.closed:
            if whence == os.SEEK_END:
                return self.__mem.seek(self.__size + offset, os.SEEK_SET)

            return self.__mem.seek(offset, whence)

        disk = self.__storage()
        if whence == os.SEEK_CUR:
            return disk.seek(max(0, disk.tell() + offset), os.SEEK_SET)
        return disk.seek(offset, whence)

    def tell(self: Self) -> int:
        self.__check_open()
        if not self.__mem.closed:
            return self.__mem.tell()

        return self.__storage().tell()

    def truncate(self: Self, size: int | None = None) -> None:
        self.__check_open()
        if size is not None:
            size = index(size)
            if size < 0:
                raise ValueError(f'Negative size value {size}')

        if not self.__mem.closed:
            size = self.__mem.tell() if size is None else size
            with self.__mem.getbuffer() as buffer:
                stored = buffer.nbytes

            self.__mem.truncate(min(size, stored))
            self.__size = size
            return

        self.__storage().truncate(size)

    def write(self: Self, data: bytes) -> int:
        self.__check_open()
        if not self.__mem.closed:
            end = self.__mem.tell() + len(data)

            if not data:
                return 0

            if max(end, self.__size) > self.__max_size:
                self.__rollover()
            else:
                ret = self.__mem.write(data)
                self.__size = max(self.__size, end)
                return ret

        return self.__storage().write(data)

    def flush(self: Self) -> None:
        self.__check_open()
        if self.__disk is not None:
            self.__disk.flush()

    def close(self: Self) -> None:
        self.__mem.close()

        if self.__disk is not None:
            self.__disk.close()

    @property
    def name(self: Self) -> str | Path:
        '''The path of the on-disk storage, which is created if the file is still in memory.

           ValueError is raised if the file was closed before storage was allocated.'''
        return self.__storage().name

    @property
    def closed(self: Self) -> bool:
        return self.__mem.closed and (self.__disk is None or self.__disk.closed)
