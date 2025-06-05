# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libarchive based container file formats for PyRMTK'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Final, cast

from .base import Container, ContainerMeta
from .canonical_path import CanonicalPath, select_archive_member
from ..tempfile import SpooledCompressedTempFile
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

try:
    import libarchive
    have_libarchive = True
except ImportError:
    have_libarchive = False

_logger: Final = logging.getLogger(__name__)


def LibarchiveMeta(name: str, id: str, aliases: frozenset[str] = frozenset()) -> ContainerMeta:
    '''Generate a ContainerMeta instance for a libarchive container type.

       The specified `id` must match the libarchive ID for the underlying
       container format.'''
    if not have_libarchive or id not in libarchive.FORMATS:
        return ContainerMeta(
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=frozenset({'NONE'}),
            preferred_file_extension='NONE',
            archive=True,
            readable=False,
            writable=False,
        )

    extensions = [k for k, v in libarchive.FORMAT_EXTENSIONS.items() if v == id]

    return ContainerMeta(
        name=name,
        id=id,
        aliases=aliases,
        file_extensions=frozenset(extensions),
        preferred_file_extension=extensions[0],
        archive=True,
        readable=libarchive.FORMATS[id][0] is not None,
        writable=libarchive.FORMATS[id][1] is not None,
    )


class LibarchiveBase(Container):
    '''Base class for libarchive-based container formats.'''
    @classmethod
    def supported(cls: type[LibarchiveBase]) -> bool:
        return cls.META.readable or cls.META.writable

    @classmethod
    def _get_file(cls: type[LibarchiveBase], path: Path) -> tuple[ROBinaryFile, bool]:
        cpath = CanonicalPath.from_path(path)

        with cpath.archive.open('rb') as f:
            with libarchive.Archive(f) as a:
                member = select_archive_member(path, a.iterpaths())

            file = SpooledCompressedTempFile()
            f.seek(0, 0)

            with libarchive.SeekableArchive(f) as a:
                copy_file_data(a.readstream(member), file)

        file.seek(0, 0)
        return (file, True)

    @classmethod
    def file_match(cls: type[LibarchiveBase], path: Path) -> FormatMatch:
        cpath = CanonicalPath.from_path(path)

        if super().file_match(cpath.archive) <= FormatMatch.NO_MATCH:
            return FormatMatch.NO_MATCH

        if libarchive.is_archive(str(cpath.archive), formats=(cls.META.id,)):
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

        with cpath.archive.open('rb') as f, target.open('w+b') as t:
            with libarchive.Archive(f) as a:
                member = select_archive_member(path, a.iterpaths())

            f.seek(0, 0)

            with libarchive.SeekableArchive(f) as a:
                t.truncate(0)
                copy_file_data(a.readstream(member), cast(RWBinaryFile, t))

    @classmethod
    def members(cls: type[LibarchiveBase], path: Path) -> list[str]:
        cpath = CanonicalPath.from_path(path)

        with cpath.archive.open('rb') as f:
            with libarchive.Archive(f) as a:
                return list(a.iterpaths())

    @classmethod
    def create(
        cls: type[Container],
        members: Sequence[Path],
        target: Path,
        /,
        **flags: int | bool,
    ) -> None:
        if not cls.META.writable:
            return NotImplemented  # type: ignore

        _logger.info(f'Creating {cls.META.name} archive {target}')

        with libarchive.archive(target, 'w') as a:
            for member in members:
                _logger.info(f'Compressing {member}')
                a.writepath(libarchive.Entry(member.name), member)

        return None


class SevenZip(LibarchiveBase):
    '''Container format for 7-zip archive files.'''
    META = LibarchiveMeta(
        name='7-zip',
        id='7zip',
        aliases=frozenset({
            '7z',
        }),
    )


class RAR(LibarchiveBase):
    '''Container format for RAR archive files.'''
    META = LibarchiveMeta(
        name='RAR',
        id='rar',
    )


class XAR(LibarchiveBase):
    '''Container format for XAR archive files.'''
    META = LibarchiveMeta(
        name='XAR',
        id='xar',
    )


class LHA(LibarchiveBase):
    '''Container format for LHA archive files.'''
    META = LibarchiveMeta(
        name='LHA',
        id='lha',
    )
