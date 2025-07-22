# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for xz-compressed files.'''

from __future__ import annotations

import lzma

from typing import TYPE_CHECKING, Self

from .base import Compressed, WritableContainer
from ...util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinary, WRBinary


class XZ(
    Compressed, WritableContainer,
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
):
    '''Container class for handling of XZ/LZMA compressed files.'''
    def extract(self: Self, target: WRBinary) -> None:
        with lzma.open(self.path, 'rb') as src:
            copy_file_data(src, target)

    def convert(self: Self, container: type[WritableContainer], target: Path) -> None:
        with lzma.open(self.path, 'rb') as src:
            container.create(src, self.name, target)

    @classmethod
    def create(cls: type[XZ], source: ROBinary, _filename: str, target: Path) -> None:
        with lzma.open(target, 'wb', format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME) as tgt:
            copy_file_data(source, tgt)

    @classmethod
    def _structure_match(cls: type[XZ], path: Path) -> bool:
        try:
            lzma.open(path, 'rb')
        except Exception:
            return False

        return True
