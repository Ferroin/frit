# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''bzip2 compression handling for PyRMTK.'''

from __future__ import annotations

import bz2
import logging
import os

from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, CanonicalPath, HandlerInfo

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class BZip2Handler(BaseHandler):
    '''Handler for bzip2 compressed files.'''
    META = HandlerInfo(
        name='bzip2',
        archive=False,
        types={
            '.bz2': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        with bz2.open(path, 'rb') as f:
            sz = f.seek(0, os.SEEK_END)
            f.seek(0, os.SEEK_SET)
            return (CanonicalPath(path), self.tempfile(f, sz))


__all__ = (
    'BZip2Handler',
)
