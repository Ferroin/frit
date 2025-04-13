# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File wrapper that stores data in memory until a specific size limit is hit.'''

from __future__ import annotations

import os

from io import BytesIO
from shutil import copyfileobj
from typing import TYPE_CHECKING, Self

from ..types.file import RWBinaryFile, RWFileBase

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


class SpooledFile(RWFileBase):
    '''File wrapper that writes to memory until a size limit is hit, then flushes to disk.

       This works similarly to tempfile.SpooledTemporaryFile from the
       standard library, with the following differences:

       - It only supports 'w+b' mode.
       - Instead of creating a temporary file, it wraps another existing file-like object.'''
    __slots__ = (
        '__file',
        '__max_size',
        '__mem',
    )

    def __init__(self: Self, file: RWBinaryFile, max_size: int) -> None:
        self.__file = file
        self.__max_size = max_size
        self.__mem = BytesIO()

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    def __del__(self: Self) -> None:
        self.close()

    def rollover(self: Self) -> None:
        if self.__mem.closed:
            return

        cur = self.__mem.tell()
        self.__mem.seek(0, os.SEEK_SET)
        self.__file.seek(0, os.SEEK_SET)
        copyfileobj(self.__mem, self.__file, 1024 * 1024)
        self.__mem.close()
        self.__file.seek(cur, os.SEEK_SET)

    def close(self: Self) -> None:
        self.__mem.close()
        self.__file.close()

    @property
    def name(self: Self) -> str | Path:
        return self.__file.name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed

    def read(self: Self, size: int = -1) -> bytes:
        if self.__mem.closed:
            return self.__file.read(size)

        return self.__mem.read(size)

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET) -> int:
        if self.__mem.closed:
            return self.__file.seek(offset, whence)

        return self.__mem.seek(offset, whence)

    def tell(self: Self) -> int:
        if self.__mem.closed:
            return self.__file.tell()

        return self.__mem.tell()

    def truncate(self: Self, size: int | None = None) -> None:
        if size is None:
            size = 0

        if not self.__mem.closed:
            if size <= self.__max_size:
                self.__mem.truncate(size)
            else:
                self.rollover()

        self.__file.truncate(size)

    def write(self: Self, data: bytes) -> int:
        if not self.__mem.closed:
            if len(data) + self.__mem.tell() > self.__max_size:
                self.rollover()
            else:
                return self.__mem.write(data)

        return self.__file.write(data)

    def flush(self: Self) -> None:
        if not self.__mem.closed:
            self.rollover()

        self.__file.flush()
