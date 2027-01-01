# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Types for matching ROMs against ROM databases.'''

import logging

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import IntEnum, auto, unique
from typing import TYPE_CHECKING
lazy from copy import copy
lazy from pathlib import PurePath
lazy from threading import Lock

from frit.core.types.info import ObjectInfo
lazy from frit.core.rom.base import ROMView, ROMViewRole, ViewDerivation
lazy from frit.core.rom.hash import hash_data, normalize_hash_names
lazy from frit.core.rom.optical.chd.file import read_header_sha1
lazy from frit.core.rom.trim import PaddedPart, padded_crc32

from .types import FILE_HASHES, LIBRETRO_SERIAL, MATCH_HASHES, DumpStatus, ItemKind, SupportStatus, info_mapping

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable
    from pathlib import Path
    from typing import Final, Literal, Self

    from frit.core.rom.base import ROM
    from frit.core.rom.hash import Hashes
    from frit.core.rom.trim import Padding
    from frit.core.types.info import InfoDict, InfoProp

    from .base import ROMDatabase
    from .types import DatabaseEntry, EntryItem

_LOGGER: Final = logging.getLogger(__name__)

DIRECT_IDENTIFIERS: Final = ('retroachievements_hash', 'libretro_crc')
'''Names of the identifiers that other software uses for a ROM in the format it is in, as named by frit.core.rom.hash.Hashes.'''

DERIVED_IDENTIFIERS: Final = frozendict({'libretro_derived_id': 'libretro_crc'})
'''Names of the identifiers that the data of a ROM would have in another format, with the DIRECT_IDENTIFIERS they stand in for.'''

IDENTIFIERS: Final = (*DIRECT_IDENTIFIERS, *DERIVED_IDENTIFIERS)
'''Names of the identifiers of a ROM as a whole that a MatchSubject provides, as named by frit.core.rom.hash.Hashes.'''

RECORDED_IDENTIFIERS: Final = frozendict({
    'retroachievements_hash': ('retroachievements_hash',),
    'libretro_crc': ('libretro_crc', LIBRETRO_SERIAL),
    'libretro_derived_id': ('libretro_crc', LIBRETRO_SERIAL),
})
'''The names that the values of each of the IDENTIFIERS can be recorded under in EntryItem.hashes.'''

RECORDED_IDENTIFIER_NAMES: Final = frozenset(name for names in RECORDED_IDENTIFIERS.values() for name in names)
'''All of the names in RECORDED_IDENTIFIERS.'''

INVALID_IDENTIFIERS: Final = frozenset({'', 'Not Supported', 'Requires Encryption Key'})
'''Identifier values that indicate that a ROM has no usable identifier.'''

WEAK_HASHES: Final = frozenset({'crc32', 'xxh3_64', 'xxh3_128'})
'''Names of the MATCH_HASHES that are not cryptographic hashes, so that a match by them alone is weak.'''

SHEET_EXTENSIONS: Final = frozenset({'.ccd', '.cue', '.gdi', '.mds', '.toc'})
'''Extensions of the sheets that describe a disc image whose data is in separate files.'''


@unique
class MatchKind(IntEnum):
    '''How a ROM matched an entry in a ROM database, from weakest to strongest.

       `NAME` means only the name of the ROM matched the entry.
       `DERIVED_IDENTIFIER` means only one of the DERIVED_IDENTIFIERS
       matched, which the data of the ROM would have in another format.
       Software that uses these identifiers does not recognize the ROM in
       the format that it is in. Unlike for `DERIVED`, no files were
       compared by their data.
       `IDENTIFIER` means only an identifier of the ROM as a whole, such as
       its serial number, RetroAchievements hash, or libretro ID, matched.
       `PARTIAL` means the data of some, but not all, of the files of the
       entry matched. `DERIVED` means the data of all of the files of the
       entry matched, but at least one only through data derived from the
       stored files, such as patched or header-stripped data, files
       extracted from a disc image, or data whose trimmed padding was
       restored, or through a CHD header SHA-1. It is
       also used if all files matched except those that cannot be checked,
       as described for unmatched_items(). `EXACT` means the data of all of
       the files of the entry matched the files of the ROM as they are
       stored.'''
    NAME = auto()
    DERIVED_IDENTIFIER = auto()
    IDENTIFIER = auto()
    PARTIAL = auto()
    DERIVED = auto()
    EXACT = auto()


