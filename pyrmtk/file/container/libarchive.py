# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libarchive based container file formats for PyRMTK'''

from __future__ import annotations

import logging

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from .canonical_path import CanonicalPath, select_archive_member
from ..tempfile import SpooledCompressedTempFile
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class LibarchiveBase(Container):
    '''Base class for libarchive-based container formats.'''
    @classmethod
    def supported(cls: type[LibarchiveBase]) -> bool:
        try:
            import libarchive  # noqa: F401
        except ImportError:
            return False

        return cls.META.id in libarchive.FORMATS.keys()

    @classmethod
    def _get_file(cls: type[LibarchiveBase], path: Path) -> tuple[ROBinaryFile, bool]:
        cpath = CanonicalPath.from_path(path)

        import libarchive

        with cpath.archive.open('rb') as f:
            with libarchive.Archive(f) as a:
                member = select_archive_member(path, a.iterpaths())

            file = SpooledCompressedTempFile()
            f.seek(0, 0)

            with libarchive.SeekableArchive(f) as a:
                copyfileobj(a.readstream(member), file, 1024 * 1024)

        file.seek(0, 0)
        return (file, True)

    @classmethod
    def file_match(cls: type[LibarchiveBase], path: Path) -> FormatMatch:
        cpath = CanonicalPath.from_path(path)

        if super().file_match(cpath.archive) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        import libarchive

        if libarchive.is_archive(str(cpath.archive), formats=(cls.META.id,)):
            return FormatMatch.FULL_MATCH

        return FormatMatch.BAD_STRUCTURE

    @classmethod
    def extract(cls: type[LibarchiveBase], path: Path, target: Path) -> None:
        cpath = CanonicalPath.from_path(path)

        import libarchive

        with cpath.archive.open('rb') as f, target.open('w+b') as t:
            with libarchive.Archive(f) as a:
                member = select_archive_member(path, a.iterpaths())

            f.seek(0, 0)

            with libarchive.SeekableArchive(f) as a:
                t.truncate(0)
                copyfileobj(a.readstream(member), t)

    @classmethod
    def members(cls: type[LibarchiveBase], path: Path) -> list[str]:
        cpath = CanonicalPath.from_path(path)

        import libarchive

        with cpath.archive.open('rb') as f:
            with libarchive.Archive(f) as a:
                return list(a.iterpaths())


class SevenZip(LibarchiveBase):
    '''Container format for 7-zip archive files.'''
    META = ContainerMeta(
        name='7-zip',
        id='7zip',
        aliases=frozenset({
            '7z',
        }),
        file_extensions=frozenset({
            '.7z',
        }),
        archive=True,
    )


class RAR(LibarchiveBase):
    '''Container format for RAR archive files.'''
    META = ContainerMeta(
        name='RAR',
        id='rar',
        file_extensions=frozenset({
            '.rar',
        }),
        archive=True,
    )


class XAR(LibarchiveBase):
    '''Container format for XAR archive files.'''
    META = ContainerMeta(
        name='XAR',
        id='xar',
        file_extensions=frozenset({
            '.xar',
        }),
        archive=True,
    )


class LHA(LibarchiveBase):
    '''Container format for LHA/LZH archive files.'''
    META = ContainerMeta(
        name='LHA/LZH',
        id='lha',
        aliases=frozenset({
            'lzh',
        }),
        file_extensions=frozenset({
            '.lha',
            '.lzh',
        }),
        archive=True,
    )
