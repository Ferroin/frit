# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of DATs in worker processes, and of managed databases, shared by the frontends.'''

from contextlib import nullcontext
from dataclasses import dataclass
from enum import Enum
from threading import Lock
from typing import TYPE_CHECKING

from frit.core.dat.plugin import DatabaseError, DatabaseParseError
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.lru import LRUCache
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.threads import map_parallel

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Any, Final, Self

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.plugin import DatabasePlugin, PopulateProgress
    from frit.core.dat.types import DatabaseEntry
    from frit.core.util import PathDependency

    from .dat_source import ResolvedDatSource

__all__: Final = (
    'DatSources',
    'DatabaseProblem',
    'DatabaseUnavailable',
    'database_collection',
    'load_collection',
    'load_dat_sources',
    'worker_collection',
)


@dataclass(frozen=True, slots=True, kw_only=True)
class DatSources:
    '''The DATs to match against, which worker processes load to match the ROMs they scan.

       `databases` lists the path and format ID of each DAT, in the order
       of the collection they were loaded into. `disk_cache` is the
       directory and largest number of entries of the DAT disk cache, or
       None if all DATs are loaded directly. `direct_paths` lists paths
       that bypass the cache, such as parsed managed databases.
       `entry_filter` is the filter
       of the collection, if any.'''
    databases: tuple[tuple[Path, str], ...]
    skip_container_formats: tuple[str, ...]
    mem_entries: int | None
    disk_cache: tuple[Path, int] | None
    entry_filter: EntryFilter | None = None
    direct_paths: frozenset[Path] = frozenset()


_WORKER_LOCK: Final = Lock()
_WORKER_COLLECTION: Final[dict[DatSources, tuple[tuple[PathDependency, ...], DatabaseCollection]]] = {}


def load_collection(sources: DatSources) -> DatabaseCollection:
    '''Load the DATs listed by `sources` into a new collection, in order, raising the error if any of them cannot be loaded.'''
    cache = None if sources.disk_cache is None else DiskCache(sources.disk_cache[0], max_entries=sources.disk_cache[1])
    entry_cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] | None = None if sources.mem_entries is None else LRUCache(sources.mem_entries)
    skip = sources.skip_container_formats
    targets = tuple((path, DATABASE_REGISTRY[fmt_id]) for path, fmt_id in sources.databases)
    cacheable = () if cache is None else tuple(n for n, (path, _) in enumerate(targets) if path not in sources.direct_paths)
    loaded: dict[int, FileDatabase] = {}

    if cache is not None:
        # Loading all of them at once marks them as used in a single transaction.
        cached = cache.load_cached(tuple(targets[n] for n in cacheable), mem_entries=sources.mem_entries)
        loaded.update((cacheable[i], database) for i, database in cached.items())

    for n, (path, fmt) in enumerate(targets):
        if n in loaded:
            continue

        if cache is None or path in sources.direct_paths:
            loaded[n] = fmt(path, skip_container_formats=skip, entry_cache=entry_cache, mem_entries=sources.mem_entries)
        else:
            loaded[n] = cache.load(path, fmt, skip_container_formats=skip, entry_cache=entry_cache, mem_entries=sources.mem_entries)

    return DatabaseCollection((loaded[n] for n in range(len(targets))), entry_filter=sources.entry_filter)


def load_dat_sources[Source: ResolvedDatSource](
    sources: Iterable[Source],
    load: Callable[[Source], DatabaseCollection],
    /,
    *,
    parallel: bool = False,
) -> DatabaseCollection:
    '''Load ordered DAT sources with the caller's loader, preserving database and error order.'''
    collections = map_parallel(load, sources, name='frit-db') if parallel else tuple(map(load, sources))
    return DatabaseCollection(
        (database for collection in collections for database in collection),
        errors=(error for collection in collections for error in collection.errors),
    )


def worker_collection(sources: DatSources, state: tuple[PathDependency, ...] = ()) -> DatabaseCollection:
    '''Return the collection of the DATs listed by `sources` for this process, loading it the first time it is needed.

       Only the collection last loaded is kept. It is loaded again if
       `state` differs from the one it was loaded for. A process that runs
       longer than the DATs stay the same MUST be given the files they are
       read from with their fingerprints, or it keeps using the old data.'''
    with _WORKER_LOCK:
        loaded = _WORKER_COLLECTION.get(sources)

        if loaded is not None and loaded[0] == state:
            return loaded[1]

        collection = load_collection(sources)
        _WORKER_COLLECTION.clear()
        _WORKER_COLLECTION[sources] = (state, collection)
        return collection


class DatabaseProblem(Enum):
    '''Why a managed database has no parsed data to use.'''
    NOT_FOUND = 'not found'
    '''FRIT cannot fetch the database, and no local copy of it was found.'''
    NOT_FETCHED = 'not fetched'
    '''The database has not been fetched.'''
    NOT_PARSED = 'not parsed'
    '''The files of the database could not be parsed.'''


class DatabaseUnavailable(DatabaseError):
    '''Raised by database_collection() when a managed database has no parsed data to use.

       `db_id` is the ID of the database, `problem` says why, and `failure`
       is the error from parsing the files of the database, if that was
       tried and failed. Frontends are meant to replace the message with one
       that says what to do.'''
    __slots__ = ('db_id', 'failure', 'problem')

    def __init__(self: Self, db_id: str, problem: DatabaseProblem, failure: DatabaseParseError | None = None) -> None:
        super().__init__(f'The {db_id} database is not available: {problem.value}')
        self.db_id = db_id
        self.problem = problem
        self.failure = failure

    def __reduce__(self: Self) -> tuple[type[Self], tuple[str, DatabaseProblem, DatabaseParseError | None], dict[str, object] | None]:
        return type(self), (self.db_id, self.problem, self.failure), self.__dict__ or None


def database_collection(
    plugin: DatabasePlugin[Any],
    /,
    *,
    outdated: Callable[[DatabaseParseError], None],
    incomplete: Callable[[int], None],
    progress: Callable[[], AbstractContextManager[PopulateProgress | None]] = nullcontext,
) -> DatabaseCollection:
    '''Return the parsed collection of a managed database, parsing its files first if needed.

       `progress` returns a context manager that is entered while the files
       are parsed, and yields the callback to report the progress to, or
       None. `outdated` is called with the error if none of the changed
       files could be parsed, so that the previously parsed data is used,
       and `incomplete` with the number of files that could not be parsed
       if the parsed data is incomplete. Raises DatabaseUnavailable if
       there is no parsed data to use.'''
    db_id = plugin.DB_INFO.db_id

    if not plugin.fetched and not plugin.populated:
        raise DatabaseUnavailable(db_id, DatabaseProblem.NOT_FETCHED if plugin.DB_INFO.fetchable else DatabaseProblem.NOT_FOUND)

    failure: DatabaseParseError | None = None

    if plugin.needs_update:
        try:
            with progress() as callback:
                plugin.populate(callback)
        except DatabaseParseError as exc:
            failure = exc

    collection = plugin.collection

    if collection is None:
        raise DatabaseUnavailable(db_id, DatabaseProblem.NOT_PARSED, failure)

    if failure is not None:
        outdated(failure)

    if plugin.incomplete:
        incomplete(len(plugin.parse_errors))

    return collection
