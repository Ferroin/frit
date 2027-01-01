# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Collections of ROM databases, including discovery of database files.'''

import contextlib
import logging

from collections.abc import Sequence
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, cast, overload
lazy import json
lazy import os
lazy import sys

lazy from concurrent.futures import as_completed
lazy from dataclasses import replace
lazy from hashlib import sha256
lazy from itertools import batched
lazy from pathlib import Path, PurePosixPath, PureWindowsPath

from frit.core.types.info import ObjectInfo
lazy from frit.core.file.node import Archive, ArchiveMemberDirectory, get_node, join_archive_member
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint, record_path_dependency, track_path_dependencies
lazy from frit.core.version import VERSION

from .match import DEFAULT_MIN_MATCH, DIRECT_IDENTIFIERS, RECORDED_IDENTIFIER_NAMES, DatabaseMatch, MatchKind, MatchSubject, ROMMatcher
lazy from .diskcache import DiskCache, source_file
lazy from .formats.frit_cache import DATCache
lazy from .lru import LRUCache
lazy from .match import WEAK_HASHES
lazy from .registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterable, Iterator, Mapping
    from concurrent.futures import Executor, Future
    from typing import Any, Final, Self

    from frit.core.file.node import Container
    from frit.core.types.info import InfoDict
    from frit.core.util import PathDependency, PathFingerprint

    from .base import FileDatabase, ROMDatabase
    from .diskcache import StoreResult
    from .filter import EntryFilter
    from .types import DatabaseEntry

_LOGGER: Final = logging.getLogger(__name__)

# Directories and cache limits already warned about by _warn_over_limit(), so that repeated scans warn only once.
_WARNED: Final[set[tuple[Path, Path, int]]] = set()
_WARNED_LOCK: Final = Lock()


@dataclass(kw_only=True, frozen=True, slots=True)
class ScanError(ObjectInfo):
    '''A file that was detected as a ROM database while scanning, but could not be loaded.

       The tracebacks of `error`, of the exceptions it was raised from or while handling, and of the exceptions it
       groups are removed when the ScanError is created. They would keep the frames of the scan alive, along with
       the databases those frames refer to and the disk cache locks the databases hold, and the recorded errors would
       refer to them in turn, so that only the garbage collector could release them.'''
    path: Path
    error: Exception

    def __post_init__(self: Self) -> None:
        pending: list[BaseException | None] = [self.error]
        seen: set[int] = set()

        while pending:
            error = pending.pop()

            if error is None or id(error) in seen:
                continue

            seen.add(id(error))
            error.__traceback__ = None
            pending.extend((error.__cause__, error.__context__))

            if isinstance(error, BaseExceptionGroup):
                pending.extend(error.exceptions)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'path': self.path,
            'error': str(self.error),
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class FilteredMatches:
    '''The matches of a ROM against a DatabaseCollection, split by its filter.

       `matches` holds the matches of entries that pass the filter, and
       `filtered` those of entries that it rejects. Both are ordered as
       described for DatabaseCollection.match_subject().'''
    matches: tuple[DatabaseMatch, ...]
    filtered: tuple[DatabaseMatch, ...] = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class CachePopulateResult:
    '''The result of pre-populating a DAT disk cache.'''
    added: int
    updated: int
    evicted: int
    broken: int
    missing: int
    errors: tuple[ScanError, ...]


