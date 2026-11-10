# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for bz2-compressed files.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2',
    'frit.core.file.node',
    'frit.core.util',
    'typing',
)

import bz2

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload

from ..node import WritableCompressedFile, get_node
from ...util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class Bzip2(
    WritableCompressedFile,
    name='Bzip2 compressed file',
    id='bzip2',
    aliases=frozenset({
        'bz2',
    }),
    file_extensions=frozenset({
        '.bz2',
    }),
    priority=1000,
):
    '''Container class for handling of Bzip2 compressed files.'''
    __slots__ = ()
    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Opening for writing creates a new file, raising FileExistsError
           if the path already exists.'''
        return cast('ROBinaryFile | WRBinaryFile', bz2.open(self.path, 'xb' if mode == 'w' else 'rb'))

    @classmethod
    def _structure_match(cls: type[Bzip2], path: Path) -> bool:
        try:
            with bz2.open(path, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[Bzip2], source: ROBinary, target: Path, name: str = '') -> Bzip2:
        with bz2.BZ2File(target, mode='xb') as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)
