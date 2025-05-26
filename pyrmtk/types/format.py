# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for object types that represent files with specific formats.'''

from __future__ import annotations

import logging
import warnings

from abc import ABC
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum, auto, unique
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final, Generic, Self, TypeVar, cast

from frozendict import frozendict

from .exceptions import PyRMTKException
from .file import ROBinaryFile, ROFileBase
from .info import ObjectInfo, infoprop

if TYPE_CHECKING:
    from types import TracebackType

_FILE = TypeVar('_FILE', bound=ROBinaryFile)
_logger: Final = logging.getLogger(__name__)


class InvalidFormat(PyRMTKException):
    '''Raised when trying to create a FormatBase instance from a file that does not match the format.'''


@unique
class FormatMatch(IntEnum):
    '''Indicates the degree to which a file matches a given format.

       BAD_STRUCTURE means that the file does not match the format due
       to required internal structures not existing. For example, if a
       format requires a header and the file does not include the
       required header.

       INVALID means that the file does not match the format due to
       non-internal properties of the file being invalid for the
       format. For example, a file format that has a hard upper limit on
       file size, and the file is larger than that limit.

       NO_MATCH means that the file does not meet any positive
       requirements for a match (for example, a specific file extension),
       but also does not fail any negative requirements (for example,
       it’s the right size). This should generally not be returned
       for formats that have a strict internal structure requirement.

       POSSIBLE_MATCH means that the file may match, but it’s not
       reasonably possible to determine for certain. The canonical
       example of this code is the special case of a `.bin` extension
       for a flat ROM file that cannot match on internal structure.

       EXTENSION_MATCH means that the file extension matches, but no
       other checks can be done to further clarify the match.

       PARTIAL_STRUCTURE_MATCH means that the file structure matches,
       but some parts appear to be incorrect. For example, the file has
       a header that matches the expected format, but the file size or
       checksum in the header is wrong.

       STRUCTURE_MATCH means that the file structure matches (whether
       the extension matches or not).

       FULL_MATCH means that the file extension and structure match.'''
    BAD_STRUCTURE = auto()
    INVALID = auto()
    NO_MATCH = auto()
    POSSIBLE_MATCH = auto()
    EXTENSION_MATCH = auto()
    PARTIAL_STRUCTURE_MATCH = auto()
    STRUCTURE_MATCH = auto()
    FULL_MATCH = auto()


@dataclass(kw_only=True, frozen=True, slots=True)
class FormatMeta(ObjectInfo):
    '''Base class for format class metadata.

       All formats must define a name, ID, and set of file extensions
       they support.

       The name is intended to be a user-friendly identifier for the format.

       The ID may only contain lowercase ASCII characters, the ASCII
       digits 0-9, '-', '_', or '.', and the first character must be a
       letter or digit.

       Formats may additionally define a set of aliases which will
       map to that format when lookups are done. Aliases have the same
       restrictions as format IDs.'''
    name: str
    id: str
    aliases: frozenset[str] = frozenset()
    file_extensions: frozenset[str]

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'id': self.id,
            'aliases': cast(list[infoprop], sorted(list(self.aliases))),
            'file_extensions': cast(list[infoprop], sorted(list(self.file_extensions))),
        }


