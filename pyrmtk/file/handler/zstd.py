# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''zstd compression handling for PyRMTK.'''

from __future__ import annotations

import logging
import os

from typing import TYPE_CHECKING, Final, Self

import pyzstd

from .base import BaseHandler, HandlerInfo
from ..zstd import ROSeekableZstdWrapper, ZstdWrapper
from ...types.file import ROBinaryFile

if TYPE_CHECKING:
    from pathlib import Path

_logger: Final = logging.getLogger(__name__)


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
        if pyzstd.SeekableZstdFile.is_seekable_format_file(path):
            return (path, ROSeekableZstdWrapper(path))

        with ZstdWrapper(path) as f:
            sz = f.seek(0, os.SEEK_END)
            f.seek(0, os.SEEK_SET)
            return (path, self.tempfile(f, sz))


__all__ = (
    'ZstdHandler',
)
