# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for 7-Zip archives.

   frit provides two plugins for reading 7-Zip archives:

   - SevenZip: Based on py7zr, lacks support for a few features (notably
     BCJ2 filters), marginally slower in some cases, always available.
   - LibArchiveSevenZip: Based on libarchive.

   The LibArchiveSevenZip plugin is preferred when available, as it
   provides more complete support for the format as well as being
   marginally faster in a number of cases.'''

from functools import cache
from typing import TYPE_CHECKING, Final, Self, cast
lazy from io import BytesIO

lazy import py7zr

from ..node import Archive
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...rom.hash import CRC32, ContainerHash, update_hashes

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path

#: The signature at the start of every 7-Zip archive.
_SIGNATURE: Final = b'7z\xbc\xaf\x27\x1c'


@cache
def _factory_type() -> Callable[[Mapping[str, SpooledCompressedTempFile | BytesIO], int | None], py7zr.WriterFactory]:
    '''Return the writer factory class used to extract selected members.

       The classes subclass py7zr's abstract base classes, so they are
       defined on first use to avoid importing py7zr when no 7-Zip
       archive is opened.'''
    class _7zIO(py7zr.Py7zIO):
        __slots__ = (
            '__file',
            '__limit',
        )

        def __init__(self: Self, file: SpooledCompressedTempFile | BytesIO, limit: int | None) -> None:
            self.__file = file
            self.__limit = limit

        def write(self: Self, data: bytes | bytearray) -> int:
            limit = self.__limit
            if limit is None:
                return self.__file.write(bytes(data))
            remaining = limit - self.__file.tell()
            if remaining > 0:
                self.__file.write(bytes(data[:remaining]))
            return len(data)

        def read(self: Self, size: int | None = None) -> bytes:
            if size is None:
                size = -1

            return self.__file.read(size)

        def seek(self: Self, offset: int, whence: int = 0) -> int:
            return self.__file.seek(offset, whence)

        def flush(self: Self) -> None:
            self.__file.flush()

        def size(self: Self) -> int:
            cur = self.__file.tell()
            ret = self.__file.seek(0, 2)
            self.__file.seek(cur, 0)
            return ret

    class Factory(py7zr.WriterFactory):
        __slots__ = ('__files', '__limit')

        def __init__(self: Self, files: Mapping[str, SpooledCompressedTempFile | BytesIO], limit: int | None) -> None:
            self.__files = files
            self.__limit = limit

        def create(self: Self, filename: str) -> py7zr.Py7zIO:
            if filename not in self.__files:
                raise RuntimeError(f'Unexpected 7-Zip member extracted: {filename}')
            return _7zIO(self.__files[filename], self.__limit)

    return Factory


class SevenZip(
    Archive,
    name='7-zip archive',
    id='7z-py7zr',
    aliases=frozenset({
        '7-zip-py7zr',
        '7zip-py7zr',
    }),
    file_extensions=frozenset({
        '.7z',
    }),
    priority=1000,
):
    '''py7zr-based container class for 7-Zip archives.'''
    __slots__ = (
        '__names',
        '__checksums',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        with self._handle() as handle:
            # py7zr lists directories without the trailing slash used by other
            # archive backends, so map conventional member names to py7zr entries.
            files = cast(py7zr.SevenZipFile, handle).list()
            self.__names = frozendict({
                f'{entry.filename}/' if entry.is_directory else entry.filename: (entry.filename, entry.is_directory)
                for entry in files
            })
            self.__checksums = frozendict({entry.filename: entry.crc32 for entry in files if entry.crc32 is not None})

    def _open_handle(self: Self) -> py7zr.SevenZipFile:
        return py7zr.SevenZipFile(self.path, mode='r')

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(py7zr.SevenZipFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        '''Archive members, with a trailing slash on directory entries.'''
        return tuple(self.__names)

    def open_member(self: Self, member: str) -> SpooledCompressedTempFile:
        '''Extract one member into a temporary file positioned at its start.

           Directory members produce an empty file.'''
        name, directory = self.__names[member]
        ret = SpooledCompressedTempFile()

        if directory:
            return ret

        try:
            with self._handle() as handle:
                archive = cast(py7zr.SevenZipFile, handle)
                try:
                    archive.reset()
                    archive.extract(targets=[name], factory=_factory_type()({name: ret}, None))
                finally:
                    # py7zr requires a reset before the archive can be read again.
                    archive.reset()

            ret.seek(0)
        except BaseException:
            ret.close()
            raise

        return ret

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes] | None:
        if not members:
            return {}
        names = {member: self.__names[member][0] for member in members}
        files = {name: BytesIO() for name in names.values()}
        # Passing an open stream keeps py7zr on the calling thread.
        # The factory only retains the prefix, while py7zr checks the CRC.
        try:
            with self.path.open('rb') as source, py7zr.SevenZipFile(source, mode='r') as archive:
                archive.extract(targets=list(files), factory=_factory_type()(files, size))
        except py7zr.exceptions.ArchiveError:
            # Let the caller reopen members individually to report which one failed.
            return None
        return {member: files[name].getvalue() for member, name in names.items()}

    def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
        stored = self.__checksums.get(member)
        if stored is None:
            return {}
        checksum = f'{stored:08x}'
        crc = CRC32()
        try:
            with self.open_member(member) as stream:
                update_hashes(stream, (crc,))
        except py7zr.exceptions.CrcError:
            valid = False
        else:
            valid = crc.value == checksum
        return {'crc32': ContainerHash(type='crc32', value=checksum, valid=valid)}

    @classmethod
    def _structure_match(cls: type[SevenZip], path: Path) -> bool:
        # The signature is checked here instead of with py7zr, so that py7zr is not imported to check other files.
        try:
            with path.open('rb') as file:
                return file.read(len(_SIGNATURE)) == _SIGNATURE
        except OSError:
            return False


try:
    from ._libarchive import LibArchive

    class LibArchiveSevenZip(
        LibArchive,
        name='7-Zip archive',
        id='7z-libarchive',
        aliases=frozenset({
            '7-zip-libarchive',
            '7zip-libarchive',
        }),
        file_extensions=frozenset({
            '.7z',
        }),
        libarchive_format='7zip',
        priority=900,
    ):
        '''Libarchive-based container class for 7-Zip archives.'''
        __slots__ = ()
except ImportError:
    pass


#: The formats provided by this module. Formats whose backend is not available are not defined, and are left out.
FORMATS: Final = tuple(fmt for name in ('LibArchiveSevenZip', 'SevenZip') if (fmt := globals().get(name)) is not None)
