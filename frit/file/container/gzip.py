# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for gzip-compressed files.'''

from __future__ import annotations

import gzip

from typing import TYPE_CHECKING, cast, overload

from ..node import WritableCompressedFile, get_node
from ...util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Literal, Self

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
        return cast(ROBinaryFile | WRBinaryFile, gzip.open(self.path, f'{mode}b'))

    @classmethod
    def _structure_match(cls: type[GZip], path: Path) -> bool:
        try:
            gzip.open(path, 'rb')
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[GZip], source: ROBinary, target: Path, name: str = '') -> GZip:
        with target.open('wb') as tgt:
            with gzip.GzipFile(filename=name, mode='wb', fileobj=tgt) as gz:
                copy_file_data(source, gz)

        return get_node(target, cls)
