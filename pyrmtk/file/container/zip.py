# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZIP archive handling for PyRMTK.'''

from __future__ import annotations

import logging
import zipfile

from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta, select_archive_member
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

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
    )

    @classmethod
    def _get_file(cls: type[Zip], path: Path) -> tuple[ROBinaryFile, bool]:
        with zipfile.ZipFile(path, 'r') as z:
            member = select_archive_member(path, z.namelist())

            return (z.open(member, 'r'), False)

    @classmethod
    def file_match(cls: type[Zip], path: Path) -> FormatMatch:
        if path.suffix not in cls.META.file_extensions:
            return FormatMatch.NO_MATCH

        if zipfile.is_zipfile(path):
            return FormatMatch.FULL_MATCH

        return FormatMatch.BAD_STRUCTURE

    @classmethod
    def extract(cls: type[Zip], path: Path, target: Path) -> None:
        with zipfile.ZipFile(path, 'r') as z:
            member = select_archive_member(path, z.namelist())
            z.extract(member, path=target)

    @classmethod
    def members(cls: type[Zip], path: Path) -> list[str]:
        with zipfile.ZipFile(path, 'r') as z:
            return z.namelist()
