# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A disk cache of parsed ROM databases, stored as frit DAT caches.

   The cache is a directory holding `index.json` and one subdirectory for
   each cached database, holding a cache written by
   frit.dat.formats.frit_cache.write_cache(). The index is an object with
   `version` set to 0 and `entries`, a list of objects with the following
   keys:

   - `path`: The absolute path the database was loaded from. For a
     database in an archive, this is the path of the archive followed by
     the path of the member in it.
   - `format`: The ID of the format the database was loaded as.
   - `dir`: The name of the subdirectory holding the cache.
   - `modified`: When the cache was written, in seconds since the epoch.
   - `read`: When the cache was last used, in seconds since the epoch.

   A cache entry is only used if the file the database was loaded from,
   or the archive holding it, was not modified after the entry was
   written. Otherwise the entry is removed and the database is loaded
   from its file again.

   Changes to the index are written to a temporary file that then
   replaces the index. On platforms that support it, an advisory lock on
   `index.lock` keeps processes sharing a cache from overwriting each
   other's changes.'''

import json
import logging

from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, local
from typing import TYPE_CHECKING, TypedDict, cast
lazy import os
lazy import shutil
lazy import time
lazy import uuid
lazy import weakref

lazy from pathlib import Path

from frit.core.types.cache import KeyedLock
from frit.dat.formats.frit_cache import DEFAULT_MEM_ENTRIES, HEADER, INDEX, DATCache, chunk_count, chunk_name, write_cache
lazy from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator
    from typing import Final, Self

    from frit.dat.base import FileDatabase
    from frit.dat.lru import LRUCache
    from frit.dat.types import DatabaseEntry

_LOGGER: Final = logging.getLogger(__name__)

INDEX_FILE: Final = 'index.json'
'''The name of the index of a disk cache.'''

LOCK_FILE: Final = 'index.lock'
'''The name of the lock file of a disk cache.'''

_DIR_LOCKS: Final[KeyedLock[Path]] = KeyedLock()
_LEASE_LOCK: Final = Lock()
_ACTIVE_DIRS: Final[dict[Path, int]] = {}
_PENDING_DELETE: Final[set[Path]] = set()
_LOOKUP_STATE: Final = local()

DEFAULT_MAX_ENTRIES: Final = 1000
'''The default largest number of databases kept in a disk cache.'''


class _Entry(TypedDict):
    '''An entry of the index of a disk cache.'''
    path: str
    format: str
    dir: str
    modified: float
    read: float


@dataclass(kw_only=True, frozen=True, slots=True)
class CacheStats:
    '''The number of databases in a disk cache, and the total apparent size of its files in bytes.'''
    entries: int
    size: int


@dataclass(kw_only=True, frozen=True, slots=True)
class PruneResult:
    '''The number of databases removed from a disk cache, and the total apparent size of the files removed in bytes.'''
    removed: int
    freed: int
    missing: int = 0
    broken: int = 0
    evicted: int = 0


@dataclass(kw_only=True, frozen=True, slots=True)
class StoreResult:
    '''The result of storing a database in a disk cache.'''
    header: Path
    updated: bool
    prune: PruneResult


def source_file(path: Path) -> Path | None:
    '''Return the file on the filesystem that a database path refers to, or None if there is none.

       For a path into an archive, this is the archive.'''
    candidate = path.absolute()

    # The root directory always exists, so this ends there at the latest.
    while not candidate.exists():
        candidate = candidate.parent

    return candidate if candidate.is_file() else None


def _valid_entry(value: object) -> bool:
    '''Return True if a value read from an index is a valid index entry.'''
    if not isinstance(value, dict):
        return False

    strings = all(isinstance(value.get(k), str) for k in ('path', 'format', 'dir'))
    times = all(type(value.get(k)) in (int, float) for k in ('modified', 'read'))
    return strings and times


def _tree_size(path: Path) -> int:
    '''Return the total apparent size of the files in a directory tree.'''
    total = 0

    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass

    return total