class DatabaseCollection(ROMMatcher, ObjectInfo, Sequence['ROMDatabase']):
    '''An immutable collection of ROM databases that are matched against together.

       `errors` holds the files that could not be loaded when the
       collection was created by scan().

       `entry_filter`, if given, selects the entries of the databases that
       are matched against: matches of the entries it rejects are left out
       of the results of match_subject() and match_subjects(), and can be
       found with match_subject_filtered() and match_subjects_filtered()
       instead. Iterating over the databases themselves still yields all
       of their entries; entries() also yields whether each passes the
       filter. An empty filter is the same as none.'''
    __slots__ = (
        '__databases',
        '__errors',
        '__filter',
    )

    def __init__(
        self: Self,
        databases: Iterable[ROMDatabase] = (),
        /, *,
        errors: Iterable[ScanError] = (),
        entry_filter: EntryFilter | None = None,
    ) -> None:
        self.__databases = tuple(databases)
        self.__errors = tuple(errors)
        self.__filter = entry_filter if entry_filter else None

    @classmethod
    def scan(
        cls: type[DatabaseCollection],
        path: Path,
        /, *,
        recursive: bool = True,
        formats: Sequence[str] = (),
        skip_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        strict: bool = False,
        read_entries: bool = False,
        mem_entries: int | None = None,
        disk_cache: DiskCache | None = None,
        executor: Executor | None = None,
        executor_factory: Callable[[], Executor | None] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> DatabaseCollection:
        '''Load all of the recognized ROM databases in a directory, archive, or file.

           Directories are scanned in sorted order, including their
           subdirectories if `recursive` is True. Every database held by an
           archive is loaded. Formats are detected with
           frit.core.dat.registry.DATABASE_REGISTRY, passing on `formats`,
           `skip_formats`, `skip_container_formats`, and `ignore_extensions`,
           and files that do not match any format well enough to be loaded
           are ignored.

           Files that are detected as a database but cannot be loaded are
           recorded in `errors`, or cause the exception to be raised if
           `strict` is True. Entries are normally only read when they are
           needed, so a file that is damaged after its metadata counts as
           loaded, and using the database raises the error. If
           `read_entries` is True, the entries of every database are read
           here instead, and errors in them are handled in the same way as
           other errors. This SHOULD be set to match ROMs, which needs all
           of the entries anyway. Databases loaded from the disk cache are
           not read, as their entries were read to store them.

           If `mem_entries` is not None, at most that many of the databases
           have their entries loaded in memory at once, as described for
           frit.core.dat.base.FileDatabase, and databases in the frit DAT cache
           format keep at most that many chunks of entries in memory, as
           described for frit.core.dat.formats.frit_cache.DATCache.

           If `disk_cache` is given, databases loaded from the filesystem
           are loaded through it as described for
           frit.core.dat.diskcache.DiskCache.load(). The formats found in
           files whose databases are in the disk cache are recorded in it,
           and files that appear unchanged are not checked again, as
           described for _Detector. If `path` is a directory
           holding more of them than the disk cache keeps, a warning is
           logged, once for each directory and disk cache in a process.

           The databases that are already in the disk cache are found, and
           marked as used, all at once, as described for
           frit.core.dat.diskcache.DiskCache.load_cached(). If `executor` is given
           along with a `disk_cache` that may hold entries, the other
           databases are then parsed and stored in the disk cache in
           parallel as tasks of the executor after one cache prune. Each
           batch is loaded before the next is submitted so that evictions
           preserve the backing files for databases already opened. Nothing
           is submitted when every database is already cached.
           With a process pool, its worker processes MUST have the same
           formats registered, such as by loading the same plugins.
           When no `executor` is given, `executor_factory` may supply it.
           The factory is called only if there are cacheable misses and
           the disk cache is enabled. Without a disk cache, loaded databases
           cannot be passed back from the workers. The caller is responsible
           for shutting down the executor, including one supplied by the factory.

           If given, `progress` receives the number of databases processed
           and the total detected. It is called in the scanning thread,
           including when worker tasks complete. Failed loads count as
           processed when the scan continues past them.'''
        detect: dict[str, Any] = {
            'formats': formats,
            'skip_formats': skip_formats,
            'skip_container_formats': skip_container_formats,
            'ignore_extensions': ignore_extensions,
        }
        databases: list[ROMDatabase] = []
        errors: list[ScanError] = []
        entry_cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] | None = None if mem_entries is None else LRUCache(mem_entries)
        detector = _Detector(disk_cache, skip_container_formats, detect)
        found = tuple(_iter_detected(path, recursive, detector, skip_container_formats))
        loaded: dict[int, FileDatabase] = {}
        failed: dict[int, Exception] = {}
        cacheable = 0
        completed = 0
        total = len(found)
        processed: set[int] = set()

        def advance(count: int) -> None:
            nonlocal completed
            completed += count
            if progress is not None:
                progress(completed, total)

        advance(0)

        if disk_cache is not None:
            loaded.update(disk_cache.load_cached(found, mem_entries=mem_entries))
            if progress is not None and loaded:
                processed.update(loaded)
                advance(len(loaded))

            missing = [
                n for n, (target, fmt) in enumerate(found) if n not in loaded and _cacheable(target, fmt)
            ] if disk_cache.max_entries > 0 and (executor is not None or executor_factory is not None) else []

            if missing and executor is None and executor_factory is not None:
                executor = executor_factory()

            if missing and executor is not None:
                try:
                    disk_cache.prune()
                except OSError as exc:
                    _LOGGER.warning(f'Could not prune the DAT cache in {disk_cache.directory}: {exc}')

                for batch in batched(missing, disk_cache.max_entries):
                    stored = _store_in_parallel(
                        [found[n] for n in batch], disk_cache, skip_container_formats, executor,
                        strict=strict, mem_entries=mem_entries, advance=advance if progress is not None else None,
                    )
                    if progress is not None:
                        processed.update(batch)
                    failed.update((batch[i], error) for i, error in stored.items() if error is not None)
                    done = [n for i, n in enumerate(batch) if stored[i] is None]
                    if done:
                        # Open readers now so that later batches can evict the index entries without deleting the data.
                        reloaded = disk_cache.load_cached([found[n] for n in done], mem_entries=mem_entries)
                        loaded.update((done[i], database) for i, database in reloaded.items())

        for n, (target, fmt) in enumerate(found):
            try:
                if n in failed:
                    raise failed[n]

                if n in loaded:
                    database = loaded[n]
                elif disk_cache is None:
                    database = fmt(target, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)
                else:
                    database = disk_cache.load(
                        target, fmt, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries,
                    )

                if read_entries and not isinstance(database, DATCache):
                    # This also builds the index used for matching, so that the entries are not read again for it.
                    _ = database.recorded_hashes

                databases.append(database)

                if _cacheable(target, fmt):
                    cacheable += 1
            except (FRITException, OSError, ValueError) as exc:
                if strict:
                    raise

                _LOGGER.warning(f'Could not load {target} as a {fmt.META.name}: {exc}')
                errors.append(ScanError(path=target, error=exc))

            if progress is not None and n not in processed:
                advance(1)

        if disk_cache is not None:
            _warn_over_limit(path, cacheable, disk_cache)
            detector.save()

        return cls(databases, errors=errors)

    @property
    def errors(self: Self) -> tuple[ScanError, ...]:
        return self.__errors

    @property
    def entry_filter(self: Self) -> EntryFilter | None:
        '''The filter selecting the entries that are matched against, or None if every entry is.'''
        return self.__filter

    def with_filter(self: Self, entry_filter: EntryFilter | None, /) -> DatabaseCollection:
        '''Return a collection of the same databases and errors that is filtered by `entry_filter` instead.'''
        return DatabaseCollection(self.__databases, errors=self.__errors, entry_filter=entry_filter)

    def __len__(self: Self) -> int:
        return len(self.__databases)

    @overload
    def __getitem__(self: Self, index: int) -> ROMDatabase: ...

    @overload
    def __getitem__(self: Self, index: slice) -> tuple[ROMDatabase, ...]: ...

    def __getitem__(self: Self, index: int | slice) -> ROMDatabase | tuple[ROMDatabase, ...]:
        return self.__databases[index]

    def __iter__(self: Self) -> Iterator[ROMDatabase]:
        return iter(self.__databases)

    def __add__(self: Self, other: object) -> DatabaseCollection:
        '''Return a collection of the databases and errors of both collections, which MUST have the same filter.

           Raises ValueError if their filters differ.'''
        if not isinstance(other, DatabaseCollection):
            return NotImplemented

        if self.entry_filter != other.entry_filter:
            raise ValueError('Collections with different entry filters cannot be combined')

        return DatabaseCollection((*self, *other), errors=(*self.errors, *other.errors), entry_filter=self.entry_filter)

    def by_name(self: Self, name: str) -> tuple[ROMDatabase, ...]:
        '''Return the databases with the given name, in order.'''
        return tuple(database for database in self.__databases if database.name == name)

    def without_hashes(self: Self, names: Collection[str]) -> tuple[ROMDatabase, ...]:
        '''Return the databases in which no file is recorded with any of the hashes in `names`, in order.

           A MatchSubject using only these hashes cannot match any file of
           these databases by its data. Databases that record only
           RECORDED_IDENTIFIER_NAMES are left out, since they never match by
           the data of files. So are databases that cannot be read, since
           matching against them raises the error.'''
        ret = []

        for database in self.__databases:
            try:
                recorded = database.recorded_hashes
            except (FRITException, OSError, ValueError) as exc:
                _LOGGER.debug(f'Could not read the hashes recorded in {database.name}: {exc}')
                continue

            if recorded.isdisjoint(names) and not (recorded and recorded.issubset(RECORDED_IDENTIFIER_NAMES)):
                ret.append(database)

        return tuple(ret)

    def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> tuple[DatabaseMatch, ...]:
        '''Match a prepared ROM against the entries of every database in the collection that pass its filter.

           Matches are returned strongest first, and in the order of the
           databases when equally strong.'''
        return self.match_subject_filtered(subject, minimum=minimum).matches

    def match_subjects(
        self: Self, subjects: Sequence[MatchSubject], /, *, minimum: MatchKind = DEFAULT_MIN_MATCH,
    ) -> tuple[tuple[DatabaseMatch, ...], ...]:
        '''Match a bounded batch against every database and return one result per subject in input order.

           Each subject's matches are those described for match_subject().'''
        return tuple(result.matches for result in self.match_subjects_filtered(subjects, minimum=minimum))

    def match_subject_filtered(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = DEFAULT_MIN_MATCH) -> FilteredMatches:
        '''Match a prepared ROM against every database in the collection, splitting the matches by the filter.

           Header-stripped views are only tried if no database matches the
           subject at PARTIAL or higher, including entries rejected by the
           filter. The subject can disable this fallback.

           The databases are treated as one for the identifiers that are only
           looked for if others are not found, as given by
           MatchSubject.identifier_order(). If any database has the first
           identifier, the others are not computed, even if the filter
           rejects the entry it is recorded for.

           If no file of a database matches the data of the ROM, and the
           format of the ROM has `trimming` rules, the database is also
           searched for the data that the ROM would have with its padding
           restored, as described in frit.core.rom.trim. This is decided for
           each database on its own, whatever the filter does. Such a match
           needs a recorded size and a hash that is not one of the
           WEAK_HASHES, and is at most DERIVED.'''
        return self.__match((subject,), minimum)[0]

    def match_subjects_filtered(
        self: Self, subjects: Sequence[MatchSubject], /, *, minimum: MatchKind = DEFAULT_MIN_MATCH,
    ) -> tuple[FilteredMatches, ...]:
        '''Match a bounded batch against every database, returning the results of match_subject_filtered() in input order.'''
        return self.__match(subjects, minimum)

    def __match(self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, /) -> tuple[FilteredMatches, ...]:
        '''Match a batch in up to four steps.

           An identifier is only computed if no database has the one to look
           for before it, and the padding of trimmed ROMs is only restored
           for databases that do not match the data they have.'''
        orders = [[subject.identifier_order(name, minimum) for name in DIRECT_IDENTIFIERS] for subject in subjects]
        first = [
            subject.without_fallback() if any(len(order) > 1 for order in names) else subject
            for subject, names in zip(subjects, orders, strict=True)
        ]
        # The matches of each subject by the positions of the databases they are from.
        found: list[dict[int, tuple[DatabaseMatch, ...]]] = [{} for _ in subjects]

        # A primary partial match blocks header fallback even when the caller only wants stronger results.
        primary_minimum = (
            MatchKind.PARTIAL if minimum == MatchKind.DERIVED and any(subject.headerless_views for subject in subjects) else minimum
        )
        for position, database in enumerate(self.__databases):
            for matches, result in zip(found, database.match_subjects(first, minimum=primary_minimum), strict=True):
                if result:
                    matches[position] = result

        pending = []
        for i, names in enumerate(orders):
            identified = {name for result in found[i].values() for match in result for name in match.identifiers}
            if any(len(order) > 1 and order[0] not in identified for order in names):
                pending.append(i)

        if pending:
            remaining = [subjects[i] for i in pending]
            for position, database in enumerate(self.__databases):
                for i, fallback in zip(pending, database._match_fallback(remaining, minimum), strict=True):
                    if fallback is not None:
                        found[i][position] = fallback

        if minimum <= MatchKind.DERIVED:
            self.__match_headerless(subjects, minimum, found)
            if primary_minimum < minimum:
                found = [
                    {
                        position: kept for position, result in matches.items()
                        if (kept := tuple(match for match in result if match.kind >= minimum))
                    }
                    for matches in found
                ]
            self.__match_untrimmed(subjects, minimum, found)

        return tuple(self.__split([match for _, result in sorted(matches.items()) for match in result]) for matches in found)

    def __match_headerless(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, found: list[dict[int, tuple[DatabaseMatch, ...]]], /,
    ) -> None:
        pending = [
            i for i, subject in enumerate(subjects)
            if subject.hashes and subject.headerless_views
            and all(match.kind < MatchKind.PARTIAL for result in found[i].values() for match in result)
        ]
        if pending:
            remaining = [subjects[i] for i in pending]
            for position, database in enumerate(self.__databases):
                for i, result in zip(pending, database._match_headerless(remaining, max(minimum, MatchKind.PARTIAL)), strict=True):
                    if result:
                        found[i][position] = _merge(found[i].get(position, ()), result)

    def __match_untrimmed(
        self: Self, subjects: Sequence[MatchSubject], minimum: MatchKind, found: list[dict[int, tuple[DatabaseMatch, ...]]], /,
    ) -> None:
        '''Add the matches of trimmed ROMs by their restored data to `found`, which holds those of each subject by database.'''
        # Finding the candidates may need data of the ROM, which is only read if a hash is selected that can prove a match.
        trimmed = [i for i, subject in enumerate(subjects) if not WEAK_HASHES.issuperset(subject.hashes) and subject.candidates]

        for position, database in enumerate(self.__databases):
            pending = [i for i in trimmed if all(match.kind < MatchKind.PARTIAL for match in found[i].get(position, ()))]

            if not pending:
                continue

            for i, result in zip(pending, database._match_untrimmed([subjects[i] for i in pending]), strict=True):
                if matches := tuple(match for match in result if match.kind >= minimum):
                    found[i][position] = _merge(found[i].get(position, ()), matches)

    def __split(self: Self, matches: list[DatabaseMatch], /) -> FilteredMatches:
        '''Sort matches strongest first, keeping the order of equally strong ones, and split them by the filter.'''
        ordered = sorted(matches, key=lambda match: -match.kind)
        entry_filter = self.__filter

        if entry_filter is None:
            return FilteredMatches(matches=tuple(ordered))

        kept: list[DatabaseMatch] = []
        rejected: list[DatabaseMatch] = []

        for match in ordered:
            (kept if entry_filter(match.entry) else rejected).append(match)

        return FilteredMatches(matches=tuple(kept), filtered=tuple(rejected))

    def entries(self: Self) -> Iterator[tuple[int, int, DatabaseEntry, bool]]:
        '''Yield every entry of the databases with the position of its database, its index, and whether it passes the filter.

           The filter is applied once to each entry, so the entries that
           pass it and those it rejects can be handled in one pass. The
           entries are read with ROMDatabase.stream(), so that those of
           many databases do not have to fit into memory together.'''
        entry_filter = self.__filter

        for position, database in enumerate(self.__databases):
            for index, entry in enumerate(database.stream()):
                yield position, index, entry, entry_filter is None or entry_filter(entry)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'databases': tuple(database.name for database in self.__databases),
            'errors': tuple(error.info for error in self.__errors),
        }


