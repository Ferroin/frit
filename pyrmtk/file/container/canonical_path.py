# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Canonical path handling code for containers.'''

from __future__ import annotations

import logging
import re

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self

from .registry import REGISTRY
from ..exceptions import ROMFileException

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
        self.__member = member

    def __str__(self: Self) -> str:
        if self.full:
            return '#'.join((str(self.__archive), str(self.__member)))
        else:
            return str(self.__archive)

    def __repr__(self: Self) -> str:
        return f'CanonicalPath(archive={self.archive}, member={self.member})'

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

            if archive_index > -1 and archive_index < len(name_parts) - 1:
                archive_name = '#'.join(name_parts[0:archive_index + 1])
                rompath = Path('#'.join(name_parts[archive_index + 1:]))
                return cls(path.with_name(archive_name), rompath)

        return cls(path)

    @property
    def full(self: Self) -> bool:
        '''Returns true if the CanonicalPath represents a member of an archive.'''
        return self.member is not None

    @property
    def archive(self: Self) -> Path:
        '''The archive file the canonical path represents a member of.'''
        return self.__archive

    @property
    def member(self: Self) -> Path | None:
        '''The member within the archive the canonical path represents.'''
        return self.__member
