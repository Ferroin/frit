# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Assembly of the games listed by ROM databases from the files of several ROMs.

   match_records() turns the matches of one ROM into small records that can
   be sent between processes, and a GameAssembler combines the records of
   any number of ROMs into the entries that are complete. Nothing in this
   module accesses files.'''

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy from collections import defaultdict
lazy from pathlib import PurePath

lazy from frit.core.rom.base import ROMViewRole, ViewDerivation

lazy from .match import required_items
lazy from .types import ItemKind

if TYPE_CHECKING:
    from collections.abc import Collection, Hashable, Iterable
    from pathlib import Path
    from typing import Final, Self

    from .collection import DatabaseCollection
    from .match import DatabaseMatch, MatchSubject
    from .types import DatabaseEntry

SHEET_EXTENSIONS: Final = frozenset({'.ccd', '.cue', '.gdi', '.mds', '.toc'})
'''Extensions of the sheets that describe a disc image whose data is in separate files.'''


@unique
class UnusedReason(StrEnum):
    '''Why the records of a source are not used for any game.

       `INCOMPLETE` records are accepted, but belong only to entries that
       are not complete, that the source, as a disc image or compressed
       file, does not supply by itself, or that only disc images supply
       completely. `HEADER` records match only without
       a header or other added structure. `UNSUPPORTED` records match
       derived data without a stated derivation. `REFUSED` records need
       another derivation that is not accepted.'''
    INCOMPLETE = 'incomplete'
    HEADER = 'header'
    UNSUPPORTED = 'unsupported'
    REFUSED = 'refused'


@dataclass(kw_only=True, frozen=True, slots=True)
class MatchRecord:
    '''A file listed by a ROM database that the data of a ROM matched.

       `source` identifies the ROM, and is any value that can be hashed,
       and pickled if the record is sent to another process. `database`,
       `entry`, and `item` are the positions of the database in its
       collection, of the entry in the database, and of the file in the
       entry. `part`, `path`, `role`, and `derivations` are those of the
       matching frit.core.rom.base.ROMView, `size` is the size of its data,
       and `matched` holds the names of the hashes that matched. `disk` is
       True if only the SHA-1 in the header of a CHD file was compared.

       `image` is True if the data is inside a disc image, bundle, or
       compressed file. `unreproducible` holds the extensions of the files
       the ROM cannot reproduce, as described for
       frit.core.rom.base.ROM.match_unreproducible. `sheet` is the extension
       of the sheet of the ROM itself, such as `.cue`, if the ROM has one
       and it did not match any file of the entry.'''
    source: Hashable
    database: int
    entry: int
    item: int
    part: str | None
    path: Path | None
    role: ROMViewRole
    derivations: frozenset[ViewDerivation]
    matched: frozenset[str]
    size: int
    disk: bool = False
    image: bool = False
    unreproducible: frozenset[str] = frozenset()
    sheet: str | None = None


@dataclass(kw_only=True, frozen=True, slots=True)
class AssembledGame:
    '''An entry of a ROM database that is complete.

       `database` and `entry` are positions as in a MatchRecord, and
       `required` holds the positions of the files that are needed. `items`
       maps the position of each file of the entry, required or not, to the
       records that can supply it on its own, and has no key for files that
       nothing supplies that way. `images` maps each source that supplies
       every required file by itself, but only as a whole, to its records.
       At least one of these is enough for the game: `images` is not empty,
       or `items` has a key for every required file.'''
    database: int
    entry: int
    required: tuple[int, ...]
    items: frozendict[int, frozenset[MatchRecord]]
    images: frozendict[Hashable, frozenset[MatchRecord]]

    @property
    def direct(self: Self) -> bool:
        '''Whether every required file can be supplied on its own, rather than as part of a disc image.'''
        return all(item in self.items for item in self.required)


@dataclass(kw_only=True, frozen=True, slots=True)
class IncompleteGame:
    '''An entry of a ROM database that accepted records matched, but that is not complete.

       `database` and `entry` are positions as in a MatchRecord. `missing`
       holds the positions of the required files that no accepted record
       matches. It is empty if there is one for each, but some of them are
       in disc images that lack other files, and if nothing is required.'''
    database: int
    entry: int
    missing: tuple[int, ...]


@dataclass(kw_only=True, frozen=True, slots=True)
class UnusedSource:
    '''Why a source is not used for any complete game, and the positions of the databases and entries its records matched.'''
    reasons: frozenset[UnusedReason]
    entries: frozenset[tuple[int, int]]


def _own_sheet(subject: MatchSubject) -> tuple[int, str] | None:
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


def match_records(
    subject: MatchSubject, matches: Iterable[DatabaseMatch], collection: DatabaseCollection, source: Hashable,
) -> tuple[MatchRecord, ...]:
    '''Return a record for each file listed by the databases of `collection` that the data of a ROM matched.

       `matches` are the matches of `subject` against `collection`. Files
       that matched only an identifier of the ROM are left out. `source` is
       stored in each record as it is.'''
    positions = {id(database): position for position, database in enumerate(collection)}
    unreproducible = subject.unreproducible
    own_sheet = _own_sheet(subject)
    records: dict[MatchRecord, None] = {}

    for match in matches:
        items: defaultdict[int, list[int]] = defaultdict(list)

        for position, item in enumerate(match.entry.items):
            items[id(item)].append(position)

        sheet = None

        if own_sheet is not None and all(id(found.view) != own_sheet[0] for found in match.items):
            sheet = own_sheet[1]

        for found in match.items:
            if (view := found.view) is None:
                continue

            for position in items[id(found.item)]:
                records[MatchRecord(
                    source=source,
                    database=positions[id(match.database)],
                    entry=match.index,
                    item=position,
                    part=view.view.part,
                    path=view.path,
                    role=view.role,
                    derivations=view.derivations,
                    matched=found.matched,
                    size=view.size,
                    disk=found.item.kind is ItemKind.DISK,
                    image=not view.derivations.isdisjoint((ViewDerivation.EXTRACTED, ViewDerivation.DECOMPRESSED)),
                    unreproducible=unreproducible,
                    sheet=sheet,
                )] = None

    return tuple(records)


def record_refusal(record: MatchRecord, accepted: Collection[ViewDerivation]) -> UnusedReason | None:
    '''Return why a GameAssembler accepting the given derivations ignores a record, whatever other records there are, or None.'''
    if record.role is ROMViewRole.STORED or record.disk:
        return None
    if not record.derivations:
        return UnusedReason.UNSUPPORTED

    refused = record.derivations.difference(accepted)

    if not refused:
        return None

    return UnusedReason.HEADER if ViewDerivation.HEADER_REMOVED in refused else UnusedReason.REFUSED


class GameAssembler:
    '''Combines the records of any number of ROMs into the entries of a collection that are complete.

       `accepted` holds the derivations that derived data may have. Stored
       files and MAME disks are always accepted, and derived data only if it
       states at least one derivation and all of them are accepted.

       An entry is complete if every file given by
       frit.core.dat.match.required_items() is supplied. An entry without
       any is never complete. Files that belong to several entries are
       needed for each of them.

       Data inside a disc image, bundle, or compressed file only counts if
       the ROM supplies every required file of the entry by itself, apart
       from those it cannot reproduce. A ROM made up of a sheet and separate
       files, whose sheet did not match, may also be used as a whole in this
       way, with one file that has the extension of its sheet missing. Its
       separate files can still be combined with other ROMs, unless the ROM
       lacks nothing, so that a sheet the entry does not list stays with its
       files.

       The order in which records are added does not affect the results.
       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__accepted',
        '__assembled',
        '__collection',
        '__records',
    )

    def __init__(self: Self, collection: DatabaseCollection, accepted: Collection[ViewDerivation], /) -> None:
        self.__collection = collection
        self.__accepted = frozenset(accepted)
        self.__records: dict[tuple[int, int], set[MatchRecord]] = {}
        self.__assembled: tuple[AssembledGame | IncompleteGame, ...] | None = None

    def add(self: Self, records: Iterable[MatchRecord], /) -> None:
        '''Add records, whose positions MUST be those of the collection of the assembler.'''
        self.__assembled = None

        for record in records:
            self.__records.setdefault((record.database, record.entry), set()).add(record)

    @staticmethod
    def __is_whole(entry: DatabaseEntry, required: tuple[int, ...], records: Iterable[MatchRecord], sheet: str | None) -> tuple[bool, bool]:
        '''Return whether the records of one source supply an entry by themselves, and whether they lack no file at all.'''
        supplied: set[int] = set()
        unreproducible: set[str] = set()

        for record in records:
            supplied.add(record.item)
            unreproducible |= record.unreproducible

        if supplied.isdisjoint(required):
            return False, False

        missing = [entry.items[item].name.lower() for item in required if item not in supplied]
        needed = [name for name in missing if not name.endswith(tuple(unreproducible))]
        return not needed or (sheet is not None and len(needed) == 1 and needed[0].endswith(sheet)), not missing

    def __assemble(self: Self, key: tuple[int, int], records: Iterable[MatchRecord]) -> AssembledGame | IncompleteGame:
        '''Assemble an entry from its accepted records.'''
        entry = self.__collection[key[0]][key[1]]
        needed = {id(item) for item in required_items(entry)}
        required = tuple(position for position, item in enumerate(entry.items) if id(item) in needed)
        by_source: defaultdict[Hashable, set[MatchRecord]] = defaultdict(set)

        for record in records:
            by_source[record.source].add(record)

        items: defaultdict[int, set[MatchRecord]] = defaultdict(set)
        images: dict[Hashable, frozenset[MatchRecord]] = {}

        for source, found in by_source.items():
            sheet = next((record.sheet for record in found if record.sheet is not None), None)
            whole = complete = False

            if sheet is not None or any(record.image for record in found):
                whole, complete = self.__is_whole(entry, required, found, sheet)

            if whole:
                images[source] = frozenset(found)

            if sheet is None or not complete:
                for record in found:
                    if not record.image:
                        items[record.item].add(record)

        if required and (images or all(item in items for item in required)):
            return AssembledGame(
                database=key[0],
                entry=key[1],
                required=required,
                items=frozendict((item, frozenset(items[item])) for item in sorted(items)),
                images=frozendict(images),
            )

        matched = {record.item for found in by_source.values() for record in found}
        return IncompleteGame(database=key[0], entry=key[1], missing=tuple(item for item in required if item not in matched))

    def __games(self: Self) -> tuple[AssembledGame | IncompleteGame, ...]:
        '''Assemble every entry that accepted records matched, unless that was done since records were last added.'''
        if self.__assembled is None:
            accepted = (
                (key, tuple(record for record in self.__records[key] if record_refusal(record, self.__accepted) is None))
                for key in sorted(self.__records)
            )
            self.__assembled = tuple(self.__assemble(key, records) for key, records in accepted if records)

        return self.__assembled

    def games(self: Self) -> tuple[AssembledGame, ...]:
        '''Return the complete games, in the order of the databases in the collection and of the entries in each database.'''
        return tuple(game for game in self.__games() if isinstance(game, AssembledGame))

    def incomplete(self: Self) -> tuple[IncompleteGame, ...]:
        '''Return the entries that accepted records matched but that are not complete, in the same order as games().'''
        return tuple(game for game in self.__games() if isinstance(game, IncompleteGame))

    def unused(self: Self) -> frozendict[Hashable, UnusedSource]:
        '''Return why each source that can supply nothing to any complete game is not used.

           A source that is one of several that supply the same file counts
           as used, as choosing between them is left to the caller. If a
           game is only complete as a disc image, sources that supply some
           of its files on their own are not used for it.'''
        used: set[Hashable] = set()

        for game in self.games():
            used.update(game.images)

            if game.direct:
                used.update(record.source for records in game.items.values() for record in records)

        reasons: defaultdict[Hashable, set[UnusedReason]] = defaultdict(set)
        entries: defaultdict[Hashable, set[tuple[int, int]]] = defaultdict(set)

        for key, records in self.__records.items():
            for record in records:
                if record.source not in used:
                    reasons[record.source].add(record_refusal(record, self.__accepted) or UnusedReason.INCOMPLETE)
                    entries[record.source].add(key)

        return frozendict(
            (source, UnusedSource(reasons=frozenset(found), entries=frozenset(entries[source]))) for source, found in reasons.items()
        )


__all__: Final = (
    'SHEET_EXTENSIONS',
    'AssembledGame',
    'GameAssembler',
    'IncompleteGame',
    'MatchRecord',
    'UnusedReason',
    'UnusedSource',
    'match_records',
    'record_refusal',
)