def _complete(directory: Path) -> bool:
    '''Return True if a cache directory holds every file its header and index name.'''
    try:
        header = json.loads((directory / HEADER).read_bytes())
        count = chunk_count(int(header['entries']), int(header['chunk_size']))
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return False

    return (directory / INDEX).is_file() and all((directory / chunk_name(n)).is_file() for n in range(count))


def _acquire_lease(directory: Path) -> Path:
    '''Record an active in-process reader for `directory` so it is not deleted while in use.'''
    resolved = directory.resolve()

    with _LEASE_LOCK:
        _ACTIVE_DIRS[resolved] = _ACTIVE_DIRS.get(resolved, 0) + 1

    return resolved


def _release_lease(resolved: Path) -> None:
    '''Release an active in-process reader lease, deleting the directory if eviction was deferred.'''
    should_delete = False

    with _LEASE_LOCK:
        remaining = _ACTIVE_DIRS.get(resolved, 0) - 1

        if remaining > 0:
            _ACTIVE_DIRS[resolved] = remaining
        else:
            _ACTIVE_DIRS.pop(resolved, None)

            if resolved in _PENDING_DELETE:
                _PENDING_DELETE.discard(resolved)
                should_delete = True

    if should_delete:
        shutil.rmtree(resolved, ignore_errors=True)


def _delete_dir(directory: Path) -> None:
    '''Delete a cache entry directory, deferring removal while in-process readers hold a lease on it.'''
    resolved = directory.resolve()

    with _LEASE_LOCK:
        if resolved in _ACTIVE_DIRS:
            _PENDING_DELETE.add(resolved)
            return

    shutil.rmtree(directory, ignore_errors=True)


