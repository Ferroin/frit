# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for ROM databases.'''

import logging

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, overload
lazy from collections import defaultdict
lazy from pathlib import Path, PurePosixPath

from frit.core.types.exceptions import FRITException
from frit.core.types.format import PRIORITY_DEFAULT, FormatBase, FormatMatch, InvalidFormat, _FormatMeta
from frit.core.types.info import ObjectInfo
lazy from frit.core.file import FileObjectInfo, open_file
lazy from frit.core.file.node import Archive, ArchiveMemberFile, get_node
lazy from frit.core.util import has_extension, path_fingerprint, record_path_dependency, stream_lock, track_path_dependencies

from .match import (
    DEFAULT_MIN_MATCH,
    DERIVED_IDENTIFIERS,
    DIRECT_IDENTIFIERS,
    RECORDED_IDENTIFIERS,
    WEAK_HASHES,
    DatabaseMatch,
    ItemMatch,
    MatchKind,
    MatchSubject,
    ROMMatcher,
    entry_kind,
    item_matches_view,
)
from .types import MATCH_HASHES, DatabaseEntry, DatabaseMetadata, DumpStatus, ItemKind, SupportStatus
lazy from .match import own_sheet, unmatched_items
lazy from .write import WritableDatabase
lazy from ..util import open_shared

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator
    from typing import Any, ClassVar, Final, Self

    from frit.core.file.node import CreateFlag, Node
    from frit.core.rom.trim import Padding
    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoDict
    from frit.core.util import PathDependency, PathFingerprint

    from .lru import LRUCache
    from .match import SubjectView


type _ProbePrefix = tuple[Path | FileObjectInfo, frozenset[str], int, bytes, frozenset[PathDependency]]
type _ArchiveProbe = Callable[[ArchiveMemberFile, int], tuple[bytes, PathDependency] | None]

_LOGGER: Final = logging.getLogger(__name__)

_PROBE_PREFIXES: Final[ContextVar[tuple[_ProbePrefix, ...] | None]] = ContextVar('_PROBE_PREFIXES', default=None)
_ARCHIVE_PROBE: Final[ContextVar[_ArchiveProbe | None]] = ContextVar('_ARCHIVE_PROBE', default=None)


@contextmanager
def _share_probe_prefixes() -> Iterator[None]:
    '''Keep DAT prefixes for the duration of one autodetection call.'''
    token = _PROBE_PREFIXES.set(())
    try:
        yield
    finally:
        _PROBE_PREFIXES.reset(token)


@contextmanager
def _use_archive_probe(probe: _ArchiveProbe, /) -> Iterator[None]:
    token = _ARCHIVE_PROBE.set(probe)
    try:
        yield
    finally:
        _ARCHIVE_PROBE.reset(token)


def _read_probe_prefix(file: Path | FileObjectInfo, size: int, skip: Collection[str], /) -> bytes:
    if isinstance(file, Path):
        try:
            with open_file(file, skip_container_formats=skip) as info:
                return info.file.read(size)
        except (FRITException, OSError, ValueError):
            return b''

    stream = file.file
    with stream_lock(stream):
        position = stream.tell()
        try:
            stream.seek(0)
            return stream.read(size)
        finally:
            stream.seek(position)


def _probe_prefix(file: Path | FileObjectInfo, node: Node, size: int, skip: Collection[str], /) -> bytes:
    prefixes = _PROBE_PREFIXES.get()
    if prefixes is None or size < 0:
        return _read_probe_prefix(file, size, skip)

    skipped = frozenset(skip)
    for source, excluded, count, head, saved_dependencies in prefixes:
        if count >= size and excluded == skipped and (source is file or isinstance(file, Path) and file == source):
            for path, fingerprint in saved_dependencies:
                record_path_dependency(path, fingerprint)
            return head[:size]

    count = max(size, FileDatabase.PROBE_SIZE)
    with track_path_dependencies() as dependencies:
        archive_probe = _ARCHIVE_PROBE.get()
        saved = (
            archive_probe(node, count)
            if archive_probe is not None and isinstance(file, Path) and isinstance(node, ArchiveMemberFile)
            else None
        )
        if saved is None:
            head = _read_probe_prefix(file, count, skip)
        else:
            head, dependency = saved
            record_path_dependency(*dependency)

    _PROBE_PREFIXES.set((*prefixes, (file, skipped, count, head, frozenset(dependencies))))
    return head[:size]


