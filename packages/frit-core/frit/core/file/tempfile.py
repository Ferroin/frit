# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom tempfile types for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.chunked',
    'frit.core.types.file',
    'frit.core.util',
    'io',
    'logging',
    'os',
    'pathlib',
    'tempfile',
    'typing',
)

import logging
import os

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from .chunked import ChunkedFile
from ..types.file import RWFileBase
from ..util import copy_file_data

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


class CompressedTempFile(RWFileBase):
    '''Class for compressed temporary files.

       Internally this uses a frit.core.file.chunked.ChunkedFile() instance
       for the data storage.'''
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
        compression_level: int = 3,
    ) -> None:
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
       - Truncating to a size larger than the in-memory buffer extends
         the file with zero bytes. While the file is in memory, those
         bytes are not stored, and rollover is deferred until data is
         written to a file larger than the rollover threshold.

       The CompressedTempFile stores on-disk data using ChunkedFile.'''
    __slots__ = (
        '__disk',
        '__max_size',
        '__mem',
        '__size',
    )

    def __init__(
        self: Self,
        /, *,
        suffix: str | None = None,
        prefix: str | None = 'frit-',
        dir: str | None = None,
        max_size: int = 1024 * 1024 * 128,
    ) -> None:
        self.__disk = CompressedTempFile(
            suffix=suffix,
            prefix=prefix,
            dir=dir,
        )
        self.__mem = BytesIO(b'')
        self.__max_size = max_size
        # The logical size of the in-memory file. Bytes past the end of
        # the buffer up to this size are zero and not stored.
        self.__size = 0

    def __rollover(self: Self) -> None:
        if self.__mem.closed:
            return

        _LOGGER.debug(f'Tempfile size exceeded {self.__max_size} bytes, rolling over to disk')

        cur = self.__mem.tell()
        self.__mem.seek(0, os.SEEK_SET)
        self.__disk.seek(0, os.SEEK_SET)
        copy_file_data(self.__mem, self.__disk, buffer_size=1024 * 1024)
        self.__disk.truncate(self.__size)
        self.__disk.seek(cur)
        self.__mem.close()

    def read(self: Self, size: int = -1) -> bytes:
        if not self.__mem.closed:
            pos = self.__mem.tell()
            available = max(self.__size - pos, 0)
            count = available if size < 0 else min(size, available)
            data = self.__mem.read(count)
            self.__mem.seek(pos + count)
            return data.ljust(count, b'\0')

        return self.__disk.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if not self.__mem.closed:
            if whence == os.SEEK_END:
                return self.__mem.seek(self.__size + offset, os.SEEK_SET)

            return self.__mem.seek(offset, whence)

        return self.__disk.seek(offset, whence)

    def tell(self: Self) -> int:
        if not self.__mem.closed:
            return self.__mem.tell()

        return self.__disk.tell()

    def truncate(self: Self, size: int | None = None) -> None:
        if not self.__mem.closed:
            size = self.__mem.tell() if size is None else size

            if size < 0:
                raise ValueError(f'Negative size value {size}')

            with self.__mem.getbuffer() as buffer:
                stored = buffer.nbytes

            self.__mem.truncate(min(size, stored))
            self.__size = size
            return

        self.__disk.truncate(size)

    def write(self: Self, data: bytes) -> int:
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

        return self.__disk.write(data)

    def flush(self: Self) -> None:
        self.__disk.flush()

    def close(self: Self) -> None:
        self.__mem.close()
        self.__disk.close()

    @property
    def name(self: Self) -> str | Path:
        return self.__disk.name

    @property
    def closed(self: Self) -> bool:
        return self.__disk.closed and self.__mem.closed
