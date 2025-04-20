# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core file handler management code for PyRMTK.

   Custom file handlers must subclass the BaseHandler class.'''

from __future__ import annotations

import logging
import re

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

from ..exceptions import ROMFileException
from ..tempfile import SpooledCompressedTempFile
from ...types.exceptions import PyRMTKException
from ...types.file import ROBinaryFile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Set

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


class UnsupportedHandler(PyRMTKException):
    '''Raised during file handler initialization to indicate the handler is not supported on this system.'''


class _HandlerRegistry:
    '''Registry for PyRMTK file handler types.

       Subclasses of BaseHandler will be automatically registered via
       the __init_subclass__() hook in that base class.

       Converting to a string will produce a user-friendly summary of
       registered file handlers.'''
    __slots__ = (
        '__handlers',
    )

    def __init__(self: Self) -> None:
        self.__handlers: dict[str, list[BaseHandler]] = dict()

    def __str__(self: Self) -> str:
        ret = ''

        for h in sorted(list(self.handlers), key=lambda x: x.META.name):
            ret += f'{h.META.name}:\n'
            ret += f'  Source: {h.__class__.__module__}.{h.__class__.__name__}\n'
            ret += f'  Supported file types: {" ".join(h.META.types.keys())}\n'

        if not ret:
            return 'No handlers registered.'

        return ret

    @property
    def handlers(self: Self) -> frozenset[BaseHandler]:
        '''A set of all of the handler instances registered with the registry.'''
        return frozenset({
            x for y in self.__handlers.values() for x in y
        })

    @property
    def archive_extensions(self: Self) -> frozenset[str]:
        '''A set of all extensions recognized by archive handlers.'''
        archive_handlers = {
            x for x in self.handlers if x.META.archive
        }

        return frozenset({
            x for y in archive_handlers for x in y.META.types.keys()
        })

    def handle(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        '''Handle a given file using registered file handlers.

           Returns either a tuple of the canonical path and file object
           for the file, or None if there is no handler for it.'''
        handler_list = []
        _logger.info(f'Checking file type handlers for {path}')

        if path.suffix in self.__handlers:
            handler_list = self.__handlers[path.suffix]
        else:
            for ext in self.__handlers:
                if not self.__handlers[ext][0].META.archive:
                    continue

                if f'{ext}#' in path.name:
                    handler_list = self.__handlers[ext]
                    break

        for handler in handler_list:
            r = handler(path)

            if r is not None:
                _logger.info(f'Using {handler.META.name} handler')
                return r

        _logger.info('No file handlers required')
        return None

    def register(self: Self, handler: type[BaseHandler]) -> None:
        '''Register a handler.'''
        try:
            h = handler()
        except UnsupportedHandler:
            return

        for ext, prio in handler.META.types.items():
            if ext not in self.__handlers:
                self.__handlers[ext] = [h]
                continue

            self.__handlers[ext].append(h)
            self.__handlers[ext].sort(key=lambda x: x.META.types[ext])


REGISTRY: Final = _HandlerRegistry()


@dataclass(kw_only=True, frozen=True, slots=True)
class HandlerInfo:
    '''Dataclass storing information about a file type handler.

       The `archive` property indicates whether the handler implements
       an archive format. If true, additional matching is done on paths
       when selecting a handler.

       The `types` property is a mapping of file extensions to handler
       priorities. If multiple handlers handle a given file extension,
       they will be tried in ascending order of priority. If multiple
       handlers use the same priority for a given file extension, the
       order they will be tried in is undefined.'''
    name: str
    archive: bool = False
    types: Mapping[str, int]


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
            suffixes = REGISTRY.archive_extensions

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


class BaseHandler(ABC):
    '''Base class for file type handlers.

       All handlers must implement a __call__() method with the specified
       type signature to actually handle files of the handled types. They
       additionally must override the META class variable with a valid
       HandlerInfo instance describing the files they handle.

       File handlers are automatically registered to PyRMTK's built-in
       file handler registry by simply importing the module they are
       defined in (specifically, an __init_subclass__() hook is used
       for the registration).

       File handlers are instantiated once on registration. If the
       __init__() method raises an UnsupportedHandler exception, the
       registration will silently fail (this is desirable for example
       if some dependency of the handler is not available). If any other
       exception is raised, it will be propagated.

       The BaseHandler class also provides an assortment of utility
       methods for commonly used functionality in file handlers.'''
    META: ClassVar[HandlerInfo]

    @classmethod
    def __init_subclass__(cls: type[BaseHandler], **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

        if not hasattr(cls, 'META') or not isinstance(cls.META, HandlerInfo):
            raise PyRMTKException('Cannot define file handler without a valid META class variable.')

        REGISTRY.register(cls)

    @abstractmethod
    def __call__(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        '''Actually handle a file of a supported type.

           The `path` argument will be the path to the file to handle
           as a pathlib.Path object.

           The handler instance is expected to return a tuple of the
           canonical path of the file, and an open file-like object
           complying with the pyrmtk.types.ROBinaryFile protocol.

           If the handler cannot handle a given file for some reason,
           it should log an error and return None.'''

    def tempfile(self: Self, file: ROBinaryFile) -> ROBinaryFile:
        '''Copy the contents of a file object to a temporary file.

           Returns the temporary file as a file object.

           If it is not possible to efficiently seek to and read from
           arbitrary locations in the underlying file, this function
           should be used to get a file object to return.'''
        _logger.debug('Copying file data to temporary file for fast access')
        ret = SpooledCompressedTempFile()

        copyfileobj(file, ret, 1024 * 1024)

        return ret

    def select_archive_member(self: Self, members: Iterable[str]) -> str:
        '''Autoselect a probable ROM file from an iterable of archive members.

           Handlers which provide support for archive formats should
           use this function when passed an archive file path with no
           embedded member name to figure out what archive memeber to
           return. It will raise a ROMFileException if it cannot figure
           out what archive member to use.'''
        _logger.info('Autodetecting archive member to use')
        possible_members = [
            x for x in members if not IGNORE_ARCHIVE_MEMBERS.match(x)
        ]

        if len(possible_members) == 1:
            return possible_members[0]

        raise ROMFileException('Failed to identify ROM file name in archive.')

    def get_archive_path(self: Self, path: Path) -> CanonicalPath | None:
        '''Split a canonical path for an archive file to the archive path and member name.

           Handlers which provide support for archive formats should
           call this with the path to be handled before doing anything
           else. If it returns None, then they should use the member
           auto-selection logic in select_archive_member to figure out
           what archive member to use. Otheriwse, they should use the
           archive path and member returned by this function.'''
        ret = CanonicalPath.from_path(path)

        if not ret.full:
            return None

        return ret

    def get_canonical_path(self: Self, path: Path, member: str) -> CanonicalPath:
        '''Return the canonical path for a given member of a specified archive.'''
        return CanonicalPath(path, Path(member))
