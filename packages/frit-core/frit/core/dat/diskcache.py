# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A disk cache of parsed ROM databases, stored as frit DAT caches.

   The cache is a directory holding `index.json` and one subdirectory for
   each cached database, holding a cache written by
   frit.core.dat.formats.frit_cache.write_cache(). The index is an object with
   `version` set to 0 and `entries`, a list of objects with the following
   keys:

   - `path`: The absolute path the database was loaded from. For a
     database in an archive, this is the path of the archive followed by
     the path of the member in it.
   - `format`: The ID of the format the database was loaded as.
   - `dir`: The name of the subdirectory holding the cache.
   - `modified`: When the cache was written, in seconds since the epoch.
   - `read`: When the cache was last used, in seconds since the epoch.
   - `source_mtime`: The modification time of the file the database was
     loaded from, or of the archive holding it, in nanoseconds since the
     epoch, as reported by the filesystem when the cache was written.
     Entries written by older versions lack it, and are treated as outdated.
   - `format_revision`: Revision of the parsed data for the source format.
     A missing revision is treated as zero.
   - `dependencies`: The other files the database was read from, as given
     by frit.core.dat.base.FileDatabase.dependencies, as a list of objects with
     the absolute `path` of the file and its `state` when it was read: a
     list of the absolute path of the nearest existing path among the file
     and its ancestors, and its mode, size in bytes, and modification time
     in nanoseconds since the epoch, as given by
     frit.core.util.path_fingerprint(), or null if no such path existed.
     It is left out for databases read from a single file.

   - `detection`: The formats found in the file the database was loaded
     from, or in the archive holding it, the last time it was checked, so
     that unchanged files need not be checked again. It is an object with
     the `key` identifying the detection options and format
     implementations the formats were found with, the absolute path of
     the file as `source`, its `state`, a list of its mode, size in bytes,
     and modification time in nanoseconds since the epoch, and the
     databases `found` in it, as a list of pairs of the name of the
     archive member, or an empty string for the file itself, and the ID of
     its format. It is recorded on every entry for a database from that
     file, and is left out until the file is checked with a disk cache
     that is not limited to 0 entries.

   The index may also have `pending`, a list of the names of subdirectories
   that are no longer used, but that could not be deleted yet, as they were
   being read.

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

   Changes to the index are written to a temporary file that then
   replaces the index. An advisory lock on `index.lock` keeps threads and
   processes sharing a cache from overwriting each other's changes.

   Each process reading the cache records the subdirectories that the
   databases it opened with load() or load_cached() are read from in a
   lease in the `readers` subdirectory, which it keeps locked while it
   runs, for as long as any of those databases exists. A subdirectory is
   only deleted while no lease that is held names it, and while the lock
   file next to it, named after it with `.lock` appended, can be taken
   exclusively, as older versions of frit took a shared lock on that file
   for each reader instead. The subdirectories of removed entries are
   added to `pending`, and are only deleted once the index without those
   entries has been written, so that an index is never left naming a
   deleted subdirectory. Those that are still being read then stay in
   `pending`, and are deleted by a later use of the cache once they are
   not.'''

import logging
import re

from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, RLock
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast
lazy import json
lazy import os
lazy import shutil
lazy import time
lazy import uuid

lazy from collections import defaultdict
lazy from pathlib import Path, PurePath

from frit.core.dat.formats.frit_cache import DEFAULT_MEM_ENTRIES, HEADER, INDEX, DATCache, write_cache
from frit.core.types.cache import KeyedLock
lazy from frit.core.dat.base import FileDatabase, SourceChanged
lazy from frit.core.filelock import FileLock
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint

lazy from ..util import read_shared_bytes, replace_file

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from typing import Final, Self

    from frit.core.dat.lru import LRUCache
    from frit.core.dat.types import DatabaseEntry
    from frit.core.util import PathDependency, PathFingerprint

_LOGGER: Final = logging.getLogger(__name__)

# Libretro RDB caches written before revision 1 may substitute a missing name or ROM name.
# RetroAchievements snapshots cached before revision 1 did not track their chunk files.
# ClrMamePro and DOSCenter caches written before revision 1 lack the nested blocks of headers and entries.
# ClrMamePro revision 2 and FDAT, Logiqx XML, and MAME listxml revision 1 exclude disks from the unsized flag.
_FORMAT_REVISIONS: Final = frozendict({
    'clrmamepro-txt': 2,
    'doscenter': 1,
    'fdat': 1,
    'frit-ra-json': 1,
    'libretro-rdb': 1,
    'logiqx-xml': 1,
    'mame-listxml': 1,
})

# The name of the detection manifest written by earlier versions, which is removed when detection results are recorded.
_LEGACY_DETECTION_FILE: Final = '.detection.json'

INDEX_FILE: Final = 'index.json'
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


class _Dependency(TypedDict):
    '''A file that the database of an entry of the index of a disk cache was read from, other than its own file.'''
    path: str
    state: _State


class _Detection(TypedDict):
    '''The formats found in the file that the database of an entry of the index of a disk cache was loaded from.'''
    key: str
    source: str
    state: list[int]
    found: list[list[str]]


class _Entry(TypedDict):
    '''An entry of the index of a disk cache.'''
    path: str
    format: str
    dir: str
    modified: float
    read: float
    source_mtime: NotRequired[int]
    format_revision: NotRequired[int]
    dependencies: NotRequired[list[_Dependency]]
    detection: NotRequired[_Detection]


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


def _dependency(dependency: PathDependency) -> _Dependency:
    '''Return a dependency as recorded in an index.'''
    path, fingerprint = dependency
    return {'path': str(path.absolute()), 'state': _state(fingerprint)}


def _valid_dependency(value: object) -> bool:
    '''Return True if a value read from an index is a valid dependency of an index entry.

       Only absolute paths are accepted, as the paths are looked up when the
       entry is checked.'''
    if not isinstance(value, dict) or not isinstance(value.get('path'), str) or not Path(value['path']).is_absolute():
        return False

    state = value.get('state', False)

    if state is None:
        return True

    return (
        isinstance(state, list) and len(state) == 4 and isinstance(state[0], str) and Path(state[0]).is_absolute()
        and all(type(x) is int for x in state[1:])
    )


def _valid_detection(value: object) -> bool:
    '''Return True if a value read from an index is a valid detection result of an index entry.

       The member names and format IDs are checked when the result is used.'''
    if not isinstance(value, dict) or not isinstance(value.get('key'), str) or not isinstance(value.get('source'), str):
        return False

    state, found = value.get('state'), value.get('found')
    return (
        Path(value['source']).is_absolute()
        and isinstance(state, list) and len(state) == 3 and all(type(x) is int for x in state)
        and isinstance(found, list)
        and all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x) for x in found)
    )


def _valid_entry(value: object) -> bool:
    '''Return True if a value read from an index is a valid index entry.'''
    if not isinstance(value, dict):
        return False

    strings = all(isinstance(value.get(k), str) for k in ('path', 'format', 'dir'))
    times = all(type(value.get(k)) in (int, float) for k in ('modified', 'read'))
    # Entries without the modification time of their file are kept, so that they are removed as outdated with their directories.
    times = times and type(value.get('source_mtime', 0)) is int
    revision = type(value.get('format_revision', 0)) is int
    dependencies = value.get('dependencies', [])
    dependencies = isinstance(dependencies, list) and all(_valid_dependency(x) for x in dependencies)
    detection = 'detection' not in value or _valid_detection(value['detection'])
    # Directories are deleted when their entries are removed, so names that lead out of the cache are rejected.
    return strings and times and revision and dependencies and detection and _valid_dir_name(value['dir'])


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
        source.stat().st_mtime_ns == entry.get('source_mtime')
        and entry.get('format_revision', 0) == _FORMAT_REVISIONS.get(entry['format'], 0)
        and all(_state(path_fingerprint(Path(d['path']))) == d['state'] for d in entry.get('dependencies', ()))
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

       A lease is created, and directories are added to it, only while the
       lock of the index is held, and its `.json` file is replaced before
       readers are handed out, so that a directory found in the index
       cannot be deleted before its reader is recorded. Directories are
       removed from it when their last reader is released, and the lease
       is deleted once it names no directories. Neither needs the lock of
       the index, as they only allow other users of the cache to delete
       directories that they could not before.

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

           The caller MUST hold the lock of the index of the disk cache.
           Raises OSError if the lease cannot be written, in which case
           nothing is recorded.'''
        if not names:
            return ()

        key = cls.__cache_key(cache)

        while True:
            with cls.__LEASES_LOCK:
                lease = cls.__LEASES.get(key)

            if lease is None:
                # Holding the lock of the index keeps other threads from creating a lease for the same cache at once.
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
       is checked, as they cannot change while the lock of the index is
       held, and the lease of this process is checked every time. Instances
       MUST only be used by the thread holding the lock of the index.'''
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
       index, so that no reader can start reading the directory once this
       has.'''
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


