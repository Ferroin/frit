# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core code for container format support.'''

from __future__ import annotations

import logging
import tempfile

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, Self, cast

from .canonical_path import CanonicalPath, select_archive_member
from .registry import REGISTRY
from ..tempfile import SpooledCompressedTempFile
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatBase, FormatMatch, FormatMeta
from ...types.info import infodict
from ...util import copy_file_data

if TYPE_CHECKING:
    import types

    from collections.abc import Sequence

_logger: Final = logging.getLogger(__name__)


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
    def info(self: Self) -> infodict:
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
        self.__canonical_path = CanonicalPath.from_path(path)

        if not self.__canonical_path.full and self.META.archive:
            member = select_archive_member(path, self.members(path))
            self.__canonical_path = CanonicalPath(path, Path(member))

        super().__init__(path)
        self._path = path

    @classmethod
    def __init_subclass__(cls: type[Container]) -> None:
        super().__init_subclass__()

        if hasattr(cls, 'META') and cls.META is not None and cls.supported():
            REGISTRY.register(cls)

    @classmethod
    def _open_file(cls: type[Container], path: Path) -> ROBinaryFile:
        file, fast = cls._get_file(path)

        if fast:
            return file

        _logger.debug('Copying file data to temporary file for fast access')
        ret = SpooledCompressedTempFile()
        copy_file_data(file, ret)
        ret.seek(0, 0)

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
        return self.__canonical_path

    @classmethod
    @abstractmethod
    def extract(
        cls: type[Container],
        path: Path,
        target: Path,
        /,
    ) -> None:
        '''Extract the specified path to the specified target.'''

    @classmethod
    def create(
        cls: type[Container],
        members: Sequence[Path],
        target: Path,
        /,
        **flags: int | bool,
    ) -> None | types.NotImplementedType:
        '''Create a container of the specified type with the requested file contents.

           The default implementation simply returns NotImplemented.

           Implementations should log progress when possible.'''
        return NotImplemented  # type: ignore

    @classmethod
    def convert(
        cls: type[Container],
        source: Container,
        target: Path,
        /,
        **flags: int | bool
    ) -> None | types.NotImplementedType:
        '''Convert another container to this type of container.

           The default implementation simply returns NotImplemented.

           Implementations should log progress when possible.'''
        if not cls.META.writable:
            return NotImplemented  # type: ignore

        assert source.canonical_path.member is not None

        if cls._direct_convert(source, target, **flags) is NotImplemented:
            _logger.warning(f'Direct conversion from {source.__class__.__name__} to {cls.__name__} not supported, using temporary files instead.')

            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True, delete=True) as tmpdir:
                tmpfile = Path(tmpdir) / source.canonical_path.member

                with tmpfile.open('wb') as t:
                    copy_file_data(source, cast(RWBinaryFile, t))

                cls.create([tmpfile], target, **flags)

        return None

    @classmethod
    def _direct_convert(
        cls: type[Container],
        source: Container,
        target: Path,
        /,
        **flags: int | bool,
    ) -> None | types.NotImplementedType:
        '''Hook to directly convert another container to this type of container.

           Subclasses should return NotImplemented from this function
           if they do not support direct conversion from the specified
           source, which will cause a fall back to extracting the data
           from the source to a temporary path and then calling the
           class’s create() method with appropriate options.

           The default implementation returns NotImplemented for all sources.'''
        return NotImplemented  # type: ignore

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

    @classmethod
    def file_match(cls: type[Container], path: Path) -> FormatMatch:
        if CanonicalPath.from_path(path).archive.suffix in cls.META.file_extensions:
            return FormatMatch.EXTENSION_MATCH

        return FormatMatch.NO_MATCH
