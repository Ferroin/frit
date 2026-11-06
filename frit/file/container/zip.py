# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for ZIP archives.

   frit provides two plugins for handling ZIP archives:

   - Zip: Slower, but always available, uses Python’s zipfile module.
   - LibArchiveZip: Faster, uses libarchive.

   If the LibArchiveZip class is available and recognizes an archive,
   it will be used in preference to the Zip class.

   Writing ZIP archives will always use the Zip class.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.node',
    'frit.util',
    'typing',
    'zipfile',
)

import zipfile

from typing import TYPE_CHECKING

from ..node import WritableArchive
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final, Self

    from ...types.file import ROBinary, ROBinaryFile


class Zip(
    WritableArchive,
    name='ZIP archive',
    id='zip',
    file_extensions=frozenset({
        '.zip',
    }),
    priority=1000,
):
    '''Container class for handling of ZIP archive files.'''
    __slots__ = (
        '__zip_ref',
    )

    def __init__(self: Self, path: Path) -> None:
        super().__init__(path)

        self.__zip_ref = zipfile.ZipFile(self.path, mode='r')

    @property
    def members(self: Self) -> Sequence[str]:
        return self.__zip_ref.namelist()

    def open_member(self: Self, member: str) -> ROBinaryFile:
        return self.__zip_ref.open(member, mode='r')

    @classmethod
    def _new_archive(cls: type[Zip], path: Path) -> zipfile.ZipFile:
        return zipfile.ZipFile(path, mode='x', compression=zipfile.ZIP_DEFLATED)

    @classmethod
    def _new_member(cls: type[Zip], archive: zipfile.ZipFile, name: str, source: ROBinary) -> None:
        with archive.open(name, mode='w', force_zip64=True) as target:
            copy_file_data(source, target)

    @classmethod
    def _structure_match(cls: type[Zip], path: Path) -> bool:
        return zipfile.is_zipfile(path)


try:
    from ._libarchive import LibArchive

    class LibArchiveZip(
        LibArchive,
        name='ZIP archive',
        id='zip-libarchive',
        file_extensions=frozenset({
            '.zip',
        }),
        libarchive_format='zip',
        priority=900,
    ):
        '''Libarchive-based container class for handling of ZIP archive files.'''
        __slots__ = ()
except ImportError:
    pass