class _MatchIndex(ABC):
    '''Lookup tables for matching ROMs against the entries of a ROM database.

       Entries are found by the names and values of the hashes and
       identifiers of their files, as pairs of the indexes of the entries
       and of the files, and by their casefolded serial numbers and names,
       and the names of their files, without extensions. Each lookup
       returns the indexes in ascending order.'''
    __slots__ = ()

    @property
    @abstractmethod
    def hash_names(self: Self) -> frozenset[str]:
        '''The names of the hashes and identifiers recorded for any file.'''

    @property
    @abstractmethod
    def unsized(self: Self) -> bool:
        '''True if the index requires whole-file hash lookups without a size match.'''

    @abstractmethod
    def has_size(self: Self, size: int, /) -> bool:
        '''Return True if any file is recorded with the given size.'''

    @abstractmethod
    def locations(self: Self, name: str, value: str, /) -> Sequence[tuple[int, int]]:
        '''Return the indexes of the entries and files recorded with the given hash or identifier value.'''

    @abstractmethod
    def serial_entries(self: Self, serial: str, /) -> Sequence[int]:
        '''Return the indexes of the entries recorded with the given casefolded serial number, for them or their files.'''

    @abstractmethod
    def name_entries(self: Self, name: str, /) -> Sequence[int]:
        '''Return the indexes of the entries with the given casefolded name, or files with it, without extensions.'''

    def view_hash_keys(self: Self, view: SubjectView, /) -> Iterator[tuple[str, str]]:
        '''Yield lookup keys for a view's CHD header and whole-file hashes, using only the hashes selected for matching.'''
        if 'sha1' in view.hash_names and 'sha1' in self.hash_names and (disk_sha1 := view.disk_sha1) is not None:
            yield 'sha1', disk_sha1

        if self.unsized or self.has_size(view.size):
            for name in view.hash_names:
                if name in self.hash_names:
                    yield name, view.hashes[name]

    def hash_keys(self: Self, subject: MatchSubject, minimum: MatchKind, /) -> Iterator[tuple[str, str]]:
        '''Yield lookup keys for the hashes, and the first identifiers to look for, that are supported by the index.'''
        for view in subject.views:
            yield from self.view_hash_keys(view)

        for first, *_ in self.__identifier_orders(subject, minimum):
            yield from self.identifier_keys(subject, first)

    def fallback_keys(self: Self, subject: MatchSubject, minimum: MatchKind, /) -> Iterator[tuple[str, str]]:
        '''Yield lookup keys for the other identifiers of a ROM, in place of those that hash_keys() gave but that are not recorded.'''
        for first, *others in self.__identifier_orders(subject, minimum):
            if others and not self.__identifier_locations(subject, first):
                for other in others:
                    yield from self.identifier_keys(subject, other)

    def identifier_keys(self: Self, subject: MatchSubject, name: str, /) -> Iterator[tuple[str, str]]:
        '''Yield the lookup key for each name that one of the IDENTIFIERS of a ROM is recorded under in the index.

           The identifier is only computed if the index has any of them.'''
        names = [recorded for recorded in RECORDED_IDENTIFIERS[name] if recorded in self.hash_names]

        if names and (value := subject.identifier(name)) is not None:
            for recorded in names:
                yield recorded, value.lower()

    def __identifier_orders(self: Self, subject: MatchSubject, minimum: MatchKind, /) -> Iterator[tuple[str, ...]]:
        '''Yield MatchSubject.identifier_order() for each of the DIRECT_IDENTIFIERS that the index has any of.'''
        for name in DIRECT_IDENTIFIERS:
            if not self.hash_names.isdisjoint(RECORDED_IDENTIFIERS[name]):
                yield subject.identifier_order(name, minimum)

    def __identifier_locations(self: Self, subject: MatchSubject, name: str, /) -> list[tuple[int, int]]:
        return [location for key in self.identifier_keys(subject, name) for location in self.locations(*key)]

    def identified(self: Self, subject: MatchSubject, minimum: MatchKind, /) -> Iterator[tuple[str, list[tuple[int, int]]]]:
        '''Yield the names of the identifiers that a ROM is found by, with the indexes of the entries and files recorded with them.

           For each of the DIRECT_IDENTIFIERS, this is only the first one of
           MatchSubject.identifier_order() that is recorded, and the ones
           after it are not computed.'''
        for order in self.__identifier_orders(subject, minimum):
            for identifier in order:
                if locations := self.__identifier_locations(subject, identifier):
                    yield identifier, locations
                    break

    def candidates(self: Self, subject: MatchSubject, minimum: MatchKind) -> frozenset[int]:
        '''Return the entry indexes that matching may request for `subject`.'''
        ret = {e for view in subject.views for key in self.view_hash_keys(view) for e, _ in self.locations(*key)}
        ret.update(e for _, locations in self.identified(subject, minimum) for e, _ in locations)

        if subject.serial is not None:
            ret.update(self.serial_entries(subject.serial.casefold()))

        if minimum <= MatchKind.NAME:
            ret.update(self.name_entries(subject.rom.path.stem.casefold()))

        return frozenset(ret)