class FormatBase[_FILE](ROFileBase, ABC):
    '''Base class for objects representing files that must match a specific format.'''
    META: ClassVar[FormatMeta]

    def __init__(self: Self, file: Path, *args: Any, **kwargs: Any) -> None:
        match = self.file_match(file)

        if match <= FormatMatch.NO_MATCH:
            raise InvalidFormat(f'{self.__class__.__name__}: {match.name}')

        self._path = file
        self._file: _FILE = self._open_file(file, *args, **kwargs)

    @classmethod
    def _open_file(cls: type[FormatBase], path: Path, *args: Any, **kwargs: Any) -> _FILE:
        return cast(_FILE, path.open('rb'))

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    @property
    def name(self: Self) -> str | Path:
        return cast(ROBinaryFile, self._file).name

    def close(self: Self) -> None:
        cast(ROBinaryFile, self._file).close()

    @property
    def closed(self: Self) -> bool:
        return cast(ROBinaryFile, self._file).closed

    def read(self: Self, size: int = -1) -> bytes:
        return cast(ROBinaryFile, self._file).read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return cast(ROBinaryFile, self._file).seek(offset, whence)

    def tell(self: Self) -> int:
        return cast(ROBinaryFile, self._file).tell()

    @classmethod
    def file_match(cls: type[FormatBase], file: Path) -> FormatMatch:
        _logger.debug(f'Checking {file} against format {cls.META.id}')
        return cls._match_format(cls._open_file(file))

    @classmethod
    def _match_format(cls: type[FormatBase], file: _FILE) -> FormatMatch:
        '''Check a given file against the required format constraints.

           Formats that open raw files should override this method to
           implement their format matching logic.

           If actually opening the file implicitly checks the format,
           then the file_match() method should be overridden instead.'''
        return NotImplemented  # type: ignore


T = TypeVar('T', bound=FormatBase)


class CompoundFormat(Generic[T]):
    '''Class associating a format ID with a group of formats.

       Compound formats are used to provide generic IDs that match
       what a normal user would expect in terms of format names, and
       can be thought of as functioning like aliases for autodetection.

       A CompoundFormat instance provides essentially the same API as
       a FormatBase class.

       Calling a CompoundFormat instance will produce an instance
       of one of the formats that were specified when creating the
       CompoundFormat, selected by determining what format indicates
       the best match. The formats are tried in order, and if multiple
       formats return the same match level from their file_match()
       method the first one tested will be used. If no format indicates
       a better match than FormatMatch.NO_MATCH, then an InvalidFormat
       exception will be raised.

       The file_match() method for a CompoundFormat will return the
       highest FormatMatch value returned by any of the formats specified
       when creating the CompoundFormat instance.'''
    __slots__ = (
        '__formats',
        '__meta',
    )

    def __init__(self: Self, /, *, meta: FormatMeta, formats: Sequence[type[T]]) -> None:
        self.__formats = formats
        self.__meta = meta

    def __call__(self: Self, file: Path, *args: Any, **kwargs: Any) -> T:
        best_fmt = None
        best_match = FormatMatch.NO_MATCH

        for fmt in self.__formats:
            match = fmt.file_match(file)

            if match > best_match:
                best_fmt = fmt
                best_match = match

        if best_fmt is None:
            raise InvalidFormat

        return fmt(file, *args, **kwargs)

    @property
    def META(self: Self) -> FormatMeta:
        return self.__meta

    @property
    def formats(self: Self) -> Sequence[type[T]]:
        return tuple(self.__formats)

    def file_match(self: Self, file: Path) -> FormatMatch:
        return max([x.file_match(file) for x in self.__formats])


