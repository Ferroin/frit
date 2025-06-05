# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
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


class GZip(Container):
    '''Container format for gzip compressed files.'''
    META = ContainerMeta(
        name='gzip',
        id='gzip',
        aliases=frozenset({
            'gz',
            'zlib',
        }),
        file_extensions=frozenset({
            '.gz',
        }),
        archive=False,
        readable=True,
        writable=True,
    )

    @classmethod
    def _get_file(cls: type[GZip], path: Path) -> tuple[ROBinaryFile, bool]:
        return (gzip.open(path, 'rb'), False)

    @classmethod
    def file_match(cls: type[GZip], path: Path) -> FormatMatch:
        if super().file_match(path) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        try:
            cls._get_file(path)
        except gzip.BadGzipFile:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH

    @classmethod
    def extract(
        cls: type[Container],
        path: Path,
        target: Path,
        /,
    ) -> None:
        with gzip.open(path, 'rb') as s, target.open('xb') as t:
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
            raise TooManyMembers('Gzip containers may only contain one member.')

        level = flags.get('level', 9)
        member = members[0]
        _logger.info(f'Creating {target} by compressiong {member}')

        with target.open('xb') as t, member.open('rb') as f:
            with gzip.GzipFile(
                filename=member.name,
                mode='wb',
                compresslevel=level,
                fileobj=t,
                mtime=member.stat().st_mtime,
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
        _logger.info(f'Converting {source.name} to GZip at {target}')

        with target.open('xb') as t:
            with gzip.GzipFile(
                filename=source.canonical_path.member,
                mode='wb',
                compresslevel=level,
                fileobj=t,
            ) as g:
                copy_file_data(t, cast(RWBinaryFile, g))
