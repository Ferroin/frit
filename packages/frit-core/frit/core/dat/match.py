# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Types for matching ROMs against ROM databases.'''

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import IntEnum, auto, unique
from typing import TYPE_CHECKING
lazy from threading import Lock

from frit.core.types.info import ObjectInfo
lazy from frit.core.rom.base import ROMViewRole
lazy from frit.core.rom.hash import CRC32, HashlibHash
lazy from frit.core.rom.optical.chd.file import read_header_sha1

from .types import FILE_HASHES, DumpStatus, ItemKind, SupportStatus, info_mapping
lazy from ..util import preserve_stream_position

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Literal, Self

    from frit.core.rom.base import ROM, ROMView, ViewDerivation
    from frit.core.types.info import InfoDict, InfoProp

    from .base import ROMDatabase
    from .types import DatabaseEntry, EntryItem

IDENTIFIERS: Final = ('retroachievements_hash', 'libretro_crc')
'''Names of the identifiers of a ROM as a whole that a MatchSubject provides, as named by frit.core.rom.hash.Hashes.'''

INVALID_IDENTIFIERS: Final = frozenset({'', 'Not Supported', 'Requires Encryption Key'})
'''Identifier values that indicate that a ROM has no usable identifier.'''

_BLOCK_SIZE: Final = 0x10_0000


@unique
class MatchKind(IntEnum):
    '''How a ROM matched an entry in a ROM database, from weakest to strongest.

       `NAME` means only the name of the ROM matched the entry.
       `IDENTIFIER` means only an identifier of the ROM as a whole, such as
       its serial number, RetroAchievements hash, or libretro ID, matched.
       `PARTIAL` means the data of some, but not all, of the files of the
       entry matched. `DERIVED` means the data of all of the files of the
       entry matched, but at least one only through data derived from the
       stored files, such as patched or header-stripped data, or files
       extracted from a disc image, or through a CHD header SHA-1. `EXACT`
       means the data of all of the files of the entry matched the files
       of the ROM as they are stored.'''
    NAME = auto()
    IDENTIFIER = auto()
    PARTIAL = auto()
    DERIVED = auto()
    EXACT = auto()


class SubjectView(ObjectInfo):
    '''A frit.core.rom.base.ROMView of a ROM being matched, with the hashes of its data.

       The FILE_HASHES of the data are computed together the first time any
       of them is needed, and are kept for the life of the view.'''
    __slots__ = (
        '__disk_sha1',
        '__hashes',
        '__lock',
        '__view',
    )

    def __init__(self: Self, view: ROMView, /) -> None:
        self.__view = view
        self.__disk_sha1: str | None | Literal[False] = False
        self.__hashes: frozendict[str, str] | None = None
        self.__lock = Lock()

    @property
    def view(self: Self) -> ROMView:
        return self.__view

    @property
    def name(self: Self) -> str:
        return self.__view.name

    @property
    def role(self: Self) -> ROMViewRole:
        return self.__view.role

    @property
    def derivations(self: Self) -> frozenset[ViewDerivation]:
        '''How the data differs from the stored files, as described for frit.core.rom.base.ROMView.'''
        return self.__view.derivations

    @property
    def path(self: Self) -> Path | None:
        '''The path of the file the view presents unchanged, as described for frit.core.rom.base.ROMView.'''
        return self.__view.path

    @property
    def size(self: Self) -> int:
        return self.__view.data.size

    @property
    def disk_sha1(self: Self) -> str | None:
        '''The overall SHA-1 recorded in a stored CHD view's header, if present.'''
        if self.role is not ROMViewRole.STORED:
            return None

        if (disk_sha1 := self.__disk_sha1) is not False:
            return disk_sha1

        with self.__lock:
            if self.__disk_sha1 is False:
                self.__disk_sha1 = read_header_sha1(self.__view.data)

            return self.__disk_sha1

    @property
    def hashes(self: Self) -> frozendict[str, str]:
        '''A mapping of the names of the FILE_HASHES to their values for the data of the view.'''
        hashes = self.__hashes

        if hashes is not None:
            return hashes

        with self.__lock:
            if self.__hashes is None:
                states = {
                    'sha256': HashlibHash('sha256'),
                    'sha1': HashlibHash('sha1'),
                    'md5': HashlibHash('md5'),
                    'crc32': CRC32(),
                }
                data = self.__view.data
                with preserve_stream_position(data):
                    data.seek(0)

                    while block := data.read(_BLOCK_SIZE):
                        for state in states.values():
                            state.update(block)

                self.__hashes = frozendict({k: v.value for k, v in states.items()})

            return self.__hashes

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'role': self.role,
            'derivations': tuple(sorted(self.derivations)),
            'part': self.__view.part,
            'size': self.size,
        }