class DiskCache:
    '''A disk cache of parsed ROM databases in a directory.

       At most `max_entries` databases are kept.

       Times of use recorded by load() are kept in memory until flush() is
       called, so that loading many databases writes the index only once.'''
    __slots__ = (
        '__directory',
        '__max_entries',
        '__reads',
        '__reads_lock',
    )

    def __init__(
        self: Self,
        directory: Path,
        /, *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        if max_entries < 0:
            raise ValueError(f'The disk cache entry limit must not be negative, got {max_entries}')

        self.__directory = directory
        self.__max_entries = max_entries
        self.__reads: dict[tuple[str, str, str], float] = {}
        self.__reads_lock = Lock()

    @property
    def directory(self: Self) -> Path:
        return self.__directory

    @property
    def max_entries(self: Self) -> int:
        return self.__max_entries

    @contextmanager
    def __locked(self: Self) -> Iterator[list[_Entry]]:
        '''Lock the index and yield its entries. Changes made to the list are written back.'''
        with _DIR_LOCKS.hold(self.__directory.resolve()):
            self.__directory.mkdir(parents=True, exist_ok=True)

            with open(self.__directory / LOCK_FILE, 'a+b') as lock:
                if os.name == 'posix':
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)

                try:
                    entries = self.__read_index()
                    before = json.dumps(entries)
                    yield entries

                    if json.dumps(entries) != before:
                        self.__write_index(entries)
                finally:
                    if os.name == 'posix':
                        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def __read_index(self: Self) -> list[_Entry]:
        try:
            data = json.loads((self.__directory / INDEX_FILE).read_bytes())
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            _LOGGER.warning(f'Ignoring unreadable DAT cache index in {self.__directory}: {exc}')
            return []

        if not isinstance(data, dict) or data.get('version') != 0 or not isinstance(data.get('entries'), list):
            _LOGGER.warning(f'Ignoring invalid DAT cache index in {self.__directory}')
            return []

        return [cast('_Entry', e) for e in data['entries'] if _valid_entry(e)]

    def __write_index(self: Self, entries: list[_Entry]) -> None:
        tmp = self.__directory / f'.{INDEX_FILE}.{uuid.uuid4().hex}'
        tmp.write_text(json.dumps({'version': 0, 'entries': entries}, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.__directory / INDEX_FILE)

    def __remove(self: Self, entries: list[_Entry], remove: Collection[int]) -> PruneResult:
        '''Remove the entries at the given positions from the index list and delete their directories.'''
        freed = 0

        for n in sorted(remove, reverse=True):
            directory = self.__directory / entries.pop(n)['dir']
            freed += _tree_size(directory)
            _delete_dir(directory)

        return PruneResult(removed=len(remove), freed=freed)

    def __prune(self: Self, entries: list[_Entry], required: int) -> PruneResult:
        missing = {n for n, e in enumerate(entries) if source_file(Path(e['path'])) is None}
        broken = {n for n, e in enumerate(entries) if n not in missing and not _complete(self.__directory / e['dir'])}
        result = self.__remove(entries, missing | broken)

        excess = len(entries) + required - self.__max_entries
        evicted = 0

        if excess > 0:
            oldest = sorted(range(len(entries)), key=lambda n: entries[n]['read'])[:excess]
            extra = self.__remove(entries, oldest)
            evicted = extra.removed
            result = PruneResult(
                removed=result.removed + extra.removed,
                freed=result.freed + extra.freed,
                missing=len(missing),
                broken=len(broken),
                evicted=evicted,
            )
        else:
            result = PruneResult(
                removed=result.removed,
                freed=result.freed,
                missing=len(missing),
                broken=len(broken),
                evicted=0,
            )

        return result

    def prune(self: Self, required: int = 0) -> PruneResult:
        '''Free space in the cache for `required` new databases.

           Entries for databases whose files no longer exist are removed
           first, then entries whose cache directories are missing files.
           Then, if the remaining entries and the `required` new ones would
           exceed `max_entries`, the least recently used entries are removed
           until they would not. Files in the cache directory that no entry
           refers to are not touched. A cache directory that does not exist
           is not created.'''
        if not self.__directory.exists():
            return PruneResult(removed=0, freed=0)

        with self.__locked() as entries:
            return self.__prune(entries, required)

    def stat(self: Self) -> CacheStats:
        '''Return the number of databases in the cache and the total apparent size of the cache directory.

           A cache directory that does not exist is not created.'''
        if not self.__directory.exists():
            return CacheStats(entries=0, size=0)

        with self.__locked() as entries:
            return CacheStats(entries=len(entries), size=_tree_size(self.__directory))

    @staticmethod
    def __key(path: Path, fmt: str) -> tuple[str, str]:
        return (str(path.absolute()), fmt)

    def is_cached(self: Self, path: Path, fmt: str, /) -> bool:
        '''Return True if a valid, up-to-date cache entry exists for `path` as `fmt`.'''
        source = source_file(path)

        if source is None or not self.__directory.exists():
            return False

        key = self.__key(path, fmt)

        with self.__locked() as entries:
            for entry in entries:
                if (entry['path'], entry['format']) != key:
                    continue

                directory = self.__directory / entry['dir']
                return source.stat().st_mtime <= entry['modified'] and _complete(directory)

        return False

    def lookup(self: Self, path: Path, fmt: str, /) -> Path | None:
        '''Return the header of the cache of the database loaded from `path` as the format with ID `fmt`, or None if there is none.

           An entry for a database whose file was modified after the entry
           was written is removed, and None is returned. The time of use of
           an entry that is returned is recorded by the next flush().'''
        source = source_file(path)

        if source is None:
            return None

        key = self.__key(path, fmt)

        with self.__locked() as entries:
            for n, entry in enumerate(entries):
                if (entry['path'], entry['format']) != key:
                    continue

                directory = self.__directory / entry['dir']

                if source.stat().st_mtime > entry['modified'] or not (directory / HEADER).is_file():
                    _LOGGER.info(f'Discarding outdated DAT cache entry for {path}')
                    self.__remove(entries, (n,))
                    return None

                with self.__reads_lock:
                    self.__reads[(*key, entry['dir'])] = time.time()

                if getattr(_LOOKUP_STATE, 'acquire_lease', False):
                    _LOOKUP_STATE.leased_dir = _acquire_lease(directory)

                return directory / HEADER

        return None

    def __store(self: Self, database: FileDatabase) -> StoreResult:
        path = database.path

        if source_file(path) is None:
            raise ValueError(f'{path} is not on the filesystem')

        if self.__max_entries == 0:
            raise ValueError('The DAT disk cache is limited to 0 entries')

        key = self.__key(path, database.META.id)
        name = uuid.uuid4().hex
        directory = self.__directory / name
        started = time.time()

        try:
            header = write_cache(database, directory, source={'path': key[0], 'format': key[1]})
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

        with self.__locked() as entries:
            existing = [n for n, e in enumerate(entries) if (e['path'], e['format']) == key]
            self.__remove(entries, existing)
            prune = self.__prune(entries, 1)
            entries.append({'path': key[0], 'format': key[1], 'dir': name, 'modified': started, 'read': started})

        return StoreResult(header=header, updated=bool(existing), prune=prune)

    def put(self: Self, database: FileDatabase, /) -> StoreResult:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the store result.

           Space is freed first as described for prune(). Every entry of
           the database is read. Raises ValueError if the database cannot be
           cached.'''
        return self.__store(database)

    def store(self: Self, database: FileDatabase, /) -> Path:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the header of the cache.

           Space is freed first as described for prune(). Every entry of
           the database is read. Raises ValueError if the database cannot be
           cached.'''
        return self.__store(database).header

    def flush(self: Self) -> None:
        '''Write the times of use recorded by lookup() to the index.'''
        with self.__reads_lock:
            if not self.__reads:
                return

        with self.__locked() as entries:
            with self.__reads_lock:
                reads, self.__reads = self.__reads, {}

            for entry in entries:
                when = reads.get((entry['path'], entry['format'], entry['dir']))

                if when is not None and when > entry['read']:
                    entry['read'] = when

    def load(
        self: Self,
        path: Path,
        fmt: type[FileDatabase],
        /, *,
        skip_container_formats: Collection[str] = (),
        entry_cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] | None = None,
        mem_entries: int | None = DEFAULT_MEM_ENTRIES,
        load: Callable[..., FileDatabase] | None = None,
    ) -> FileDatabase:
        '''Load a database from `path` as `fmt`, from the cache if possible.

           On a cache miss the database is loaded from its file, by calling
           `load` (or `fmt`) with `path`, `skip_container_formats`,
           `entry_cache`, and `mem_entries`, and a cache of it is written.
           A database loaded from the cache keeps at most `mem_entries`
           chunks of entries in memory, as described for
           frit.dat.formats.frit_cache.DATCache. Databases in the
           frit DAT cache format, and databases that are not on the
           filesystem, are loaded directly and never cached. Failures to
           use or write the cache are logged and otherwise ignored.'''
        loader = fmt if load is None else load

        if issubclass(fmt, DATCache) or source_file(path) is None:
            return loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)

        _LOOKUP_STATE.acquire_lease = True
        _LOOKUP_STATE.leased_dir = None

        try:
            header = self.lookup(path, fmt.META.id)
        except OSError as exc:
            _LOGGER.warning(f'Could not read the DAT cache in {self.__directory}: {exc}')
            header = None
        finally:
            _LOOKUP_STATE.acquire_lease = False
            lease_dir: Path | None = _LOOKUP_STATE.leased_dir
            _LOOKUP_STATE.leased_dir = None

        if header is not None:
            attached = False

            try:
                dat = DATCache(header, mem_entries=mem_entries)

                if lease_dir is not None:
                    weakref.finalize(dat, _release_lease, lease_dir)
                    attached = True

                return dat
            except (FRITException, OSError, ValueError) as exc:
                _LOGGER.warning(f'Could not load the cached copy of {path}, loading it directly: {exc}')
            finally:
                if lease_dir is not None and not attached:
                    _release_lease(lease_dir)

        database = loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)

        try:
            self.store(database)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.warning(f'Could not cache {path}: {exc}')

        return database


__all__: Final = (
    'DEFAULT_MAX_ENTRIES',
    'INDEX_FILE',
    'LOCK_FILE',
    'CacheStats',
    'DiskCache',
    'PruneResult',
    'StoreResult',
    'source_file',
)
