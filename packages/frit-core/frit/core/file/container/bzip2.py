# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for bz2-compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import bz2

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ..expansion import open_shared_decoder
lazy from ...util import copy_file_data, new_output, open_shared, refuse_existing_path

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
    priority=PRIORITY_DIRECTORY,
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
        if mode == 'w':
            refuse_existing_path(self.path)
            return cast('WRBinaryFile', bz2.open(self.path, 'xb'))
        return self.open_sequential()

    def open_sequential(self: Self) -> ROBinaryFile:
        return open_shared_decoder(self.path, lambda file: cast('ROBinaryFile', bz2.open(file, 'rb')))

    @classmethod
    def _structure_match(cls: type[Bzip2], path: Path) -> bool:
        try:
            with open_shared(path) as source, bz2.open(source, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[Bzip2], source: ROBinary, target: Path, name: str = '') -> Bzip2:
        with new_output(target) as output, bz2.BZ2File(output, mode='wb') as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)


#: The formats provided by this module.
FORMATS: Final = (
    Bzip2,
)
