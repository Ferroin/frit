# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for xz-compressed files.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.node',
    'frit.core.util',
    'lzma',
    'typing',
)

import lzma

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload

from ..node import WritableCompressedFile, get_node
from ...util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class XZ(
    WritableCompressedFile,
    name='XZ/LZMA compressed file',
    id='xz',
    aliases=frozenset({
        'lzma',
        'lzma2',
    }),
    file_extensions=frozenset({
        '.xz',
        '.lzma',
    }),
    priority=1000,
):
    '''Container class for handling of XZ/LZMA compressed files.

       Files are written in the legacy LZMA format when their name has
       a `.lzma` extension, and in the XZ format otherwise.'''
    __slots__ = ()

    @staticmethod
    def _write_format(path: Path) -> int:
        return lzma.FORMAT_ALONE if path.suffix.lower() == '.lzma' else lzma.FORMAT_XZ

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Opening for writing creates a new file, raising FileExistsError
           if the path already exists.'''
        if mode == 'w':
            return cast('WRBinaryFile', lzma.open(self.path, 'xb', format=self._write_format(self.path)))

        return cast('ROBinaryFile', lzma.open(self.path, 'rb'))

    @classmethod
    def _structure_match(cls: type[XZ], path: Path) -> bool:
        try:
            with lzma.open(path, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[XZ], source: ROBinary, target: Path, name: str = '') -> XZ:
        with lzma.open(target, 'xb', format=cls._write_format(target), preset=9 | lzma.PRESET_EXTREME) as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)
