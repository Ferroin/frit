# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A disk cache of parsed ROM databases, stored as frit DAT caches.

   The cache is a directory holding `index.sqlite3` and one subdirectory
   for each cached database, holding a cache written by
   frit.core.dat.formats.frit_cache.write_cache(). The index is an SQLite
   database with `user_version` set to 1 and the following tables. Paths
   are stored as UTF-8 blobs, in which lone surrogates are allowed.

   - `entry` has one row for each cached database:
     - `path`: The absolute path the database was loaded from. For a
       database in an archive, this is the path of the archive followed by
       the path of the member in it.
     - `format`: The ID of the format the database was loaded as.
     - `mark`: 2 if the database was used since frit.core.sqlite.clock_scan()
       last came to the row, and 1 otherwise.
     - `source`: The absolute path of the file the database was loaded
       from, or of the archive holding it.
     - `directory`: The name of the subdirectory holding the cache.
     - `source_mtime`: The modification time of `source` in nanoseconds
       since the epoch, as reported by the filesystem when the cache was
       written.
     - `format_revision`: Revision of the parsed data for the source format.
     - `dependencies`: The other files the database was read from, as given
       by frit.core.dat.base.FileDatabase.dependencies, as a JSON array of
       pairs of the absolute path of the file and its state when it was
       read: an array of the absolute path of the nearest existing path
       among the file and its ancestors, and its mode, size in bytes, and
       modification time in nanoseconds since the epoch, as given by
       frit.core.util.path_fingerprint(), or null if no such path existed.
   - `detection` has the formats found in the files that databases were
     loaded from, with one row for each `source`:
     - `key`: The detection options and format implementations the formats
       were found with.
     - `state`: A JSON array of the mode of the file, its size in bytes, and
       its modification time in nanoseconds since the epoch.
     - `found`: The databases found in the file, as a JSON array of pairs of
       the name of the archive member, or an empty string for the file
       itself, and the ID of its format.

     A row is only kept while an entry has the same `source`.
   - `pending` has the names of subdirectories that no entry uses any more,
     but that could not be deleted yet, as they were being read.
   - `state` has the `position` and `end` of clock_scan().

   A cache entry is only used while the modification time that the
   filesystem reports for the file the database was loaded from, or the
   archive holding it, is the one recorded in `source_mtime`, and the
   state of each of its `dependencies` is the one recorded for it.
   Otherwise the entry is removed and the database is loaded from its file
   again. The same applies if the parsed data revision has changed. Device
   and inode numbers are not recorded, as they may change when a
   filesystem is mounted again.
   Comparing the recorded time instead of the time the entry was written
   keeps clock differences and lagging timestamps from hiding changes,
   but changes that leave the modification time as it was are not
   detected. These are rewrites within the timestamp granularity of the
   filesystem, such as 2 seconds on FAT, or a clock tick of the kernel on
   systems that set timestamps at that granularity, and rewrites whose
   modification time is restored afterwards, such as by copying tools
   that preserve it. The modification time recorded is the one the file
   had before the metadata of the database was read. A change to the
   file or its dependencies that is made before the entry is written,
   including one that replaces the file while keeping its modification
   time, keeps the entry from being written.

   Looking up entries does not write to the index, unless an entry is
   outdated or not marked as used yet. Everything that writes to the index
   holds an advisory lock on `index.lock`, and changes it in a
   transaction. A damaged index is treated as empty, and is replaced by
   the next write.

   Each process reading the cache records the subdirectories that the
   databases it opened with load() or load_cached() are read from in a
   lease in the `readers` subdirectory, which it keeps locked while it
   runs, for as long as any of those databases exists. A subdirectory is
   only deleted while no lease that is held names it, and while the lock
   file next to it, named after it with `.lock` appended, can be taken
   exclusively. As lookups do not hold the lock of the index, the order of
   the steps keeps a subdirectory from being deleted while it is read:

   - A reader finds the entry, adds its subdirectory to the lease of the
     process, and then looks the entry up again. It only reads the
     subdirectory if the entry still names it, and otherwise starts again.
   - Removing an entry deletes its row and adds its subdirectory to
     `pending`, commits this, then reads the leases, and only then deletes
     the subdirectory, holding the lock of the index all the time.

   If the reader still finds the entry, it had not been removed yet, so
   whoever removes it afterwards finds the subdirectory in the lease. A
   lease is created while holding the lock of the index, so that it cannot
   be taken for one that a stopped process left behind before it is
   locked. Subdirectories that are still being read stay in `pending`, and
   are deleted by a later write once they are not.'''

import logging
import re

from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, RLock
from typing import TYPE_CHECKING, cast
lazy import json
lazy import os
lazy import shutil
lazy import sqlite3
lazy import uuid

lazy from collections import defaultdict
lazy from contextlib import closing, suppress
lazy from pathlib import Path

from frit.core.dat.formats.frit_cache import DEFAULT_MEM_ENTRIES, HEADER, INDEX, DATCache, write_cache
from frit.core.types.cache import KeyedLock
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.base import FileDatabase, SourceChanged
lazy from frit.core.filelock import FileLock
lazy from frit.core.sqlite import clock_scan, connect
lazy from frit.core.util import path_fingerprint

lazy from ..util import read_shared_bytes, replace_file

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from typing import Any, Final, Self

    from frit.core.dat.lru import LRUCache
    from frit.core.dat.types import DatabaseEntry
    from frit.core.util import PathDependency, PathFingerprint

_LOGGER: Final = logging.getLogger(__name__)

# Libretro RDB caches written before revision 1 may substitute a missing name or ROM name.
# Libretro RDB caches written before revision 2 lack the libretro IDs based on serial numbers.
# RetroAchievements snapshots cached before revision 1 did not track their chunk files.
# ClrMamePro and DOSCenter caches written before revision 1 lack the nested blocks of headers and entries.
# ClrMamePro revision 2 and FDAT, Logiqx XML, and MAME listxml revision 1 exclude disks from the unsized flag.
# ClrMamePro revision 3 and Logiqx XML revision 2 read placeholders as files without a size and hashes.
_FORMAT_REVISIONS: Final = frozendict({
    'clrmamepro-txt': 3,
    'doscenter': 1,
    'fdat': 1,
    'frit-ra-json': 1,
    'libretro-rdb': 2,
    'logiqx-xml': 2,
    'mame-listxml': 1,
})

_SCHEMA_VERSION: Final = 1
_SCHEMA: Final = (
    # A row with any other mark would never be removed by clock_scan(). An id is never used twice, as a new row could otherwise
    # get one that is part of the current round.
    '''CREATE TABLE entry (
        id INTEGER PRIMARY KEY AUTOINCREMENT, path BLOB NOT NULL, format TEXT NOT NULL, mark INTEGER NOT NULL CHECK (mark IN (1, 2)),
        source BLOB NOT NULL, directory TEXT NOT NULL, source_mtime INTEGER NOT NULL, format_revision INTEGER NOT NULL,
        dependencies TEXT NOT NULL, UNIQUE (path, format)
    )''',
    'CREATE INDEX entry_source ON entry (source)',
    '''CREATE TABLE detection (
        source BLOB PRIMARY KEY, key TEXT NOT NULL, state TEXT NOT NULL, found TEXT NOT NULL
    ) WITHOUT ROWID''',
    'CREATE TABLE pending (directory TEXT PRIMARY KEY) WITHOUT ROWID',
    'CREATE TABLE state (name TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID',
)
_SELECT_ENTRY: Final = '''
    SELECT id, path, format, mark, directory, source_mtime, format_revision, dependencies FROM entry WHERE path = ? AND format = ?
