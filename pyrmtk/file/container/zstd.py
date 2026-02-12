# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for zstandard compressed files.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Self, overload

import pyzstd

from .. import zstd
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
    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        match mode:
            case 'r':
                return zstd.open(self.path, 'rb')
            case 'w':
                return zstd.open(self.path, 'wb')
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
        with pyzstd.SeekableZstdFile(target, mode='wb', level_or_option=22, max_frame_content_size=1024 * 1024) as tgt:
            copy_file_data(source, tgt)

        return get_node(target, cls)
