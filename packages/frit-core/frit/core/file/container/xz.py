# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for xz-compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import lzma

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ...util import copy_file_data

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
    priority=PRIORITY_DIRECTORY,
):
    '''Container class for handling of XZ/LZMA compressed files.

       Both XZ and legacy LZMA files are read, but files are always
       written in the XZ format, whatever their extension.'''
    __slots__ = ()

    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Opening for writing creates a new file, raising FileExistsError
           if the path already exists.'''
        if mode == 'w':
            return cast('WRBinaryFile', lzma.open(self.path, 'xb', format=lzma.FORMAT_XZ))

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
        with lzma.open(target, 'xb', format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME) as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)


#: The formats provided by this module.
FORMATS: Final = (
    XZ,
)
