# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom tempfile types for pyrmtk.'''

from __future__ import annotations

from io import BytesIO
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Self

from .chunked import ChunkedFile
from ..types.file import RWFileBase

if TYPE_CHECKING:
    from pathlib import Path


def TempFile(
    *,
    size: int,
    suffix: str | None = None,
    prefix: str | None = None,
    dir: str | None = None,
) -> CompressedTempFile | BytesIO:
    '''Return a temporary file of an appropriate type for the given size.

       For files of 128 MiB or less, returns a BytesIO object.

       For files larger than 128 MiB, returns a CompressedTempFile object
       generated using the other parameters.'''
    if size <= 1024 * 1024 * 128:
        return BytesIO()

    return CompressedTempFile(
        prefix=prefix,
        suffix=suffix,
        dir=dir,
    )


class CompressedTempFile(RWFileBase):
    '''Class for compressed temporary files.

       Internally this uses a pyrmtk.file.chunked.ChunkedFile() instance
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
        self.__file = ChunkedFile(
            dir=Path(self.__dir.name),
        )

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

    @property
    def name(self: Self) -> str | Path:
        return self.__file.name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed
