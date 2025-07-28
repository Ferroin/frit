# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for containers.'''

from __future__ import annotations

import re

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, Protocol, Self, overload

from ..tempfile import SpooledCompressedTempFile
from ...registry import CONTAINER_REGISTRY, FORMAT_REGISTRY
from ...types.format import FormatBase, FormatMatch, _FormatMeta
from ...types.info import ObjectInfo, infodict
from ...util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from .. import FileObjectInfo
    from ...types.file import ROBinary, ROBinaryFile, RWBinaryFile, WRBinary

IGNORE_ARCHIVE_MEMBERS: Final = re.compile(r'.*\.(txt|nfo|[iub]ps|xdelta3?)$')


def _split_archive_parts(path: Path, suffix: str | Iterable[str]) -> tuple[Path, str]:
    '''Split a unified path to the archive name and member component.'''
    p = str(Path)

    for idx in [i for i, c in enumerate(p) if c == '#']:
        if p[:idx].endswith(tuple(suffix)):
            return (Path(p[:idx]), p[idx+1:])

    return (path, '')


@dataclass(kw_only=True, frozen=True, slots=True)
class _ContainerMeta(_FormatMeta):
    writable: bool


class Container(
    FormatBase, ObjectInfo, ABC,
    meta=_ContainerMeta,
    base=True,
):
    '''Base class for all container types.

       Actual implementations should inherit from the Archive or
       Compressed base classes instead.'''
    __slots__ = (
        '__path',
    )

    META: ClassVar[_ContainerMeta]

    def __init__(self: Self, path: Path, *args: Any) -> None:
        if not issubclass(self.__class__, (Archive, Compressed)):
            raise RuntimeError('Container cannot be subclassed directly')

        self.__path = path

    @classmethod
    def __init_subclass__(
        cls: type[Container],
        /, *,
        meta: type[_ContainerMeta] = _ContainerMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            writable=issubclass(cls, WritableContainer),
            **kwargs,
        )

        if not base:
            CONTAINER_REGISTRY.register(cls)

    def __repr__(self: Self) -> str:
        return f'<{self.__class__.__name__}: path={self.path}>'

    @property
    @abstractmethod
    def name(self: Self) -> str:
        '''The filename within the container.'''

    @abstractmethod
    def extract(self: Self, target: WRBinary) -> None:
        '''Copy the ROM from the container to the specified target file object.'''

    def convert(self: Self, container: type[WritableContainer], target: Path) -> None:
        '''Convert the container into another container format.

           The default implementation uses a SpooledCompressedTempFile
           for the conversion, but subclasses are encouraged to implement
           more direct conversion when possible.'''
        with SpooledCompressedTempFile() as temp:
            self.extract(temp)
            container.create(temp, self.name, target)

    @property
    def path(self: Self) -> Path:
        '''The path to the container file.'''
        return self.__path

    @property
    def info(self: Self) -> infodict:
        return {
            'path': self.path,
            'format': self.META.id,
        }

    @classmethod
    @abstractmethod
    def _structure_match(cls: type[Container], path: Path) -> bool:
        '''Indicate whether the structure of the specified file is valid for this container format.'''

    @classmethod
    def _match_format(cls: type[Container], file: Path | FileObjectInfo) -> FormatMatch:
        member: str | None = None

        if isinstance(file, Path):
            archive, member = _split_archive_parts(file, cls.META.file_extensions)
        else:
            archive, member = file.path, file.member

        if not archive.is_file():
            return FormatMatch.NO_MATCH

        if member:
            if issubclass(cls, Compressed):
                return FormatMatch.NO_MATCH

        if str(archive).endswith(tuple(cls.META.file_extensions)):
            if cls._structure_match(archive):
                return FormatMatch.FULL_MATCH

            return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH


class WritableContainer(ABC):
    '''Mixin for writable container types.'''
    @classmethod
    @abstractmethod
    def create(cls: type[WritableContainer], source: ROBinary, filename: str, target: Path) -> None:
        '''Create a new container from the source file object at the target path.'''


