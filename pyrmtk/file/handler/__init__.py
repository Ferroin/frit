# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Archive and compression format handler code for PyRMTK.

   Archive and compression format handling is done via a prioritized
   plugin system that matches on file extensions. The stock version of
   PyRMTK provides support for:

   - gzip, bzip2, and xz compressed files using Python’s standard library modules.
   - zstd compressed files using pyzstd.
   - zip archives using either Python’s standard library modules or libarchive.
   - 7-zip, RAR, LHA/LZH, and XAR archives using libarchive.

   Users can provide their own additional format handlers as plugins. For
   details, see pyrmtk.file.handler.base.'''

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Final

from .base import REGISTRY, CanonicalPath

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

__HANDLER_MODULES: Final = (
    'archive',
    'bzip2',
    'gzip',
    'xz',
    'zip',
    'zstd',
)

for mod in __HANDLER_MODULES:
    import_module(f'.{mod}', package=__package__)


def get_fileobj(path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
    '''Handle a given path using the built-in registry.

       Returns either a tuple of canonical path and file object, or None
       if no handler handled the file.'''
    return REGISTRY.handle(path)


__all__ = (
    'REGISTRY',
    'CanonicalPath',
    'get_fileobj',
)
