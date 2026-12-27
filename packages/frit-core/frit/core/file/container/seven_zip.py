# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''7-Zip containers, using the official native engine when installed.

   Self-extracting 7-Zip archives are read by a read-only format of their own.'''

from contextlib import contextmanager
from functools import cache
from typing import TYPE_CHECKING, Final, Self, cast
lazy import os

lazy from io import BytesIO
lazy from struct import error as StructError
lazy from zlib import crc32

from ._seven_zip import NativeArchive, _load_native, container_errors
from ._sfx import SFXArchive
from ..node import Archive, CreateFlag, WritableArchive
from ...types.format import PRIORITY_DIRECTORY
lazy from ._sfx import OffsetFile, archive_offset, find_archive
lazy from ._volumes import VolumeFile, numbered_paths
lazy from ..exceptions import ContainerError
lazy from ..expansion import check_expanded_size
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...rom.hash import CRC32, ContainerHash, RecordedDigest, update_hashes
lazy from ...util import copy_file_data, open_shared, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import IO, BinaryIO

    from ..node import CreateFlagValue
    from ...types.file import ROBinary

#: The signature at the start of every 7-Zip archive.
_SIGNATURE: Final = b'7z\xbc\xaf\x27\x1c'


def _open_source(path: Path) -> IO[bytes]:
    if path.suffix == '.001':
        return cast('IO[bytes]', VolumeFile(numbered_paths(path)))
    return open_shared(path)


def _matches_signature(path: Path) -> bool:
    '''Check the signature without loading an archive backend.'''
    try:
        with open_shared(path) as file:
            return file.read(len(_SIGNATURE)) == _SIGNATURE
    except OSError:
        return False


def _start_header(data: memoryview) -> bool:
    '''Check the signature header at the start of `data` as the 7-Zip 7z handler does, through its CRC.'''
    return len(data) >= 0x20 and crc32(data[0x0C:0x20]) == int.from_bytes(data[0x08:0x0C], 'little')


def _split_header_match(path: Path) -> bool:
    '''Check the start and next header CRCs across numbered volumes.'''
    try:
        with _open_source(path) as source:
            header = source.read(32)
            if not header.startswith(_SIGNATURE + b'\0') or not _start_header(memoryview(header)):
                return False
            offset = 32 + int.from_bytes(header[12:20], 'little')
            size = int.from_bytes(header[20:28], 'little')
            if offset + size > source.seek(0, os.SEEK_END):
                return False
            source.seek(offset)
            checksum = 0
            while size:
                data = source.read(min(size, 65536))
                if not data:
                    return False
                checksum = crc32(data, checksum)
                size -= len(data)
            return checksum == int.from_bytes(header[28:32], 'little')
    except OSError:
        return False


def _find_sfx(path: Path) -> int | None:
    '''Return the offset of the archive in a self-extracting 7-Zip archive, if one is found.

       Like the 7-Zip 7z handler, this looks for the first signature header
       with a valid CRC within the first 8 MiB of the file.'''
    return next(find_archive(path, _SIGNATURE, _start_header), None)


def _open_sfx_source(path: Path) -> IO[bytes]:
    if (offset := archive_offset(path, _find_sfx)) is None:
        raise OSError(f'No 7-Zip archive found in {path}')
    return cast('IO[bytes]', OffsetFile(path, offset))


class _StagedMember:
    '''A single reader's view of an interval of the shared staging file.'''

    __slots__ = ('_file', '_offset', '_remaining')

    def __init__(self: Self, file: SpooledCompressedTempFile, offset: int, size: int) -> None:
        self._file = file
        self._offset = offset
        self._remaining = size

    def read(self: Self, size: int = -1, /) -> bytes:
        count = self._remaining if size < 0 else min(size, self._remaining)
        with stream_lock(self._file):
            self._file.seek(self._offset)
            data = self._file.read(count)
        self._offset += len(data)
        self._remaining -= len(data)
        return data


_BACKEND: Final = _load_native()

