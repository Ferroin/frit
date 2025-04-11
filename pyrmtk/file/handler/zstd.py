# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''zstd compression handling for PyRMTK.'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Final, Self

import pyzstd

from .base import BaseHandler, HandlerInfo

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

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
        with pyzstd.open(path, 'rb') as f:
            return (path, self.tempfile(f))


__all__ = (
    'ZstdHandler',
)
