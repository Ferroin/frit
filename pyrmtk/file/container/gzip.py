# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
import logging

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
    def extract(cls: type[GZip], path: Path, target: Path) -> None:
        with gzip.open(path, 'rb') as s, target.open('w+b') as t:
            t.truncate(0)
            copyfileobj(s, t, 1024 * 1024)

    @classmethod
    def create(cls: type[GZip], members: Sequence[Path], target: Path, **flags: int | bool) -> None:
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
                copyfileobj(f, g, 1024 * 1024)

    @classmethod
    def _direct_convert(cls: type[GZip], source: Container, target: Path, **flags: int | bool) -> None:
        level = flags.get('level', 9)
        _logger.info(f'Converting {source.name} to GZip at {target}')

        with target.open('xb') as t:
            with gzip.GzipFile(
                filename=source.canonical_path.member,
                mode='wb',
                compresslevel=level,
                fileobj=t,
            ) as g:
                copyfileobj(source, g, 1024 * 1024)