DEFAULT_MIN_MATCH: Final = MatchKind.DERIVED_IDENTIFIER
'''The weakest kind of match that is returned by default.'''


class SubjectView(ObjectInfo):
    '''A frit.core.rom.base.ROMView of a ROM being matched, with the hashes of its data.

       `hash_names` holds the names of the hashes selected for matching,
       which are some of the MATCH_HASHES whose optional dependencies are
       installed. They are computed together the first time any of them is
       needed, and are kept for the life of the view.

       `rom_hashes` is ROM.hashes of the ROM that the view belongs to. If it
       is given, the hashes are taken from it, so that they are also kept
       there. Otherwise, they are always computed.'''
    __slots__ = (
        '__disk_sha1',
        '__hash_names',
        '__hashes',
        '__lock',
        '__rom_hashes',
        '__view',
    )

    def __init__(
        self: Self, view: ROMView, /, hash_names: tuple[str, ...] = FILE_HASHES, *, rom_hashes: Hashes | None = None,
    ) -> None:
        self.__view = view
        self.__rom_hashes = rom_hashes
        self.__hash_names = hash_names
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
    def stored_size(self: Self) -> int:
        '''The size of the data without the padding that was restored to get it.'''
        data = self.__view.data
        return data.stored_size if isinstance(data, PaddedPart) else data.size

    @property
    def padding(self: Self) -> Padding | None:
        '''The padding that was restored to get the data, or None if the data does not include any that is not in the ROM.'''
        data = self.__view.data
        return data.padding if isinstance(data, PaddedPart) else None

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
    def hash_names(self: Self) -> tuple[str, ...]:
        '''The names of the hashes selected for matching.'''
        return self.__hash_names

    @property
    def hashes(self: Self) -> frozendict[str, str]:
        '''A mapping of the names in `hash_names` to the values of the hashes for the data of the view.'''
        hashes = self.__hashes

        if hashes is not None:
            return hashes

        with self.__lock:
            if self.__hashes is None:
                rom_hashes = self.__rom_hashes
                self.__hashes = (
                    hash_data(self.__view.data, self.__hash_names) if rom_hashes is None
                    else rom_hashes.match_digests(self.__view, self.__hash_names)
                )

            return self.__hashes

    @property
    def info(self: Self) -> InfoDict:
        ret: InfoDict = {
            'name': self.name,
            'role': self.role,
            'derivations': tuple(sorted(self.derivations)),
            'part': self.__view.part,
            'size': self.size,
        }

        if (padding := self.padding) is not None:
            ret |= {'stored_size': self.stored_size, 'full_size': padding.size, 'padding_byte': padding.byte}

        return ret


