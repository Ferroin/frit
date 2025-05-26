# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''XZ/LZMA compression handling for PyRMTK.'''

from __future__ import annotations

import logging
import lzma

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from .exceptions import TooManyMembers
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class XZ(Container):
    '''Container format for xz/lzma compressed files.'''
    META = ContainerMeta(
        name='XZ/LZMA',
        id='xz',
        aliases=frozenset({
            'lzma',
        }),
        file_extensions=frozenset({
            '.lzma',
            '.xz',
        }),
        archive=False,
        readable=True,
        writable=True,
    )

    @classmethod
    def _get_file(cls: type[XZ], path: Path) -> tuple[ROBinaryFile, bool]:
        return (lzma.open(path, 'rb'), False)

    @classmethod
    def file_match(cls: type[XZ], path: Path) -> FormatMatch:
        if super().file_match(path) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        f, _ = cls._get_file(path)

        try:
            f.read()
        except lzma.LZMAError:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH

    @classmethod
    def extract(cls: type[XZ], path: Path, target: Path) -> None:
        with lzma.open(path, 'rb') as s, target.open('w+b') as t:
            t.truncate(0)
            copyfileobj(s, t, 1024 * 1024)

    @classmethod
    def create(cls: type[XZ], members: Sequence[Path], target: Path, **flags: int | bool) -> None:
        if len(members) > 1:
            raise TooManyMembers('XZ containers may only contain one member.')

        level = flags.get('level', 9)
        extreme = flags.get('extreme', True)
        preset = level | (lzma.PRESET_EXTREME if extreme else 0)
        member = members[0]
        _logger.info(f'Creating {target} by compressiong {member}')

        with target.open('xb') as t, member.open('rb') as f:
            with lzma.LZMAFile(
                filename=t,
                mode='wb',
                preset=preset,
                format=lzma.FORMAT_XZ,
                check=lzma.CHECK_CRC64,
            ) as g:
                copyfileobj(f, g, 1024 * 1024)

    @classmethod
    def _direct_convert(cls: type[XZ], source: Container, target: Path, **flags: int | bool) -> None:
        level = flags.get('level', 9)
        extreme = flags.get('extreme', True)
        preset = level | (lzma.PRESET_EXTREME if extreme else 0)
        _logger.info(f'Converting {source.name} to XZ at {target}')

        with target.open('xb') as t:
            with lzma.LZMAFile(
                filename=t,
                mode='wb',
                preset=preset,
                format=lzma.FORMAT_XZ,
                check=lzma.CHECK_CRC64,
            ) as g:
                copyfileobj(source, g, 1024 * 1024)
