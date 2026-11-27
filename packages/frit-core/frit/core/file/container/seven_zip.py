# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''7-Zip containers, using the official native engine when installed.'''

from functools import cache
from importlib import import_module
from typing import TYPE_CHECKING, Final, Protocol, Self, cast
lazy import os

lazy from io import BytesIO

from ..node import Archive, CreateFlag, WritableArchive
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_STEP
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...rom.hash import CRC32, ContainerHash, RecordedDigest, update_hashes
lazy from ...util import copy_file_data, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path
    from typing import BinaryIO

    from ..node import CreateFlagValue
    from ...types.file import ROBinary, WRBinary

#: The signature at the start of every 7-Zip archive.
_SIGNATURE: Final = b'7z\xbc\xaf\x27\x1c'


def _matches_signature(path: Path) -> bool:
    '''Check the signature without loading an archive backend.'''
    try:
        with path.open('rb') as file:
            return file.read(len(_SIGNATURE)) == _SIGNATURE
    except OSError:
        return False


class _Member(Protocol):
    __slots__ = ()

    @property
    def name(self: Self) -> str: ...

    @property
    def directory(self: Self) -> bool: ...

    @property
    def crc32(self: Self) -> int | None: ...


class _Prefix:
    '''Keep the requested prefix while the decoder verifies the complete member.'''

    __slots__ = ('data', 'limit')

    def __init__(self: Self, limit: int) -> None:
        self.data = bytearray()
        self.limit = limit

    def write(self: Self, chunk: bytes) -> int:
        remaining = self.limit - len(self.data)
        if remaining > 0:
            self.data.extend(chunk[:remaining])
        return len(chunk)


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


try:
    _NATIVE: Final = import_module('frit.native.7z._seven_zip')
except ImportError:
    pass

if '_NATIVE' not in globals():
    lazy import py7zr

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


    class _PySevenZip(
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
        priority=PRIORITY_DIRECTORY,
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
            except py7zr.exceptions.CrcError:
                valid = False
            else:
                valid = crc.value == checksum
            return {'crc32': ContainerHash(type='crc32', value=checksum, valid=valid)}

        @classmethod
        def _structure_match(cls: type[_PySevenZip], path: Path) -> bool:
            return _matches_signature(path)

else:
    _METADATA: Final = import_module('frit.native.7z._metadata')
    _OPEN_SOURCE: Final = import_module('frit.native.7z._volumes').open_source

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
            member = _METADATA.Member(name=name.rstrip('/'), directory=directory, size=self._end - start)
            self._entries.append(_METADATA.WriteMember(member=member, source=staged))

        def close(self: Self) -> None:
            if self._target.closed:
                return
            with self._staging, self._target:
                _NATIVE.write(self._target, self._entries, properties={
                    '0': self._flags['method'],
                    'x': self._flags['level'],
                    's': self._flags['solid'],
                    'mtf': False,  # Core writes use one compression method on the calling thread.
                })

    class NativeSevenZip(
        WritableArchive,
        name='7-Zip archive',
        id='7z-native',
        aliases=frozenset({'7z-libarchive', '7-zip-libarchive', '7zip-libarchive'}),
        file_extensions=frozenset({'.7z', '.7z.001'}),
        # Prefer the native engine when another container format also matches.
        priority=PRIORITY_DIRECTORY - PRIORITY_STEP,
        create_flags=frozendict({
            'method': CreateFlag(type=str, default='LZMA2', doc='7-Zip compression method.'),
            'level': CreateFlag(type=int, default=5, doc='7-Zip compression level from 0 through 9.'),
            'solid': CreateFlag(type=bool, default=True, doc='Compress members in solid blocks.'),
        }),
    ):
        '''Read and write 7-Zip archives through the official archive engine.'''

        __slots__ = ('__members', '__password')

        def __init__(
            self: Self, path: Path, /, *,
            skip_container_formats: Collection[str] = frozenset(),
            password: str | None = None,
        ) -> None:
            super().__init__(path, skip_container_formats=skip_container_formats)
            self.__password = password
            with _OPEN_SOURCE(self.path) as source:
                entries = cast(tuple[_Member, ...], _NATIVE.members(source, password=password))
            self.__members = frozendict({
                entry.name.rstrip('/') + '/' if entry.directory else entry.name: (index, entry)
                for index, entry in enumerate(entries)
            })

        @property
        def members(self: Self) -> Sequence[str]:
            return tuple(self.__members)

        def open_member(self: Self, member: str) -> SpooledCompressedTempFile:
            target = SpooledCompressedTempFile()
            try:
                self.extract_member(member, target)
                target.seek(0)
            except BaseException:
                target.close()
                raise
            return target

        def extract_member(self: Self, member: str, target: WRBinary) -> None:
            index, _ = self.__members[member]
            with _OPEN_SOURCE(self.path) as source:
                _NATIVE.extract(source, {index: target}, password=self.__password)

        def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes] | None:
            prefixes = {name: _Prefix(size) for name in members}
            try:
                with _OPEN_SOURCE(self.path) as source:
                    _NATIVE.extract(source, {
                        self.__members[name][0]: prefix for name, prefix in prefixes.items()
                    }, password=self.__password)
            except _NATIVE.ArchiveError:
                return None
            return {name: bytes(prefix.data) for name, prefix in prefixes.items()}

        def member_digests(self: Self, member: str) -> Mapping[str, RecordedDigest]:
            stored = self.__members[member][1].crc32
            return {} if stored is None else {'crc32': RecordedDigest(type='crc32', value=f'{stored:08x}')}

        def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
            index, entry = self.__members[member]
            stored = entry.crc32
            if stored is None:
                return {}
            try:
                with _OPEN_SOURCE(self.path) as source:
                    _NATIVE.extract(source, {index: _Prefix(0)}, password=self.__password)
            except _NATIVE.ChecksumError:
                valid = False
            else:
                valid = True
            return {'crc32': ContainerHash(type='crc32', value=f'{stored:08x}', valid=valid)}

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
            if _matches_signature(path):
                return True
            try:
                with _OPEN_SOURCE(path) as source:
                    _NATIVE.members(source)
            except OSError:
                return False
            return True

FORMATS: Final = (_PySevenZip,) if '_NATIVE' not in globals() else (NativeSevenZip,)
SevenZip: Final = FORMATS[0]
