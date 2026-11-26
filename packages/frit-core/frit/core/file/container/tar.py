# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for TAR archives.

   TAR archives are read by the TAR class, which uses Python’s tarfile
   module. Archives compressed as a whole with gzip, bzip2, xz/LZMA,
   or zstd are decompressed transparently by tarfile, so they are read
   as TAR archives instead of as compressed files holding one.'''

from typing import IO, TYPE_CHECKING, Final, Self, cast
lazy import tarfile

from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_STEP
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path

    from ...types.file import ROBinaryFile


def _member_name(info: tarfile.TarInfo) -> str | None:
    '''Return the name a TAR entry is listed under, or None if it is not listed.

       Only regular files and directories are listed. Leading `./`
       components are removed, entries naming the root of the archive
       are not listed, and directory names end with a slash.'''
    if not (info.isreg() or info.isdir()):
        return None

    name = info.name.rstrip('/')

    while name.startswith('./'):
        name = name.removeprefix('./').lstrip('/')

    if name in ('', '.'):
        return None

    return f'{name}/' if info.isdir() else name


class TAR(
    Archive,
    name='TAR archive',
    id='tar',
    file_extensions=frozenset({
        '.tar',
        '.tar.bz2',
        '.tar.gz',
        '.tar.lzma',
        '.tar.xz',
        '.tar.zst',
        '.tar.zstd',
        '.tb2',
        '.tbz',
        '.tbz2',
        '.tgz',
        '.txz',
        '.tzst',
    }),
    # Compressed TAR archives also match the compressed file formats, which MUST NOT take precedence.
    priority=PRIORITY_DIRECTORY - PRIORITY_STEP,
):
    '''Container class for handling of TAR archive files, including compressed ones.

       Only regular files and directories are exposed as members. Links,
       devices, and other special entries are left out. If several entries
       share a name, the last one is used, as when extracting with tar.'''
    __slots__ = (
        '__members',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        members: dict[str, tarfile.TarInfo] = {}

        with self._handle() as handle:
            for info in cast(tarfile.TarFile, handle).getmembers():
                if (name := _member_name(info)) is not None:
                    members[name] = info

        self.__members = frozendict(members)

    def _open_handle(self: Self) -> tarfile.TarFile:
        return tarfile.open(self.path, mode='r:*')

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(tarfile.TarFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        '''Archive members, with a trailing slash on directory entries.'''
        return tuple(self.__members)

    def open_member(self: Self, member: str) -> ROBinaryFile:
        '''Extract one member into a temporary file positioned at its start.

           Member streams read from the shared archive handle, so the data
           is copied out while the handle is leased. Directory members
           produce an empty file.'''
        info = self.__members[member]
        ret = SpooledCompressedTempFile()

        try:
            if info.isreg():
                with self._handle() as handle:
                    # extractfile() only returns None for entries that are neither regular files nor links.
                    with cast('IO[bytes]', cast(tarfile.TarFile, handle).extractfile(info)) as src:
                        copy_file_data(src, ret)

            ret.seek(0, 0)
        except BaseException:
            ret.close()
            raise

        return ret

    @classmethod
    def _structure_match(cls: type[TAR], path: Path) -> bool:
        return tarfile.is_tarfile(path)


#: The formats provided by this module.
FORMATS: Final = (
    TAR,
)