class _Candidates:
    '''What is known about the candidates for the full data of a trimmed ROM, shared by every MatchSubject for the ROM.

       If the ROM cannot be read, the error is logged, and the ROM has no
       candidates from then on. Errors are not raised, as the ROM may have
       been matched already in other ways.'''
    __slots__ = ('__crc32', '__hash_names', '__lock', '__paddings', '__rom', '__views')

    def __init__(self: Self, rom: ROM, hash_names: tuple[str, ...], /, *, paddings: tuple[Padding, ...] | None = None) -> None:
        self.__rom = rom
        self.__hash_names = hash_names
        self.__paddings = paddings
        self.__crc32: tuple[int, int] | None = None
        self.__views: dict[Padding, SubjectView] = {}
        self.__lock = Lock()

    def __fail(self: Self, error: Exception, /) -> None:
        '''Handle an error from reading the ROM. The lock MUST be held.'''
        _LOGGER.warning(f'Could not check whether {self.__rom.path} is trimmed: {error}')
        self.__paddings = ()

    def __get_paddings(self: Self) -> tuple[Padding, ...]:
        '''Return the candidates. The lock MUST be held.'''
        if self.__paddings is None:
            try:
                self.__paddings = self.__rom.padding_candidates()
            except Exception as error:
                # The libraries that read archives and compressed files raise many kinds of errors for damaged data.
                self.__fail(error)

        return self.__paddings or ()

    @property
    def paddings(self: Self) -> tuple[Padding, ...]:
        with self.__lock:
            return self.__get_paddings()

    def crc32(self: Self, padding: Padding, /) -> str | None:
        '''Return the CRC32 of the full data for a candidate, or None if the ROM cannot be read.'''
        with self.__lock:
            if padding not in self.__get_paddings():
                return None

            if self.__crc32 is None:
                rom = self.__rom
                rules = rom.META.trimming
                assert rules is not None  # nosec B101 # Otherwise, there are no candidates.

                try:
                    data = rom[rules.part]
                    view = ROMView(name=data.name, role=ROMViewRole.DERIVED, data=data, part=rules.part, derivations=rules.derivations)
                    self.__crc32 = int(rom.hashes.match_digests(view, ('crc32',))['crc32'], 16), data.size
                except Exception as error:
                    self.__fail(error)
                    return None

            return f'{padded_crc32(*self.__crc32, padding):08x}'

    def views(self: Self, paddings: Iterable[Padding], /) -> tuple[SubjectView, ...]:
        '''Return views of the full data for some of the candidates, whose hashes are known, or none if the ROM cannot be read.'''
        views = []

        with self.__lock:
            for padding in paddings:
                if padding not in self.__get_paddings():
                    return ()

                if (view := self.__views.get(padding)) is None:
                    try:
                        view = SubjectView(self.__rom.untrimmed_view(padding), self.__hash_names, rom_hashes=self.__rom.hashes)
                        view.hashes  # noqa: B018
                    except Exception as error:
                        self.__fail(error)
                        return ()

                    self.__views[padding] = view

                views.append(view)

        return tuple(views)