if _BACKEND is None:
    lazy import py7zr

    type _PyHandle = tuple[py7zr.SevenZipFile, IO[bytes]]

    def _py_errors() -> tuple[type[Exception], ...]:
        '''Return the errors that py7zr reports, which have no common base class, without importing it at module scope.'''
        return py7zr.exceptions.AbsolutePathError, py7zr.exceptions.ArchiveError, py7zr.exceptions.PasswordRequired

    @contextmanager
    def _py_container_errors() -> Iterator[None]:
        '''Raise the errors reported by py7zr as ContainerError.'''
        try:
            yield
        except _py_errors() as exc:
            raise ContainerError(str(exc)) from exc

    @cache
    def _factory_type() -> Callable[[Mapping[str, SpooledCompressedTempFile | BytesIO], int | None], py7zr.WriterFactory]:
        '''Return the writer factory class used to extract selected members.

           The classes subclass py7zr's abstract base classes, so they are
           defined on first use to defer importing py7zr until an archive
           needs the fallback.'''
        class _7zIO(py7zr.Py7zIO):
            __slots__ = (
                '__file',
                '__limit',
                '__written',
            )

            def __init__(self: Self, file: SpooledCompressedTempFile | BytesIO, limit: int | None) -> None:
                self.__file = file
                self.__limit = limit
                self.__written = 0

            def write(self: Self, data: bytes | bytearray) -> int:
                self.__written += len(data)
                check_expanded_size(self.__written)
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


    def _check_members(archive: py7zr.SevenZipFile, names: Collection[str]) -> None:
        # Solid folders also decode preceding members to reach a requested entry.
        largest: dict[int, int] = {}
        for entry in archive.files:
            folder = id(entry.folder)
            if not entry.emptystream:
                largest[folder] = max(largest.get(folder, 0), entry.uncompressed)
            if entry.filename in names:
                check_expanded_size(largest.get(folder, 0))


    class _PySevenZipReader(Archive, base=True):
        '''Read 7-Zip archives through py7zr.'''
        __slots__ = (
            '__names',
            '__checksums',
        )

        def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)

            with self._handle() as handle:
                # py7zr lists directories without the trailing slash used by other
                # archive backends, so map conventional member names to py7zr entries.
                files = cast('_PyHandle', handle)[0].list()
                self.__names = frozendict({
                    f'{entry.filename}/' if entry.is_directory else entry.filename: (entry.filename, entry.is_directory)
                    for entry in files
                })
                self.__checksums = frozendict({entry.filename: entry.crc32 for entry in files if entry.crc32 is not None})

        _source = staticmethod(_open_source)

        def _open_handle(self: Self) -> _PyHandle:
            source = self._source(self.path)
            try:
                with _py_container_errors():
                    return py7zr.SevenZipFile(source, mode='r'), source
            except BaseException:
                source.close()
                raise

        @staticmethod
        def _close_handle(handle: object) -> None:
            archive, source = cast('_PyHandle', handle)
            try:
                archive.close()
            finally:
                source.close()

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
                with _py_container_errors(), self._handle() as handle:
                    archive = cast('_PyHandle', handle)[0]
                    try:
                        archive.reset()
                        _check_members(archive, {name})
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
                with self._source(self.path) as source, py7zr.SevenZipFile(source, mode='r') as archive:
                    _check_members(archive, files.keys())
                    archive.extract(targets=list(files), factory=_factory_type()(files, size))
            except _py_errors():
                # Let the caller reopen members individually to report which one failed.
                return None
            return {member: files[name].getvalue() for member, name in names.items()}

        def member_digests(self: Self, member: str) -> Mapping[str, RecordedDigest]:
            stored = self.__checksums.get(member)
            return {} if stored is None else {'crc32': RecordedDigest(type='crc32', value=f'{stored:08x}')}

        def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
            stored = self.__checksums.get(member)
            if stored is None:
                return {}
            checksum = f'{stored:08x}'
            crc = CRC32()
            try:
                with self.open_member(member) as stream:
                    update_hashes(stream, (crc,))
            except ContainerError as exc:
                if not isinstance(exc.__cause__, py7zr.exceptions.CrcError):
                    raise
                valid = False
            else:
                valid = crc.value == checksum
            return {'crc32': ContainerHash(type='crc32', value=checksum, valid=valid)}

    class _PySevenZip(
        _PySevenZipReader,
        name='7-Zip archive',
        id='7z',
        aliases=frozenset({'7-zip', '7zip'}),
        file_extensions=frozenset({
            '.7z',
            '.7z.001',
        }),
        output_extensions=frozenset({'.7z'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''py7zr-based container class for 7-Zip archives.'''
        __slots__ = ()

        @classmethod
        def _structure_match(cls: type[_PySevenZip], path: Path) -> bool:
            return _split_header_match(path) if path.suffix == '.001' else _matches_signature(path)

    class _PySevenZipSFX(
        SFXArchive, _PySevenZipReader,
        name='Self-extracting 7-Zip archive',
        id='7z-sfx',
        aliases=frozenset({'7-zip-sfx', '7zip-sfx'}),
        file_extensions=frozenset({'.exe'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''py7zr-based read-only container class for self-extracting 7-Zip archives.

           The archive is found as described for _find_sfx().'''
        __slots__ = ()

        _source = staticmethod(_open_sfx_source)

        @classmethod
        def _archive_match(cls: type[_PySevenZipSFX], path: Path) -> bool:
            try:
                with _open_sfx_source(path) as source, py7zr.SevenZipFile(source, mode='r'):
                    return True
            except (OSError, EOFError, ValueError, StructError):
                return False
            except _py_errors():
                return False

else:
    _NATIVE: Final = _BACKEND

    class _Writer:
        '''Stage the inputs that the 7-Zip engine must be able to read together.'''

        __slots__ = ('_target', '_flags', '_staging', '_entries', '_end')

        def __init__(self: Self, target: BinaryIO, flags: Mapping[str, CreateFlagValue]) -> None:
            self._target = target
            self._flags = flags
            self._staging = SpooledCompressedTempFile()
            self._entries: list[object] = []
            self._end = 0

        def add(self: Self, name: str, source: ROBinary) -> None:
            name = name.replace(os.path.sep, '/')
            directory = name.endswith('/')
            start = self._end
            if directory:
                staged = None
            else:
                copy_file_data(source, self._staging, target_offset=start)
                self._end = self._staging.seek(0, 2)
                staged = _StagedMember(self._staging, start, self._end - start)
            member = _NATIVE.Member(name=name.rstrip('/'), directory=directory, size=self._end - start)
            self._entries.append(_NATIVE.WriteMember(member=member, source=staged))

        def close(self: Self) -> None:
            if self._target.closed:
                return
            with container_errors(_NATIVE), self._staging, self._target:
                _NATIVE.write(self._target, self._entries, properties={
                    '0': self._flags['method'],
                    'x': self._flags['level'],
                    's': self._flags['solid'],
                    'mtf': False,  # Core writes use one compression method on the calling thread.
                })

    class NativeSevenZip(
        NativeArchive, WritableArchive,
        name='7-Zip archive',
        id='7z',
        aliases=frozenset({'7-zip', '7zip'}),
        file_extensions=frozenset({'.7z', '.7z.001'}),
        output_extensions=frozenset({'.7z'}),
        priority=PRIORITY_DIRECTORY,
        create_flags=frozendict({
            'method': CreateFlag(type=str, default='LZMA2', doc='7-Zip compression method.'),
            'level': CreateFlag(type=int, default=5, doc='7-Zip compression level from 0 through 9.'),
            'solid': CreateFlag(type=bool, default=True, doc='Compress members in solid blocks.'),
        }),
    ):
        '''Read and write 7-Zip archives through the official archive engine.'''

        __slots__ = ()

        _source = staticmethod(_open_source)

        @classmethod
        def check_flags(cls: type[NativeSevenZip], flags: Mapping[str, CreateFlagValue]) -> frozendict[str, CreateFlagValue]:
            ret = super().check_flags(flags)
            if not 0 <= cast(int, ret['level']) <= 9:
                raise ValueError('7-Zip compression level must be between 0 and 9')
            return ret

        @classmethod
        def _new_archive(cls: type[NativeSevenZip], path: Path, flags: frozendict[str, CreateFlagValue]) -> _Writer:
            target = path.open('xb')
            try:
                return _Writer(target, flags)
            except BaseException:
                target.close()
                path.unlink(missing_ok=True)
                raise

        @classmethod
        def _new_member(cls: type[NativeSevenZip], archive: _Writer, name: str, source: ROBinary) -> None:
            archive.add(name, source)

        @classmethod
        def _structure_match(cls: type[NativeSevenZip], path: Path) -> bool:
            if path.suffix != '.001' and _matches_signature(path):
                return True
            try:
                with _open_source(path) as source:
                    _NATIVE.members(source)
            except OSError:
                return False
            return True

    class NativeSevenZipSFX(
        SFXArchive, NativeArchive,
        name='Self-extracting 7-Zip archive',
        id='7z-sfx',
        aliases=frozenset({'7-zip-sfx', '7zip-sfx'}),
        file_extensions=frozenset({'.exe'}),
        priority=PRIORITY_DIRECTORY,
    ):
        '''Read self-extracting 7-Zip archives through the official archive engine.

           The engine looks for the archive after the stub itself, the same
           way as _find_sfx().'''

        __slots__ = ()

        @classmethod
        def _archive_match(cls: type[NativeSevenZipSFX], path: Path) -> bool:
            try:
                if archive_offset(path, _find_sfx) is None:
                    return False
                with open_shared(path) as source:
                    _NATIVE.members(source)
            except OSError:
                return False
            return True

FORMATS: Final = (_PySevenZip, _PySevenZipSFX) if '_NATIVE' not in globals() else (NativeSevenZip, NativeSevenZipSFX)
SevenZip: Final = FORMATS[0]
