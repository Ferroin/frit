# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for object types that represent files with specific formats.'''

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import IntEnum, unique
from pathlib import Path
from typing import TYPE_CHECKING, Self, TypeVar, cast

from .exceptions import PyRMTKException
from .file import ROBinaryFile, ROFileBase

if TYPE_CHECKING:
    from types import TracebackType

_FILE = TypeVar('_FILE', bound=ROBinaryFile)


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
    BAD_STRUCTURE = -20
    INVALID = -10
    NO_MATCH = 0
    POSSIBLE_MATCH = 10
    EXTENSION_MATCH = 20
    PARTIAL_STRUCTURE_MATCH = 30
    STRUCTURE_MATCH = 40
    FULL_MATCH = 50


class FormatBase[_FILE](ROFileBase, ABC):
    '''Base class for objects representing files that must match a specific format.'''
    def __init__(self: Self, file: Path) -> None:
        self._path = file
        self._file: _FILE = self._open_file(file)

        if self._match_format(self._file) <= FormatMatch.NO_MATCH:
            raise InvalidFormat

    @staticmethod
    def _open_file(path: Path) -> _FILE:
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
        return cls._match_format(cls._open_file(file))

    @classmethod
    @abstractmethod
    def _match_format(cls: type[FormatBase], file: _FILE) -> FormatMatch:
        '''Check a given path against the required format constraints.'''
