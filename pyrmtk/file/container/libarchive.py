# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libarchive based container file formats for PyRMTK'''

from __future__ import annotations

import logging

from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

from .base import Container, ContainerMeta
from .canonical_path import CanonicalPath, select_archive_member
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

        file = cpath.archive.open('rb')
        archive = libarchive.SeekableArchive(file)
        member = select_archive_member(path, archive.iterpaths())
        return (archive.readstream(member), False)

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
            archive = libarchive.SeekableArchive(f)
            member = select_archive_member(path, archive.iterpaths())
            t.truncate(0)
            copyfileobj(archive.readstream(member), t)
            archive.close()

    @classmethod
    def members(cls: type[LibarchiveBase], path: Path) -> list[str]:
        cpath = CanonicalPath.from_path(path)

        import libarchive

        with cpath.archive.open('rb') as f:
            archive = libarchive.SeekableArchive(f)
            ret = list(archive.iterpaths())
            archive.close()

        return ret


class SevenZip(LibarchiveBase):
    '''Container format for 7-zip archive files.'''
    META = ContainerMeta(
        name='7-zip',
        id='7zip',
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
        file_extensions=frozenset({
            '.lha',
            '.lzh',
        }),
        archive=True,
    )
