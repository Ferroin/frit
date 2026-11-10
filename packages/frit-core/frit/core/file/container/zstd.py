# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for zstandard compressed files.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression',
    'frit.core.file.node',
    'frit.core.util',
    'typing',
)

from compression import zstd
from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload

from ..node import WritableCompressedFile, get_node
from ...util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path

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
                return cast('ROBinaryFile', zstd.open(self.path, mode='rb'))
            case 'w':
                return cast('WRBinaryFile', zstd.open(self.path, mode='xb'))
            case _:
                raise RuntimeError

    @classmethod
    def _structure_match(cls: type[Zstd], path: Path) -> bool:
        try:
            with zstd.open(path, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[Zstd], source: ROBinary, target: Path, name: str = '') -> Zstd:
        with zstd.open(target, mode='xb', level=22) as tgt:
            # Starting a frame also ensures an empty source produces valid compressed data.
            tgt.write(b'')
            copy_file_data(source, tgt)

        return get_node(target, cls)
