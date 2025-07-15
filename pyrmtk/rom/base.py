# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base ROM type for PyRMTK'''

from __future__ import annotations

import types

from abc import ABC, abstractmethod
from collections.abc import Generator, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, ClassVar, Self

from .convert import ROMConverter
from .exceptions import ROMTooSmall
from .registry import REGISTRY
from ..types.format import CompoundFormat, FormatBase, FormatMatch, FormatMeta
from ..types.info import ObjectInfo, infodict

if TYPE_CHECKING:
    from .hash import DeferredHash, FullHash, Hashes
    from ..types.file import ROBinary


@dataclass(kw_only=True, frozen=True, slots=True)
class ROMMeta(FormatMeta):
    '''Dataclass providing information about a ROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only 'cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `description` is an optional, user-facing, description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).

       `ra_hash` is a CustomHash class that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a CustomHash class that implements the libretro
       'crc32' ID for the ROM format.

       `supports_softpatching` is a boolean indicating wehether PyRMTK
       supports softpatching of this ROM format.

       `convert` is a ROMConverter instance describing conversion from
       other formats to this format.'''
    platform: str
    description: str | None = None
    ra_hash: type[DeferredHash | FullHash]
    lr_crc: type[DeferredHash | FullHash]
    supports_softpatching: bool = False
    supports_containers: bool = True
    converter: ROMConverter | None = None

    @property
    def info(self: Self) -> infodict:
        return super(ROMMeta, self).info | {
            'platform': self.platform,
            'retroachievements_hash_type': self.ra_hash.NAME,
            'libretro_crc32_id_type': self.lr_crc.NAME,
            'supports_conversion_from': None if self.converter is None else self.converter.formats,
            'supports_softpatching': self.supports_softpatching,
        }


class ROMPart(ABC):
    '''Base class representing part of a ROM.

       Provides a basic seekable file-like interface for reading the
       data from this part of the ROM.'''
    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        pass

    @abstractmethod
    def read(self: Self, size: int = -1) -> bytes: ...

    @abstractmethod
    def seek(self: Self, offset: int, whence: int = 0) -> int: ...

    @abstractmethod
    def tell(self: Self) -> int: ...

    @property
    @abstractmethod
    def size(self: Self) -> int: ...

    @property
    @abstractmethod
    def name(self: Self) -> str: ...