@dataclass(kw_only=True, frozen=True, slots=True)
class _Index:
    '''The contents of the index of a disk cache, changed in place while it is locked.'''
    entries: list[_Entry]
    pending: list[str]
    in_use: _InUse

    def dump(self: Self) -> str:
        data: dict[str, object] = {'version': 0, 'entries': self.entries}

        if self.pending:
            data['pending'] = self.pending

        return json.dumps(data, separators=(',', ':'), ensure_ascii=False)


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
    def __locked(self: Self) -> Iterator[_Index]:
        '''Lock the index and yield its contents. Changes made to them are written back.

           Pending subdirectories that are no longer being read are deleted
           first, and again once the changes have been written, so that
           the subdirectories of entries removed by the caller are only
           deleted once the index no longer names them. Failing to write
           the index again after that second deletion is logged, as the
           deleted names left in `pending` are harmless, and are dropped
           by the next use of the cache.'''
        with _DIR_LOCKS.hold(self.__directory.resolve()):
            self.__directory.mkdir(parents=True, exist_ok=True)

            with FileLock(self.__directory / LOCK_FILE):
                index = self.__read_index(_InUse(self.__directory))
                before_entries = [entry.copy() for entry in index.entries]
                before_pending = index.pending.copy()
                index.pending[:] = [name for name in index.pending if not _delete_dir(self.__directory / name, index.in_use)]
                yield index

                if index.entries == before_entries and index.pending == before_pending:
                    return

                self.__write_index(index)
                pending = len(index.pending)
                index.pending[:] = [name for name in index.pending if not _delete_dir(self.__directory / name, index.in_use)]

                if len(index.pending) != pending:
                    try:
                        self.__write_index(index)
                    except OSError as exc:
                        _LOGGER.warning(f'Could not update the DAT cache index in {self.__directory}: {exc}')

    def __read_index(self: Self, in_use: _InUse, /) -> _Index:
        try:
            data = json.loads(read_shared_bytes(self.__directory / INDEX_FILE))
        except FileNotFoundError:
            return _Index(entries=[], pending=[], in_use=in_use)
        except (OSError, ValueError) as exc:
            _LOGGER.warning(f'Ignoring unreadable DAT cache index in {self.__directory}: {exc}')
            return _Index(entries=[], pending=[], in_use=in_use)

        if not isinstance(data, dict) or data.get('version') != 0 or not isinstance(data.get('entries'), list):
            _LOGGER.warning(f'Ignoring invalid DAT cache index in {self.__directory}')
            return _Index(entries=[], pending=[], in_use=in_use)

        pending = data.get('pending')

        return _Index(
            entries=[cast('_Entry', e) for e in data['entries'] if _valid_entry(e)],
            pending=[cast('str', p) for p in pending if _valid_dir_name(p)] if isinstance(pending, list) else [],
            in_use=in_use,
        )

    def __write_index(self: Self, index: _Index) -> None:
        self.__replace(INDEX_FILE, index.dump())

    def __replace(self: Self, name: str, data: str, /) -> None:
        tmp = self.__directory / f'{name}.{uuid.uuid4().hex}.tmp'
        try:
            tmp.write_text(data, encoding='utf-8')
            replace_file(tmp, self.__directory / name)
        finally:
            tmp.unlink(missing_ok=True)

    def _detections(self: Self, key: str, /) -> dict[str, list[object]]:
        '''Return the detection results recorded with `key`, by the absolute path of their files.

           Each result is a pair of the state of the file and the databases
           found in it, as recorded in the `detection` of the index entries.'''
        if not self.__directory.exists():
            return {}

        ret: dict[str, list[object]] = {}

        with self.__locked() as index:
            for entry in index.entries:
                detection = entry.get('detection')

                if detection is not None and detection['key'] == key:
                    ret.setdefault(detection['source'], [detection['state'], detection['found']])

        return ret

    def _record_detections(self: Self, key: str, results: Mapping[str, list[object]], /) -> None:
        '''Record detection results, given as described for _detections(), in the entries for databases from their files.

           Results for files without entries are not kept. The detection
           manifest written by earlier versions is removed.'''
        if not self.__directory.exists():
            return

        with self.__locked() as index:
            (self.__directory / _LEGACY_DETECTION_FILE).unlink(missing_ok=True)

            for entry in index.entries:
                path = PurePath(entry['path'])
                source = next((str(p) for p in (path, *path.parents) if str(p) in results), None)

                if source is None:
                    continue

                state, found = results[source]
                detection = cast('_Detection', {'key': key, 'source': source, 'state': state, 'found': found})

                if entry.get('detection') != detection:
                    entry['detection'] = detection

    def __remove(self: Self, index: _Index, remove: Collection[int]) -> PruneResult:
        '''Remove the entries at the given positions from the index, adding their directories to its pending directories.

           The directories are deleted by __locked() once the index without
           the entries has been written.'''
        freed = 0

        for n in sorted(remove, reverse=True):
            name = index.entries.pop(n)['dir']
            freed += _tree_size(self.__directory / name)
            index.pending.append(name)

        return PruneResult(removed=len(remove), freed=freed)

    def __prune(self: Self, index: _Index, required: int, *, verify: bool = True) -> PruneResult:
        '''Free space as described for prune(), only evicting the least recently used entries if `verify` is False.'''
        entries = index.entries

        if verify:
            missing = {n for n, e in enumerate(entries) if source_file(Path(e['path'])) is None}
            broken = {n for n, e in enumerate(entries) if n not in missing and not _complete(self.__directory / e['dir'])}
        else:
            missing, broken = set(), set()

        result = self.__remove(index, missing | broken)

        excess = len(entries) + required - self.__max_entries
        evicted = 0

        if excess > 0:
            oldest = sorted(range(len(entries)), key=lambda n: entries[n]['read'])[:excess]
            extra = self.__remove(index, oldest)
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

        with self.__locked() as index:
            return self.__prune(index, required)

    def stat(self: Self) -> CacheStats:
        '''Return the number of databases in the cache and the total apparent size of the cache directory.

           A cache directory that does not exist is not created.'''
        if not self.__directory.exists():
            return CacheStats(entries=0, size=0)

        with self.__locked() as index:
            return CacheStats(entries=len(index.entries), size=_tree_size(self.__directory))

    @staticmethod
    def __key(path: Path, fmt: str) -> tuple[str, str]:
        return (str(path.absolute()), fmt)

    def is_cached(self: Self, path: Path, fmt: str, /) -> bool:
        '''Return True if a valid, up-to-date cache entry exists for `path` as `fmt`.'''
        source = source_file(path)

        if source is None or not self.__directory.exists():
            return False

        key = self.__key(path, fmt)

        with self.__locked() as index:
            for entry in index.entries:
                if (entry['path'], entry['format']) != key:
                    continue

                directory = self.__directory / entry['dir']
                return _current(entry, source) and _complete(directory)

        return False

    def lookup(self: Self, path: Path, fmt: str, /) -> Path | None:
        '''Return the header of the cache of the database loaded from `path` as the format with ID `fmt`, or None if there is none.

           An entry for a database whose file no longer has the modification
           time recorded when the entry was written, or whose cache has no
           header or match index, is removed, and None is returned. The time of use of
           an entry that is returned is recorded by the next flush().

           Unlike the caches load() opens, the cache returned can be deleted
           by other users of the disk cache at any time.'''
        return self.__lookup_many(((path, fmt),), lock=False)[0][0]

    def __lookup_many(
        self: Self, keys: Sequence[tuple[Path, str]], /, *, lock: bool, touch: bool = False,
    ) -> list[tuple[Path | None, _SharedReader | None]]:
        '''Look up caches as described for lookup(), with the index locked once.

           If `lock` is True, the directories of the caches found are also
           recorded in the lease of the process, as described for _Lease.
           Returns a pair of the header and the reader, or of None and None
           if there is no cache, for each of `keys`, which are pairs of paths
           and format IDs. The directories are recorded while the index is
           locked, so they cannot be deleted in between.'''
        ret: list[tuple[Path | None, _SharedReader | None]] = [(None, None)] * len(keys)
        wanted: dict[tuple[str, str], tuple[list[int], Path]] = {}

        for n, (path, fmt) in enumerate(keys):
            source = source_file(path)

            if source is not None:
                wanted.setdefault(self.__key(path, fmt), ([], source))[0].append(n)

        if not wanted:
            return ret

        try:
            with self.__locked() as index:
                outdated = []
                read: list[tuple[int, str]] = []

                for n, entry in enumerate(index.entries):
                    key = (entry['path'], entry['format'])
                    found = wanted.pop(key, None)

                    if found is None:
                        continue

                    positions, source = found
                    directory = self.__directory / entry['dir']

                    # Caches without an index file were written in an older layout, or damaged, and cannot be matched against.
                    complete = (directory / HEADER).is_file() and (directory / INDEX).is_file()

                    if not _current(entry, source) or not complete:
                        _LOGGER.info(f'Discarding outdated DAT cache entry for {entry["path"]}')
                        outdated.append(n)
                        continue

                    when = time.time()
                    if touch:
                        entry['read'] = max(entry['read'], when)
                    else:
                        with self.__reads_lock:
                            self.__reads[(*key, entry['dir'])] = when

                    for position in positions:
                        ret[position] = (directory / HEADER, None)
                        read.append((position, entry['dir']))

                    if not wanted:
                        break

                if lock:
                    readers = _Lease.acquire(self.__directory, tuple(name for _, name in read))

                    for (position, _), reader in zip(read, readers, strict=True):
                        ret[position] = (ret[position][0], reader)

                self.__remove(index, outdated)
        except BaseException:
            _release(reader for _, reader in ret)
            raise

        return ret

    def load_cached(
        self: Self,
        targets: Sequence[tuple[Path, type[FileDatabase]]],
        /, *,
        mem_entries: int | None = DEFAULT_MEM_ENTRIES,
        touch: bool = False,
    ) -> dict[int, DATCache]:
        '''Load the databases at `targets`, pairs of paths and formats, that are in the cache, with the index locked once.

           Returns the databases loaded from the cache by their positions in
           `targets`, opened as described for load(). Targets that are not
           cached, or whose cache cannot be used, are left out, as are
           databases in the frit DAT cache format and databases that are not
           on the filesystem, which are never cached. Outdated entries are
           removed as described for lookup(), and failures to use the cache
           are logged and otherwise ignored. If `touch` is true, times of
           use are written during the lookup instead of waiting for flush().'''
        positions = [n for n, (_, fmt) in enumerate(targets) if not issubclass(fmt, DATCache)]

        try:
            found = self.__lookup_many(tuple((targets[n][0], targets[n][1].META.id) for n in positions), lock=True, touch=touch)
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

    def __store(self: Self, database: FileDatabase, *, verify: bool = True) -> StoreResult:
        path = database.path

        source = source_file(path)

        if source is None:
            raise ValueError(f'{path} is not on the filesystem')

        if self.__max_entries == 0:
            raise ValueError('The DAT disk cache is limited to 0 entries')

        key = self.__key(path, database.META.id)
        name = uuid.uuid4().hex
        directory = self.__directory / name
        started = time.time()
        fingerprint = database.source_fingerprint

        # The modification time recorded before the metadata was read is stored, so that a change made after that is
        # never taken to be cached.
        if fingerprint is None or fingerprint[0] != source:
            raise SourceChanged(f'{source} did not exist when the {database.META.name} was loaded from {path}')

        source_mtime = fingerprint[5]

        try:
            header = write_cache(database, directory, source={'path': key[0], 'format': key[1]})
            dependencies = [_dependency(x) for x in database.dependencies]
            _check_unchanged(database)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

        try:
            with self.__locked() as index:
                # Checked again while the index is locked, as a change made since may otherwise be cached.
                _check_unchanged(database)
                existing = [n for n, e in enumerate(index.entries) if (e['path'], e['format']) == key]
                self.__remove(index, existing)
                prune = self.__prune(index, 1, verify=verify)
                entry: _Entry = {
                    'path': key[0], 'format': key[1], 'dir': name, 'modified': started, 'read': started, 'source_mtime': source_mtime,
                    'format_revision': _FORMAT_REVISIONS.get(key[1], 0),
                }

                if dependencies:
                    entry['dependencies'] = dependencies

                index.entries.append(entry)
        except BaseException:
            # The index still names only the directories it had before, and no reader can know of this one, so it is
            # deleted even though the lock is no longer held.
            shutil.rmtree(directory, ignore_errors=True)
            raise

        return StoreResult(header=header, updated=bool(existing), prune=prune)

    def put(self: Self, database: FileDatabase, /, *, verify: bool = True) -> StoreResult:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the store result.

           Space is freed first as described for prune(). If `verify` is
           False, the other entries are not checked, and only the least
           recently used entries are removed to make space, which suits
           storing many databases right after a prune(). Every entry of the
           database is read. Raises ValueError if the database cannot be
           cached, and frit.core.dat.base.SourceChanged, without writing an
           entry, if the file it was loaded from, or a file listed in its
           `dependencies`, has changed since it was read.'''
        return self.__store(database, verify=verify)

    def store(self: Self, database: FileDatabase, /) -> Path:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the header of the cache.

           Space is freed first as described for prune(). Every entry of
           the database is read. Raises ValueError if the database cannot be
           cached, and frit.core.dat.base.SourceChanged, without writing an
           entry, if the file it was loaded from, or a file listed in its
           `dependencies`, has changed since it was read.'''
        return self.__store(database).header

    def flush(self: Self) -> None:
        '''Write the times of use recorded by lookup() to the index.'''
        with self.__reads_lock:
            if not self.__reads:
                return

        with self.__locked() as index:
            with self.__reads_lock:
                reads, self.__reads = self.__reads, {}

            for entry in index.entries:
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
            self.store(database)
            return database
        except SourceChanged:
            # The entries of the database can no longer be read, so it is loaded again from the changed file.
            database = loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.warning(f'Could not cache {path}: {exc}')
            return database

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
    'DIR_LOCK_SUFFIX',
)
