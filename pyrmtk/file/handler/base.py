# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core file handler management code for PyRMTK.

   Custom file handlers must subclass the BaseHandler class.'''

from __future__ import annotations

import logging
import os
import re

from abc import ABC, abstractmethod
from dataclasses import dataclass
from io import BytesIO
from shutil import copyfileobj
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast

from ..exceptions import ROMFileException
from ..tempfile import CompressedTempFile
from ...types.exceptions import PyRMTKException
from ...types.file import ROBinaryFile, RWBinaryFile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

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

        for h in sorted(list(self.handlers), key=lambda x: x.INFO.name):
            ret += f'{h.INFO.name}:\n'
            ret += f'  Source: {h.__class__.__module__}.{h.__class__.__name__}\n'
            ret += f'  Supported file types: {" ".join(h.INFO.types.keys())}\n'

        if not ret:
            return 'No handlers registered.'

        return ret

    @property
    def handlers(self: Self) -> frozenset[BaseHandler]:
        '''A set of all of the handler instances registered with the registry.'''
        return frozenset({
            x for y in self.__handlers.values() for x in y
        })

    def handle(self: Self, path: Path) -> tuple[Path, ROBinaryFile] | None:
        '''Handle a given file using registered file handlers.

           Returns either a tuple of the canonical path and file object
           for the file, or None if there is no handler for it.'''
        handler_list = []

        if path.suffix in self.__handlers:
            handler_list = self.__handlers[path.suffix]
        else:
            for ext in self.__handlers:
                if not self.__handlers[ext][0].INFO.archive:
                    continue

                if f'{ext}#' in path.name:
                    handler_list = self.__handlers[ext]
                    break

        for handler in handler_list:
            r = handler(path)

            if r is not None:
                return r

        return None

    def register(self: Self, handler: type[BaseHandler]) -> None:
        '''Register a handler.'''
        try:
            h = handler()
        except UnsupportedHandler:
            return

        for ext, prio in handler.INFO.types.items():
            if ext not in self.__handlers:
                self.__handlers[ext] = [h]
                continue

            self.__handlers[ext].append(h)
            self.__handlers[ext].sort(key=lambda x: x.INFO.types[ext])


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


class BaseHandler(ABC):
    '''Base class for file type handlers.

       All handlers must implement a __call__() method with the specified
       type signature to actually handle files of the handled types. They
       additionally must override the INFO class variable with a valid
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
    INFO: ClassVar[HandlerInfo]

    @classmethod
    def __init_subclass__(cls: type[BaseHandler], **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

        if not hasattr(cls, 'INFO') or not isinstance(cls.INFO, HandlerInfo):
            raise PyRMTKException('Cannot define file handler without a valid INFO class variable.')

        REGISTRY.register(cls)

    @abstractmethod
    def __call__(self: Self, path: Path) -> tuple[Path, ROBinaryFile] | None:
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
        sz = file.seek(0, os.SEEK_END)
        file.seek(0, os.SEEK_SET)

        if sz < 1024 * 1024 * 64:
            ret: RWBinaryFile = cast(RWBinaryFile, BytesIO())
        else:
            ret = CompressedTempFile()

        copyfileobj(file, ret, 1024 * 1024)

        return ret

    def select_archive_member(self: Self, members: Iterable[str]) -> str:
        '''Autoselect a probable ROM file from an iterable of archive members.

           Handlers which provide support for archive formats should
           use this function when passed an archive file path with no
           embedded member name to figure out what archive memeber to
           return. It will raise a ROMFileException if it cannot figure
           out what archive member to use.'''
        possible_members = [
            x for x in members if not IGNORE_ARCHIVE_MEMBERS.match(x)
        ]

        if len(possible_members) == 1:
            return possible_members[0]

        raise ROMFileException('Failed to identify ROM file name in archive.')

    def get_archive_path(self: Self, path: Path) -> tuple[Path, str] | None:
        '''Split a canonical path for an archive file to the archive path and member name.

           Handlers which provide support for archive formats should
           call this with the path to be handled before doing anything
           else. If it returns None, then they should use the member
           auto-selection logic in select_archive_member to figure out
           what archive member to use. Otheriwse, they should use the
           archive path and member returned by this function.'''
        suffixes = self.INFO.types.keys()
        name_parts = path.name.split('#')
        archive_name: str | None = None

        if len(name_parts) > 1:
            archive_index = -1

            for idx, part in enumerate(name_parts):
                for suffix in suffixes:
                    if part.endswith(suffix.lower()):
                        archive_index = idx
                        break

            if archive_index > -1:
                archive_name = '#'.join(name_parts[0:archive_index + 1])
                rompath = '#'.join(name_parts[archive_index + 1:])
                return (path.with_name(archive_name), rompath)

        return None

    def get_canonical_path(self: Self, archive: Path, member: str) -> Path:
        '''Return the canonical path for a given member of a specified archive.'''
        return archive.with_name('#'.join((archive.name, member)))
