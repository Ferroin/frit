# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for zstandard compressed files.'''

from __future__ import annotations

import sys

from typing import TYPE_CHECKING, cast, overload

from ..node import WritableCompressedFile, get_node
from ...util import copy_file_data

if sys.version_info >= (3, 14):
    from compression import zstd
else:
    from backports import zstd

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Literal, Self

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class Zstd(
    WritableCompressedFile,
    name='Zstd compressed file',
    id='zstd',
    aliases=frozenset({
        'zst',
        'zstandard',
    }),
    file_extensions=frozenset({
        '.zst',
        '.zstd',
    }),
    priority=1000,
):
    '''Container class for handling of Zstd compressed files.'''
    __slots__ = ()
    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        match mode:
            case 'r':
                return cast(ROBinaryFile, zstd.open(self.path, mode='rb'))
            case 'w':
                return cast(WRBinaryFile, zstd.open(self.path, mode='xb'))
            case _:
                raise RuntimeError

    @classmethod
    def _structure_match(cls: type[Zstd], path: Path) -> bool:
        try:
            zstd.open(path, 'rb')
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[Zstd], source: ROBinary, target: Path, name: str = '') -> Zstd:
        with zstd.open(target, mode='xb', level=22) as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)
