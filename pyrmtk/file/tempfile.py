# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom temporary file code for PyRMTK.'''

from __future__ import annotations

import os

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Self

from .chunked import ChunkedFile
from .spool import SpooledFile
from ..types import RWFileBase

if TYPE_CHECKING:
    from types import TracebackType


class ChunkedTempFile(RWFileBase):
    '''Use a pyrmtk.file.chunked.ChunkedFile instance as a temporary file.

       This creates a tempfile.TemporaryDirectory instance and then uses
       it as the root for a ChunkedFile instance.

       The `prefix`, `suffix`, and `dir` parameters are passed directly
       to the tempfile.TemporaryDirectory constructor.

       The remaining parameters are passed directly to the
       pyrmtk.file.chunked.ChunkedFile constructor.'''
    __slots__ = (
        '__dir',
        '__file',
    )

    def __init__(
        self: Self,
        prefix: str | None = None,
        suffix: str | None = None,
        dir: str | None = None,
        block_cache: int = 32,
        index_cache: int = 256,
        block_size: int = 0x100000,
        leaf_characters: int = 2,
        hash_characters: int = 2,
        hash_levels: int = 2,
        compression_level: int = 3,
        compression_threads: int = 1,
    ) -> None:
        self.__dir: None | TemporaryDirectory = TemporaryDirectory(
            prefix=prefix,
            suffix=suffix,
            dir=dir,
            ignore_cleanup_errors=True,
        )
        self.__file: None | ChunkedFile = ChunkedFile(
            dir=Path(self.__dir.name),
            block_cache=block_cache,
            index_cache=index_cache,
            block_size=block_size,
            leaf_characters=leaf_characters,
            hash_characters=hash_characters,
            hash_levels=hash_levels,
            compression_level=compression_level,
            compression_threads=compression_threads,
        )

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    def __del__(self: Self) -> None:
        self.close()

    def close(self: Self) -> None:
        self.__file = None
        self.__dir = None

    @property
    def closed(self: Self) -> bool:
        return self.__file is None

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET) -> int:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')

        return self.__file.seek(offset, whence)

    def tell(self: Self) -> int:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')

        return self.__file.tell()

    def truncate(self: Self, size: int | None = None) -> None:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')

        return self.__file.truncate(size)

    def read(self: Self, size: int = -1) -> bytes:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')

        return self.__file.read(size)

    def write(self: Self, data: bytes) -> int:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')

        return self.__file.write(data)

    def flush(self: Self) -> None:
        if self.__file is None:
            raise OSError('Attempting to operate on closed file.')


class SpooledChunkedTempFile(SpooledFile):
    '''SpooledFile wrapper around ChunkedTempFile.'''
    def __init__(
        self: Self,
        max_size: int = 16 * 1024 * 1024,
        prefix: str | None = None,
        suffix: str | None = None,
        dir: str | None = None,
        block_cache: int = 32,
        index_cache: int = 256,
        block_size: int = 0x100000,
        leaf_characters: int = 2,
        hash_characters: int = 2,
        hash_levels: int = 2,
        compression_level: int = 3,
        compression_threads: int = 1,
    ) -> None:
        super().__init__(
            ChunkedTempFile(
                prefix=prefix,
                suffix=suffix,
                dir=dir,
                block_cache=block_cache,
                index_cache=index_cache,
                block_size=block_size,
                leaf_characters=leaf_characters,
                hash_characters=hash_characters,
                hash_levels=hash_levels,
                compression_level=compression_level,
                compression_threads=compression_threads,
            ),
            max_size=max_size,
        )
