# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZIP archive handling for PyRMTK.'''

from __future__ import annotations

import logging
import zipfile

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from .canonical_path import CanonicalPath, select_archive_member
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
    def extract(cls: type[Zip], path: Path, target: Path) -> None:
        cpath = CanonicalPath.from_path(path)

        with zipfile.ZipFile(cpath.archive, 'r') as z:
            member = select_archive_member(path, z.namelist())

            with z.open(member, 'r') as s, target.open('w+b') as t:
                t.truncate(0)
                copyfileobj(s, t, 1024 * 1024)

    @classmethod
    def members(cls: type[Zip], path: Path) -> list[str]:
        cpath = CanonicalPath.from_path(path)

        with zipfile.ZipFile(cpath.archive, 'r') as z:
            return z.namelist()
