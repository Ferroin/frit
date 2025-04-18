# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
import logging
import os

from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, CanonicalPath, HandlerInfo

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class GzipHandler(BaseHandler):
    '''Handler for gzip compressed files.'''
    META = HandlerInfo(
        name='gzip',
        archive=False,
        types={
            '.gz': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        with gzip.open(path, 'rb') as f:
            return (CanonicalPath(path), self.tempfile(f))


__all__ = (
    'GzipHandler',
)