class ROMFile(ROMPart):
    '''ROMPart wrapper around a binary file-like object.'''
    __slots__ = (
        '__file',
        '__name',
        '__size',
        '__offset',
    )

    def __init__(self: Self, /, *, file: ROBinary, name: str) -> None:
        self.__file = file
        self.__name = name
        self.__size = file.seek(0, 2)
        self.__offset = 0

    def read(self: Self, size: int = -1) -> bytes:
        self.__file.seek(self.__offset, 0)
        ret = self.__file.read(size)
        self.__offset += len(ret)
        return ret

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                self.__offset = offset
            case 1:
                self.__offset += offset
            case 2:
                self.__offset = self.__size + offset
            case _:
                raise ValueError

        return self.__offset

    def tell(self: Self) -> int:
        return self.__offset

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class ROMFileRegion(ROMPart):
    '''ROMPart that exposes only a specific region of an underlying file-like object.'''
    __slots__ = (
        '__file',
        '__name',
        '__size',
        '__start',
        '__offset',
    )

    def __init__(self: Self, /, *, file: ROBinary | ROMPart, name: str, start: int, size: int) -> None:
        self.__file = file
        self.__name = name
        self.__size = size
        self.__start = start
        self.__offset = 0

        file_sz = file.seek(0, 2)

        if start >= file_sz:
            raise ROMTooSmall

        if file_sz < start + size:
            self.__size = file_sz - start

    def read(self: Self, size: int = -1) -> bytes:
        self.__file.seek(self.__offset + self.__start, 0)
        ret = self.__file.read(size)
        self.__offset += len(ret)
        return ret

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                self.__offset = offset
            case 1:
                self.__offset += offset
            case 2:
                self.__offset = self.__size + offset
            case _:
                raise ValueError

        return self.__offset

    def tell(self: Self) -> int:
        return self.__offset

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class ROM(ObjectInfo, FormatBase, Mapping[str, ROMPart], ABC):
    '''Base class for ROM types.

       Provides a Mapping of names to associated parts of the
       ROM. Subclasses may choose to provide properties to access
       specific, well-defined, parts of the ROM directly in a typed
       manner.'''
    __slots__ = (
        '_parts',
        '__path',
        '__hashes',
    )

    META: ClassVar[ROMMeta]

    def __init__(
        self: Self,
        path: Path,
        **kwargs: Any,
    ) -> None:
        self._parts: dict[str, ROMPart] = dict()
        self.__path = path
        self.__hashes: Hashes | None = None

    @classmethod
    def __init_subclass__(cls: type[ROM]) -> None:
        super().__init_subclass__()

        if hasattr(cls, 'META'):
            REGISTRY.register(cls)

    def __contains__(self: Self, key: Any) -> bool:
        return key in self._parts

    def __len__(self: Self) -> int:
        return len(self._parts)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self._parts)

    def __getitem__(self: Self, key: Any) -> ROMPart:
        return self._parts[key]

    @property
    def path(self: Self) -> Path:
        '''The path used to load the ROM.'''
        return self.__path

    @property
    def info(self: Self) -> infodict:
        return {
            'path': self.path,
            'format': self.META.name,
            'platform': self.META.platform,
            'hashes': self.hashes.info,
        }

    @classmethod
    def _match_format(cls: type[ROM], path: Path) -> FormatMatch:
        if path.suffix == '.bin' and '.bin' in cls.META.file_extensions:
            return FormatMatch.POSSIBLE_MATCH

        if path.suffix in cls.META.file_extensions:
            return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH

    @classmethod
    def convert(cls: type[ROM], source: ROM, target: Path) -> None | types.NotImplementedType:
        '''Convert another ROM file to this format.'''
        if cls.META.converter is None:
            return NotImplemented  # type: ignore

        return cls.META.converter(source, target)

    @abstractmethod
    def _hash_data(self: Self) -> Generator[bytes, None, None]:
        '''Return a generator that produces the data which should be processed when computing hashes of the ROM.'''

    @property
    def hashes(self: Self) -> Hashes:
        '''A mapping of hash names to specific hashes for the ROM.'''
        if self.__hashes is None:
            self.__hashes = Hashes(
                rom=self,
                ra_hash=self.META.ra_hash,
                lr_crc=self.META.lr_crc,
            )

        return self.__hashes


@dataclass(kw_only=True, frozen=True, slots=True)
class _CompoundInfo(FormatMeta):
    '''Dataclass providing information about a compound ROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format uses the `bin` extension and
       is a single-file format, flag that with `bin_valid` instead. If
       the format is a multi-file format, then only the extensions for
       the primary file should be listed (for example, for optical media
       formats that support bin/cue, only 'cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `supports_softpatching` is a boolean indicating wehether PyRMTK
       supports softpatching of this ROM format.

       `description` is an optional, user-facing, description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).'''
    platform: str
    formats: Sequence[type[ROM]]
    supports_softpatching: bool
    description: str | None = None

    @property
    def info(self: Self) -> infodict:
        return super(_CompoundInfo, self).info | {
            'platform': self.platform,
            'formats': [x.META.info for x in self.formats],
            'supports_softpatching': self.supports_softpatching,
            'description': self.description
        }


class CompoundROMFormat(CompoundFormat[ROM]):
    '''CompoundFormat class for ROM formats.

       This will auto-register the format on creation.'''
    def __init__(
        self: Self,
        /, *,
        name: str,
        id: str,
        aliases: frozenset[str],
        platform: str,
        formats: Sequence[type[ROM]],
    ) -> None:
        extensions: set[str] = set()

        if not formats:
            raise RuntimeError

        assert all([f.META.supports_softpatching for f in formats])

        for fmt in formats:
            assert fmt.META.id != id
            assert fmt.META.id not in aliases
            assert fmt.META.aliases.isdisjoint(aliases)
            assert id not in fmt.META.aliases
            assert fmt.META.platform == platform

            extensions |= fmt.META.file_extensions

        meta = _CompoundInfo(
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=frozenset(extensions),
            platform=platform,
            supports_softpatching=any([f.META.supports_softpatching for f in formats]),
            formats=formats,
        )

        super().__init__(
            meta=meta,
            formats=formats,
        )

        REGISTRY.register(self)
