# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR files.

   frit provides two RAR file handling plugins:

   - RAR: Uses rarfile and thus requires external commands.
   - LibArchiveRAR: Uses libarchive, and thus only supports some RAR files.

   Both require external tooling to be usable.

   The RAR plugin is preferred when both plugins match as it provides
   more comprehensive support for the format.'''

from typing import TYPE_CHECKING, Final, Self, cast

import rarfile

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from ...types.file import ROBinaryFile

try:
    rarfile.tool_setup()

    from pathlib import Path

    from ..node import Archive
    from ..sequential import SpooledSequentialFile

    class RAR(
        Archive,
        name='RAR archive',
        id='rar',
        file_extensions=frozenset({
            '.rar',
        }),
        priority=900,
    ):
        '''Container class for handling of RAR archive files.'''
        __slots__ = (
            '__members',
        )

        def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)

            with self._handle() as handle:
                self.__members = tuple(cast(list[str], cast(rarfile.RarFile, handle).namelist()))

        def _open_handle(self: Self) -> rarfile.RarFile:
            return rarfile.RarFile(self.path, mode='r')

        @staticmethod
        def _close_handle(handle: object) -> None:
            cast(rarfile.RarFile, handle).close()

        @property
        def members(self: Self) -> Sequence[str]:
            return self.__members

        def open_member(self: Self, member: str) -> ROBinaryFile:
            # Member streams decompress again from the start to seek backwards, so they are wrapped to only be read sequentially.
            with self._handle() as handle:
                archive = cast(rarfile.RarFile, handle)
                stream = cast('ROBinaryFile', archive.open(member, mode='r'))
                return SpooledSequentialFile(stream, cast(int, archive.getinfo(member).file_size))

        @classmethod
        def _structure_match(cls: type[RAR], path: Path) -> bool:
            return cast(bool, rarfile.is_rarfile(path))
except rarfile.RarCannotExec:
    pass

try:
    from ._libarchive import LibArchive

    class LibArchiveRAR(
        LibArchive,
        name='RAR archive',
        id='rar-libarchive',
        file_extensions=frozenset({
            '.rar',
        }),
        libarchive_format='rar',
        priority=1000,
    ):
        '''Libarchive-based container class for RAR archives.'''
        __slots__ = ()
except ImportError:
    pass


#: The formats provided by this module, in the order they are registered. Formats whose backend is not available are
#: not defined, and are left out.
FORMATS: Final = tuple(fmt for name in ('RAR', 'LibArchiveRAR') if (fmt := globals().get(name)) is not None)
