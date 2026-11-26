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
   - `source_mtime`: The modification time of the file the database was
     loaded from, or of the archive holding it, in nanoseconds since the
     epoch, as reported by the filesystem when the cache was written.
     Entries written by older versions lack it, and are treated as outdated.
   - `format_revision`: Revision of the parsed data for the source format.
     A missing revision is treated as zero.
   - `dependencies`: The other files the database was read from, as given
     by frit.dat.base.FileDatabase.dependencies, as a list of objects with
     the absolute `path` of the file and its `state` when it was read: a
     list of the absolute path of the nearest existing path among the file
     and its ancestors, and its mode, size in bytes, and modification time
     in nanoseconds since the epoch, as given by
     frit.core.util.path_fingerprint(), or null if no such path existed.
     It is left out for databases read from a single file.

   An optional detection manifest records successful probes from the last
   directory scan. It is keyed by the scan options and built-in format
   implementations and can be discarded independently of the index.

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
   that preserve it. Changes made after the database was loaded but
   before its cache was written are not detected either.

   Changes to the index are written to a temporary file that then
   replaces the index. An advisory lock on `index.lock` keeps threads and
   processes sharing a cache from overwriting each other's changes.

   Each subdirectory also has a lock file next to it, named after it with
   `.lock` appended. A process holds a shared lock on it for as long as
   any database it opened from the cache with load() or load_cached()
   exists, taking one lock however many of them there are, and a
   subdirectory is only deleted while its lock can be taken exclusively.
   Subdirectories that are locked when their entries are removed are added
   to `pending` instead, and deleted by a later use of the cache once they
   are not.'''

import json
import logging

from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, RLock
from typing import TYPE_CHECKING, NotRequired, TypedDict, cast
lazy import os
lazy import shutil
lazy import time
lazy import uuid

lazy from pathlib import Path

from frit.core.types.cache import KeyedLock
from frit.dat.formats.frit_cache import DEFAULT_MEM_ENTRIES, HEADER, INDEX, DATCache, chunk_count, chunk_name, write_cache
lazy from frit.core.filelock import FileLock
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from typing import Final, Self

    from frit.core.util import PathDependency, PathFingerprint
    from frit.dat.base import FileDatabase
    from frit.dat.lru import LRUCache
    from frit.dat.types import DatabaseEntry

_LOGGER: Final = logging.getLogger(__name__)

# Libretro RDB caches written before revision 1 may substitute a missing name or ROM name.
_FORMAT_REVISIONS: Final = frozendict({'libretro-rdb': 1})

_DETECTION_FILE: Final = '.detection.json'

INDEX_FILE: Final = 'index.json'
'''The name of the index of a disk cache.'''

LOCK_FILE: Final = 'index.lock'
'''The name of the lock file of a disk cache.'''

DIR_LOCK_SUFFIX: Final = '.lock'
'''The suffix added to the name of a cache subdirectory to name its lock file.'''

_DIR_LOCKS: Final[KeyedLock[Path]] = KeyedLock()

DEFAULT_MAX_ENTRIES: Final = 1000
'''The default largest number of databases kept in a disk cache.'''


type _State = list[str | int] | None


class _Dependency(TypedDict):
    '''A file that the database of an entry of the index of a disk cache was read from, other than its own file.'''
    path: str
    state: _State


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
    # Directories are deleted when their entries are removed, so names that lead out of the cache are rejected.
    return strings and times and revision and dependencies and _valid_dir_name(value['dir'])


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
    '''Return True if a cache directory holds every file its header and index name.

       The directory is listed once, instead of checking each file on its
       own, as large caches hold thousands of chunk files.'''
    try:
        header = json.loads((directory / HEADER).read_bytes())
        count = chunk_count(int(header['entries']), int(header['chunk_size']))
        if header.get('inline_chunks') is True:
            return (directory / INDEX).is_file()

        with os.scandir(directory) as listing:
            files = {entry.name for entry in listing if entry.is_file()}
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return False

    return INDEX in files and all(chunk_name(n) in files for n in range(count))


class _SharedReader:
    '''A shared lock on a cache directory, held for one reader of it.

       Every reader of the same directory in a process shares one
       frit.core.filelock.FileLock, which is taken when the first of them
       is created and released when the last of them is released, so that
       a process holds one file descriptor per directory it reads instead
       of one for each database opened from it. Other attempts to lock the
       file, including exclusive ones by the same process, conflict with
       the shared lock as they would with one taken for each reader.

       release() MAY be called more than once, and only the first call
       has any effect. Instances are safe for concurrent use.'''
    __slots__ = (
        '__key',
        '__released',
    )

    # The lock and the number of readers holding it, for each lock file, which MUST only be changed while
    # __LOCK is held. Taking and releasing the file lock is serialized for each lock file by __KEYS, which
    # MUST be acquired before __LOCK. __LOCK is re-entrant because the readers held by a database are
    # released by a finalizer, which may run during garbage collection in any thread holding it.
    __HELD: Final[dict[Path, tuple[FileLock, int]]] = {}
    __LOCK: Final = RLock()
    __KEYS: Final[KeyedLock[Path]] = KeyedLock()

    def __init__(self: Self, path: Path, /) -> None:
        key = path.absolute()
        self.__key = key
        self.__released = Lock()

        if self.__join(key):
            return

        with self.__KEYS.hold(key):
            if self.__join(key):
                return

            lock = FileLock(key, shared=True)
            lock.acquire()

            with self.__LOCK:
                self.__HELD[key] = (lock, 1)

    @classmethod
    def __join(cls: type[_SharedReader], key: Path, /) -> bool:
        '''Count another reader of a lock that is already held, returning whether it was.'''
        with cls.__LOCK:
            held = cls.__HELD.get(key)

            if held is None:
                return False

            cls.__HELD[key] = (held[0], held[1] + 1)
            return True

    @classmethod
    def held(cls: type[_SharedReader], path: Path, /) -> int:
        '''Return the number of readers in this process holding the lock file at `path`.'''
        with cls.__LOCK:
            held = cls.__HELD.get(path.absolute())

        return 0 if held is None else held[1]

    def release(self: Self) -> None:
        '''Stop holding the lock, releasing the file lock if no other reader in the process holds it.'''
        if not self.__released.acquire(blocking=False):
            return

        key = self.__key

        with self.__KEYS.hold(key):
            with self.__LOCK:
                lock, count = self.__HELD[key]

                if count > 1:
                    self.__HELD[key] = (lock, count - 1)
                    return

                del self.__HELD[key]

            lock.release()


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


def _delete_dir(directory: Path) -> bool:
    '''Delete a cache directory and its lock file, unless a reader holds the lock, returning whether it was deleted.

       The caller MUST hold the lock of the index, so that no reader can
       lock the directory once this has.'''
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
           first.'''
        with _DIR_LOCKS.hold(self.__directory.resolve()):
            self.__directory.mkdir(parents=True, exist_ok=True)

            with FileLock(self.__directory / LOCK_FILE):
                index = self.__read_index()
                before_entries = [entry.copy() for entry in index.entries]
                before_pending = index.pending.copy()
                index.pending[:] = [name for name in index.pending if not _delete_dir(self.__directory / name)]
                yield index

                if index.entries != before_entries or index.pending != before_pending:
                    self.__write_index(index)

    def __read_index(self: Self) -> _Index:
        try:
            data = json.loads((self.__directory / INDEX_FILE).read_bytes())
        except FileNotFoundError:
            return _Index(entries=[], pending=[])
        except (OSError, ValueError) as exc:
            _LOGGER.warning(f'Ignoring unreadable DAT cache index in {self.__directory}: {exc}')
            return _Index(entries=[], pending=[])

        if not isinstance(data, dict) or data.get('version') != 0 or not isinstance(data.get('entries'), list):
            _LOGGER.warning(f'Ignoring invalid DAT cache index in {self.__directory}')
            return _Index(entries=[], pending=[])

        pending = data.get('pending')

        return _Index(
            entries=[cast('_Entry', e) for e in data['entries'] if _valid_entry(e)],
            pending=[cast('str', p) for p in pending if _valid_dir_name(p)] if isinstance(pending, list) else [],
        )

    def __write_index(self: Self, index: _Index) -> None:
        self.__replace(INDEX_FILE, index.dump())

    def __replace(self: Self, name: str, data: str, /) -> None:
        tmp = self.__directory / f'{name}.{uuid.uuid4().hex}.tmp'
        try:
            tmp.write_text(data, encoding='utf-8')
            os.replace(tmp, self.__directory / name)
        finally:
            tmp.unlink(missing_ok=True)

    def _read_detection_manifest(self: Self, key: str, /) -> dict[str, object]:
        '''Read the most recent detection manifest if it was written for this scan.'''
        try:
            data = json.loads((self.__directory / _DETECTION_FILE).read_bytes())
        except (OSError, ValueError):
            return {}

        if not isinstance(data, dict) or data.get('key') != key or not isinstance(data.get('files'), dict):
            return {}

        return cast('dict[str, object]', data['files'])

    def _write_detection_manifest(self: Self, key: str, files: Mapping[str, object], /) -> None:
        '''Atomically replace the detection manifest. Only the most recent scan is kept.'''
        with _DIR_LOCKS.hold(self.__directory.resolve()):
            self.__directory.mkdir(parents=True, exist_ok=True)
            with FileLock(self.__directory / LOCK_FILE):
                self.__replace(_DETECTION_FILE, json.dumps({'files': files, 'key': key}, separators=(',', ':')))

    def __remove(self: Self, index: _Index, remove: Collection[int]) -> PruneResult:
        '''Remove the entries at the given positions from the index and delete their directories.

           Directories that are being read are added to the pending
           directories of the index instead.'''
        freed = 0

        for n in sorted(remove, reverse=True):
            name = index.entries.pop(n)['dir']
            directory = self.__directory / name
            freed += _tree_size(directory)

            if not _delete_dir(directory):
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

           If `lock` is True, shared locks on the directories of the caches
           found are taken too. Returns a pair of the header and the lock, or of None and None if
           there is no cache, for each of `keys`, which are pairs of paths and
           format IDs. The locks are taken while the index is locked, so the
           directories cannot be deleted in between.'''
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
                        reader = None

                        if lock:
                            reader = _SharedReader(_lock_path(directory))

                        ret[position] = (directory / HEADER, reader)

                    if not wanted:
                        break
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
        source_mtime = source.stat().st_mtime_ns

        try:
            header = write_cache(database, directory, source={'path': key[0], 'format': key[1]}, inline_chunks=True)
            dependencies = [_dependency(x) for x in database.dependencies]
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

        with self.__locked() as index:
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

        return StoreResult(header=header, updated=bool(existing), prune=prune)

    def put(self: Self, database: FileDatabase, /, *, verify: bool = True) -> StoreResult:
        '''Write a cache of a database loaded from a file, replacing any existing entry for it, and return the store result.

           Space is freed first as described for prune(). If `verify` is
           False, the other entries are not checked, and only the least
           recently used entries are removed to make space, which suits
           storing many databases right after a prune(). Every entry of the
           database is read. Raises ValueError if the database cannot be
           cached.'''
        return self.__store(database, verify=verify)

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
           frit.dat.formats.frit_cache.DATCache. Databases in the
           frit DAT cache format, and databases that are not on the
           filesystem, are loaded directly and never cached. Failures to
           use or write the cache are logged and otherwise ignored.'''
        loader = fmt if load is None else load

        if issubclass(fmt, DATCache) or source_file(path) is None:
            return loader(path, skip_container_formats=skip_container_formats, entry_cache=entry_cache, mem_entries=mem_entries)

        cached = self.load_cached(((path, fmt),), mem_entries=mem_entries)

        if cached:
            return cached[0]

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
