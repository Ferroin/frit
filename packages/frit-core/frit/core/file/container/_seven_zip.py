# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared reader for archive formats provided by the optional 7-Zip engine.'''

from importlib import import_module
from typing import TYPE_CHECKING, Final, Protocol, Self, cast

from ..node import Archive
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...rom.hash import ContainerHash, RecordedDigest
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path
    from types import ModuleType
    from typing import BinaryIO, ClassVar

    from .. import FileObjectInfo
    from ...types.file import WRBinary


def _load_native() -> ModuleType | None:
    try:
        return import_module('frit.native.7z._seven_zip')
    except ImportError:
        return None


_NATIVE: Final = _load_native()
AVAILABLE: Final = _NATIVE is not None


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


class NativeArchive(Archive, base=True):
    '''Read members using a fresh native handle and stream per operation.'''

    __slots__ = ('__members', '__password', '_backend')
    _ARCHIVE_TYPE: ClassVar[str] = '7z'

    @staticmethod
    def _source(path: Path) -> AbstractContextManager[BinaryIO]:
        return path.open('rb')

    def __init__(
        self: Self, path: Path, /, *,
        skip_container_formats: Collection[str] = frozenset(),
        password: str | None = None,
    ) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)
        if _NATIVE is None:
            raise RuntimeError('Install frit-core[7z] to read this archive')
        self._backend = _NATIVE
        self.__password = password
        with self._source(self.path) as source:
            entries = cast(tuple[_Member, ...], self._backend.members(source, password=password, archive_type=self._ARCHIVE_TYPE))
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
        with self._source(self.path) as source:
            self._backend.extract(source, {index: target}, password=self.__password, archive_type=self._ARCHIVE_TYPE)

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes] | None:
        prefixes = {name: _Prefix(size) for name in members}
        try:
            with self._source(self.path) as source:
                self._backend.extract(source, {
                    self.__members[name][0]: prefix for name, prefix in prefixes.items()
                }, password=self.__password, archive_type=self._ARCHIVE_TYPE)
        except self._backend.ArchiveError:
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
            with self._source(self.path) as source:
                self._backend.extract(source, {index: _Prefix(0)}, password=self.__password, archive_type=self._ARCHIVE_TYPE)
        except self._backend.ChecksumError:
            valid = False
        else:
            valid = True
        return {'crc32': ContainerHash(type='crc32', value=f'{stored:08x}', valid=valid)}


class ReadOnlyNativeArchive(NativeArchive, base=True):
    '''Detect read-only formats by checking their headers with the native reader.'''

    __slots__ = ()
    _SIGNATURE: ClassVar[bytes]

    @classmethod
    def _match_format(
        cls: type[ReadOnlyNativeArchive],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        match = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.NO_MATCH if match is FormatMatch.EXTENSION_MATCH else match

    @classmethod
    def _structure_match(cls: type[ReadOnlyNativeArchive], path: Path) -> bool:
        if _NATIVE is None:
            return False
        try:
            with path.open('rb') as source:
                if source.read(len(cls._SIGNATURE)) != cls._SIGNATURE:
                    return False
                _NATIVE.members(source, archive_type=cls._ARCHIVE_TYPE)
        except OSError:
            return False
        return True
