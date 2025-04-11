# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Custom type hint types for PyRMTK.'''

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self, runtime_checkable

if TYPE_CHECKING:
    from types import TracebackType


@runtime_checkable
@dataclass
class Dataclass(Protocol):
    '''Runtime checkable protocol for dataclasses.'''


class ROBinaryFile(Protocol):
    '''Protocol for read-only binary file-like objects as used by PyRMTK.'''
    def __enter__(self: Self) -> Self: ...

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None: ...

    def read(self: Self, size: int = -1) -> bytes: ...

    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    def tell(self: Self) -> int: ...

    def close(self: Self) -> None: ...

    @property
    def closed(self: Self) -> bool: ...


class ROFileBase(ABC, ROBinaryFile):
    '''ABC for our own internal read-only file implementations.

       This enforces compliance with the ROBinaryFile protocol.'''
    @abstractmethod
    def __enter__(self: Self) -> Self: ...

    @abstractmethod
    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None: ...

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


class RWBinaryFile(ROBinaryFile, Protocol):
    '''Protocol for read-write binary file-like objects as used by PyRMTK.'''
    def truncate(self: Self, size: int | None = None) -> None: ...

    def write(self: Self, data: bytes) -> int: ...

    def flush(self: Self) -> None: ...


class RWFileBase(ABC, RWBinaryFile):
    '''ABC for our own internal read-write file implementations.

       This enforces compliance with the RWBinaryFile protocol.'''
    @abstractmethod
    def truncate(self: Self, size: int | None = None) -> None: ...

    @abstractmethod
    def write(self: Self, data: bytes) -> int: ...

    @abstractmethod
    def flush(self: Self) -> None: ...
