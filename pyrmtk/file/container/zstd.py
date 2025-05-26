# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''zstd compression handling for PyRMTK.'''

from __future__ import annotations

import logging

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

import pyzstd

from .base import Container, ContainerMeta
from .exceptions import TooManyMembers
from ..zstd import ROSeekableZstdWrapper, ZstdWrapper
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class Zstd(Container):
    '''Container format for zstd compressed files.'''
    META = ContainerMeta(
        name='zstandard',
        id='zstd',
        aliases=frozenset({
            'zstandard',
        }),
        file_extensions=frozenset({
            '.zst',
            '.zstd',
        }),
        archive=False,
        readable=True,
        writable=True,
    )

    @classmethod
    def _get_file(cls: type[Zstd], path: Path) -> tuple[ROBinaryFile, bool]:
        if pyzstd.SeekableZstdFile.is_seekable_format_file(path):
            return (
                ROSeekableZstdWrapper(path),
                True,
            )

        return (
            ZstdWrapper(path),
            False,
        )

    @classmethod
    def file_match(cls: type[Zstd], path: Path) -> FormatMatch:
        if super().file_match(path) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        if pyzstd.SeekableZstdFile.is_seekable_format_file(path):
            return FormatMatch.FULL_MATCH

        f = pyzstd.open(path, 'rb')

        try:
            f.read()
        except pyzstd.ZstdError:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH

    @classmethod
    def extract(cls: type[Zstd], path: Path, target: Path) -> None:
        with pyzstd.open(path, 'rb') as s, target.open('w+b') as t:
            t.truncate(0)
            copyfileobj(s, t, 1024 * 1024)

    @classmethod
    def create(cls: type[Zstd], members: Sequence[Path], target: Path, **flags: int | bool) -> None:
        if len(members) > 1:
            raise TooManyMembers('Zstd containers may only contain one member.')

        level = flags.get('level', 22)
        member = members[0]
        _logger.info(f'Creating {target} by compressiong {member}')

        with target.open('xb') as t, member.open('rb') as f:
            with pyzstd.SeekableZstdFile(
                filename=t,
                mode='ab',
                level_or_option={
                    pyzstd.CParameter.compressionLevel: level,
                    pyzstd.CParameter.checksumFlag: 1,
                },
                max_frame_content_size=1024 * 1024,
            ) as g:
                copyfileobj(f, g, 1024 * 1024)

    @classmethod
    def _direct_convert(cls: type[Zstd], source: Container, target: Path, **flags: int | bool) -> None:
        level = flags.get('level', 22)
        _logger.info(f'Converting {source.name} to Zstd at {target}')

        with target.open('xb') as t:
            with pyzstd.SeekableZstdFile(
                filename=t,
                mode='ab',
                level_or_option={
                    pyzstd.CParameter.compressionLevel: level,
                    pyzstd.CParameter.checksumFlag: 1,
                },
                max_frame_content_size=1024 * 1024,
            ) as g:
                copyfileobj(source, g, 1024 * 1024)