class AutodetectionRegistry(Mapping[str, type[T] | CompoundFormat[T]]):
    '''Class for managing format autodetection.

       Most users will not need to instantiate this class themselves and
       can instead use the global registries managed by the various
       pyrmtk modules.

       Mapping access to an AutodetectionRegistry instance allows lookup
       of the registered formats by format ID with the following behavior:

       - Lookups will first search registered formats, and then aliases
         of registered formats.
       - Checking membership will return True if any registered format
         ID or alias of a registered format ID matches.
       - Length computation and iteration ignore aliases.'''
    __slots__ = (
        '__aliases',
        '__compound',
        '__formats',
    )

    def __init__(self: Self) -> None:
        self.__aliases: dict[str, str] = dict()
        self.__compound: dict[str, CompoundFormat[T]] = dict()
        self.__formats: dict[str, type[T]] = dict()

    def __len__(self: Self) -> int:
        return len(self.__formats) + len(self.__compound)

    def __iter__(self: Self) -> Iterator[str]:
        return chain(self.__formats, self.__compound)

    def __contains__(self: Self, key: Any) -> bool:
        return any([
            key in {x for x in self.__formats.keys()},
            key in {x for x in self.__compound.keys()},
            key in {x for x in self.__aliases.keys()},
        ])

    def __getitem__(self: Self, key: Any) -> type[T] | CompoundFormat[T]:
        if key in self.__formats:
            return self.__formats[key]
        elif key in self.__compound:
            return self.__compound[key]
        elif key in self.__aliases:
            if self.__aliases[key] in self.__formats:
                return self.__formats[self.__aliases[key]]
            elif self.__aliases[key] in self.__compound:
                return self.__compound[self.__aliases[key]]

            raise RuntimeError

        raise KeyError

    @property
    def extensions(self: Self) -> frozendict[str, tuple[type[T], ...]]:
        '''A forzendict mapping file extensions to tuples of registered formats for those extensions.'''
        ret: dict[str, tuple[type[T], ...]] = dict()

        for f in self.__formats.values():
            for ext in f.META.file_extensions:
                if ext not in ret:
                    ret[ext] = (f,)
                else:
                    ret[ext] = ret[ext] + (f,)

        return frozendict(ret)

    @property
    def formats(self: Self) -> frozendict[str, type[T]]:
        '''A frozendict mapping format IDs to registered formats, ignoring compound formats.'''
        return frozendict(self.__formats)

    @property
    def compound(self: Self) -> frozendict[str, CompoundFormat[T]]:
        '''A frozendict mapping format IDs to registered compound formats.'''
        return frozendict(self.__compound)

    @property
    def aliases(self: Self) -> frozendict[str, str]:
        '''A frozendict mapping aliases for registered formats to format IDs.'''
        return frozendict(self.__aliases)

    def register(self: Self, fmt: type[T] | CompoundFormat[T]) -> None:
        '''Register a format for autodetection.

           This method is idempotent.

           Attempting to register a format with the same ID as a format
           that is already registered will issue a warning and then
           override the existing format.'''
        try:
            if self[fmt.META.id] == fmt:
                return
        except KeyError:
            _logger.debug(f'Registering format {fmt.META.id} for autodetection')
        else:
            _logger.warning(f'Registering format with duplicate ID {fmt.META.id}')
            warnings.warn(
                f'Duplicate format ID {fmt.META.id}: {fmt.__class__.__name__} and {self.__formats[fmt.META.id].__class__.__name__}',
                RuntimeWarning,
            )

        if isinstance(fmt, CompoundFormat):
            try:
                del self.__formats[fmt.META.id]
            except KeyError:
                pass

            self.__compound[fmt.META.id] = fmt
        else:
            try:
                del self.__compound[fmt.META.id]
            except KeyError:
                pass

            self.__formats[fmt.META.id] = fmt

        for alias in fmt.META.aliases:
            self.__aliases[alias] = fmt.META.id

    def detect_format(
        self: Self,
        /,
        path: Path,
        *,
        formats: Sequence[str] = [],
        return_all: bool = False,
    ) -> list[tuple[type[T], FormatMatch]]:
        '''Run autodetection on a given path.

           This will try the file_match() method of every registered
           format class on it, returning a list of tuples consisting
           of a format class and the FormatMatch value returned by the
           file_match method.

           Only formats with their ID listed in `formats` will be
           checked. If `formats` is empty (the default), then all
           registered formats will be checked.

           If `return_all` is the False (the default), then only the
           best matches will be returned. Otherwise, results from all
           registered formats will be returned.

           Registered CompoundFormat instances will be skipped during
           autodetection.'''
        ret: list[tuple[type[T], FormatMatch]] = []
        best_match = FormatMatch.POSSIBLE_MATCH
        match_formats = {x for x in formats}
        _logger.info(f'Running format autodetection for {path}')

        for f in self.__formats.values():
            if match_formats and \
               f.META.id not in match_formats and \
               f.META.aliases.isdisjoint(match_formats):
                continue

            r = f.file_match(path)

            if return_all:
                ret.append((f, r))
            else:
                if r > best_match:
                    best_match = r
                    ret.clear()

                if r == best_match:
                    ret.append((f, r))

        return ret


