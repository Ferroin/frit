# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''bzip2 compression handling for PyRMTK.'''

from __future__ import annotations

import bz2
import logging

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


class BZip2(Container):
    '''Container format for bzip2 compressed files.'''
    META = ContainerMeta(
        name='bzip2',
        id='bzip2',
        aliases=frozenset({
            'bz2',
        }),
        file_extensions=frozenset({
            '.bz2',
        }),
        archive=False,
        readable=True,
        writable=True,
    )

    @classmethod
    def _get_file(cls: type[BZip2], path: Path) -> tuple[ROBinaryFile, bool]:
        return (bz2.open(path, 'rb'), False)

    @classmethod
    def file_match(cls: type[BZip2], path: Path) -> FormatMatch:
        if super().file_match(path) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        f, _ = cls._get_file(path)

        try:
            f.read()
        except OSError:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH

    @classmethod
    def extract(
        cls: type[BZip2],
        path: Path,
        target: Path,
        /,
    ) -> None:
        with bz2.open(path, 'rb') as s, target.open('w+b') as t:
            t.truncate(0)
            copy_file_data(s, cast(RWBinaryFile, t))

    @classmethod
    def create(
        cls: type[BZip2],
        members: Sequence[Path],
        target: Path,
        /,
        **flags: int | bool,
    ) -> None:
        if len(members) > 1:
            raise TooManyMembers('Bzip2 containers may only contain one member.')

        level = flags.get('level', 9)
        member = members[0]
        _logger.info(f'Creating {target} by compressiong {member}')

        with target.open('xb') as t, member.open('rb') as f:
            with bz2.BZ2File(
                filename=t,
                mode='wb',
                compresslevel=level,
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
        _logger.info(f'Converting {source.name} to BZip2 at {target}')

        with target.open('xb') as t:
            with bz2.BZ2File(
                filename=t,
                mode='wb',
                compresslevel=level,
            ) as g:
                copy_file_data(t, cast(RWBinaryFile, g))