'''
_SELECT_ENTRIES: Final = '''
    SELECT id, path, format, mark, directory, source_mtime, format_revision, dependencies FROM entry ORDER BY id
'''

# How many entries clock_scan() looks at in one step.
_SCAN_ROWS: Final = 64
# How many rounds of clock_scan() may start without finding an entry to remove. Both the rest of the last round and the
# whole of the next one can only clear marks, so more than this mean that the rows are damaged.
_MAX_ROUNDS: Final = 3

# The names that delete_old_cache() looks for.
_OLD_INDEX_FILE: Final = 'index.json'
_OLD_DETECTION_FILE: Final = '.detection.json'
_OLD_DIRECTORY: Final = re.compile('[0-9a-f]{32}')

INDEX_FILE: Final = 'index.sqlite3'
'''The name of the index of a disk cache.'''

LOCK_FILE: Final = 'index.lock'
'''The name of the lock file of a disk cache.'''

DIR_LOCK_SUFFIX: Final = '.lock'
'''The suffix added to the name of a cache subdirectory to name its lock file.'''

# The subdirectory holding the leases of the processes reading the cache, and the names of the files in it.
_LEASE_DIR: Final = 'readers'
_LEASE_FILE: Final = re.compile(r'([0-9a-f]{32})\.(?:lock|json(?:\.[0-9a-f]{32}\.tmp)?)')

_DIR_LOCKS: Final[KeyedLock[Path]] = KeyedLock()

DEFAULT_MAX_ENTRIES: Final = 1000
'''The default largest number of databases kept in a disk cache.'''


type _State = list[str | int] | None


@dataclass(kw_only=True, frozen=True, slots=True)
class _Entry:
    '''An entry of the index of a disk cache, with the values described for the `entry` table.'''
    id: int
    path: str
    format: str
    mark: int
    directory: str
    source_mtime: int
    format_revision: int
    dependencies: tuple[tuple[str, _State], ...]

    @property
    def key(self: Self) -> tuple[str, str]:
        '''The path and format, which identify the database.'''
        return self.path, self.format


class _DamagedIndex(FRITException, OSError):
    '''The index of a disk cache is damaged. This is an OSError, so that callers treat it like an index that cannot be read.'''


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


def _state(fingerprint: PathFingerprint) -> _State:
    '''Return the state of a file recorded for a dependency in an index, from its fingerprint.'''
    if fingerprint is None:
        return None

    path, _, _, mode, size, mtime = fingerprint
    return [str(path.absolute()), mode, size, mtime]


def _encode_path(path: str) -> bytes:
    '''Encode a path for the index, as a path can have lone surrogates, which a TEXT value cannot hold.'''
    return path.encode('utf-8', 'surrogatepass')


def _text_factory(value: bytes) -> str:
    '''Read TEXT values without raising an error for invalid ones, so that the checks of the values find them.'''
    return value.decode('utf-8', 'surrogateescape')


def _dump(value: object) -> str:
    return json.dumps(value, separators=(',', ':'))


def _absolute(value: object) -> str:
    '''Return a value read from an index if it is an absolute path, and raise ValueError otherwise.'''
    if not isinstance(value, str) or '\0' in value or not Path(value).is_absolute():
        raise ValueError('Invalid path in the DAT cache index')

    return value


def _integers(value: object, count: int) -> list[int]:
    '''Return a value read from an index if it is a list of `count` integers, and raise ValueError otherwise.'''
    if not isinstance(value, list) or len(value) != count or any(type(x) is not int for x in value):
        raise ValueError('Invalid numbers in the DAT cache index')

    return value


def _decode_dependency(value: object) -> tuple[str, _State]:
    '''Return a dependency read from an index. Only absolute paths are accepted, as the paths are looked up when the entry is checked.'''
    path, state = cast('list[object]', value)

    if state is None:
        return _absolute(path), None

    nearest, *numbers = cast('list[object]', state)
    return _absolute(path), [_absolute(nearest), *_integers(numbers, 3)]


# What decoding a damaged value can raise. RuntimeError includes the RecursionError of deeply nested JSON.
_INVALID: Final = (AttributeError, RuntimeError, TypeError, ValueError)


def _decode_entry(row: Sequence[Any]) -> _Entry | None:
    '''Return the entry in a row read with _SELECT_ENTRY, or None if it is invalid.'''
    row_id, path, fmt, mark, directory, source_mtime, format_revision, dependencies = row

    try:
        # The directory is deleted when the entry is removed, so names that lead out of the cache are rejected.
        if not isinstance(fmt, str) or not _valid_dir_name(directory):
            return None

        mark, source_mtime, format_revision = _integers([mark, source_mtime, format_revision], 3)
        return _Entry(
            id=row_id, path=_absolute(path.decode('utf-8', 'surrogatepass')), format=fmt, mark=mark, directory=directory,
            source_mtime=source_mtime, format_revision=format_revision,
            dependencies=tuple(map(_decode_dependency, json.loads(dependencies))),
        )
    except _INVALID:
        return None


def _decode_detection(state: str, found: str) -> list[object] | None:
    '''Return a pair of the state of a file and the databases found in it from an index, or None if they are invalid.

       The member names and format IDs are checked when the result is used.'''
    try:
        databases = json.loads(found)

        if not isinstance(databases, list) or not all(
            isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in databases
        ):
            return None

        return [_integers(json.loads(state), 3), databases]
    except _INVALID:
        return None


def _check_unchanged(database: FileDatabase) -> None:
    '''Raise SourceChanged unless the files a database was read from still have the fingerprints recorded when they were read.'''
    if path_fingerprint(database.path) != database.source_fingerprint:
        raise SourceChanged(f'{database.path} has changed since the {database.META.name} was loaded from it')

    for path, fingerprint in database.dependencies:
        if path_fingerprint(path) != fingerprint:
            raise SourceChanged(f'{path} has changed since the entries of {database.path} were read from it')


def _current(entry: _Entry, source: Path) -> bool:
    '''Return whether an entry reflects the current source file, the files it depends on, and parser revision.'''
    return (
        source.stat().st_mtime_ns == entry.source_mtime
        and entry.format_revision == _FORMAT_REVISIONS.get(entry.format, 0)
        and all(_state(path_fingerprint(Path(path))) == state for path, state in entry.dependencies)
    )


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
    '''Return True if a cache directory holds both its match index and a header recording its entries.'''
    try:
        header = json.loads(read_shared_bytes(directory / HEADER))
    except (OSError, ValueError):
        return False

    return (
        isinstance(header, dict) and type(header.get('entries')) is int and type(header.get('chunk_size')) is int
        and (directory / INDEX).is_file()
    )


@contextmanager
def _index_lock(cache: Path, /) -> Iterator[None]:
    '''Hold the lock of the index of the disk cache in `cache`, whose directory MUST exist.

       It MUST be taken before the locks of the leases of this process.'''
    with _DIR_LOCKS.hold(cache.resolve()), FileLock(cache / LOCK_FILE):
        yield


class _Lease:
    '''The record of the cache directories that this process reads, kept for the other users of a disk cache.

       Each process reading a disk cache has one lease in its `readers`
       subdirectory while it reads any of its cache directories, named with
       a random hexadecimal string. The process holds an exclusive lock on
       the `.lock` file of its lease, and the `.json` file of the lease
       holds an object with `dirs`, the sorted names of the cache
       directories that databases opened by the process are read from. A
       process therefore keeps one file open for each disk cache it reads,
       however many databases it opens from it.

       A lease is created only while the lock of the index is held, so that
       no other user of the cache finds it before it is locked, and takes
       it for one that was left behind. Its `.json` file is replaced before
       readers are handed out. Directories are removed from it when their
       last reader is released, and the lease is deleted once it names no
       directories. Neither this nor adding directories needs the lock of
       the index. A directory that is added may already have been removed
       from the index, so its entry MUST be looked up again afterwards.

       Leases are kept per process, so that a child created by fork()
       creates its own instead of writing to that of its parent. A lease
       left behind by a process that did not exit cleanly, or whose files
       could not be deleted, protects nothing once its lock is no longer
       held, and is deleted the next time a cache directory is.
       Instances are safe for concurrent use.'''
    __slots__ = (
        '__closed',
        '__counts',
        '__directory',
        '__key',
        '__lock',
        '__mutex',
        '__name',
    )

    # The lease of each process for each cache directory, by process ID and resolved cache directory.
    __LEASES: Final[dict[tuple[int, Path], _Lease]] = {}
    # Re-entrant because a finalizer that releases the last reader of a lease removes it, and garbage collection can run
    # finalizers in a thread that already holds this lock.
    __LEASES_LOCK: Final = RLock()

    def __init__(self: Self, cache: Path, key: tuple[int, Path], /) -> None:
        directory = cache / _LEASE_DIR
        directory.mkdir(exist_ok=True)
        name = uuid.uuid4().hex
        lock = FileLock(directory / f'{name}.lock')
        lock.acquire()
        self.__directory = directory
        self.__key = key
        self.__name = name
        self.__lock = lock
        self.__counts: dict[str, int] = {}
        # Re-entrant because readers are released by finalizers, which may run in any thread during garbage collection.
        self.__mutex = RLock()
        self.__closed = False

        try:
            self.__write()
        except BaseException:
            self.__delete()
            raise

    @staticmethod
    def __cache_key(cache: Path, /) -> tuple[int, Path]:
        return (os.getpid(), cache.resolve())

    @classmethod
    def acquire(cls: type[_Lease], cache: Path, names: Sequence[str], /) -> tuple[_SharedReader, ...]:
        '''Record that the cache directories `names` of the disk cache in `cache` are read, returning a reader for each.

           The caller MUST NOT hold the lock of the index, as this takes it
           if the process has no lease yet. The directories are only
           protected if their entries are still in the index after this has
           returned. Raises OSError if the lease cannot be written, in which
           case nothing is recorded.'''
        if not names:
            return ()

        key = cls.__cache_key(cache)

        while True:
            with cls.__LEASES_LOCK:
                lease = cls.__LEASES.get(key)

            if lease is None:
                with _index_lock(cache):
                    # Another thread may have created the lease while this one waited for the lock.
                    with cls.__LEASES_LOCK:
                        lease = cls.__LEASES.get(key)

                    if lease is None:
                        lease = cls(cache, key)

                        with cls.__LEASES_LOCK:
                            cls.__LEASES[key] = lease

            readers = lease.__add(names)

            # A lease that was deleted after its last reader was released is replaced.
            if readers is not None:
                return readers

    @classmethod
    def held(cls: type[_Lease], cache: Path, name: str, /) -> int:
        '''Return the number of readers in this process of the cache directory `name` of the disk cache in `cache`.'''
        with cls.__LEASES_LOCK:
            lease = cls.__LEASES.get(cls.__cache_key(cache))

        if lease is None:
            return 0

        with lease.__mutex:
            return lease.__counts.get(name, 0)

    def __add(self: Self, names: Sequence[str], /) -> tuple[_SharedReader, ...] | None:
        '''Add readers of the directories `names`, returning None if the lease has been deleted.'''
        with self.__mutex:
            if self.__closed:
                return None

            counts = self.__counts
            before = counts.copy()

            for name in names:
                counts[name] = counts.get(name, 0) + 1

            if counts.keys() != before.keys():
                try:
                    self.__write()
                except BaseException:
                    counts.clear()
                    counts.update(before)

                    if not counts:
                        self.__close()

                    raise

        return tuple(_SharedReader(self, name) for name in names)

    def _release(self: Self, name: str, /) -> None:
        '''Release one reader of the cache directory `name`, removing it from the lease if it was the last.'''
        with self.__mutex:
            count = self.__counts.get(name, 0)

            if count > 1:
                self.__counts[name] = count - 1
                return

            self.__counts.pop(name, None)

            if self.__closed:
                return

            if not self.__counts:
                self.__close()
                return

            try:
                self.__write()
            except OSError as exc:
                _LOGGER.warning(f'Could not update the DAT cache reader lease in {self.__directory}: {exc}')

    def __write(self: Self) -> None:
        '''Atomically replace the `.json` file of the lease with the directories being read. The caller MUST hold __mutex.'''
        data = json.dumps({'dirs': sorted(self.__counts)}, separators=(',', ':'))
        tmp = self.__directory / f'{self.__name}.json.{uuid.uuid4().hex}.tmp'

        try:
            tmp.write_text(data, encoding='utf-8')
            replace_file(tmp, self.__directory / f'{self.__name}.json')
        finally:
            tmp.unlink(missing_ok=True)

    def __close(self: Self) -> None:
        '''Stop using the lease and delete it. The caller MUST hold __mutex.'''
        self.__closed = True

        # Only a lease that is not closed is ever registered, so the one registered for the key is this one.
        with self.__LEASES_LOCK:
            self.__LEASES.pop(self.__key, None)

        self.__delete()

    def __delete(self: Self) -> None:
        '''Delete the files of the lease, which stops protecting the directories in it.

           The lock is always released, so that a lease whose files cannot
           be deleted is treated as stale by other users of the cache.'''
        try:
            (self.__directory / f'{self.__name}.json').unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.debug(f'Could not delete the DAT cache reader lease {self.__name} in {self.__directory}: {exc}')

        # The lock is released before its file is deleted, as Windows does not delete files that are open.
        self.__lock.release()

        try:
            (self.__directory / f'{self.__name}.lock').unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.debug(f'Could not delete the DAT cache reader lease {self.__name} in {self.__directory}: {exc}')


class _SharedReader:
    '''One reader of a cache directory, recorded in the lease of the process as described for _Lease.

       release() MAY be called more than once, and only the first call
       has any effect. Instances are safe for concurrent use.'''
    __slots__ = (
        '__lease',
        '__name',
        '__released',
    )

    def __init__(self: Self, lease: _Lease, name: str, /) -> None:
        self.__lease = lease
        self.__name = name
        self.__released = Lock()

    def release(self: Self) -> None:
        '''Stop reading the directory, removing it from the lease if no other reader in the process reads it.'''
        if self.__released.acquire(blocking=False):
            self.__lease._release(self.__name)


def _leased(cache: Path) -> frozenset[str] | None:
    '''Return the names of the cache directories recorded in the leases of the readers of the disk cache in `cache`.

       Leases whose lock is not held are deleted, along with files of
       leases that have no lock file. Returns None if a lease that is held
       cannot be read, in which case every directory MUST be treated as
       being read. The caller MUST hold the lock of the index.'''
    directory = cache / _LEASE_DIR

    try:
        listing = os.listdir(directory)
    except FileNotFoundError:
        return frozenset()
    except OSError as exc:
        _LOGGER.warning(f'Could not read the DAT cache reader leases in {directory}: {exc}')
        return None

    files: defaultdict[str, list[str]] = defaultdict(list)

    for file in listing:
        if match := _LEASE_FILE.fullmatch(file):
            files[match[1]].append(file)

    used: set[str] = set()

    for name, owned in sorted(files.items()):
        lock_path = directory / f'{name}.lock'

        if lock_path.exists():
            probe = FileLock(lock_path)

            if not probe.acquire(blocking=False):
                try:
                    data = json.loads(read_shared_bytes(directory / f'{name}.json'))
                except FileNotFoundError:
                    # The lease is being deleted by its process as it exits.
                    continue
                except (OSError, ValueError) as exc:
                    _LOGGER.warning(f'Could not read the DAT cache reader lease {name} in {directory}: {exc}')
                    return None

                dirs = data.get('dirs') if isinstance(data, dict) else None

                if not isinstance(dirs, list):
                    _LOGGER.warning(f'Ignoring the cache directories of the invalid DAT cache reader lease {name} in {directory}')
                    return None

                used.update(cast('str', d) for d in dirs if _valid_dir_name(d))
                continue

            probe.release()

        # The process holding the lease is gone, so nothing protects the directories in it any longer.
        try:
            for file in sorted(owned, key=lambda f: f.endswith('.lock')):
                (directory / file).unlink(missing_ok=True)
        except OSError as exc:
            _LOGGER.debug(f'Could not delete the stale DAT cache reader lease {name} in {directory}: {exc}')

    return frozenset(used)


class _InUse:
    '''The cache directories of a disk cache that are being read, as found while the index is locked.

       The leases of other processes are read the first time a directory
       is checked, and the lease of this process is checked every time.
       Other processes can add directories to their leases at any time, but
       only read those that an entry still names afterwards. An instance
       MUST therefore only be asked about directories that no entry named
       any more when it was created, and MUST only be used by the thread
       holding the lock of the index.'''
    __slots__ = (
        '__cache',
        '__leased',
        '__scanned',
    )

    def __init__(self: Self, cache: Path, /) -> None:
        self.__cache = cache
        self.__leased: frozenset[str] | None = frozenset()
        self.__scanned = False

    def __contains__(self: Self, name: str, /) -> bool:
        if _Lease.held(self.__cache, name):
            return True

        if not self.__scanned:
            self.__leased = _leased(self.__cache)
            self.__scanned = True

        return self.__leased is None or name in self.__leased


def _release(readers: Iterable[_SharedReader | None]) -> None:
    '''Release the shared locks on cache directories that were taken, ignoring those that were not.'''
    for reader in readers:
        if reader is not None:
            reader.release()


def _lock_path(directory: Path) -> Path:
    '''Return the path of the lock file of a cache directory, which is next to it.'''
    return directory.with_name(f'{directory.name}{DIR_LOCK_SUFFIX}')


def _valid_dir_name(value: object) -> bool:
    '''Return True if a value read from an index names a directory directly in the cache directory.'''
    return isinstance(value, str) and value not in ('', '.', '..') and Path(value).name == value


def _delete_dir(directory: Path, in_use: _InUse) -> bool:
    '''Delete a cache directory and its lock file, unless it is being read, returning whether it was deleted.

       A directory is being read if it is in `in_use`, or if the lock file
       next to it is held, which older versions of frit did for each
       reader instead of using leases. The caller MUST hold the lock of the
       index, and MUST have committed the removal of the entry that named
       the directory before creating `in_use`.'''
    if directory.name in in_use:
        return False

    lock = FileLock(_lock_path(directory))

    if not lock.acquire(blocking=False):
        return False

    try:
        shutil.rmtree(directory, ignore_errors=True)
    finally:
        lock.release()

    if directory.exists():
        return False

    _lock_path(directory).unlink(missing_ok=True)
    return True


@contextmanager
def _index_errors() -> Iterator[None]:
    '''Raise errors of SQLite as OSError, or as _DamagedIndex if they mean that the index is damaged.

       The statements are fixed, so SQLITE_ERROR means that the tables are
       not the expected ones.'''
    try:
        yield
    except sqlite3.Error as exc:
        # The low byte of an extended error code is the primary one. Errors that do not come from SQLite have none.
        code = getattr(exc, 'sqlite_errorcode', 0) & 0xFF
        damaged = code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR)
        raise (_DamagedIndex if damaged else OSError)(str(exc)) from exc


class _Index:
    '''The index of a disk cache, used through a connection that the caller opens and closes.

       Methods that change the index MUST be called in a transaction and
       with the lock of the index held. Instances MUST only be used by a
       single thread.'''
    __slots__ = (
        '__db',
        '__directory',
        '__removed',
    )

    def __init__(self: Self, db: sqlite3.Connection, directory: Path, /) -> None:
        db.text_factory = _text_factory
        self.__db = db
        self.__directory = directory
        # The encoded paths of the source files of the entries removed since the last commit.
        self.__removed: set[object] = set()

    def exists(self: Self) -> bool:
        '''Return whether the database has the tables of an index, or False if it is empty.

           Raises _DamagedIndex if it has other tables.'''
        version, = self.__db.execute('PRAGMA user_version').fetchone()

        if version == _SCHEMA_VERSION:
            return True

        if version != 0 or self.__db.execute('SELECT count(*) FROM sqlite_master').fetchone()[0]:
            raise _DamagedIndex(f'Unsupported schema version {version}')

        return False

    def begin(self: Self) -> None:
        '''Start a transaction, creating the tables if the database is empty.'''
        self.__db.execute('BEGIN IMMEDIATE').close()

        if not self.exists():
            for statement in _SCHEMA:
                self.__db.execute(statement).close()

            self.__db.execute(f'PRAGMA user_version = {_SCHEMA_VERSION:d}').close()

    def commit(self: Self) -> bool:
        '''Commit the transaction, and return whether it removed entries, whose directories delete_pending() can then delete.'''
        for source in self.__removed:
            self.__db.execute(
                'DELETE FROM detection WHERE source = ? AND NOT EXISTS (SELECT 1 FROM entry WHERE entry.source = detection.source)',
                (source,),
            ).close()

        self.__db.execute('COMMIT').close()
        removed = bool(self.__removed)
        self.__removed.clear()
        return removed

    def delete_pending(self: Self) -> None:
        '''Delete the pending directories that are not being read. They MUST have been committed as pending.'''
        in_use = _InUse(self.__directory)

        for name, in self.__db.execute('SELECT directory FROM pending').fetchall():
            if not _valid_dir_name(name) or _delete_dir(self.__directory / name, in_use):
                self.__db.execute('DELETE FROM pending WHERE directory = ?', (name,)).close()

    def count(self: Self) -> int:
        return cast('int', self.__db.execute('SELECT count(*) FROM entry').fetchone()[0])

    def entries(self: Self) -> list[tuple[int, _Entry | None]]:
        '''Return all entries with their IDs, with None for invalid ones.'''
        return [(row[0], _decode_entry(row)) for row in self.__db.execute(_SELECT_ENTRIES).fetchall()]

    def find(self: Self, path: str, fmt: str, /) -> _Entry | None:
        '''Return the entry for a database, or None if there is no valid one.'''
        # All rows are fetched, as the database would otherwise stay locked until the cursor is deleted.
        rows = self.__db.execute(_SELECT_ENTRY, (_encode_path(path), fmt)).fetchall()
        return _decode_entry(rows[0]) if rows else None

    def names(self: Self, entry: _Entry, /) -> bool:
        '''Return whether an entry that was found before is still in the index with the same directory.'''
        found = self.find(*entry.key)
        return found is not None and found.directory == entry.directory

    def mark(self: Self, entries: Iterable[_Entry], /) -> None:
        '''Mark entries as used, unless they were removed or replaced.'''
        self.__db.executemany(
            'UPDATE entry SET mark = 2 WHERE id = ? AND directory = ? AND mark != 2', ((e.id, e.directory) for e in entries),
        ).close()

    def add(
        self: Self, path: str, fmt: str, /, *, used: bool, source: Path, directory: str, source_mtime: int,
        dependencies: Iterable[PathDependency],
    ) -> None:
        '''Add an entry. There MUST NOT be one for the same database.'''
        states = [(str(file.absolute()), _state(fingerprint)) for file, fingerprint in dependencies]
        self.__db.execute(
            '''INSERT INTO entry (path, format, mark, source, directory, source_mtime, format_revision, dependencies)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            (
                _encode_path(path), fmt, 2 if used else 1, _encode_path(str(source)), directory, source_mtime,
                _FORMAT_REVISIONS.get(fmt, 0), _dump(states),
            ),
        ).close()

    def remove(self: Self, entry_id: int, /) -> int:
        '''Remove an entry, adding its directory to the pending ones, and return the size of the files in the directory.'''
        (source, name), = self.__db.execute('DELETE FROM entry WHERE id = ? RETURNING source, directory', (entry_id,)).fetchall()
        self.__removed.add(source)

        if not _valid_dir_name(name):
            return 0

        self.__db.execute('INSERT OR IGNORE INTO pending (directory) VALUES (?)', (name,)).close()
        return _tree_size(self.__directory / name)

    def replace(self: Self, path: str, fmt: str, /) -> bool:
        '''Remove the entry for a database that is about to be added, even if it is invalid, and return whether there was one.'''
        rows = self.__db.execute('SELECT id FROM entry WHERE path = ? AND format = ?', (_encode_path(path), fmt)).fetchall()

        for entry_id, in rows:
            self.remove(entry_id)

        return bool(rows)

    def evict(self: Self, required: int, max_entries: int, /) -> tuple[int, int]:
        '''Remove entries that were not used lately if there would be more than `max_entries` after adding `required` ones.

           This leaves no more than 95% of the limit, rounded up, so that
           not every new entry has to remove another one. Returns the
           number of entries removed and the size of their files.'''
        count = self.count()

        if count + required <= max_entries:
            return 0, 0

        excess = count - max(min(max_entries - required, (max_entries * 95 + 99) // 100), 0)
        removed = freed = rounds = 0
        state = dict(self.__db.execute('SELECT name, value FROM state').fetchall())
        position, end = state.get('position', 0), state.get('end', 0)

        while removed < excess and rounds < _MAX_ROUNDS:
            scan = clock_scan(self.__db, 'entry', position=position, end=end, limit=_SCAN_ROWS, max_remove=excess - removed)
            position, end = scan.position, scan.end
            freed += sum(map(self.remove, scan.remove))
            removed += len(scan.remove)
            rounds = 0 if scan.remove else rounds + (scan.looked_at == 0)

        self.__db.executemany('INSERT OR REPLACE INTO state (name, value) VALUES (?, ?)', (('position', position), ('end', end))).close()
        return removed, freed

    def detection(self: Self, source: str, /) -> tuple[str, str, str] | None:
        '''Return the encoded detection result for a file, as the values of its row other than its path.'''
        rows = self.__db.execute('SELECT key, state, found FROM detection WHERE source = ?', (_encode_path(source),)).fetchall()
        return cast('tuple[str, str, str]', rows[0]) if rows else None

    def has_source(self: Self, source: str, /) -> bool:
        '''Return whether an entry is for a database from the given file.'''
        return bool(self.__db.execute('SELECT EXISTS (SELECT 1 FROM entry WHERE source = ?)', (_encode_path(source),)).fetchone()[0])

    def record_detection(self: Self, source: str, values: tuple[str, str, str], /) -> None:
        '''Record a detection result, given as detection() returns it, unless there is no entry for a database from the file.'''
        self.__db.execute(
            '''INSERT OR REPLACE INTO detection (source, key, state, found)
                SELECT ?1, ?2, ?3, ?4 WHERE EXISTS (SELECT 1 FROM entry WHERE source = ?1)''',
            (_encode_path(source), *values),
        ).close()


class DiskCache:
    '''A disk cache of parsed ROM databases in a directory.

       At most `max_entries` databases are kept. Instances are safe for
       concurrent use, and any number of them can use the same directory.'''
    __slots__ = (
        '__directory',
        '__max_entries',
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

    @property
    def directory(self: Self) -> Path:
        return self.__directory

    @property
    def max_entries(self: Self) -> int:
        return self.__max_entries

    @contextmanager
    def __reading(self: Self) -> Iterator[_Index | None]:
        '''Open the index to read it, without taking its lock, or yield None if there is none.

           Each statement reads the current state of the index. Raises
           OSError if it cannot be read.'''
        path = self.__directory / INDEX_FILE

        if not path.is_file():
            yield None
            return

        with _index_errors():
            # The database is not created, as this does not hold the lock of the index.
            try:
                opened = connect(path, read_only=True, isolation_level=None, create=False)
            except sqlite3.OperationalError:
                # A damaged index may have been deleted since the check.
                if path.is_file():
                    raise

                opened = None

            if opened is None:
                yield None
                return

            with closing(opened) as db:
                index = _Index(db, self.__directory)
                yield index if index.exists() else None

    def __warn_damaged(self: Self, error: _DamagedIndex) -> None:
        _LOGGER.warning(f'Ignoring damaged DAT cache index in {self.__directory}: {error}')

    def __update[T](self: Self, change: Callable[[_Index], T], /, *, create: bool = False) -> T | None:
        '''Change the index with `change` while it is locked, and return the result of `change`.

           If there is no index, it is created if `create` is True, and
           None is returned without calling `change` otherwise. A damaged
           index is replaced, in which case `change` MAY be called twice.'''
        if create:
            self.__directory.mkdir(parents=True, exist_ok=True)
        elif not (self.__directory / INDEX_FILE).is_file():
            return None

        with _index_lock(self.__directory):
            try:
                return self.__transaction(change, create)
            except _DamagedIndex as exc:
                self.__warn_damaged(exc)

            # The database is deleted last, as SQLite could otherwise apply an old journal to a new database.
            for suffix in ('-wal', '-shm', '-journal', ''):
                (self.__directory / f'{INDEX_FILE}{suffix}').unlink(missing_ok=True)

            return self.__transaction(change, create)

    def __transaction[T](self: Self, change: Callable[[_Index], T], create: bool, /) -> T | None:
        '''Change the index as described for __update(), in a transaction. The caller MUST hold the lock of the index.

           Pending directories that are no longer being read are deleted
           first, and again once the changes have been committed, so that
           the directories of entries removed by `change` are only deleted
           once the index no longer names them. Failures of that second
           deletion are logged, as the names left in `pending` are
           harmless, and are dropped by the next write.'''
        path = self.__directory / INDEX_FILE

        if not create and not path.is_file():
            return None

        # Closing the connection rolls back a transaction that was not committed.
        with _index_errors(), closing(connect(path, isolation_level=None, optimize=False)) as db:
            index = _Index(db, self.__directory)
            index.begin()
            index.delete_pending()
            ret = change(index)

            if index.commit():
                try:
                    index.begin()
                    index.delete_pending()
                    index.commit()
                except (OSError, sqlite3.Error) as exc:
                    _LOGGER.warning(f'Could not update the DAT cache index in {self.__directory}: {exc}')

            return ret

    def _detection(self: Self, key: str, source: str, /) -> list[object] | None:
        '''Return the detection result recorded with `key` for the file with the absolute path `source`, or None if there is none.

           The result is a pair of the state of the file and the databases
           found in it, as recorded in the `detection` table. Raises OSError
           if the index cannot be read.'''
        with self.__reading() as index:
            values = None if index is None else index.detection(source)

        return None if values is None or values[0] != key else _decode_detection(*values[1:])

    def _record_detections(self: Self, key: str, results: Mapping[str, list[object]], /) -> None:
        '''Record detection results, given as described for _detection(), by the absolute paths of their files.

           Results for files without entries are not kept. Nothing is
           written if the others are already recorded.'''
        encoded = {source: (key, _dump(state), _dump(found)) for source, (state, found) in results.items()}

        with self.__reading() as index:
            if index is None:
                return

            changed = {s: values for s, values in encoded.items() if index.detection(s) != values and index.has_source(s)}

        def record(index: _Index) -> None:
            for source, values in changed.items():
                index.record_detection(source, values)

        if changed:
            self.__update(record)

    def __prune(self: Self, index: _Index, required: int, *, verify: bool = True) -> PruneResult:
        '''Free space as described for prune(), only evicting entries that were not used lately if `verify` is False.'''
        missing = broken = freed = 0

        for entry_id, entry in index.entries() if verify else ():
            if entry is not None and source_file(Path(entry.path)) is None:
                missing += 1
            elif entry is None or not _complete(self.__directory / entry.directory):
                broken += 1
            else:
                continue

            freed += index.remove(entry_id)

        evicted, size = index.evict(required, self.__max_entries)
        return PruneResult(removed=missing + broken + evicted, freed=freed + size, missing=missing, broken=broken, evicted=evicted)

    def prune(self: Self, required: int = 0) -> PruneResult:
        '''Free space in the cache for `required` new databases.

           Entries for databases whose files no longer exist are removed
           first, then entries whose cache directories are missing files.
           Then, if the remaining entries and the `required` new ones would
           exceed `max_entries`, entries that were not used lately are
           removed until no more than 95% of that limit is left. Files in
           the cache directory that no entry refers to are not touched. A
           cache directory that does not exist is not created.'''
        return self.__update(lambda index: self.__prune(index, required)) or PruneResult(removed=0, freed=0)

    def stat(self: Self) -> CacheStats:
        '''Return the number of databases in the cache and the total apparent size of the cache directory.

           Nothing is changed, and a cache directory that does not exist is
           not created. The size includes directories that wait for being
           deleted. A damaged index is ignored with a warning.'''
        try:
            with self.__reading() as index:
                entries = 0 if index is None else index.count()
        except _DamagedIndex as exc:
            self.__warn_damaged(exc)
            entries = 0

        return CacheStats(entries=entries, size=_tree_size(self.__directory))

    @staticmethod
    def __key(path: Path, fmt: str) -> tuple[str, str]:
        return (str(path.absolute()), fmt)

    def is_cached(self: Self, path: Path, fmt: str, /) -> bool:
        '''Return True if a valid, up-to-date cache entry exists for `path` as `fmt`.'''
        source = source_file(path)

        if source is None:
            return False

        try:
            with self.__reading() as index:
                entry = None if index is None else index.find(*self.__key(path, fmt))
        except _DamagedIndex as exc:
            self.__warn_damaged(exc)
            return False

        return entry is not None and _current(entry, source) and _complete(self.__directory / entry.directory)

    def lookup(self: Self, path: Path, fmt: str, /) -> Path | None:
        '''Return the header of the cache of the database loaded from `path` as the format with ID `fmt`, or None if there is none.

           An entry for a database whose file no longer has the modification
           time recorded when the entry was written, or whose cache has no
           header or match index, is removed, and None is returned. An
           entry that is returned is marked as used.

           Unlike the caches load() opens, the cache returned can be deleted
           by other users of the disk cache at any time.'''
        return self.__lookup_many(((path, fmt),), lock=False)[0][0]

    def __usable(self: Self, entry: _Entry, source: Path, /) -> bool:
        '''Return whether an entry is up to date and has the files needed to use it.'''
        directory = self.__directory / entry.directory
        # Caches without an index file were written in an older layout, or damaged, and cannot be matched against.
        return _current(entry, source) and (directory / HEADER).is_file() and (directory / INDEX).is_file()

    def __discard(self: Self, entries: Sequence[_Entry], /) -> set[tuple[str, str]]:
        '''Remove outdated entries, and return the keys of those that others have replaced since they were found.

           Failures to write to the index are logged and otherwise ignored.'''
        def discard(index: _Index) -> set[tuple[str, str]]:
            replaced = set()

            for entry in entries:
                if index.names(entry):
                    _LOGGER.info(f'Discarding outdated DAT cache entry for {entry.path}')
                    index.remove(entry.id)
                elif index.find(*entry.key) is not None:
                    replaced.add(entry.key)

            return replaced

        return self.__try_update(discard) or set()

    def __try_update[T](self: Self, change: Callable[[_Index], T], /) -> T | None:
        '''Change the index as described for __update(), logging failures and returning None for them.'''
        try:
            return self.__update(change)
        except OSError as exc:
            _LOGGER.warning(f'Could not update the DAT cache in {self.__directory}: {exc}')
            return None

    def __lookup_many(self: Self, keys: Sequence[tuple[Path, str]], /, *, lock: bool) -> list[tuple[Path | None, _SharedReader | None]]:
        '''Look up caches as described for lookup(), marking the entries found in one transaction.

           If `lock` is True, the directories of the caches found are also
           recorded in the lease of the process, in the order of steps given
           in the module documentation, so that they cannot be deleted.
           Returns a pair of the header and the reader, or of None and None
           if there is no cache, for each of `keys`, which are pairs of paths
           and format IDs. Nothing is written if all entries found are up to
           date and already marked.'''
        ret: list[tuple[Path | None, _SharedReader | None]] = [(None, None)] * len(keys)
        wanted: dict[tuple[str, str], tuple[list[int], Path]] = {}
        unmarked: list[_Entry] = []

        for n, (path, fmt) in enumerate(keys):
            source = source_file(path)

            if source is not None:
                wanted.setdefault(self.__key(path, fmt), ([], source))[0].append(n)

        try:
            # Entries that others remove or replace in the meantime are looked up again.
            while wanted:
                usable: list[_Entry] = []
                outdated: list[_Entry] = []

                with self.__reading() as index:
                    if index is None:
                        break

                    for key, (_, source) in wanted.items():
                        entry = index.find(*key)

                        if entry is not None:
                            (usable if self.__usable(entry, source) else outdated).append(entry)

                    used = [(position, entry) for entry in usable for position in wanted[entry.key][0]]
                    readers: Sequence[_SharedReader | None] = (None,) * len(used)

                    if lock:
                        readers = _Lease.acquire(self.__directory, tuple(entry.directory for _, entry in used))

                    for (position, entry), reader in zip(used, readers, strict=True):
                        ret[position] = (self.__directory / entry.directory / HEADER, reader)

                    # Directories are only protected by the lease if their entries had not been removed before they were in it.
                    retry = {entry.key for entry in usable if not index.names(entry)}

                for position, entry in used:
                    if entry.key in retry:
                        _release((ret[position][1],))
                        ret[position] = (None, None)

                unmarked += [entry for entry in usable if entry.mark != 2 and entry.key not in retry]

                if outdated:
                    retry |= self.__discard(outdated)

                wanted = {key: value for key, value in wanted.items() if key in retry}

            if unmarked:
                self.__try_update(lambda index: index.mark(unmarked))
        except _DamagedIndex as exc:
            _release(reader for _, reader in ret)
            self.__warn_damaged(exc)
            return [(None, None)] * len(keys)
        except BaseException:
            _release(reader for _, reader in ret)
            raise

        return ret

    def load_cached(
        self: Self,
        targets: Sequence[tuple[Path, type[FileDatabase]]],
        /, *,
        mem_entries: int | None = DEFAULT_MEM_ENTRIES,
    ) -> dict[int, DATCache]:
        '''Load the databases at `targets`, pairs of paths and formats, that are in the cache, marking them all at once as used.

           Returns the databases loaded from the cache by their positions in
           `targets`, opened as described for load(). Targets that are not
           cached, or whose cache cannot be used, are left out, as are
           databases in the frit DAT cache format and databases that are not
           on the filesystem, which are never cached. Outdated entries are
           removed as described for lookup(), and failures to use the cache
           are logged and otherwise ignored. The index is not written to if
           all databases found were already marked as used.'''
        positions = [n for n, (_, fmt) in enumerate(targets) if not issubclass(fmt, DATCache)]

        try:
            found = self.__lookup_many(tuple((targets[n][0], targets[n][1].META.id) for n in positions), lock=True)
        except OSError as exc:
            _LOGGER.warning(f'Could not read the DAT cache in {self.__directory}: {exc}')
            return {}

        ret: dict[int, DATCache] = {}

        for i, (n, (header, reader)) in enumerate(zip(positions, found, strict=True)):
            if header is None or reader is None:
                continue

            try:
                dat = DATCache(header, mem_entries=mem_entries)
            except (FRITException, OSError, ValueError) as exc:
                reader.release()
                _LOGGER.warning(f'Could not load the cached copy of {targets[n][0]}, loading it directly: {exc}')
            except BaseException:
                _release(reader for _, reader in found[i:])
                raise
            else:
                # The directory is kept until the database is no longer used.
                try:
                    dat._retain_index(reader.release)
                except BaseException:
                    _release(remaining for _, remaining in found[i:])
                    raise
                ret[n] = dat

        return ret

    def __store(self: Self, database: FileDatabase, *, verify: bool = True, used: bool = False) -> StoreResult:
        path = database.path

        source = source_file(path)

        if source is None:
            raise ValueError(f'{path} is not on the filesystem')

        if self.__max_entries == 0:
            raise ValueError('The DAT disk cache is limited to 0 entries')

        key = self.__key(path, database.META.id)
        name = uuid.uuid4().hex
        directory = self.__directory / name
        fingerprint = database.source_fingerprint

        # The modification time recorded before the metadata was read is stored, so that a change made after that is
        # never taken to be cached. The fingerprint has the path as it was given, which may be relative.
        if fingerprint is None or fingerprint[0].absolute() != source:
            raise SourceChanged(f'{source} did not exist when the {database.META.name} was loaded from {path}')

        source_mtime = fingerprint[5]

        def add(index: _Index) -> tuple[bool, PruneResult]:
            # Checked again while the index is locked, as a change made since may otherwise be cached.
            _check_unchanged(database)
            updated = index.replace(*key)
            prune = self.__prune(index, 1, verify=verify)
            index.add(*key, used=used, source=source, directory=name, source_mtime=source_mtime, dependencies=database.dependencies)
            return updated, prune

        try:
            header = write_cache(database, directory, source={'path': key[0], 'format': key[1]})
            _check_unchanged(database)
            updated, prune = cast('tuple[bool, PruneResult]', self.__update(add, create=True))
        except BaseException:
            # The index still names only the directories it had before, and no reader can know of this one, so it is
            # deleted even though the lock is no longer held.
            shutil.rmtree(directory, ignore_errors=True)
            raise

        return StoreResult(header=header, updated=updated, prune=prune)

    def put(self: Self, database: FileDatabase, /, *, verify: bool = True, used: bool = False) -> StoreResult:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the store result.

           Space is freed first as described for prune(). If `verify` is
           False, the other entries are not checked, and only entries that
           were not used lately are removed to make space, which suits
           storing many databases right after a prune(). The entry is marked
           as used if `used` is True, which SHOULD be set if the database is
           stored because it is needed, and not only in advance. Every entry
           of the database is read. Raises ValueError if the database cannot
           be cached, and frit.core.dat.base.SourceChanged, without writing
           an entry, if the file it was loaded from, or a file listed in its
           `dependencies`, has changed since it was read.'''
        return self.__store(database, verify=verify, used=used)

    def store(self: Self, database: FileDatabase, /) -> Path:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the header of the cache.

           Space is freed first as described for prune(), and the entry is
           not marked as used. Every entry of the database is read. Raises
           ValueError if the database cannot be cached, and
           frit.core.dat.base.SourceChanged, without writing an entry, if the
           file it was loaded from, or a file listed in its `dependencies`,
           has changed since it was read.'''
        return self.__store(database).header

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
           frit.core.dat.formats.frit_cache.DATCache. Databases in the
           frit DAT cache format, and databases that are not on the
           filesystem, are loaded directly and never cached. If the file
           changes while the cache is written, the database is loaded from
           it again, and a cache of the reloaded database is written
           instead. Failures to use or write the cache are logged and
           otherwise ignored.'''
        loader = fmt if load is None else load

        if issubclass(fmt, DATCache) or source_file(path) is None:
            return loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)

        cached = self.load_cached(((path, fmt),), mem_entries=mem_entries)

        if cached:
            return cached[0]

        database = loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)

        try:
            self.__store(database, used=True)
            return database
        except SourceChanged:
            # The entries of the database can no longer be read, so it is loaded again from the changed file.
            database = loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.warning(f'Could not cache {path}: {exc}')
            return database

        try:
            self.__store(database, used=True)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.warning(f'Could not cache {path}: {exc}')

        return database

def delete_old_cache(directory: Path, /) -> tuple[bool | None, int]:
    '''Delete the entries of the disk cache that versions of frit without an SQLite index kept in `directory`, unless it is in use.

       Returns True if they were deleted, False if the cache is in use, or
       None if there are none, and the number of bytes freed. Raises
       OSError if they cannot be deleted. The lock file of the index stays,
       as an older version may be waiting for it.'''
    def matching(suffix: str = '') -> list[Path]:
        '''Return the paths of the cache directories, or with a suffix, those of the files named after them.'''
        try:
            paths = [p for p in directory.iterdir() if p.name.endswith(suffix) and _OLD_DIRECTORY.fullmatch(p.name.removesuffix(suffix))]
        except (FileNotFoundError, NotADirectoryError):
            return []

        # Anything else with such a name does not belong to the cache.
        return sorted(p for p in paths if not p.is_symlink() and (p.is_file() if suffix else p.is_dir()))

    index = directory / _OLD_INDEX_FILE

    if not index.is_file() and not matching():
        return None, 0

    lock = FileLock(directory / LOCK_FILE)

    if not lock.acquire(blocking=False):
        return False, 0

    freed = 0

    try:
        # Older versions only start to read a directory while they hold the lock of the index, so checking once is enough.
        if _leased(directory) != frozenset():
            return False, 0

        for path in matching(DIR_LOCK_SUFFIX):
            reader = FileLock(path)

            if not reader.acquire(blocking=False):
                return False, 0

            reader.release()

        # The index is deleted first, so that it never names a deleted directory.
        for file in (index, directory / _OLD_DETECTION_FILE):
            with suppress(FileNotFoundError):
                size = file.stat().st_size
                file.unlink()
                freed += size

        for path in matching():
            size = _tree_size(path)
            shutil.rmtree(path)
            freed += size

        for path in matching(DIR_LOCK_SUFFIX):
            path.unlink(missing_ok=True)
    except PermissionError:
        # Windows does not delete files that are open, such as those that an older version is writing.
        if os.name != 'nt':
            raise

        return False, freed
    finally:
        lock.release()

    return True, freed


__all__: Final = (
    'DEFAULT_MAX_ENTRIES',
    'INDEX_FILE',
    'LOCK_FILE',
    'CacheStats',
    'DiskCache',
    'PruneResult',
    'StoreResult',
    'delete_old_cache',
    'source_file',
    'DIR_LOCK_SUFFIX',
)
