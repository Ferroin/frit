# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File protocols and base classes for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'abc',
    'typing',
)

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Final, Protocol, Self

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType


class ROBinary(Protocol):
    '''Minimal protocol for a readable, seekable binary stream.'''
    __slots__ = ()
    def read(self: Self, size: int = -1) -> bytes: ...

    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    def tell(self: Self) -> int: ...


class ROBinaryFile(Protocol):
    '''Protocol for read-only binary file-like objects as used by frit.'''
    __slots__ = ()
    def __enter__(self: Self) -> Self: ...

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None: ...

    def read(self: Self, size: int = -1) -> bytes: ...

    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    def tell(self: Self) -> int: ...

    def close(self: Self) -> None: ...

    @property
    def closed(self: Self) -> bool: ...

    @property
    def name(self: Self) -> str | Path: ...


class ROFileBase(ABC, ROBinaryFile):
    '''ABC for our own internal read-only file implementations.

       This enforces compliance with our ROBinaryFile protocol.'''
    __slots__ = ()

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    @abstractmethod
    def read(self: Self, size: int = -1) -> bytes: ...

    @abstractmethod
    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    @abstractmethod
    def tell(self: Self) -> int: ...

    @abstractmethod
    def close(self: Self) -> None: ...

    @property
    @abstractmethod
    def closed(self: Self) -> bool: ...

    @property
    @abstractmethod
    def name(self: Self) -> str | Path: ...


class WRBinary(Protocol):
    '''Minimal protocol for a writable binary stream.'''
    __slots__ = ()
    def write(self: Self, data: bytes) -> int: ...


class WRBinaryFile(Protocol):
    '''Protocol for writable binary file-like objects as used by frit.'''
    __slots__ = ()
    def __enter__(self: Self) -> Self: ...

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None: ...

    def truncate(self: Self, size: int | None = None) -> None: ...

    def write(self: Self, data: bytes) -> int: ...

    def flush(self: Self) -> None: ...

    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    def tell(self: Self) -> int: ...

    def close(self: Self) -> None: ...

    @property
    def closed(self: Self) -> bool: ...


class RWBinaryFile(ROBinaryFile, Protocol):
    '''Protocol for read-write binary file-like objects as used by frit.'''
    __slots__ = ()
    def truncate(self: Self, size: int | None = None) -> None: ...

    def write(self: Self, data: bytes) -> int: ...

    def flush(self: Self) -> None: ...


class RWFileBase(ROFileBase, ABC, RWBinaryFile):
    '''ABC for our own internal read-write file implementations.

       This enforces compliance with our RWBinaryFile protocol.'''
    __slots__ = ()
    @abstractmethod
    def truncate(self: Self, size: int | None = None) -> None: ...

    @abstractmethod
    def write(self: Self, data: bytes) -> int: ...

    @abstractmethod
    def flush(self: Self) -> None: ...