class LiteAutodetectionRegistry(Mapping[str, type[T]]):
    '''Class for managing format autodetection without compound formats.

       This is functionally identical to the regular AutodetectionRegistry
       class, but without support for registering CompoundFOrmat
       instances.'''
    __slots__ = (
        '__aliases',
        '__formats',
    )

    def __init__(self: Self) -> None:
        self.__aliases: dict[str, str] = dict()
        self.__formats: dict[str, type[T]] = dict()

    def __len__(self: Self) -> int:
        return len(self.__formats)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__formats)

    def __contains__(self: Self, key: Any) -> bool:
        return any([
            key in {x for x in self.__formats.keys()},
            key in {x for x in self.__aliases.keys()},
        ])

    def __getitem__(self: Self, key: Any) -> type[T]:
        try:
            return self.__formats[key]
        except KeyError:
            return self.__formats[self.__aliases[key]]

    @property
    def extensions(self: Self) -> frozendict[str, tuple[type[T], ...]]:
        '''A forzendict mapping file extensions to tuples of registered formats for those extensions.'''
        ret: dict[str, tuple[type[T], ...]] = dict()

        for f in self.__formats.values():
            for ext in f.META.file_extensions:
                if ext not in ret:
                    ret[ext] = (f,)
                else:
                    ret[ext] = ret[ext] + (f,)

        return frozendict(ret)

    @property
    def formats(self: Self) -> frozendict[str, type[T]]:
        '''A frozendict mapping format IDs to registered formats, ignoring compound formats.'''
        return frozendict(self.__formats)

    @property
    def compound(self: Self) -> frozendict[str, CompoundFormat[T]]:
        '''A frozendict mapping format IDs to registered compound formats.'''
        return frozendict()

    @property
    def aliases(self: Self) -> frozendict[str, str]:
        '''A frozendict mapping aliases for registered formats to format IDs.'''
        return frozendict(self.__aliases)

    def register(self: Self, fmt: type[T]) -> None:
        '''Register a format for autodetection.

           This method is idempotent.

           Attempting to register a format with the same ID as a format
           that is already registered will issue a warning and then
           override the existing format.'''
        try:
            if self[fmt.META.id] == fmt:
                return
        except KeyError:
            _logger.debug(f'Registering format {fmt.META.id} for autodetection')
        else:
            _logger.warning(f'Registering format with duplicate ID {fmt.META.id}')
            warnings.warn(
                f'Duplicate format ID {fmt.META.id}: {fmt.__class__.__name__} and {self.__formats[fmt.META.id].__class__.__name__}',
                RuntimeWarning,
            )

        self.__formats[fmt.META.id] = fmt

        for alias in fmt.META.aliases:
            self.__aliases[alias] = fmt.META.id

    def detect_format(
        self: Self,
        /,
        path: Path,
        *,
        formats: Sequence[str] = [],
        return_all: bool = False,
    ) -> list[tuple[type[T], FormatMatch]]:
        '''Run autodetection on a given path.

           This will try the file_match() method of every registered
           format class on it, returning a list of tuples consisting
           of a format class and the FormatMatch value returned by the
           file_match method.

           Only formats with their ID listed in `formats` will be
           checked. If `formats` is empty (the default), then all
           registered formats will be checked.

           If `return_all` is the False (the default), then only the
           best matches will be returned. Otherwise, results from all
           registered formats will be returned.'''
        ret: list[tuple[type[T], FormatMatch]] = []
        best_match = FormatMatch.POSSIBLE_MATCH
        match_formats = {x for x in formats}
        _logger.info(f'Running format autodetection for {path}')

        for f in self.__formats.values():
            if match_formats and \
               f.META.id not in match_formats and \
               f.META.aliases.isdisjoint(match_formats):
                continue

            r = f.file_match(path)

            if return_all:
                ret.append((f, r))
            else:
                if r > best_match:
                    best_match = r
                    ret.clear()

                if r == best_match:
                    ret.append((f, r))

        return ret