def _merge(earlier: tuple[DatabaseMatch, ...], matches: tuple[DatabaseMatch, ...], /) -> tuple[DatabaseMatch, ...]:
    '''Add matches by data to weaker ones from the same database, combining those of the same entry.'''
    weaker = {match.index: match for match in earlier}
    ret = []

    for match in matches:
        if (other := weaker.pop(match.index, None)) is not None:
            # As without padding, the first file with a support status of its own decides, and any bad dump counts.
            supported = any(item.item.support is not None for item in match.items)
            other_supported = any(item.item.support is not None for item in other.items)
            match = replace(
                match,
                items=match.items + other.items,
                identifiers=match.identifiers | other.identifiers,
                support=other.support if other_supported and not supported else match.support,
                bad_dump=match.bad_dump or other.bad_dump,
                details=other.details | match.details,
            )

        ret.append(match)

    return (*ret, *weaker.values())


def _detect(file: Path, skip_container_formats: Collection[str], detect: Mapping[str, Any]) -> tuple[tuple[str, type[FileDatabase]], ...]:
    '''Find the ROM databases in a file, as pairs of archive member names, or an empty string for the file itself, and formats.'''
    node = get_node(file, skip_container_formats=skip_container_formats)

    if isinstance(node, Archive):
        return DATABASE_REGISTRY.scan_archive(node, **detect)

    fmt = DATABASE_REGISTRY.best_format(file, **detect)
    return () if fmt is None else (('', fmt),)


