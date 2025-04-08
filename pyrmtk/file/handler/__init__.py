# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Archive and compression format handler code for PyRMTK.'''

from __future__ import annotations

from typing import TYPE_CHECKING

from .bzip2 import HANDLERS as BZ2_HANDLERS
from .gzip import HANDLERS as GZ_HANDLERS
from .xz import HANDLERS as XZ_HANDLERS
from .zip import HANDLERS as ZIP_HANDLERS
from .zstd import HANDLERS as ZSTD_HANDLERS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from ...types import ROBinaryFile

HANDLERS: dict[str, Callable[[Path], tuple[Path, ROBinaryFile]]] = dict()
HANDLERS |= BZ2_HANDLERS
HANDLERS |= GZ_HANDLERS
HANDLERS |= XZ_HANDLERS
HANDLERS |= ZIP_HANDLERS
HANDLERS |= ZSTD_HANDLERS

try:
    import libarchive  # noqa: F401
except ImportError:
    pass
else:
    from .archive import HANDLERS as ARCHIVE_HANDLERS
    HANDLERS |= ARCHIVE_HANDLERS


def get_handler(p: Path) -> Callable[[Path], tuple[Path, ROBinaryFile]] | None:
    '''Return a handler for the specified path based on the filename.

       If no handler matches, return None instead.'''
    for ext, handler in HANDLERS.items():
        if ext == p.suffix:
            return handler

        if f'{ext}#' in p.name:
            return handler

    return None


__all__ = (
    'HANDLERS',
    'get_handler',
)
