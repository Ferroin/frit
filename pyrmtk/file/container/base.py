# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core code for container format support.'''

from __future__ import annotations

import logging
import re

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

from .registry import REGISTRY
from ..exceptions import ROMFileException
from ..tempfile import SpooledCompressedTempFile
from ...types.file import ROBinaryFile
from ...types.format import FormatBase, FormatMeta
from ...types.info import infoprop

if TYPE_CHECKING:
    from collections.abc import Iterable, Set

_logger: Final = logging.getLogger(__name__)

IGNORE_ARCHIVE_MEMBERS: Final = re.compile(
    r'''.*\.(?:
        (?:txt) |       # Various text files are common
        (?:nfo) |       # Common archive metadata format
        (?:[iub]ps) |   # Standard binary patch formats
        (?:xdelta)      # Less common binary patch format
        )''',
    re.VERBOSE | re.IGNORECASE,
)


def select_archive_member(path: Path, members: Iterable[str]) -> str:
    '''Utility function to autoselect a probable ROM file from an iterable of archive members.

        Archive container formats should use this function to determine
        which archive member is the ROM file to read. It will raise a
        ROMFileException if it cannot figure out what archive member
        to use.'''
    ret = CanonicalPath.from_path(path)

    if not ret.full:
        _logger.info('Autodetecting archive member to use')
        possible_members = [
            x for x in members if not IGNORE_ARCHIVE_MEMBERS.match(x)
        ]

        if len(possible_members) == 1:
            return possible_members[0]

        raise ROMFileException('Failed to identify ROM file name in archive.')

    return str(ret.member)


class CanonicalPath:
    '''Class representing the canonical path to a member of an archive.'''
    __slots__ = (
        '__archive',
        '__member',
    )
    __match_args__ = (
        'archive',
        'member',
    )

    def __init__(self: Self, archive: Path, member: Path | None = None) -> None:
        self.__archive = archive

        if member is None:
            self.__member = Path('.')
        else:
            self.__member = member

    def __str__(self: Self) -> str:
        if self.full:
            return '#'.join((str(self.__archive), str(self.__member)))
        else:
            return str(self.__archive)

    def __eq__(self: Self, other: Any) -> bool:
        match other:
            case CanonicalPath(a, m):
                return a == self.archive and m == self.member
            case _:
                return False

    @classmethod
    def from_path(cls: type[CanonicalPath], path: Path, suffixes: Set[str] = set()) -> CanonicalPath:
        '''Convert a path to a CanonicalPath object.'''
        name_parts = path.name.split('#')
        archive_name: str | None = None

        if not suffixes:
            suffixes = frozenset.union(*[
                x.META.file_extensions for x in REGISTRY.formats.values() if x.META.archive
            ])

        if len(name_parts) > 1:
            archive_index = -1

            for idx, part in enumerate(name_parts):
                for suffix in suffixes:
                    if part.endswith(suffix.lower()):
                        archive_index = idx
                        break

            if archive_index > -1:
                archive_name = '#'.join(name_parts[0:archive_index + 1])
                rompath = Path('#'.join(name_parts[archive_index + 1:]))
                return cls(path.with_name(archive_name), rompath)

        return cls(path, Path('.'))

    @property
    def full(self: Self) -> bool:
        '''Returns true if the CanonicalPath represents a member of an archive.'''
        return self.member != Path('.')

    @property
    def archive(self: Self) -> Path:
        '''The archive file the canonical path represents a member of.'''
        return self.__archive

    @property
    def member(self: Self) -> Path:
        '''The member within the archive the canonical path represents.'''
        return self.__member


@dataclass(kw_only=True, frozen=True, slots=True)
class ContainerMeta(FormatMeta):
    '''Dataclass representing information about a container format.

       `name` is the container format name.

       `file_extensions` is a frozenset of file extensions for the container format.

       `preferred_file_extension` is the file extension that should be
       used by pyrmtk when creating files in this format.

       `id` is the container format id.

       `archive` is a boolean indicating if this is an archive format.

       `readable` is True if the container format implementation supports
       reading the format.

       `writable` is True if the container format implementation supports
       writing the format.'''
    preferred_file_extension: str | None = None
    archive: bool
    readable: bool = True
    writable: bool = False

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return super().info | {
            'preferred_file_extension': self.preferred_file_extension,
            'archive': self.archive,
            'readable': self.readable,
            'writable': self.writable,
        }


class Container(FormatBase[ROBinaryFile], ABC):
    '''Abstract base class for container formats.'''
    META: ClassVar[ContainerMeta]

    def __init__(self: Self, path: Path) -> None:
        super().__init__(path)
        self._path = path

    @classmethod
    def __init_subclass__(cls: type[Container]) -> None:
        if hasattr(cls, 'META') and cls.META is not None and cls.supported():
            REGISTRY.register(cls)

    @classmethod
    def _open_file(cls: type[Container], path: Path) -> ROBinaryFile:
        file, fast = cls._get_file(path)

        if fast:
            return file

        _logger.debug('Copying file data to temporary file for fast access')
        ret = SpooledCompressedTempFile()

        copyfileobj(file, ret, 1024 * 1024)

        return ret

    @classmethod
    @abstractmethod
    def _get_file(cls: type[Container], path: Path) -> tuple[ROBinaryFile, bool]:
        '''Method to get a file from a path.

           This takes a path, and is expected to return a tuple of a
           file object and a boolean indicating whether the file object
           supports fast random access. If the boolean is false, the
           contents of the file object will be read exactly once to
           copy them into a compressed temporary file for fast random
           access.'''

    @classmethod
    def supported(cls: type[Container]) -> bool:
        '''Indicate whether the format is supported on the system.

           This is called during registration, and if it returns False
           the class will not be registered.

           The default implementation always returns True.'''
        return True

    @property
    def canonical_path(self: Self) -> CanonicalPath:
        '''The canonical path of the ROM file within the container.'''
        return CanonicalPath.from_path(self._path)

    @classmethod
    @abstractmethod
    def extract(cls: type[Container], path: Path, target: Path) -> None:
        '''Extract the specified path to the specified target.'''

    @classmethod
    def members(cls: type[Container], path: Path) -> list[str]:
        '''Return a list of files within the container.

           For archive formats this should return a list of the archive
           members.

           For non-archive formats that store the original filename, this
           should return a single item list containing just that filename.

           For non-archive formats that do not store the original
           filename, this should return an empty list.

           The default implementation produces an empty list.'''
        return []