class Archive(
    Container,
    base=True,
):
    '''Base class for archive formats.

       This should be used for any container format that stores more
       than one file at a time.'''
    __slots__ = (
        '__member',
        '__members',
    )

    def __init__(self: Self, path: Path, *args: Any) -> None:
        path, member = _split_archive_parts(path, self.META.file_extensions)

        super().__init__(path, *args)
        self.__members: Sequence[str] | None = None

        if not member:
            self.__member = self._select_default_member(self.members)
        else:
            self.__member = member

    def __repr__(self: Self) -> str:
        return f'<{self.__class__.__name__}: path={self.path} member={self.member}>'

    @property
    def name(self: Self) -> str:
        if self.__member is not None:
            return Path(self.__member).name

        raise AttributeError('No archive member specified for archive')

    @staticmethod
    def _select_default_member(members: Sequence[str]) -> str | None:
        '''Select the default archive member to use.

           This is used when an archive member is not explicitly specified
           on creation, and inspects the file names within the archive to
           try and figure out which one to assume is a ROM file.

           The rules are a bit complex:

           1. All files that are known to _not_ be ROM files are filtered
              from the list of members.
           2. If there is exactly one member left, return that.
           3. If all but one remaining member has a `.bin` extension,
              return the member that has a different extension.
           4. If there is exactly one member left that has an extension
              supported by a registered ROM format, return that.'''
        possible = list(filter(
            lambda x: not IGNORE_ARCHIVE_MEMBERS.match(x),
            members,
        ))

        if len(possible) == 1:
            return possible[0]

        if any([x.endswith('.bin') for x in possible]):
            nonbin = list(filter(
                lambda x: not x.endswith('.bin'),
                possible,
            ))

            if len(nonbin) == 1:
                return nonbin[0]

        rom_matches = list(filter(
            lambda x: FORMAT_REGISTRY.extension_match(x),
            members,
        ))

        if len(rom_matches) == 1:
            return rom_matches[0]

        return None

    @property
    def member(self: Self) -> str | None:
        '''The archive member referenced by the container.'''
        return self.__member

    @property
    def members(self: Self) -> Sequence[str]:
        '''A sequence of the names of members within the archive.'''
        if self.__members is None:
            self.__members = self._list_members()

        return self.__members

    @abstractmethod
    def extract_member(self: Self, member: str, target: WRBinary) -> None:
        '''Extract the specified member from the archive into the target file object.'''

    def extract(self: Self, target: WRBinary) -> None:
        if self.member is not None:
            self.extract_member(self.member, target)
        else:
            raise RuntimeError

    @abstractmethod
    def _list_members(self: Self) -> Sequence[str]:
        '''Produce a sequence of member names within the archive.

           The implementation of this method must not reference the
           `member` property of the object it is being invoked on, as
           it is used in the __init__() method to determine what member
           to use by default if no member was explicitly specified..'''


class Compressed(
    Container,
    base=True,
):
    '''Base class for compressed file container formats.

       This should be used for any container format that stores exactly
       one file at a time.'''
    @property
    def name(self: Self) -> str:
        return self.path.stem


class _SimpleCompressedProtocol(Protocol):
    '''Protocol for the modules for the SimpleCompressed class.

       This effectively just requires the object to have an `open()`
       method that’s compatible with that of the gzip module from the
       standard library.'''
    @overload
    @staticmethod
    def open(filename: Path, mode: Literal['rb'], *args: Any, **kwargs: Any) -> ROBinaryFile: ...

    @overload
    @staticmethod
    def open(filename: Path, mode: Literal['wb'], *args: Any, **kwargs: Any) -> RWBinaryFile: ...


class SimpleCompressed(
    Compressed, WritableContainer,
    base=True,
):
    '''Base class for simple compressed file container formats.

       This provides implementations of all the required abstract methods
       for both a Container and a WritableContainer, plus an optimized
       implementation of Container.convert(). It simply requires a module
       (or other object) that provides an API compatible with the gzip
       module from the standard library for accessing compressed files.'''
    _module: ClassVar[ModuleType]

    def __init_subclass__(
        cls: type[SimpleCompressed],
        /, *,
        meta: type[_ContainerMeta] = _ContainerMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        module: ModuleType,
    ) -> None:
        cls._module = module

        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
        )

    def extract(self: Self, target: WRBinary) -> None:
        with self._module.open(self.path, 'rb') as src:
            copy_file_data(src, target)

    def convert(self: Self, container: type[WritableContainer], target: Path) -> None:
        with self._module.open(self.path, 'rb') as src:
            container.create(src, self.name, target)

    @classmethod
    def create(cls: type[SimpleCompressed], source: ROBinary, _filename: str, target: Path) -> None:
        with cls._module.open(target, 'wb') as tgt:
            copy_file_data(source, tgt)

    @classmethod
    def _structure_match(cls: type[SimpleCompressed], path: Path) -> bool:
        try:
            cls._module.open(path, 'rb')
        except Exception:
            return False

        return True