def _files(path: Path, recursive: bool, skip_container_formats: Collection[str]) -> Iterator[Path]:
    '''Yield the files to check for ROM databases under a path, in sorted order.'''
    if not path.is_dir():
        if not path.exists():
            try:
                node = get_node(path, skip_container_formats=skip_container_formats)
            except (FRITException, OSError, ValueError):
                pass  # Detection will handle failures for the original path.
            else:
                if isinstance(node, ArchiveMemberDirectory):
                    for member in sorted(node.children):
                        if isinstance(member, ArchiveMemberDirectory):
                            if recursive:
                                yield from _files(member.path, recursive, skip_container_formats)
                        else:
                            yield member.path
                    return
        yield path
        return

    for child in sorted(path.iterdir()):
        if child.is_dir():
            if recursive:
                yield from _files(child, recursive, skip_container_formats)
        else:
            yield child


def _detection_key(
    detect: Mapping[str, Any],
    dat_formats: Mapping[str, type[FileDatabase]],
    containers: Mapping[str, type[Container]],
) -> str | None:
    '''Key results from built-in format probes and their current selection options.

       Plugins can read arbitrary configuration and files while probing.
       Results are not recorded when any external format is active.
       Fingerprint the built-in implementations as well as the release so
       probes changed in an editable installation invalidate old results.'''
    registries = (
        (dat_formats, DATABASE_REGISTRY.aliases, 'frit.core.dat.formats.'),
        (containers, CONTAINER_REGISTRY.aliases, 'frit.core.file.container.'),
    )
    modules = {__name__, 'frit.core.dat.registry', 'frit.core.dat.base', 'frit.core.file', 'frit.core.file.node', 'frit.core.types.format'}
    selections = []
    for formats, aliases, prefix in registries:
        if any(not fmt.__module__.startswith(prefix) for fmt in formats.values()):
            return None

        modules.update(fmt.__module__ for fmt in formats.values())
        selections.append((
            tuple((name, fmt.__module__, fmt.__qualname__) for name, fmt in formats.items()),
            sorted(aliases.items()),
        ))

    revisions = []
    for name in sorted(modules):
        origin = getattr(sys.modules.get(name), '__file__', None)
        if origin is None:
            return None
        fingerprint = path_fingerprint(Path(origin))
        if fingerprint is None:
            return None
        revisions.append(tuple(str(part) for part in fingerprint))

    options = (
        tuple(detect['formats']),
        sorted(detect['skip_formats']),
        sorted(detect['skip_container_formats']),
        detect['ignore_extensions'],
    )
    key = json.dumps((VERSION, sys.version, sys.prefix, selections, revisions, options))
    return sha256(key.encode()).hexdigest()


