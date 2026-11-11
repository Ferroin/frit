# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for ZIP archives.

   frit provides two plugins for handling ZIP archives:

   - Zip: Slower, but always available, uses Python’s zipfile module.
   - LibArchiveZip: Faster, uses libarchive.

   If the LibArchiveZip class is available and recognizes an archive,
   it will be used in preference to the Zip class.

   Writing ZIP archives will always use the Zip class, which can write
   three types of archive, selected by its `type` creation flag:

   - `torrentzip` (the default): deterministic TorrentZip archives, which
     are compressed with deflate.
   - `rvzstd`: deterministic RVZSTD archives, which are compressed with
     zstd.
   - `zip`: regular ZIP archives written by Python’s zipfile module.

   The deterministic types are only supported when the optional
   frit.native.zip package is installed. Without it, they are rejected
   as invalid flag values, and `zip` is the default instead. See
   frit.core.file.container._torrentzip for their details.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.container._torrentzip',
    'frit.core.file.node',
    'frit.core.types.frozen',
    'frit.core.util',
    'typing',
    'zipfile',
)

import zipfile

from typing import TYPE_CHECKING, ClassVar, Final, Self, cast

from ._torrentzip import RVZSTD, TORRENTZIP, TorrentZipWriter, available as deterministic_available
from ..node import CreateFlag, WritableArchive
from ...types.frozen import frozendict
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from ..node import CreateFlagValue
    from ...types.file import ROBinary, ROBinaryFile


class Zip(
    WritableArchive,
    name='ZIP archive',
    id='zip',
    file_extensions=frozenset({
        '.zip',
    }),
    priority=1000,
    create_flags=frozendict({
        'type': CreateFlag(
            type=str,
            default='torrentzip',
            choices=('torrentzip', 'rvzstd', 'zip'),
            doc=(
                'The type of ZIP archive to write: torrentzip (TorrentZip), rvzstd (RVZSTD), or zip (a regular ZIP archive). '
                'torrentzip and rvzstd require frit-native-zip, without which the default is zip.'
            ),
        ),
    }),
):
    '''Container class for handling of ZIP archive files.'''
    __slots__ = (
        '__members',
    )
    # ZipFile serializes access to the shared archive file internally.
    _HANDLE_THREAD_SAFE: ClassVar[bool] = True

    def __init__(self: Self, path: Path) -> None:
        super().__init__(path)

        with self._handle() as handle:
            self.__members = tuple(cast(zipfile.ZipFile, handle).namelist())

    def _open_handle(self: Self) -> zipfile.ZipFile:
        return zipfile.ZipFile(self.path, mode='r')

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(zipfile.ZipFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        return self.__members

    def open_member(self: Self, member: str) -> ROBinaryFile:
        # Member streams keep their own reference to the archive file,
        # so they remain usable after the ZipFile itself is closed.
        with self._handle() as handle:
            return cast(zipfile.ZipFile, handle).open(member, mode='r')

    @classmethod
    def check_flags(cls: type[Zip], flags: Mapping[str, CreateFlagValue]) -> frozendict[str, CreateFlagValue]:
        '''Validate creation flags, rejecting the deterministic types when frit.native.zip is not installed.

           Without frit.native.zip, the type defaults to zip.'''
        available = deterministic_available()

        if not available and 'type' not in flags:
            flags = {**flags, 'type': 'zip'}

        ret = super().check_flags(flags)

        if not available and ret['type'] != 'zip':
            raise ValueError(f"ZIP archive type {ret['type']!r} requires the frit-native-zip package; install frit-core[zip]")

        return ret

    @classmethod
    def _new_archive(cls: type[Zip], path: Path, flags: frozendict[str, CreateFlagValue]) -> zipfile.ZipFile | TorrentZipWriter:
        match flags['type']:
            case 'torrentzip':
                return TorrentZipWriter(path, TORRENTZIP)
            case 'rvzstd':
                return TorrentZipWriter(path, RVZSTD)
            case 'zip':
                return zipfile.ZipFile(path, mode='x', compression=zipfile.ZIP_DEFLATED)
            case _:
                raise RuntimeError

    @classmethod
    def _new_member(cls: type[Zip], archive: zipfile.ZipFile | TorrentZipWriter, name: str, source: ROBinary) -> None:
        if isinstance(archive, TorrentZipWriter):
            archive.add(name, source)
        else:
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
