# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''bzip2 compression handling for PyRMTK.'''

from __future__ import annotations

import bz2
import logging

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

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
    def extract(cls: type[BZip2], path: Path, target: Path) -> None:
        with bz2.open(path, 'rb') as s, target.open('w+b') as t:
            t.truncate(0)
            copyfileobj(s, t, 1024 * 1024)