def safe_member(name: str, /) -> bool:
    '''Check that a relative path read from a file, such as of the member of an archive, cannot leave its directory.

       Absolute paths, paths with a `..` component or a drive letter, and
       paths with a null character are rejected, by the rules of both POSIX
       systems and Windows on every platform. The path is not changed, and
       may still not be a valid file name. An empty path is accepted, as it
       stands for the directory or archive itself.'''
    if not name:
        return True
    posix, windows = PurePosixPath(name), PureWindowsPath(name)
    return (
        bool(posix.parts) and bool(windows.parts) and not windows.anchor and not posix.anchor
        and '..' not in posix.parts and '..' not in windows.parts and '\x00' not in name
    )


type _Found = tuple[tuple[str, type[FileDatabase]], ...]
#: A detection result as recorded in a disk cache: the mode, size, and modification time in nanoseconds of the file, and a
#: pair of the archive member name, or an empty string for the file itself, and the format ID of each database found.
type _Record = list[object]


def _file_state(file: Path, /) -> PathFingerprint:
    '''Return the fingerprint of a readable file whose detection result may be recorded, or None if it may not be.'''
    absolute = file.absolute()
    fingerprint = path_fingerprint(absolute)
    return fingerprint if fingerprint is not None and fingerprint[0] == absolute and os.access(absolute, os.R_OK) else None


def _detect_file(
    file: Path, skip_container_formats: Collection[str], detect: Mapping[str, Any], record: bool, /,
) -> tuple[_Found, _Record | None]:
    '''Find the ROM databases in a file as described for _detect(), and return them with their record, if `record` is True.

       Only results that depend on nothing but the file itself, and that
       were found while it did not change, are returned with a record.
       Otherwise the record is None.'''
    fingerprint = _file_state(file) if record else None

    if fingerprint is None:
        return _detect(file, skip_container_formats, detect), None

    with track_path_dependencies() as recorded:
        found = _detect(file, skip_container_formats, detect)

    if (
        found and _file_state(file) == fingerprint
        and all(_covered_by_source(dependency, file, fingerprint) for dependency in recorded)
        and all(safe_member(member) for member, _ in found)
    ):
        return found, [list(fingerprint[3:]), [[member, fmt.META.id] for member, fmt in found]]

    return found, None