class MatchSubject:
    '''A ROM prepared for matching against ROM databases.

       A single MatchSubject can be matched against any number of
       databases, and computes the hashes and identifiers of the ROM at
       most once, only when a database needs them.'''
    __slots__ = (
        '__identifiers',
        '__lock',
        '__rom',
        '__views',
    )

    def __init__(self: Self, rom: ROM, /) -> None:
        self.__rom = rom
        self.__views = tuple(SubjectView(view) for view in rom.match_views)
        self.__identifiers: dict[str, str | None] = {}
        self.__lock = Lock()

    @property
    def rom(self: Self) -> ROM:
        return self.__rom

    @property
    def views(self: Self) -> tuple[SubjectView, ...]:
        return self.__views

    @property
    def unreproducible(self: Self) -> frozenset[str]:
        '''Extensions of files the ROM cannot reproduce exactly, as described for frit.core.rom.base.ROM.match_unreproducible.'''
        return self.__rom.match_unreproducible

    @property
    def serial(self: Self) -> str | None:
        '''The serial number of the ROM, if the ROM type provides one and it is known.'''
        serial = getattr(self.__rom, 'serial', None)
        return serial if isinstance(serial, str) and serial else None

    def identifier(self: Self, name: str, /) -> str | None:
        '''Return the value of one of the IDENTIFIERS of the ROM, or None if the ROM has no usable value for it.'''
        if name not in IDENTIFIERS:
            raise KeyError(name)

        with self.__lock:
            if name not in self.__identifiers:
                value = self.__rom.hashes[name]
                self.__identifiers[name] = None if value in INVALID_IDENTIFIERS else value

            return self.__identifiers[name]


@dataclass(kw_only=True, frozen=True, slots=True)
class ItemMatch(ObjectInfo):
    '''A file recorded in a ROM database that matched a ROM.

       `view` is the view of the ROM whose data matched, or None if the
       file matched an identifier of the ROM as a whole. `matched` holds
       the names of the hashes or identifiers that matched.'''
    item: EntryItem
    view: SubjectView | None
    matched: frozenset[str]

    @property
    def info(self: Self) -> InfoDict:
        return {
            'item': self.item.info,
            'view': None if self.view is None else self.view.info,
            'matched': self.matched,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class DatabaseMatch(ObjectInfo):
    '''An entry in a ROM database that matched a ROM.

       `database` is the database the entry came from, and `index` is the
       index of the entry in it. `items` holds the files of the entry that
       matched. `identifiers` holds the names of the identifiers of the ROM
       as a whole that matched the entry or its files. `weak` is True if every file that matched
       by its data matched only by CRC32. `bad_dump` is True if any matched
       file is recorded as a bad dump. `details` holds information specific
       to the type of database.'''
    database: ROMDatabase
    entry: DatabaseEntry
    index: int
    kind: MatchKind
    items: tuple[ItemMatch, ...]
    identifiers: frozenset[str] = frozenset()
    support: SupportStatus = SupportStatus.RECOGNIZED
    weak: bool = False
    bad_dump: bool = False
    details: frozendict[str, InfoProp] = field(default_factory=frozendict)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'database': self.database.name,
            'entry': self.entry.name,
            'index': self.index,
            'kind': self.kind.name,
            'support': self.support,
            'weak': self.weak,
            'bad_dump': self.bad_dump,
            'items': tuple(item.info for item in self.items),
            'identifiers': self.identifiers,
            'details': info_mapping(self.details),
        }


class ROMMatcher(ABC):
    '''Interface for objects that match ROMs against ROM databases.'''
    __slots__ = ()

    def match(self: Self, rom: ROM, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        '''Match a ROM, returning the matches at least as strong as `minimum`, strongest first.'''
        return self.match_subject(MatchSubject(rom), minimum=minimum)

    @abstractmethod
    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[DatabaseMatch, ...]:
        '''Match a prepared ROM, returning the matches at least as strong as `minimum`, strongest first.'''


def item_matches_view(item: EntryItem, view: SubjectView) -> frozenset[str] | None:
    '''Compare a recorded file against a view of a ROM.

       Returns the names of the FILE_HASHES that matched, or None if the
       file does not match. A file matches if its size, when known, is the
       size of the view, every one of the FILE_HASHES recorded for it
       matches, and at least one of them is recorded. Disk items compare
       only their SHA-1 to the overall SHA-1 in a stored CHD header.'''
    if item.kind is ItemKind.DISK:
        sha1 = item.hashes.get('sha1')
        return frozenset({'sha1'}) if sha1 is not None and sha1 == view.disk_sha1 else None

    if item.size is not None and item.size != view.size:
        return None

    names = [name for name in FILE_HASHES if name in item.hashes]

    if not names or any(item.hashes[name] != view.hashes[name] for name in names):
        return None

    return frozenset(names)


def entry_kind(entry: DatabaseEntry, matches: tuple[ItemMatch, ...], unreproducible: frozenset[str]) -> MatchKind | None:
    '''Determine how strongly the files of an entry matched a ROM, given the files of the entry that matched.

       Only files matched by their data count. Files recorded as not
       dumped and audio samples are never required. Files with an
       extension in `unreproducible` are not required if they did not
       match, but then the match is at most DERIVED. Returns None if no
       file matched by its data.'''
    by_data = [match for match in matches if match.view is not None]

    if not by_data:
        return None

    matched = {id(match.item) for match in by_data}
    required = [item for item in entry.items if item.dump_status is not DumpStatus.NODUMP and item.kind is not ItemKind.SAMPLE]
    missing = [item for item in required if id(item) not in matched]
    skipped = [item for item in missing if any(item.name.lower().endswith(ext) for ext in unreproducible)]

    if len(skipped) != len(missing):
        return MatchKind.PARTIAL

    if skipped or any(
        match.item.kind is ItemKind.DISK or match.view.role is not ROMViewRole.STORED
        for match in by_data if match.view is not None
    ):
        return MatchKind.DERIVED

    return MatchKind.EXACT


__all__: Final = (
    'IDENTIFIERS',
    'INVALID_IDENTIFIERS',
    'DatabaseMatch',
    'ItemMatch',
    'MatchKind',
    'MatchSubject',
    'ROMMatcher',
    'SubjectView',
    'entry_kind',
    'item_matches_view',
)
