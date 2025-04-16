# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
import logging
import os

from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, HandlerInfo

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class GzipHandler(BaseHandler):
    '''Handler for gzip compressed files.'''
    INFO = HandlerInfo(
        name='gzip',
        archive=False,
        types={
            '.gz': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[Path, ROBinaryFile] | None:
        with gzip.open(path, 'rb') as f:
            sz = f.seek(0, os.SEEK_END)
            f.seek(0, os.SEEK_SET)
            return (path, self.tempfile(f, sz))


__all__ = (
    'GzipHandler',
)