class _Detector:
    '''Find the ROM databases in files, reusing the results recorded in a disk cache for files that appear unchanged.

       Results are only recorded for the files whose databases are cached.
       The result of a file is read from the disk cache when it is needed.
       A file appears unchanged when its mode, size, and modification time are the
       ones recorded. Results are only recorded and reused for the built-in
       formats, with the same detection options, as described for
       _detection_key(), and only while the registered formats stay the
       same. New results are recorded in the disk cache by save().

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__cache',
        '__detect',
        '__formats',
        '__generations',
        '__key',
        '__records',
        '__skip_container_formats',
    )

    def __init__(self: Self, disk_cache: DiskCache | None, skip_container_formats: Collection[str], detect: Mapping[str, Any], /) -> None:
        self.__cache = disk_cache
        self.__detect = detect
        self.__skip_container_formats = skip_container_formats
        self.__key: str | None = None
        self.__formats: Mapping[str, type[FileDatabase]] = frozendict()
        self.__generations: tuple[int, int] | None = None
        self.__records: dict[str, _Record] = {}

        if disk_cache is None or disk_cache.max_entries == 0:
            return

        formats = DATABASE_REGISTRY.formats
        # Resolve lazy plugins before observing the registry generations.
        containers = CONTAINER_REGISTRY.formats
        generations = DATABASE_REGISTRY.generation, CONTAINER_REGISTRY.generation
        key = _detection_key(detect, formats, containers)

        if key is None or generations != (DATABASE_REGISTRY.generation, CONTAINER_REGISTRY.generation):
            return

        self.__key = key
        self.__formats = formats
        self.__generations = generations

    @property
    def recording(self: Self) -> bool:
        '''Whether detection results are recorded.'''
        return self.__key is not None

    def known(self: Self, file: Path, /) -> _Found | None:
        '''Return the recorded result for a file that appears unchanged, or None if there is none.'''
        cache = self.__cache

        if cache is None or self.__key is None:
            return None

        absolute = file.absolute()

        try:
            saved = cache._detection(self.__key, str(absolute))
        except OSError as exc:
            _LOGGER.debug(f'Could not read the DAT detection result of {file} in {cache.directory}: {exc}')
            return None

        if saved is None:
            return None

        fingerprint = _file_state(file)
        found = None if fingerprint is None else _restore(saved, fingerprint, self.__formats)

        if found is None:
            return None

        record_path_dependency(absolute, fingerprint)
        self.__records[str(absolute)] = saved
        return found

    def add(self: Self, file: Path, record: _Record | None, /) -> None:
        '''Record the detection result for a file, as returned by _detect_file(), unless it is None.'''
        if record is not None and self.__key is not None:
            self.__records[str(file.absolute())] = record

    def detect(self: Self, file: Path, /) -> _Found:
        '''Find the ROM databases in a file, using its recorded result if it appears unchanged.'''
        found = self.known(file)

        if found is None:
            found, record = _detect_file(file, self.__skip_container_formats, self.__detect, self.recording)
            self.add(file, record)

        return found

    def save(self: Self) -> None:
        '''Record the results of the files checked in the disk cache, unless the registered formats have changed.

           Results are only kept for files whose databases are cached.
           Failures to write them are logged and otherwise ignored.'''
        cache = self.__cache

        if (
            cache is None or self.__key is None or not self.__records
            or self.__generations != (DATABASE_REGISTRY.generation, CONTAINER_REGISTRY.generation)
        ):
            return

        try:
            cache._record_detections(self.__key, self.__records)
        except OSError as exc:
            _LOGGER.debug(f'Could not record DAT detection results in {cache.directory}: {exc}')


def _restore(saved: object, fingerprint: tuple[Path, int, int, int, int, int], formats: Mapping[str, type[FileDatabase]], /) -> _Found | None:
    '''Return the databases of a recorded result for a file with the given fingerprint, or None if it does not apply.

       `saved` is a pair of the state of the file and the databases found
       in it, as returned by frit.core.dat.diskcache.DiskCache._detection(),
       which checks its structure. Results with no databases, unknown
       formats, or member names that could lead out of an archive are not
       used.'''
    state, found = cast('tuple[list[int], list[list[str]]]', saved)

    if state != list(fingerprint[3:]) or not found or any(name not in formats or not safe_member(member) for member, name in found):
        return None

    return tuple((member, formats[name]) for member, name in found)


def _iter_detected(
    path: Path, recursive: bool, detector: _Detector, skip_container_formats: Collection[str],
) -> Iterator[tuple[Path, type[FileDatabase]]]:
    '''Yield `(target, format)` pairs for every detected ROM database under `path`.'''
    for file in _files(path, recursive, skip_container_formats):
        try:
            found = detector.detect(file)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.debug(f'Could not check {file} for ROM databases: {exc}')
            continue

        for member, fmt in found:
            yield (join_archive_member(file, member) if member else file, fmt)


def _covered_by_source(
    dependency: PathDependency, file: Path, fingerprint: PathFingerprint, /,
) -> bool:
    '''Whether a probe depends only on the source or a virtual member of that source.'''
    path, state = dependency
    return (
        state is not None and fingerprint is not None and path.absolute().is_relative_to(file.absolute())
        and state[0].absolute() == fingerprint[0] and state[1:] == fingerprint[1:]
    )


def _cacheable(target: Path, fmt: type[FileDatabase]) -> bool:
    '''Return whether a database found at `target` would be kept in a disk cache.'''
    return not issubclass(fmt, DATCache) and source_file(target) is not None


def _warn_over_limit(path: Path, count: int, disk_cache: DiskCache) -> None:
    '''Warn if the directory `path` holds `count` databases that can be cached, more than `disk_cache` keeps.

       Each directory and disk cache is only warned about once in a process.'''
    if count <= disk_cache.max_entries or not path.is_dir():
        return

    key = (path.absolute(), disk_cache.directory.absolute(), disk_cache.max_entries)

    with _WARNED_LOCK:
        if key in _WARNED:
            return

        _WARNED.add(key)

    _LOGGER.warning(
        f'{path} holds {count} DAT files, more than the {disk_cache.max_entries} that the DAT cache in {disk_cache.directory} '
        'keeps, so they cannot all stay cached and some are parsed again each time they are used',
    )


@dataclass(kw_only=True, frozen=True, slots=True)
class _Cached:
    '''A database found by _cache_file(), with the result of storing it in the disk cache if it was stored.

       `error` is the error loading it from its file, and `store_error`
       the error storing it in the disk cache.'''
    target: Path
    fmt: type[FileDatabase]
    stored: StoreResult | None = None
    error: Exception | None = None
    store_error: Exception | None = None


def _cache_file(
    file: Path,
    disk_cache: DiskCache | tuple[Path, int],
    skip_container_formats: Collection[str],
    detect: Mapping[str, Any],
    force: bool,
    strict: bool,
    mem_entries: int | None,
    known: _Found | None = None,
    record: bool = False,
) -> tuple[tuple[_Cached, ...], _Record | None]:
    '''Find the ROM databases in a file, and store those that are not already cached in the disk cache, unless `force` is True.

       `disk_cache` is the disk cache, or its directory and largest number
       of entries when this runs in a worker process. Databases in the frit
       DAT cache format and databases that are not on the filesystem are
       found but not stored. Databases are stored without checking the
       other entries of the disk cache, as described for
       frit.core.dat.diskcache.DiskCache.put(), so the disk cache MUST have been
       pruned first. Errors loading a database raise when `strict` is True,
       and are otherwise returned, as are errors storing it.

       If `known` is given, it is used as the databases in the file instead
       of detecting them. Otherwise they are detected, and returned with
       their detection record, as described for _detect_file(), if
       `record` is True.'''
    cache = DiskCache(disk_cache[0], max_entries=disk_cache[1]) if isinstance(disk_cache, tuple) else disk_cache
    detected: _Record | None = None

    if known is not None:
        found = known
    else:
        try:
            found, detected = _detect_file(file, skip_container_formats, detect, record)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.debug(f'Could not check {file} for ROM databases: {exc}')
            return (), None

    ret = []

    for member, fmt in found:
        target = join_archive_member(file, member) if member else file

        if issubclass(fmt, DATCache) or source_file(target) is None or (not force and cache.is_cached(target, fmt.META.id)):
            ret.append(_Cached(target=target, fmt=fmt))
            continue

        try:
            database = fmt(target, skip_container_formats=skip_container_formats, mem_entries=mem_entries)
        except (FRITException, OSError, ValueError) as exc:
            if strict:
                raise

            ret.append(_Cached(target=target, fmt=fmt, error=exc))
            continue

        try:
            ret.append(_Cached(target=target, fmt=fmt, stored=cache.put(database, verify=False)))
        except (FRITException, OSError, ValueError) as exc:
            ret.append(_Cached(target=target, fmt=fmt, store_error=exc))

    return tuple(ret), detected


@contextlib.contextmanager
def _cache_files(
    path: Path,
    recursive: bool,
    disk_cache: DiskCache,
    detector: _Detector,
    skip_container_formats: Collection[str],
    detect: Mapping[str, Any],
    executor: Executor | None,
    /, *,
    force: bool,
    strict: bool,
    mem_entries: int | None,
    progress: Callable[[int, int], None] | None,
) -> Generator[Iterator[_Cached], None, None]:
    '''Provide the results of _cache_file() for every file under `path`, in order.

       Recorded detection results are taken from `detector` for files that
       appear unchanged, and new ones are added to it as the results are
       provided. With `executor`, the files are all submitted to it at once,
       and the tasks that have not started yet are cancelled at the end of
       the `with` block. The disk cache is then passed to the tasks as its
       directory and largest number of entries, so that they can run in
       worker processes.'''
    files = tuple(_files(path, recursive, skip_container_formats))
    known = tuple(detector.known(file) for file in files)
    record = detector.recording

    total = len(files)
    if progress is not None:
        progress(0, total)

    def track(batches: Iterable[tuple[tuple[_Cached, ...], _Record | None]]) -> Iterator[_Cached]:
        for completed, (file, (batch, detected)) in enumerate(zip(files, batches), start=1):
            detector.add(file, detected)
            if progress is not None:
                progress(completed, total)
            yield from batch

    if executor is None:
        yield track(
            _cache_file(file, disk_cache, skip_container_formats, detect, force, strict, mem_entries, found, record)
            for file, found in zip(files, known, strict=True)
        )
        return

    spec = (disk_cache.directory, disk_cache.max_entries)
    futures: list[Future[tuple[tuple[_Cached, ...], _Record | None]]] = [
        executor.submit(_cache_file, file, spec, skip_container_formats, detect, force, strict, mem_entries, found, record)
        for file, found in zip(files, known, strict=True)
    ]

    try:
        yield track(future.result() for future in futures)
    finally:
        for future in futures:
            future.cancel()


def _store_database(
    target: Path,
    fmt: type[FileDatabase],
    disk_cache: tuple[Path, int],
    skip_container_formats: Collection[str],
    strict: bool,
    mem_entries: int | None,
) -> Exception | None:
    '''Parse a database that is needed, and store it in the disk cache with the given directory and largest number of entries.

       Returns the error loading the database, which is raised instead
       when `strict` is True, or None. Errors storing it are logged and
       otherwise ignored, so that it is loaded directly instead. The
       caller prunes the cache once before submitting workers.'''
    try:
        database = fmt(target, skip_container_formats=skip_container_formats, mem_entries=mem_entries)
    except (FRITException, OSError, ValueError) as exc:
        if strict:
            raise

        return exc

    try:
        DiskCache(disk_cache[0], max_entries=disk_cache[1]).put(database, verify=False, used=True)
    except (FRITException, OSError, ValueError) as exc:
        _LOGGER.warning(f'Could not cache {target}: {exc}')

    return None


def _store_in_parallel(
    targets: Sequence[tuple[Path, type[FileDatabase]]],
    disk_cache: DiskCache,
    skip_container_formats: Collection[str],
    executor: Executor,
    /, *,
    strict: bool,
    mem_entries: int | None,
    advance: Callable[[int], None] | None,
) -> dict[int, Exception | None]:
    '''Parse and store databases in the disk cache in parallel with `executor`, as described for _store_database().

       Returns the errors loading them by their positions in `targets`.
       The tasks that have not started yet are cancelled if one raises.'''
    spec = (disk_cache.directory, disk_cache.max_entries)
    futures: list[Future[Exception | None]] = [
        executor.submit(_store_database, target, fmt, spec, skip_container_formats, strict, mem_entries) for target, fmt in targets
    ]

    try:
        results = {}
        for n, future in _by_position(futures, in_order=advance is None or strict):
            results[n] = future.result()
            if advance is not None:
                advance(1)
        return results
    finally:
        for future in futures:
            future.cancel()

        # An error raised from here keeps this frame alive through its traceback, and its future refers to the error, so
        # any reference to the futures left in this frame would form a reference cycle. That would keep the frames of
        # the caller alive, with the databases they have loaded, until garbage collection.
        if futures:
            del future

        futures.clear()


def _by_position[T](futures: Sequence[Future[T]], /, *, in_order: bool) -> Iterator[tuple[int, Future[T]]]:
    '''Yield `futures` with their positions, in order if `in_order` is True, otherwise as they complete.'''
    if in_order:
        yield from enumerate(futures)
        return

    positions = {future: n for n, future in enumerate(futures)}

    for future in as_completed(futures):
        yield positions[future], future


def populate_cache(
    path: Path,
    disk_cache: DiskCache,
    /, *,
    recursive: bool = True,
    formats: Sequence[str] = (),
    skip_formats: Collection[str] = (),
    skip_container_formats: Collection[str] = (),
    ignore_extensions: bool = False,
    strict: bool = False,
    force: bool = False,
    mem_entries: int | None = None,
    executor: Executor | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> CachePopulateResult:
    '''Pre-populate `disk_cache` with all recognized ROM databases under `path`.

       The disk cache is pruned first, as described for
       frit.core.dat.diskcache.DiskCache.prune(), and the broken and missing
       entries it removes are reported, along with the entries evicted to
       make space. Already up-to-date cache entries are skipped unless
       `force` is True.
       Databases in the frit DAT cache format or not on the filesystem are
       skipped. The formats found are recorded in the disk cache, and files
       that appear unchanged are not checked again, as described for
       DatabaseCollection.scan(). If `path` is a directory holding more databases that can
       be cached than `disk_cache` keeps, a warning is logged, once for
       each directory and disk cache in a process. Files that are detected as a database but cannot be loaded
       are recorded in `errors`, or cause the exception to be raised if
       `strict` is True.

       If `executor` is given, the files are checked, parsed, and stored in
       parallel as tasks of the executor. With a process pool, its worker
       processes MUST have the same formats registered, such as by loading
       the same plugins.

       If given, `progress` receives the number of input files checked
       and the total found. It is called in the scanning thread. Each
       archive counts as one input file regardless of its contents.'''
    if disk_cache.max_entries == 0:
        raise ValueError('The DAT disk cache is limited to 0 entries')

    detect: dict[str, Any] = {
        'formats': formats,
        'skip_formats': skip_formats,
        'skip_container_formats': skip_container_formats,
        'ignore_extensions': ignore_extensions,
    }
    pruned = disk_cache.prune()
    added = 0
    updated = 0
    evicted = pruned.evicted
    errors: list[ScanError] = []
    cacheable = 0

    detector = _Detector(disk_cache, skip_container_formats, detect)

    with _cache_files(
        path, recursive, disk_cache, detector, skip_container_formats, detect, executor, force=force, strict=strict,
        mem_entries=mem_entries, progress=progress,
    ) as results:
        for result in results:
            if result.error is not None:
                _LOGGER.warning(f'Could not cache {result.target} as a {result.fmt.META.name}: {result.error}')
                errors.append(ScanError(path=result.target, error=result.error))
                continue

            if result.store_error is not None:
                raise result.store_error

            if _cacheable(result.target, result.fmt):
                cacheable += 1

            if result.stored is None:
                continue

            if result.stored.updated:
                updated += 1
            else:
                added += 1

            evicted += result.stored.prune.evicted

    _warn_over_limit(path, cacheable, disk_cache)
    detector.save()

    return CachePopulateResult(
        added=added,
        updated=updated,
        evicted=evicted,
        broken=pruned.broken,
        missing=pruned.missing,
        errors=tuple(errors),
    )


__all__: Final = (
    'CachePopulateResult',
    'DatabaseCollection',
    'FilteredMatches',
    'ScanError',
    'populate_cache',
    'safe_member',
)
