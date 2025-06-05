# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZIP archive handling for PyRMTK.'''

from __future__ import annotations

import logging
import zipfile

from typing import TYPE_CHECKING, Final, cast

from .base import Container, ContainerMeta
from .canonical_path import CanonicalPath, select_archive_member
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

_logger: Final = logging.getLogger(__name__)


class Zip(Container):
    '''Container format for zip archive files.'''
    META = ContainerMeta(
        name='zip',
        id='zip',
        file_extensions=frozenset({
            '.zip',
        }),
        archive=True,
        readable=True,
        writable=True,
    )

    @classmethod
    def _get_file(cls: type[Zip], path: Path) -> tuple[ROBinaryFile, bool]:
        cpath = CanonicalPath.from_path(path)

        with zipfile.ZipFile(cpath.archive, 'r') as z:
            member = select_archive_member(path, z.namelist())

            return (z.open(member, 'r'), False)

    @classmethod
    def file_match(cls: type[Zip], path: Path) -> FormatMatch:
        cpath = CanonicalPath.from_path(path)

        if super().file_match(cpath.archive) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        if zipfile.is_zipfile(cpath.archive):
            return FormatMatch.FULL_MATCH

        return FormatMatch.BAD_STRUCTURE

    @classmethod
    def extract(
        cls: type[Container],
        path: Path,
        target: Path,
        /,
    ) -> None:
        cpath = CanonicalPath.from_path(path)

        with zipfile.ZipFile(cpath.archive, 'r') as z:
            member = select_archive_member(path, z.namelist())

            with z.open(member, 'r') as s, target.open('xb') as t:
                copy_file_data(s, cast(RWBinaryFile, t))

    @classmethod
    def members(cls: type[Zip], path: Path) -> list[str]:
        cpath = CanonicalPath.from_path(path)

        with zipfile.ZipFile(cpath.archive, 'r') as z:
            return z.namelist()

    @classmethod
    def create(
        cls: type[Container],
        members: Sequence[Path],
        target: Path,
        /,
        **flags: int | bool,
    ) -> None:
        level = flags.get('level', 9)
        _logger.info(f'Creating ZIP archive {target}')

        with zipfile.ZipFile(
            target,
            mode='x',
            compression=zipfile.ZIP_DEFLATED,
            allowZip64=True,
            compresslevel=level,
            strict_timestamps=False,
        ) as z:
            for member in members:
                if member.stat().st_size < 1024:
                    _logger.info(f'Storing {member}')
                    z.write(
                        member,
                        arcname=member.name,
                        compress_type=zipfile.ZIP_STORED,
                    )
                else:
                    _logger.info(f'Deflating {member}')
                    z.write(
                        member,
                        arcname=member.name,
                        compress_type=zipfile.ZIP_DEFLATED,
                    )
