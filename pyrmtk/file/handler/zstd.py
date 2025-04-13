# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''zstd compression handling for PyRMTK.'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Final, Self

import pyzstd

from .base import BaseHandler, HandlerInfo
from ...types.file import ROBinaryFile, ROFileBase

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


class ZstdHandler(BaseHandler):
    '''Handler for zstd compressed files.'''
    INFO = HandlerInfo(
        name='zstandard',
        archive=False,
        types={
            '.zst': 10,
            '.zstd': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[Path, ROBinaryFile] | None:
        with ZstdWrapper(path) as f:
            return (path, self.tempfile(f))


__all__ = (
    'ZstdHandler',
)
