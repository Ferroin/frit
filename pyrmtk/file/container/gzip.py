# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
import logging

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from ...types.format import FormatMatch

if TYPE_CHECKING:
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
