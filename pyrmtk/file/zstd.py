# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Wrappers for pyzstd types to provide our required file interfaces.'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Any, Final, Literal, Self, overload

import pyzstd

from ..types.file import ROFileBase, RWFileBase

if TYPE_CHECKING:
    from pathlib import Path

_logger: Final = logging.getLogger(__name__)


class ZstdWrapper(ROFileBase):
    '''Wrapper for pyzstd.ZstdFile to conform with ROBinaryFile protocol.'''
    __slots__ = (
        '__file',
        '__name',
    )

    def __init__(self: Self, path: str | Path) -> None:
        self.__file = pyzstd.open(path, 'rb')
        self.__name = path

    def read(self: Self, size: int = -1) -> bytes:
        return self.__file.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.__file.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.__file.tell()

    def close(self: Self) -> None:
        self.__file.close()

    @property
    def name(self: Self) -> str | Path:
        return self.__name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed


class ROSeekableZstdWrapper(ROFileBase):
    '''Wrapper for pyzstd.SeekableZstdFile to conform with ROBinaryFile protocol.'''
    __slots__ = (
        '__file',
        '__name',
    )

    def __init__(self: Self, path: str | Path) -> None:
        self.__file = pyzstd.SeekableZstdFile(
            path,
            mode='rb',
        )
        self.__name = path

    def read(self: Self, size: int = -1) -> bytes:
        return self.__file.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self.__file.seek(offset, whence)

    def tell(self: Self) -> int:
        return self.__file.tell()

    def close(self: Self) -> None:
        self.__file.close()

    @property
    def name(self: Self) -> str | Path:
        return self.__name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed


class RWSeekableZstdWrapper(RWFileBase):
    '''Wrapper for pyzstd.SeekableZstdFile to conform with RWBinaryFile protocol.'''
    __slots__ = (
        '__file',
        '__name',
    )

    def __init__(self: Self, path: str | Path, level: int = 3, max_block: int = 1024 * 1024) -> None:
        self.__file = pyzstd.SeekableZstdFile(
            path,
            mode='wb',
            level_or_option=level,
            max_frame_content_size=max_block,
        )
        self.__name = path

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
        return self.__name

    @property
    def closed(self: Self) -> bool:
        return self.__file.closed


@overload
def open(
    filename: str | Path,
    mode: Literal['rb'],
    *_args: Any,
    level: int = 22,
    max_block: int = 1024 * 1024,
    **_kwargs: Any,
) -> ZstdWrapper | ROSeekableZstdWrapper: ...


@overload
def open(
    filename: str | Path,
    mode: Literal['wb'],
    *_args: Any,
    level: int = 22,
    max_block: int = 1024 * 1024,
    **_kwargs: Any,
) -> RWSeekableZstdWrapper: ...


def open(
    filename: str | Path,
    mode: Literal['rb'] | Literal['wb'],
    *_args: Any,
    level: int = 22,
    max_block: int = 1024 * 1024,
    **_kwargs: Any,
) -> ZstdWrapper | ROSeekableZstdWrapper | RWSeekableZstdWrapper:
    match mode:
        case 'rb':
            if pyzstd.SeekableZstdFile.is_seekable_format_file(filename):
                return ROSeekableZstdWrapper(filename)

            return ZstdWrapper(filename)
        case 'wb':
            return RWSeekableZstdWrapper(
                filename,
                level=level,
                max_block=max_block,
            )
        case _:
            raise ValueError('Mode must be "rb" or "wb"')


__all__ = (
    'ROSeekableZstdWrapper',
    'RWSeekableZstdWrapper',
    'ZstdWrapper',
)