@dataclass(kw_only=True, frozen=True, slots=True)
class _DatabaseIndex(_MatchIndex):
    '''Lookup tables for matching ROMs against the entries of a ROM database, held in memory.

       `hashes` maps pairs of hash or identifier names and values to the
       indexes of the entries and files they are recorded for, and
       `hash_names` holds the names that appear in it. `sizes` holds the
       recorded file sizes, and `unsized` is True if any non-disk file has
       one of the MATCH_HASHES and no size. `sizes_without_crc32` holds the
       sizes of the non-disk files that have one of them, but no CRC32.
       `serials` and `names` map casefolded serial numbers and names of
       entries and of their files, without extensions, to the indexes of
       the entries they are recorded for.'''
    hashes: dict[tuple[str, str], list[tuple[int, int]]]
    hash_names: frozenset[str]
    sizes: frozenset[int]
    unsized: bool
    sizes_without_crc32: frozenset[int]
    serials: dict[str, list[int]]
    names: dict[str, list[int]]

    @classmethod
    def build(cls: type[_DatabaseIndex], entries: Sequence[DatabaseEntry]) -> _DatabaseIndex:
        hashes: defaultdict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
        serials: defaultdict[str, list[int]] = defaultdict(list)
        names: defaultdict[str, list[int]] = defaultdict(list)
        sizes = set()
        sizes_without_crc32 = set()
        unsized = False

        for e, entry in enumerate(entries):
            entry_names = {entry.name.casefold()}
            entry_serials = {serial.casefold() for serial in entry.serials}

            for serial in entry_serials:
                serials[serial].append(e)

            for i, item in enumerate(entry.items):
                for name, value in item.hashes.items():
                    hashes[(name, value)].append((e, i))

                if item.serial is not None and item.serial.casefold() not in entry_serials:
                    entry_serials.add(item.serial.casefold())
                    serials[item.serial.casefold()].append(e)

                hashed = item.kind is not ItemKind.DISK and not item.hashes.keys().isdisjoint(MATCH_HASHES)

                if item.size is not None:
                    sizes.add(item.size)

                    if hashed and 'crc32' not in item.hashes:
                        sizes_without_crc32.add(item.size)
                elif hashed:
                    unsized = True

                entry_names.add(PurePosixPath(item.name).stem.casefold())

            for name in entry_names:
                names[name].append(e)

        return cls(
            hashes=dict(hashes),
            hash_names=frozenset(name for name, _ in hashes),
            sizes=frozenset(sizes),
            unsized=unsized,
            sizes_without_crc32=frozenset(sizes_without_crc32),
            serials=dict(serials),
            names=dict(names),
        )

    def has_size(self: Self, size: int, /) -> bool:
        return size in self.sizes

    def locations(self: Self, name: str, value: str, /) -> Sequence[tuple[int, int]]:
        return self.hashes.get((name, value), ())

    def serial_entries(self: Self, serial: str, /) -> Sequence[int]:
        return self.serials.get(serial, ())

    def name_entries(self: Self, name: str, /) -> Sequence[int]:
        return self.names.get(name, ())