class MatchSubject:
    '''A ROM prepared for matching against ROM databases.

       A single MatchSubject can be matched against any number of
       databases, and computes the hashes and identifiers of the ROM at
       most once, only when a database needs them.

       `hashes` selects the MATCH_HASHES that files are matched by, and is
       the FILE_HASHES by default. Databases MUST NOT match files by other
       hashes. If it is empty, no file matches by its data. The
       identifiers of the ROM are not affected by it.

       `match_headered` enables header-stripped views for collection fallback.

       Raises ValueError if `hashes` holds a name that is not one of the
       MATCH_HASHES, or one whose optional dependency is not installed.'''
    __slots__ = (
        '__candidates',
        '__fallback',
        '__hashes',
        '__headerless_views',
        '__identified',
        '__identifiers',
        '__lock',
        '__rom',
        '__views',
    )

    def __init__(self: Self, rom: ROM, /, hashes: Iterable[str] = FILE_HASHES, *, match_headered: bool = True) -> None:
        selected = normalize_hash_names(hashes, allowed=MATCH_HASHES)
        self.__hashes = tuple(name for name in MATCH_HASHES if name in selected)
        self.__rom = rom
        primary = []
        headerless = []
        for view in rom.match_views:
            if ViewDerivation.HEADER_REMOVED not in view.derivations:
                primary.append(SubjectView(view, self.__hashes, rom_hashes=rom.hashes))
            elif match_headered:
                headerless.append(SubjectView(view, self.__hashes, rom_hashes=rom.hashes))
        self.__views = tuple(primary)
        self.__headerless_views = tuple(headerless)
        self.__candidates = _Candidates(rom, self.__hashes)
        self.__fallback = True
        self.__identified = True
        self.__identifiers: dict[str, str | None] = {}
        self.__lock = Lock()

    def readable(self: Self) -> tuple[MatchSubject, tuple[tuple[SubjectView, Exception], ...]]:
        '''Return a subject with only the views whose data can be read, and the other views with the errors from reading them.

           This is for a ROM that could not be matched, because some of its
           data is damaged or cannot be read. The hashes of every view are
           computed, except for those that are already known, and are kept in
           the views, which both subjects share. As the identifiers and the
           serial number may need the data that cannot be read, the new
           subject has none. It has no `candidates` either if the data that
           lacks the padding is in one of the views that cannot be read.'''
        views = []
        errors = []

        for view in (*self.__views, *self.__headerless_views):
            try:
                view.hashes, view.disk_sha1  # noqa: B018
            except Exception as error:
                # The libraries that read archives and compressed files raise many kinds of errors for damaged data.
                errors.append((view, error))
            else:
                views.append(view)

        ret = copy(self)
        ret.__views = tuple(view for view in views if view in self.__views)
        ret.__headerless_views = tuple(view for view in views if view in self.__headerless_views)
        ret.__identified = False
        ret.__candidates = self.__candidates
        rules = self.__rom.META.trimming

        if rules is not None and any(view.view.part == rules.part for view, _ in errors):
            ret.__candidates = _Candidates(self.__rom, self.__hashes, paddings=())

        return ret, tuple(errors)

    @property
    def rom(self: Self) -> ROM:
        return self.__rom

    @property
    def hashes(self: Self) -> tuple[str, ...]:
        '''The names of the hashes that files are matched by, in the order of MATCH_HASHES.'''
        return self.__hashes

    @property
    def views(self: Self) -> tuple[SubjectView, ...]:
        return self.__views

    @property
    def headerless_views(self: Self) -> tuple[SubjectView, ...]:
        return self.__headerless_views

    def with_headerless(self: Self) -> MatchSubject:
        '''Use only header-stripped data, sharing the original lazy views and their locks.'''
        ret = copy(self)
        ret.__views = self.__headerless_views
        ret.__headerless_views = ()
        ret.__identified = False
        return ret

    @property
    def unreproducible(self: Self) -> frozenset[str]:
        '''Extensions of files the ROM cannot reproduce exactly, as described for frit.core.rom.base.ROM.match_unreproducible.'''
        return self.__rom.match_unreproducible

    @property
    def serial(self: Self) -> str | None:
        '''The serial number of the ROM, if the ROM type provides one and it is known.'''
        serial = getattr(self.__rom, 'serial', None) if self.__identified else None
        return serial if isinstance(serial, str) and serial else None

    def identifier(self: Self, name: str, /) -> str | None:
        '''Return the value of one of the IDENTIFIERS of the ROM, or None if the ROM has no usable value for it.'''
        if name not in IDENTIFIERS:
            raise KeyError(name)
        if not self.__identified:
            return None

        with self.__lock:
            if name not in self.__identifiers:
                value = self.__rom.hashes[name]
                self.__identifiers[name] = None if value in INVALID_IDENTIFIERS else value

            return self.__identifiers[name]

    def has_distinct_derived_identifier(self: Self, name: str, /) -> bool:
        '''Return whether one of the DERIVED_IDENTIFIERS of the ROM can differ from the identifier it stands in for.'''
        if name not in DERIVED_IDENTIFIERS:
            raise KeyError(name)

        meta = self.__rom.META
        return meta.libretro_derived_id is not None and meta.libretro_derived_id is not meta.lr_crc

    def prefer_derived_identifier(self: Self, name: str, /) -> bool:
        '''Return whether to look for one of the DERIVED_IDENTIFIERS of the ROM before the identifier it stands in for.'''
        return self.has_distinct_derived_identifier(name) and self.__rom.libretro_derived_id_first

    def identifier_order(self: Self, name: str, minimum: MatchKind, /) -> tuple[str, ...]:
        '''Return the names of the identifiers to look for in place of one of the DIRECT_IDENTIFIERS, in order.

           Each of them is only needed if the ones before it were not found.
           Derived identifiers are only included if `minimum` allows matches
           by them, and they can differ from the direct one. Only the first
           name is returned for a subject from without_fallback().'''
        if name not in DIRECT_IDENTIFIERS:
            raise KeyError(name)

        order = [name]

        if minimum <= MatchKind.DERIVED_IDENTIFIER:
            for derived, direct in DERIVED_IDENTIFIERS.items():
                if direct == name and self.has_distinct_derived_identifier(derived):
                    order.insert(0 if self.prefer_derived_identifier(derived) else len(order), derived)

        return tuple(order if self.__fallback else order[:1])

    @property
    def candidates(self: Self) -> tuple[Padding, ...]:
        '''Each padding that could turn the data of the ROM into that of a full dump, as described for ROM.padding_candidates().

           There are none if the ROM cannot be read, which is logged once.'''
        return self.__candidates.paddings

    def candidate_crc32(self: Self, padding: Padding, /) -> str | None:
        '''Return the CRC32 of the full data for one of the candidates, or None if the ROM cannot be read.

           The ROM is only read for the first candidate, and the full data is
           never built. CRC32 need not be one of the selected hashes. The
           result is only meant for ruling out candidates, and databases MUST
           NOT treat it as a match.'''
        return self.__candidates.crc32(padding)

    def with_candidates(self: Self, paddings: Iterable[Padding], /) -> MatchSubject:
        '''Return a subject for the same ROM that only has views of the full data for the given candidates, and no identifiers.

           The selected hashes of these views are computed right away, and
           are shared by all subjects for the ROM. The new subject has no
           views if the ROM cannot be read.'''
        ret = copy(self)
        ret.__views = self.__candidates.views(paddings)
        ret.__identified = False
        return ret

    def without_fallback(self: Self) -> MatchSubject:
        '''Return a subject for the same ROM that is only matched by the first of each identifier_order().

           What either of the subjects computes is shared by both. This lets
           a DatabaseCollection look for the first identifier in all of its
           databases before the next one is computed.'''
        ret = copy(self)
        ret.__fallback = False
        return ret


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
       as a whole that matched the entry or its files. `weak` is True if
       every file that matched by its data matched only by WEAK_HASHES.
       `bad_dump` is True if any matched file is recorded as a bad dump.
       `missing` and `unverified` hold the names of files as described for
       unmatched_items(), and are empty if no file matched by its data.
       `details` holds information specific to the type of database.'''
    database: ROMDatabase
    entry: DatabaseEntry
    index: int
    kind: MatchKind
    items: tuple[ItemMatch, ...]
    identifiers: frozenset[str] = frozenset()
    support: SupportStatus = SupportStatus.RECOGNIZED
    weak: bool = False
    bad_dump: bool = False
    missing: tuple[str, ...] = ()
    unverified: tuple[str, ...] = ()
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
            'missing': self.missing,
            'unverified': self.unverified,
            'items': tuple(item.info for item in self.items),
            'identifiers': self.identifiers,
            'details': info_mapping(self.details),
        }


class ROMMatcher(ABC):
    '''Interface for objects that match ROMs against ROM databases.'''
    __slots__ = ()

    def match(self: Self, rom: ROM, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> tuple[DatabaseMatch, ...]:
        '''Match a ROM, returning the matches at least as strong as `minimum`, strongest first.'''
        return self.match_subject(MatchSubject(rom), minimum=minimum)

    @abstractmethod
    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> tuple[DatabaseMatch, ...]:
        '''Match a prepared ROM, returning the matches at least as strong as `minimum`, strongest first.'''


def item_matches_view(item: EntryItem, view: SubjectView) -> frozenset[str] | None:
    '''Compare a recorded file against a view of a ROM.

       Returns the names of the selected hashes, as given by the
       `hash_names` of the view, that matched, or None if the file does not
       match. A file matches if its size, when known, is the size of the
       view, every one of the selected hashes recorded for it matches, and
       at least one of them is recorded. If the view includes restored
       padding, the size has to be recorded, and one of the hashes that
       matched has to be other than the WEAK_HASHES, as many possible sizes
       are tried. Disk items compare only their
       SHA-1 to the overall SHA-1 in a stored CHD header, and only match if
       SHA-1 is selected.'''
    if item.kind is ItemKind.DISK:
        if 'sha1' not in view.hash_names:
            return None

        sha1 = item.hashes.get('sha1')
        return frozenset({'sha1'}) if sha1 is not None and sha1 == view.disk_sha1 else None

    if item.size != view.size and (item.size is not None or view.padding is not None):
        return None

    names = [name for name in view.hash_names if name in item.hashes]

    if not names or any(item.hashes[name] != view.hashes[name] for name in names):
        return None
    if view.padding is not None and WEAK_HASHES.issuperset(names):
        return None

    return frozenset(names)


def is_checkable(item: EntryItem, hashes: Collection[str]) -> bool:
    '''Return whether a recorded file can match any data if files are matched by the given hashes.

       This is whether item_matches_view() can return a match for it. For
       disk items, SHA-1 has to be both selected and recorded. For any
       other item, at least one of the hashes has to be recorded.'''
    if item.kind is ItemKind.DISK:
        return 'sha1' in hashes and 'sha1' in item.hashes

    return any(name in item.hashes for name in hashes)


def required_items(entry: DatabaseEntry) -> tuple[EntryItem, ...]:
    '''Return the files of an entry that are needed for it to be complete, in the order they are recorded.

       Files recorded as not dumped and audio samples are never required.'''
    return tuple(item for item in entry.items if item.dump_status is not DumpStatus.NODUMP and item.kind is not ItemKind.SAMPLE)


def own_sheet(subject: MatchSubject) -> tuple[int, str] | None:
    '''Return the identity of the view of the sheet of a ROM with separate files, and its extension, or None if it has none.'''
    if len(subject.views) < 2:
        return None

    view = subject.views[0]
    suffixes = [suffix.lower() for suffix in PurePath(view.name).suffixes]

    # The data of a compressed sheet, such as `disc.cue.gz`, does not have a path.
    if view.path is None and suffixes and suffixes[-1] not in SHEET_EXTENSIONS:
        suffixes.pop()

    if view.role is not ROMViewRole.STORED or not suffixes or suffixes[-1] not in SHEET_EXTENSIONS:
        return None

    return id(view), suffixes[-1]


def _is_unrecorded(item: EntryItem) -> bool:
    '''Return whether an entry lists a file as a good one without recording anything about its data.'''
    return item.kind is ItemKind.ROM and item.dump_status is DumpStatus.GOOD and item.size is None and not item.hashes


def unmatched_items(
    entry: DatabaseEntry, matches: tuple[ItemMatch, ...], unreproducible: frozenset[str], sheet: str | None = None,
) -> tuple[tuple[EntryItem, ...], tuple[EntryItem, ...]]:
    '''Return the required files of an entry that the ROM lacks or has with other data, and those that cannot be checked.

       `matches` holds the files that matched. Files that cannot be checked
       are those with an extension in `unreproducible`, and the sheet that
       belongs to the ROM itself. `sheet` is the extension of that sheet,
       as given by own_sheet(), if it did not match any file of the entry.
       It stands for the first file with that extension for which the entry
       records neither a size nor hashes.'''
    matched = {id(match.item) for match in matches if match.view is not None}
    missing = []
    unverified = []

    for item in required_items(entry):
        if id(item) in matched:
            continue

        name = item.name.lower()

        if any(name.endswith(ext) for ext in unreproducible):
            unverified.append(item)
        elif sheet is not None and name.endswith(sheet) and _is_unrecorded(item):
            unverified.append(item)
            sheet = None
        else:
            missing.append(item)

    return tuple(missing), tuple(unverified)


def entry_kind(
    entry: DatabaseEntry, matches: tuple[ItemMatch, ...], unreproducible: frozenset[str], sheet: str | None = None,
) -> MatchKind | None:
    '''Determine how strongly the files of an entry matched a ROM, given the files of the entry that matched.

       Only files matched by their data count, and only the files given by
       required_items() are required. Files that cannot be checked, as
       described for unmatched_items(), are not required if they did not
       match, but then the match is at most DERIVED. Returns None if no file
       matched by its data.'''
    by_data = [match for match in matches if match.view is not None]

    if not by_data:
        return None

    missing, unverified = unmatched_items(entry, matches, unreproducible, sheet)

    if missing:
        return MatchKind.PARTIAL

    if unverified or any(
        match.item.kind is ItemKind.DISK or match.view.role is not ROMViewRole.STORED
        for match in by_data if match.view is not None
    ):
        return MatchKind.DERIVED

    return MatchKind.EXACT


__all__: Final = (
    'DEFAULT_MIN_MATCH',
    'DERIVED_IDENTIFIERS',
    'DIRECT_IDENTIFIERS',
    'IDENTIFIERS',
    'INVALID_IDENTIFIERS',
    'RECORDED_IDENTIFIERS',
    'RECORDED_IDENTIFIER_NAMES',
    'SHEET_EXTENSIONS',
    'WEAK_HASHES',
    'DatabaseMatch',
    'ItemMatch',
    'MatchKind',
    'MatchSubject',
    'ROMMatcher',
    'SubjectView',
    'entry_kind',
    'is_checkable',
    'item_matches_view',
    'own_sheet',
    'required_items',
    'unmatched_items',
)
