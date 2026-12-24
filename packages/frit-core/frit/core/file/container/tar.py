# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for TAR archives.

   TAR archives are read by the TAR class, which uses Python’s tarfile
   module. Archives compressed as a whole with gzip, bzip2, xz/LZMA,
   or zstd are decompressed transparently by tarfile, so they are read
   as TAR archives instead of as compressed files holding one.'''

import tarfile

from typing import IO, TYPE_CHECKING, Any, Final, Literal, Self, cast
lazy from functools import partial
lazy from io import BufferedReader

from ..node import Archive
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_STEP
lazy from ..expansion import ExpansionLimitError, LimitedExpansionReader, check_expanded_size
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...util import copy_file_data, open_shared

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from os import PathLike
    from pathlib import Path
    from types import TracebackType

    from ...rom.hash import ContainerHash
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


_TAR_HEADER_ERROR: Final = tarfile.HeaderError
_TAR_END_HEADER: Final = getattr(tarfile, 'EOFHeaderError')
_TAR_READ_ERROR: Final = tarfile.ReadError


class _VerifiedTarInfo(tarfile.TarInfo):
    '''Propagate invalid headers that TarFile.next() otherwise treats as end-of-archive.'''

    __slots__ = ()

    @classmethod
    def fromtarfile(cls: type[_VerifiedTarInfo], tarfile: tarfile.TarFile) -> _VerifiedTarInfo:
        try:
            return super().fromtarfile(tarfile)
        except _TAR_HEADER_ERROR as error:
            if isinstance(error, _TAR_END_HEADER):
                raise
            raise _TAR_READ_ERROR(str(error)) from error


def _no_digests() -> Mapping[str, ContainerHash]:
    return {}


class _LimitedTarFile(tarfile.TarFile):
    '''Bound the decoded TAR stream before tarfile reads headers or skips data.

       Instances have a __dict__, as those of tarfile.TarFile do.'''

    __slots__ = ('__shared',)

    __shared: BufferedReader

    @classmethod
    def open_path(cls: type[Self], path: Path, **kwargs: Any) -> Self:
        '''Open the archive at `path` for reading with open_shared(). The file is closed with the archive.'''
        file = open_shared(path)
        try:
            archive = cls.open(fileobj=file, mode='r:*', **kwargs)
        except BaseException:
            file.close()
            raise
        archive.__shared = file
        return archive

    def close(self: Self) -> None:
        try:
            super().close()
        finally:
            self.__shared.close()

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        # TarFile only closes files that it opened itself if the block raises an exception.
        self.close()

    @classmethod
    def taropen(
        cls: type[Self], name: str | bytes | PathLike[str] | PathLike[bytes] | None,
        mode: Literal['r', 'a', 'w', 'x'] = 'r', fileobj: object | None = None, **kwargs: Any,
    ) -> Self:
        # An archive that is not compressed is read from the file itself, which needs no limit.
        if fileobj is not None and mode == 'r' and not isinstance(fileobj, BufferedReader):
            fileobj = LimitedExpansionReader(cast('ROBinaryFile', fileobj))
        return super().taropen(name, mode, cast('Any', fileobj), **kwargs)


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
        return _LimitedTarFile.open_path(self.path)

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(tarfile.TarFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        '''Archive members, with a trailing slash on directory entries.'''
        return tuple(self.__members)

    def member_recorded_size(self: Self, member: str) -> int | None:
        info = self.__members[member]
        return info.size if info.isreg() else 0

    def open_member(self: Self, member: str) -> ROBinaryFile:
        '''Extract one member into a temporary file positioned at its start.

           Member streams read from the shared archive handle, so the data
           is copied out while the handle is leased. Directory members
           produce an empty file.'''
        info = self.__members[member]
        if info.sparse is not None:
            check_expanded_size(info.size)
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

    def _verification_entries(
        self: Self,
    ) -> Iterator[tuple[str, Callable[[], Mapping[str, ContainerHash]], Callable[[], ROBinaryFile]]]:
        # Open a separate handle so all headers are walked, including
        # those of entries with duplicate names and special entries.
        with _LimitedTarFile.open_path(self.path, tarinfo=_VerifiedTarInfo) as archive:
            for info in archive:
                if info.isreg():
                    if info.sparse is not None:
                        check_expanded_size(info.size)
                    open_payload = cast('Callable[[], ROBinaryFile]', partial(archive.extractfile, info))
                    yield info.name, _no_digests, open_payload

            if archive.fileobj.read(tarfile.BLOCKSIZE) != bytes(tarfile.BLOCKSIZE):
                raise tarfile.ReadError('Missing second TAR end-of-archive block')
            while padding := archive.fileobj.read(0x10_0000):
                if padding.count(0) != len(padding):
                    raise tarfile.ReadError('Unexpected data after the TAR end-of-archive blocks')

    @classmethod
    def _structure_match(cls: type[TAR], path: Path) -> bool:
        try:
            with _LimitedTarFile.open_path(path):
                return True
        except (tarfile.TarError, ExpansionLimitError):
            return False


#: The formats provided by this module.
FORMATS: Final = (
    TAR,
)
