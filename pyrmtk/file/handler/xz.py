# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''XZ compression handling for PyRMTK.'''

from __future__ import annotations

import logging
import lzma
import os

from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, CanonicalPath, HandlerInfo

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class XZHandler(BaseHandler):
    '''Handler for xz compressed files.'''
    META = HandlerInfo(
        name='xz',
        archive=False,
        types={
            '.lzma': 10,
            '.xz': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        with lzma.open(path, 'rb') as f:
            sz = f.seek(0, os.SEEK_END)
            f.seek(0, os.SEEK_SET)
            return (CanonicalPath(path), self.tempfile(f, sz))


__all__ = (
    'XZHandler',
)
