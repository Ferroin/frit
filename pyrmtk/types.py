# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom type hint types for PyRMTK.'''

from __future__ import annotations

from typing import Protocol, Self


class ROBinaryFile(Protocol):
    '''Protocol for read-only binary file-like objects as used by PyRMTK.'''
    def __enter__(self: Self) -> Self: ...

    def __exit__(self: Self) -> None: ...

    def read(self: Self, size: int = -1) -> bytes: ...

    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    def tell(self: Self) -> int: ...

    def close(self: Self) -> None: ...

    @property
    def closed(self: Self) -> bool: ...


class RWBinaryFile(ROBinaryFile, Protocol):
    '''Protocol for read-write binary file-like objects as used by PyRMTK.'''
    def truncate(self: Self, size: int | None = None) -> None: ...

    def write(self: Self, data: bytes) -> int: ...

    def flush(self: Self) -> None: ...
