# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for gzip-compressed files.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.node',
    'gzip',
    'shutil',
    'typing',
)

import gzip

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload

from ..node import WritableCompressedFile, get_node

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class GZip(
    WritableCompressedFile,
    name='GZip compressed file',
    id='gzip',
    aliases=frozenset({
        'gz',
    }),
    file_extensions=frozenset({
        '.gz',
    }),
    priority=1000,
):
    '''Container class for handling of GZip compressed files.'''
    __slots__ = ()
    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Opening for writing creates a new file, raising FileExistsError
           if the path already exists.'''
        return cast('ROBinaryFile | WRBinaryFile', gzip.open(self.path, 'xb' if mode == 'w' else 'rb'))

    @classmethod
    def _structure_match(cls: type[GZip], path: Path) -> bool:
        try:
            with gzip.open(path, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[GZip], source: ROBinary, target: Path, name: str = '') -> GZip:
        with target.open('xb') as tgt:
            with gzip.GzipFile(filename=name, mode='wb', fileobj=tgt) as gz:
                copyfileobj(source, gz)

        return get_node(target, cls)
