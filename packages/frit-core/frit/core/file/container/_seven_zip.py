# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared reader for archive formats provided by the optional 7-Zip engine.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, Protocol, Self, cast
lazy from contextlib import ExitStack
lazy from zlib import crc32_combine

from ..node import Archive
lazy from ..exceptions import ContainerError
lazy from ..expansion import LimitedExpansionWriter, check_expanded_size
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...rom.hash import ContainerHash, RecordedDigest
lazy from ...types.format import FormatMatch
lazy from ...util import open_shared

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path
    from types import ModuleType
    from typing import BinaryIO, ClassVar

    from .. import FileObjectInfo
    from ...types.file import ROBinary, WRBinary


def _load_native() -> ModuleType | None:
    try:
        import frit.native.seven_zip as backend
        # The public package defers the extension import until an export is accessed.
        return backend if callable(backend.members) else None
    except ImportError:
        return None


_NATIVE: Final = _load_native()
AVAILABLE: Final = _NATIVE is not None


@contextmanager
def container_errors(backend: ModuleType) -> Iterator[None]:
    '''Raise the errors reported by the 7-Zip engine as ContainerError.'''
    try:
        yield
    except backend.ArchiveError as exc:
        raise ContainerError(str(exc)) from exc


class _Member(Protocol):
    __slots__ = ()

    @property
    def name(self: Self) -> str: ...

    @property
    def directory(self: Self) -> bool: ...

    @property
    def anti(self: Self) -> bool: ...

    @property
    def crc32(self: Self) -> int | None: ...

    @property
    def size(self: Self) -> int: ...


type _Part = tuple[Path, int, _Member]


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

    __slots__ = ('__members', '__password', '__volumes', '_backend')
    _ARCHIVE_TYPE: ClassVar[str] = '7z'

    @staticmethod
    def _source(path: Path) -> AbstractContextManager[ROBinary]:
        return open_shared(path)

    @staticmethod
    def _volume_opener(path: Path, stack: ExitStack) -> Callable[[str], BinaryIO] | None:
        return None

    @classmethod
    def _entries(cls: type[NativeArchive], path: Path, password: str | None) -> tuple[_Member, ...]:
        if _NATIVE is None:
            raise RuntimeError('Install frit-core[7z] to read this archive')
        with container_errors(_NATIVE), ExitStack() as stack:
            source = stack.enter_context(cls._source(path))
            return cast(tuple[_Member, ...], _NATIVE.members(
                source, password=password, archive_type=cls._ARCHIVE_TYPE, open_volume=cls._volume_opener(path, stack),
            ))

    @classmethod
    def _catalog(cls: type[NativeArchive], path: Path, password: str | None) -> dict[str, tuple[_Part, ...]]:
        return {
            entry.name.rstrip('/') + '/' if entry.directory else entry.name: ((path, index, entry),)
            for index, entry in enumerate(cls._entries(path, password))
            if not entry.anti
        }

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
        self.__members = frozendict(self._catalog(self.path, password))
        self.__volumes = tuple(dict.fromkeys(path for parts in self.__members.values() for path, _, _ in parts))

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

    def _extract(self: Self, path: Path, targets: Mapping[int, WRBinary]) -> None:
        with container_errors(self._backend), ExitStack() as stack:
            source = stack.enter_context(self._source(path))
            self._backend.extract(
                source, targets, password=self.__password, archive_type=self._ARCHIVE_TYPE,
                open_volume=self._volume_opener(path, stack), check_size=check_expanded_size,
            )

    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        parts = self.__members[member]
        check_expanded_size(sum(entry.size for _, _, entry in parts))
        output = LimitedExpansionWriter(target)
        for path, index, _ in parts:
            self._extract(path, {index: output})

    def read_member_prefixes(self: Self, members: Sequence[str], size: int, /) -> Mapping[str, bytes] | None:
        prefixes = {name: _Prefix(size) for name in members}
        volumes: dict[Path, dict[int, WRBinary]] = {}
        for name, prefix in prefixes.items():
            parts = self.__members[name]
            check_expanded_size(sum(entry.size for _, _, entry in parts))
            output = LimitedExpansionWriter(prefix)
            for path, index, _ in parts:
                volumes.setdefault(path, {})[index] = output
        # A caller can request a later member first. Process volumes in archive order
        # so that bytes of a member that spans volumes reach its sink in order.
        try:
            for path in self.__volumes:
                if path in volumes:
                    self._extract(path, volumes[path])
        except OSError:
            return None
        return {name: bytes(prefix.data) for name, prefix in prefixes.items()}

    def _member_crc32(self: Self, member: str) -> int | None:
        parts = self.__members[member]
        checksum = parts[0][2].crc32
        if checksum is None:
            return None
        for _, _, entry in parts[1:]:
            if entry.crc32 is None:
                return None
            checksum = crc32_combine(checksum, entry.crc32, entry.size)
        return checksum

    def member_digests(self: Self, member: str) -> Mapping[str, RecordedDigest]:
        checksum = self._member_crc32(member)
        return {} if checksum is None else {'crc32': RecordedDigest(type='crc32', value=f'{checksum:08x}')}

    def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
        checksum = self._member_crc32(member)
        if checksum is None:
            return {}
        try:
            self.extract_member(member, _Prefix(0))
        except ContainerError as exc:
            if not isinstance(exc.__cause__, self._backend.ChecksumError):
                raise
            valid = False
        else:
            valid = True
        return {'crc32': ContainerHash(type='crc32', value=f'{checksum:08x}', valid=valid)}


class ReadOnlyNativeArchive(NativeArchive, base=True):
    '''Detect read-only formats by checking their headers and, when available, their native catalogs.'''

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
    def _header_match(cls: type[ReadOnlyNativeArchive], source: ROBinary) -> bool:
        '''Check the header of a plain archive without the native engine.'''
        raise NotImplementedError

    @classmethod
    def _structure_match(cls: type[ReadOnlyNativeArchive], path: Path) -> bool:
        try:
            with open_shared(path) as source:
                if _NATIVE is None:
                    return cls._header_match(source)
                if source.read(len(cls._SIGNATURE)) != cls._SIGNATURE:
                    return False
            cls._catalog(path, None)
        except OSError:
            return False
        return True