class ROMDatabase(ROMMatcher, ObjectInfo, Sequence[DatabaseEntry], ABC):
    '''Base class for ROM databases, such as DAT files.

       A ROM database is an immutable sequence of DatabaseEntry objects,
       and can match ROMs against its entries as described for
       match_subject().'''
    __slots__ = ()

    @property
    @abstractmethod
    def metadata(self: Self) -> DatabaseMetadata:
        '''Metadata describing the database as a whole.'''

    @property
    @abstractmethod
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        '''The entries of the database.'''

    @property
    @abstractmethod
    def _fallback_name(self: Self) -> str:
        '''The name of the database if its metadata does not name it.'''

    @property
    def name(self: Self) -> str:
        '''The name of the database, from the name or description in its metadata, or else from `_fallback_name`.'''
        return self.metadata.name or self.metadata.description or self._fallback_name

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'metadata': self.metadata.info,
            'entries': len(self),
        }

    def __len__(self: Self) -> int:
        return len(self._entries)

    @overload
    def __getitem__(self: Self, index: int) -> DatabaseEntry: ...

    @overload
    def __getitem__(self: Self, index: slice) -> tuple[DatabaseEntry, ...]: ...

    def __getitem__(self: Self, index: int | slice) -> DatabaseEntry | tuple[DatabaseEntry, ...]:
        return self._entries[index]

    def __iter__(self: Self) -> Iterator[DatabaseEntry]:
        return iter(self._entries)

    def stream(self: Self) -> Iterator[DatabaseEntry]:
        '''Yield the entries in order, without keeping in memory what is only read for this.

           Use it to go through many databases once. Iterating over the
           database is better if its entries are needed again soon. The
           default does the same as that, for databases that hold all of
           their entries in memory anyway.'''
        return iter(self)

    def entries_named(self: Self, name: str) -> tuple[DatabaseEntry, ...]:
        '''Return the entries with the given name, in order.'''
        return tuple(entry for entry in self._entries if entry.name == name)

    @cached_property
    def _index(self: Self) -> _DatabaseIndex:
        return _DatabaseIndex.build(self._entries)

    @property
    def recorded_hashes(self: Self) -> frozenset[str]:
        '''The names of the hashes and identifiers recorded for any file in the database.'''
        return self._index.hash_names

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> tuple[DatabaseMatch, ...]:
        '''Match a prepared ROM against the entries of the database.

           The views of the ROM are compared against the files of each
           entry by their data, using the hashes selected by the subject,
           as described for
           frit.core.dat.match.item_matches_view(), and the strength of the
           match is determined as described for frit.core.dat.match.entry_kind().
           Entries whose files did not match by data are IDENTIFIER matches
           if one of the DIRECT_IDENTIFIERS of the ROM matched one recorded
           for a file, or the serial number of the ROM matched one recorded
           for the entry or a file. Otherwise, they are DERIVED_IDENTIFIER
           matches if one of the DERIVED_IDENTIFIERS did, and NAME matches if the name
           of the ROM file without its extension matched the name of the
           entry or of one of its files without their extensions.

           Only one of a derived identifier and the direct one that it
           stands in for is used, in the order given by
           MatchSubject.identifier_order(). If the first one is found, the
           other one is not computed.

           Header-stripped and padding-restored data are only searched
           when matching against a
           frit.core.dat.collection.DatabaseCollection.

           Matches are returned strongest first, and in the order of the
           entries when equally strong.'''
        return self._match_entries(subject, minimum, self._index, self._entry)

    def match_subjects(
        self: Self, subjects: Sequence[MatchSubject], /, *, minimum: MatchKind = DEFAULT_MIN_MATCH,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match a batch of prepared ROMs, returning a match tuple for each subject in input order.

           The results for each subject follow match_subject(). Callers
           processing large collections should pass bounded batches.'''
        return tuple(self.match_subject(subject, minimum=minimum) for subject in subjects)

    def _match_fallback(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /,
    ) -> tuple[tuple[DatabaseMatch, ...] | None, ...]:
        '''Match ROMs that no database has the first of an identifier_order() of by the identifiers after it.

           This is the second step of matching against a DatabaseCollection,
           after matching against each of its databases with subjects from
           MatchSubject.without_fallback(). The result for a subject is None
           if the database does not have any of its other identifiers.
           Otherwise, it holds all of the matches of the subject, including
           those that the first step has found.'''
        if not self._records_fallback(subjects, minimum):
            return (None,) * len(subjects)

        index = self._index
        return tuple(
            self.match_subject(subject, minimum=minimum) if any(index.locations(*key) for key in index.fallback_keys(subject, minimum)) else None
            for subject in subjects
        )

    def _records_fallback(self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /) -> bool:
        '''Return whether any file is recorded with the kind of identifiers that _match_fallback() looks for, without computing them.'''
        names = {
            recorded for subject in subjects for name in DIRECT_IDENTIFIERS
            for other in subject.identifier_order(name, minimum)[1:] for recorded in RECORDED_IDENTIFIERS[other]
        }
        return bool(names) and not self.recorded_hashes.isdisjoint(names)

    def _match_headerless(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match header-stripped views whose sizes can occur in this database.'''
        index = self._index
        return tuple(
            self.match_subject(subject.with_headerless(), minimum=minimum)
            if index.unsized or any(index.has_size(view.size) for view in subject.headerless_views) else ()
            for subject in subjects
        )

    def _match_untrimmed(self: Self, subjects: Sequence[MatchSubject], /) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match ROMs that may be trimmed by the data they would have with their padding restored, returning one result per subject.

           This is the last step of matching against a DatabaseCollection.
           Only the matches by restored data are returned. There are none
           for a ROM that a file in the database matches by the data that it
           has, or if the database has no strong hash that is selected.'''
        ret: list[tuple[DatabaseMatch, ...]] = []

        for subject in subjects:
            if not self._can_prove_padding(subject, self.recorded_hashes):
                ret.append(())
                continue

            index = self._index
            paddings = self._possible_paddings(
                subject, self._unmatched_paddings(subject, index, self._entry), index, lambda: index.sizes_without_crc32,
            )
            ret.append(self.match_subject(subject.with_candidates(paddings), minimum=MatchKind.PARTIAL) if paddings else ())

        return tuple(ret)

    @staticmethod
    def _can_prove_padding(subject: MatchSubject, recorded: Collection[str], /) -> bool:
        '''Return whether any of the `recorded` hashes is selected for a ROM, and can prove that restored data is right.'''
        return any(name in recorded and name not in WEAK_HASHES for name in subject.hashes)

    @staticmethod
    def _unmatched_paddings(subject: MatchSubject, index: _MatchIndex, entry_at: Callable[[int], DatabaseEntry], /) -> tuple[Padding, ...]:
        '''Return the candidates of a ROM whose size is recorded, or none if a file matches the data that it has.'''
        paddings = tuple(padding for padding in subject.candidates if index.has_size(padding.size))

        if not paddings or any(
            item_matches_view(entry_at(e).items[i], view) is not None
            for view in subject.views for key in index.view_hash_keys(view) for e, i in index.locations(*key)
        ):
            return ()

        return paddings

    @staticmethod
    def _possible_paddings(
        subject: MatchSubject, paddings: Iterable[Padding], index: _MatchIndex, sizes_without_crc32: Callable[[], Collection[int]], /,
    ) -> tuple[Padding, ...]:
        '''Return those of the given candidates of a ROM that its data has to be hashed for, or none if the ROM cannot be read.

           `sizes_without_crc32` returns the sizes described for
           _DatabaseIndex, and is only called if the CRC32 of a candidate is not recorded.'''
        ret = []

        for padding in paddings:
            if 'crc32' in index.hash_names:
                if (crc32 := subject.candidate_crc32(padding)) is None:
                    return ()

                if index.locations('crc32', crc32):
                    ret.append(padding)
                    continue

            if padding.size in sizes_without_crc32():
                ret.append(padding)

        return tuple(ret)

    def _entry(self: Self, index: int, /) -> DatabaseEntry:
        '''Return the entry at a nonnegative index, as used for matching.'''
        return self._entries[index]

    def _match_entries(
        self: Self,
        subject: MatchSubject,
        minimum: MatchKind,
        index: _MatchIndex,
        entry_at: Callable[[int], DatabaseEntry],
        /,
    ) -> tuple[DatabaseMatch, ...]:
        '''Match a prepared ROM as described for match_subject(), using `index` to find entries and `entry_at` to read them.'''
        by_data: defaultdict[int, list[ItemMatch]] = defaultdict(list)
        identified: defaultdict[int, set[str]] = defaultdict(set)

        for view in subject.views:
            checked = set()

            for name, digest in index.view_hash_keys(view):
                for e, i in index.locations(name, digest):
                    if (e, i) in checked:
                        continue

                    checked.add((e, i))
                    item = entry_at(e).items[i]
                    matched = item_matches_view(item, view)

                    if matched is not None:
                        by_data[e].append(ItemMatch(item=item, view=view, matched=matched))

        for name, locations in index.identified(subject, minimum):
            if name in DERIVED_IDENTIFIERS:
                order = 'before' if subject.prefer_derived_identifier(name) else 'after'
                _LOGGER.debug(f'Found {subject.rom.path} in {self.name} by its {name}, looked for {order} its {DERIVED_IDENTIFIERS[name]}')

            for e, i in locations:
                by_data[e].append(ItemMatch(item=entry_at(e).items[i], view=None, matched=frozenset({name})))
                identified[e].add(name)

        if subject.serial is not None:
            for e in index.serial_entries(subject.serial.casefold()):
                identified[e].add('serial')

        named = set(index.name_entries(subject.rom.path.stem.casefold())) if minimum <= MatchKind.NAME else set()
        own = own_sheet(subject)
        ret = []

        for e in sorted(by_data.keys() | identified.keys() | named):
            entry = entry_at(e)
            items = tuple(by_data.get(e, ()))
            sheet = None if own is None or any(id(match.view) == own[0] for match in items) else own[1]
            kind = entry_kind(entry, items, subject.unreproducible, sheet)

            if kind is None:
                if e not in identified:
                    kind = MatchKind.NAME
                elif identified[e] <= DERIVED_IDENTIFIERS.keys():
                    kind = MatchKind.DERIVED_IDENTIFIER
                else:
                    kind = MatchKind.IDENTIFIER

            if kind < minimum:
                continue

            data_matches = [match for match in items if match.view is not None]
            missing, unverified = unmatched_items(entry, items, subject.unreproducible, sheet) if data_matches else ((), ())
            support = next((match.item.support for match in items if match.item.support is not None), entry.support)
            ret.append(DatabaseMatch(
                database=self,
                entry=entry,
                index=e,
                kind=kind,
                items=items,
                identifiers=frozenset(identified.get(e, ())),
                support=SupportStatus.RECOGNIZED if support is None else support,
                weak=bool(data_matches) and all(match.matched <= WEAK_HASHES for match in data_matches),
                bad_dump=any(match.item.dump_status is DumpStatus.BAD for match in items),
                missing=tuple(item.name for item in missing),
                unverified=tuple(item.name for item in unverified),
            ))

        return tuple(sorted(ret, key=lambda match: -match.kind))


class MemoryDatabase(ROMDatabase):
    '''A ROM database held in memory, such as one made from the files of a collection.

       `entries` are the entries of the database, in order, and `metadata`
       describes it. `name` is the name of the database if its metadata
       does not name it. Instances are immutable, and are safe to use from
       several threads at once.'''
    __slots__ = ('__entries', '__metadata', '__name')

    def __init__(self: Self, entries: Iterable[DatabaseEntry] = (), /, metadata: DatabaseMetadata | None = None, *, name: str = 'memory') -> None:
        self.__entries = tuple(entries)
        self.__metadata = DatabaseMetadata() if metadata is None else metadata
        self.__name = name

    @property
    def metadata(self: Self) -> DatabaseMetadata:
        return self.__metadata

    @property
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        return self.__entries

    @property
    def _fallback_name(self: Self) -> str:
        return self.__name


@dataclass(kw_only=True, frozen=True, slots=True)
class _DatabaseMeta(_FormatMeta):
    '''Meta information about a ROM database file format.

       `internal` is whether the format is written and read only by frit
       itself, `writable` whether databases can be written in the format,
       and `write_flags` the flags accepted when writing them, as described
       for frit.core.dat.write.WritableDatabase.'''
    internal: bool = False
    writable: bool = False
    write_flags: frozendict[str, CreateFlag] = frozendict()

    @property
    def info(self: Self) -> InfoDict:
        # The annotations are required for the nested dictionaries to be checked as InfoDict values.
        flags: InfoDict = {}

        for name, flag in self.write_flags.items():
            entry: InfoDict = {'type': flag.type.__name__, 'default': flag.default, 'description': flag.doc}

            if flag.choices:
                entry['choices'] = flag.choices

            flags[name] = entry

        return super().info | {
            'internal': self.internal,
            'writable': self.writable,
            'write_flags': flags,
        }


class SourceChanged(FRITException):
    '''Raised when the file a database was loaded from has changed since its metadata was read.

       The entries of the database are not read from the changed file, so
       that they are not combined with metadata from an earlier version of
       it. Loading the database again reads both from the current file.'''


class FileDatabase(
    FormatBase, ROMDatabase,
    meta=_DatabaseMeta,
    base=True,
):
    '''Base class for ROM databases loaded from files, with format detection.

       The following subclass parameters are supported, as described for
       frit.core.types.format.FormatBase: `name`, `id`, `aliases`,
       `file_extensions`, and `priority`. The `internal` subclass parameter
       marks a format that is written and read only by frit itself, whose
       databases are not converted to other formats, and the
       `write_flags` parameter declares the flags accepted when writing a
       format that also subclasses frit.core.dat.write.WritableDatabase, as
       frit.core.file.node.CreateFlag instances. Formats are not registered when
       they are defined; they are registered with
       frit.core.dat.registry.DATABASE_REGISTRY by the plugins providing them.

       Files are opened with frit.core.file.open_file(), so a database may be
       loaded from a compressed file or from a member of an archive.
       Container formats listed in `skip_container_formats` are excluded,
       as described for frit.core.file.node.get_node(). A database cannot be
       loaded from an archive as a whole, since an archive may hold more
       than one database. Use frit.core.dat.collection.DatabaseCollection.scan()
       to load all of the databases in an archive.

       Only the metadata of the database is read when it is loaded. The
       entries are read the first time they are needed, and SourceChanged
       is raised instead if the file, or the archive holding it, no longer
       has the `source_fingerprint` recorded before the metadata was read. They are then kept
       for the life of the database, unless an `entry_cache` is given, in
       which case they are kept in that cache, keyed by the database, and
       read again if the cache has discarded them. Sharing one
       frit.core.dat.lru.LRUCache between databases limits how many of them
       have their entries loaded at once.

       Subclasses must implement _probe(), _load_metadata(), and
       _load_entries().'''
    __slots__ = (
        '__entry_cache',
        '__loaded',
        '__metadata',
        '__path',
        '__skip_container_formats',
        '__source_fingerprint',
    )

    META: ClassVar[_DatabaseMeta]
    PROBE_SIZE: ClassVar[int] = 0x1000
    '''The number of bytes at the start of a file passed to _probe().'''
    FILESYSTEM_ONLY: ClassVar[bool] = False
    '''Whether databases of the class are only read from files on the filesystem.

       If True, the file is opened directly, without detecting container
       formats or applying patches, so databases cannot be loaded from
       archive members or compressed files.'''

    def __init__(
        self: Self,
        path: Path,
        /, *,
        skip_container_formats: Collection[str] = (),
        entry_cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] | None = None,
        **kwargs: Any,
    ) -> None:
        if kwargs.get('patches') or kwargs.get('autopatch'):
            raise TypeError('ROM databases cannot be patched')

        self.__entry_cache = entry_cache
        self.__loaded: tuple[DatabaseEntry, ...] | None = None
        self.__path = path
        self.__skip_container_formats = frozenset(skip_container_formats)
        # Recorded before anything is read, so that a change made while the metadata is read is noticed as well.
        self.__source_fingerprint = path_fingerprint(path)

        if not self.FILESYSTEM_ONLY and isinstance(get_node(path, skip_container_formats=self.__skip_container_formats), Archive):
            raise InvalidFormat(f'{path} is an archive, which may hold more than one ROM database')

        with self.__open() as file:
            if not self._probe(file.read(self.PROBE_SIZE)):
                raise InvalidFormat(f'{path} is not a {self.META.name}')

            file.seek(0)
            self.__metadata = self._load_metadata(file)

    @classmethod
    def __init_subclass__(
        cls: type[FileDatabase],
        /, *,
        meta: type[_DatabaseMeta] = _DatabaseMeta,
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        priority: int = PRIORITY_DEFAULT,
        internal: bool = False,
        write_flags: frozendict[str, CreateFlag] = frozendict(),
        **kwargs: Any,
    ) -> None:
        writable = issubclass(cls, WritableDatabase)

        if write_flags and not writable:
            raise TypeError('Only writable DAT formats can declare write flags')

        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            priority=priority,
            internal=internal,
            writable=writable,
            write_flags=write_flags,
            **kwargs,
        )

    @contextmanager
    def __open(self: Self) -> Iterator[ROBinary]:
        if self.FILESYSTEM_ONLY:
            with open_shared(self.__path) as file:
                yield file
        else:
            with open_file(self.__path, skip_container_formats=self.__skip_container_formats) as info:
                yield info.file

    @property
    def path(self: Self) -> Path:
        '''The path the database was loaded from.'''
        return self.__path

    @property
    def skip_container_formats(self: Self) -> frozenset[str]:
        '''The IDs and aliases of the container formats excluded when loading the database.'''
        return self.__skip_container_formats

    @property
    def source_fingerprint(self: Self) -> PathFingerprint:
        '''The fingerprint of `path` recorded before the metadata was read, as given by frit.core.util.path_fingerprint().

           For a database in an archive, or in a file that is not on the
           filesystem, it is the fingerprint of the nearest enclosing file
           or directory that is.'''
        return self.__source_fingerprint

    @property
    def dependencies(self: Self) -> tuple[PathDependency, ...]:
        '''The files other than `path` that the entries were last read from, with their state when they were read.

           Each is a pair of a path and its fingerprint, as given by
           frit.core.util.path_fingerprint() before the file was read.
           Files that were looked for but could not be read are included,
           so that creating them is noticed. Reading this property reads
           the entries if they have not been read. It is empty unless a
           subclass reads entries from other files, which frit.core.dat.diskcache
           uses to tell whether a cached copy of the database is current.'''
        return ()

    @property
    def metadata(self: Self) -> DatabaseMetadata:
        return self.__metadata

    @property
    def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
        if self.__entry_cache is not None:
            return self.__entry_cache.get(self, self.__read_entries)

        if self.__loaded is None:
            self.__loaded = self.__read_entries()

        return self.__loaded

    def __read_entries(self: Self) -> tuple[DatabaseEntry, ...]:
        # Checked once the file is open, so that it is not read if it has already changed, and again once it has been
        # read, as it may have been changed or replaced while it was opened or read.
        with self.__open() as file:
            self.__check_source()
            entries = self._load_entries(file)

        self.__check_source()
        return entries

    def __check_source(self: Self) -> None:
        if path_fingerprint(self.__path) != self.__source_fingerprint:
            raise SourceChanged(f'{self.__path} has changed since the {self.META.name} was loaded from it')

    @property
    def _fallback_name(self: Self) -> str:
        '''The name of the database file without its extension.'''
        return self.__path.stem

    @property
    def info(self: Self) -> InfoDict:
        return {
            'path': self.__path,
            'format': self.META.name,
            'name': self.name,
            'metadata': self.metadata.info,
            'entries': len(self),
        }

    @classmethod
    def _match_format(
        cls: type[FileDatabase],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        '''Check a file against the format by passing the start of its data to _probe().

           Returns FormatMatch.FULL_MATCH if the probe succeeds and the file
           has one of the extensions of the format, FormatMatch.STRUCTURE_MATCH
           if the probe succeeds otherwise, FormatMatch.BAD_STRUCTURE if only
           the extension matches, and FormatMatch.NO_MATCH if neither does.
           Archives as a whole are FormatMatch.UNDETECTABLE. Extensions are
           ignored if `ignore_extensions` is True.'''
        node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node
        if isinstance(file, Path) and isinstance(node, Archive):
            return FormatMatch.UNDETECTABLE

        head = _probe_prefix(file, node, cls.PROBE_SIZE, skip_container_formats)
        extension = not ignore_extensions and has_extension(node.file_name, cls.META.file_extensions)

        if cls._probe(head):
            return FormatMatch.FULL_MATCH if extension else FormatMatch.STRUCTURE_MATCH

        return FormatMatch.BAD_STRUCTURE if extension else FormatMatch.NO_MATCH

    @classmethod
    @abstractmethod
    def _probe(cls: type[FileDatabase], head: bytes) -> bool:
        '''Return True if a file starting with `head` appears to be in the format.

           `head` holds up to PROBE_SIZE bytes from the start of the file.'''

    @abstractmethod
    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        '''Read the metadata of the database from its file, positioned at the start.'''

    @abstractmethod
    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        '''Read the entries of the database from its file, positioned at the start.

           Raises frit.core.types.format.InvalidFormat if the entries cannot be read.'''


__all__: Final = (
    'FileDatabase',
    'MemoryDatabase',
    'ROMDatabase',
    'SourceChanged',
)
