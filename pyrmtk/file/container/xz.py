# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''XZ/LZMA compression handling for PyRMTK.'''

from __future__ import annotations

import logging
import lzma

from typing import TYPE_CHECKING, Final, cast

from .base import Container, ContainerMeta
from .exceptions import TooManyMembers
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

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
    def file_match(cls: type[XZ], file: Path) -> FormatMatch:
        if super().file_match(file) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        f, _ = cls._get_file(file)

        try:
            f.read()
        except lzma.LZMAError:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH

    @classmethod
    def extract(
        cls: type[Container],
        path: Path,
        target: Path,
        /,
    ) -> None:
        with lzma.open(path, 'rb') as s, target.open('w+b') as t:
            copy_file_data(s, cast(RWBinaryFile, t))

    @classmethod
    def create(
        cls: type[Container],
        members: Sequence[Path],
        target: Path,
        /,
        **flags: int | bool,
    ) -> None:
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
                copy_file_data(f, cast(RWBinaryFile, g))

    @classmethod
    def _direct_convert(
        cls: type[Container],
        source: Container,
        target: Path,
        /,
        **flags: int | bool,
    ) -> None:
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
                copy_file_data(source, cast(RWBinaryFile, g))
