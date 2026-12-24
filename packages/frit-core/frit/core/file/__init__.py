# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File access interface for frit.

   This provides a high-level interface intended to operate consistently
   with how most emulators would interact with the ROM files.'''

import contextlib
import logging
import os

from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable
lazy import time
lazy import weakref

lazy from threading import Lock, RLock

lazy import frit.core.file.tempfile as tempfile

from . import patch
from ..types.cache import Cache, KeyedLock
from ..types.file import ROBinaryFile, ROFileBase
from ..util import (
    PathDependency,
    PathFingerprint,
    path_dependencies_unchanged,
    path_fingerprint,
    record_path_dependency,
    track_path_dependencies,
    track_read_errors,
)
lazy from . import container
lazy from .expansion import get_max_expanded_size
lazy from .node import File, FileBase, Node, get_node
lazy from ..types.exceptions import InvalidPath, SoftPatchFailed

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Iterator, Sequence
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)

type FileSource = tuple[Path, PathFingerprint, tuple[str | Path | patch.Patch, ...], bool, frozenset[str], frozenset[str]]
'''Identifies the data presented by a file object returned by open_file().

   This consists of the full path that was opened, the fingerprint of
   its on-disk state when it was opened as described for
   frit.core.util.path_fingerprint(), the patches requested, whether
   autopatching was requested, the patch formats excluded, and the
   container formats excluded. Two file objects with equal sources
   present the same data, so a source can be used as a key for caching
   values computed from the data.'''


def _close_streams(file: ROBinaryFile, unpatched_file: ROBinaryFile, patches: Sequence[patch.Patch]) -> None:
    '''Close the streams and patches backing an _OpenFileState.

       This is the finalizer for _OpenFileState, so it MUST NOT reference
       the state itself, or the state could never be collected.'''
    for p in patches:
        try:
            if not p.closed:
                p.close()
        except OSError:
            pass

    for f in (file, unpatched_file):
        try:
            if not f.closed:
                f.close()
        except OSError:
            pass


class _OpenFileState:
    '''Shared state for every result of open_file() for one cache key.

       This owns the underlying streams and patches. They are closed once
       the state has left the open_file() cache and no SharedFileView
       still uses it: immediately when the last open view is closed or
       the state is evicted, whichever happens last, or otherwise when the
       state is garbage collected.

       It also records the size of the data of each stream, determined
       once when the streams are opened, so that views do not have to seek
       to the end of streams that decompress their data on the fly, which
       would decompress all of it every time. The size of the unpatched
       data is also kept in _SIZE_CACHE, so that states created for
       other cache keys of the same file can reuse it.

       __weakref__ is included in __slots__ because weakref.finalize()
       requires weak references to the state.'''
    __slots__ = (
        '__cached',
        '__finalizer',
        '__views',
        '__weakref__',
        'autopatches',
        'file',
        'lock',
        'patches',
        'size',
        'source',
        'unpatched_file',
        'unpatched_size',
        'unpatched_source',
    )

    def __init__(self: Self, /, *, file: ROBinaryFile, unpatched_file: ROBinaryFile, patches: Sequence[patch.Patch],
                 owned_patches: Sequence[patch.Patch], source: FileSource, unpatched_source: FileSource,
                 size: int, unpatched_size: int, autopatches: Sequence[patch.Patch] = ()) -> None:
        self.file = file
        self.unpatched_file = unpatched_file
        self.size = size
        self.unpatched_size = unpatched_size
        self.patches = tuple(patches)
        self.autopatches = tuple(autopatches)
        self.source = source
        self.unpatched_source = unpatched_source
        self.lock = RLock()
        self.__cached = True
        self.__views = 0
        self.__finalizer = weakref.finalize(self, _close_streams, file, unpatched_file, tuple(owned_patches))

    @property
    def closed(self: Self) -> bool:
        '''True if the underlying streams have been closed.'''
        return not self.__finalizer.alive or self.file.closed or self.unpatched_file.closed

    def acquire(self: Self) -> None:
        '''Register a new view of the state.

           Raises ValueError if the underlying streams are already closed.'''
        with self.lock:
            if self.closed:
                raise ValueError('I/O operation on closed file.')

            self.__views += 1

    def release(self: Self) -> None:
        '''Unregister a view, closing the streams if it was the last one and the state is no longer cached.'''
        with self.lock:
            self.__views -= 1

            if not self.__views and not self.__cached:
                self.__finalizer()

    def evict(self: Self) -> None:
        '''Mark the state as no longer cached, closing the streams if no views remain.'''
        with self.lock:
            self.__cached = False

            if not self.__views:
                self.__finalizer()


class SharedFileView(ROFileBase):
    '''An independent read-only view of a stream shared between open_file() results.

       Each view has its own position and closed state. Reads are
       serialized with a lock shared by all views of the same stream, so
       views of one stream can be used concurrently from different
       threads, but a single view is not safe for concurrent use.

       Closing a view does not close the underlying stream. That is
       closed automatically once it is no longer cached by open_file()
       and every view of it has been closed or deleted.

       __weakref__ is included in __slots__ because weakref.finalize()
       requires weak references to the view.'''
    __slots__ = (
        '__file',
        '__finalizer',
        '__name',
        '__offset',
        '__size',
        '__source',
        '__state',
        '__weakref__',
    )

    def __init__(self: Self, state: _OpenFileState, file: ROBinaryFile, source: FileSource, size: int, /) -> None:
        state.acquire()
        self.__finalizer = weakref.finalize(self, state.release)
        self.__size = size
        self.__state: _OpenFileState | None = state
        self.__file = file
        self.__name = file.name
        self.__offset = 0
        self.__source = source

    def __check(self: Self) -> _OpenFileState:
        if self.__state is None:
            raise ValueError('I/O operation on closed file.')

        return self.__state

    def read(self: Self, size: int = -1) -> bytes:
        state = self.__check()

        with state.lock:
            self.__file.seek(self.__offset, os.SEEK_SET)
            ret = self.__file.read(size)

        self.__offset += len(ret)
        return ret

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET) -> int:
        self.__check()

        match whence:
            case os.SEEK_SET:
                position = offset
            case os.SEEK_CUR:
                position = self.__offset + offset
            case os.SEEK_END:
                position = self.__size + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')

        if position < 0:
            raise ValueError(f'Negative seek position {position}')

        self.__offset = position
        return position

    def tell(self: Self) -> int:
        self.__check()
        return self.__offset

    def close(self: Self) -> None:
        self.__state = None
        self.__finalizer()

    @property
    def closed(self: Self) -> bool:
        return self.__state is None

    @property
    def name(self: Self) -> str | Path:
        return self.__name

    @property
    def source(self: Self) -> FileSource:
        '''Identifies the data presented by this view, for use as a cache key.

           See FileSource for details.'''
        return self.__source


@dataclass(kw_only=True, frozen=True, slots=True)
class FileObjectInfo:
    '''The result of open_file().

       file and unpatched_file are SharedFileView objects private to
       this result. Closing this object, or either of those views,
       does not affect other results of open_file().'''
    file: ROBinaryFile
    patches: Sequence[patch.Patch]
    unpatched_file: ROBinaryFile
    path: Path
    node: Node
    autopatches: Sequence[patch.Patch] = ()

    def __enter__(self: Self) -> Self:
        return self

    def __exit__(self: Self, *_args: object) -> None:
        self.close()

    def close(self: Self) -> None:
        '''Close the file objects of this result.'''
        self.file.close()
        self.unpatched_file.close()

    @property
    def closed(self: Self) -> bool:
        '''True if the patched file object of this result has been closed.'''
        return self.file.closed


@contextlib.contextmanager
def retain_loaded_resources(*resources: object, borrowed: tuple[object, ...] = ()) -> Iterator[None]:
    '''Transfer loaded resources on success and close owned resources on failure.'''
    try:
        yield
    except BaseException:
        closed = {id(resource) for resource in borrowed}
        for resource in reversed(resources):
            if id(resource) in closed:
                continue
            closed.add(id(resource))
            close = getattr(resource, 'close', None)
            if callable(close):
                try:
                    close()
                except Exception:
                    _LOGGER.debug('Could not close a resource after loading failed', exc_info=True)
        raise


@contextlib.contextmanager
def retain_opened_file(file: FileObjectInfo, /, *, owned: bool = True) -> Iterator[FileObjectInfo]:
    '''Keep a file for a successful load, closing its owned views if loading fails.'''
    with retain_loaded_resources(file, borrowed=() if owned else (file,)):
        yield file


def _new_info(state: _OpenFileState, path: Path, node: Node) -> FileObjectInfo:
    '''Create a new open_file() result backed by the given state.'''
    return FileObjectInfo(
        file=SharedFileView(state, state.file, state.source, state.size),
        patches=state.patches,
        autopatches=state.autopatches,
        unpatched_file=SharedFileView(state, state.unpatched_file, state.unpatched_source, state.unpatched_size),
        path=path,
        node=node,
    )


@runtime_checkable
class SourcedFile(Protocol):
    '''Protocol for file-like wrappers that present the same data as a file with a known FileSource.'''
    __slots__ = ()

    @property
    def data_source(self: Self) -> FileSource | None:
        '''The FileSource of the wrapped data, or None if it is not known.'''


def file_source(file: object) -> FileSource | None:
    '''Get the FileSource identifying the data of a file object, if known.

       This supports file objects created by open_file(), and wrappers
       implementing SourcedFile that present the same data. Returns None
       for any other file object.'''
    match file:
        case SharedFileView():
            return file.source
        case SourcedFile():
            return file.data_source
        case _:
            return None


type _OpenFileKey = tuple[Path, tuple[str | Path | patch.Patch, ...], bool, frozenset[str], frozenset[str], patch.PatchLimits, int | None]


DEFAULT_CHANGE_CHECK_INTERVAL: Final = 0.01
'''The default interval, in seconds, set by set_change_check_interval().'''

_check_interval_ns = 10_000_000
'''How long, in nanoseconds, open_file() reuses a cache entry without checking whether its paths have changed.

   It is only rebound as a whole, and read once by each check, so it
   needs no lock.'''


def set_change_check_interval(seconds: float) -> None:
    '''Set how often open_file() checks cached data for changes on disk.

       Cached data is checked at most once every `seconds` seconds for
       each cache entry, which MUST NOT be negative. `0` checks it on
       every call. The default is DEFAULT_CHANGE_CHECK_INTERVAL. The new
       interval applies to every later check, including those of data
       that is already cached.'''
    global _check_interval_ns

    if seconds < 0:
        raise ValueError(f'change check interval must not be negative: {seconds!r}')

    _check_interval_ns = round(seconds * 1_000_000_000)


def get_change_check_interval() -> float:
    '''Return the interval set by set_change_check_interval(), in seconds.'''
    return _check_interval_ns / 1_000_000_000


class _OpenFileEntry:
    '''An open_file() cache entry.

       `checked` is the time.monotonic_ns() value at which the paths in
       `dependencies` were last found unchanged. It is only read or
       written while the construction lock for the entry's key is held.
       `failed` says whether an error was noted when the file was opened, as
       described for frit.core.util.track_read_errors(), in which case the
       entry is only held until it is evicted and is not used again.'''
    __slots__ = ('checked', 'dependencies', 'failed', 'node', 'state')

    def __init__(
        self: Self, state: _OpenFileState, node: Node, dependencies: frozenset[PathDependency], checked: int, /, *, failed: bool = False,
    ) -> None:
        self.state = state
        self.node = node
        self.dependencies = dependencies
        self.checked = checked
        self.failed = failed

    def unchanged(self: Self) -> bool:
        '''Check whether the entry can be used again, as the paths it depends on appear unchanged.

           The paths are checked on disk at most once per interval set
           by set_change_check_interval(); in between, they are assumed
           to be unchanged.'''
        if self.failed:
            return False

        now = time.monotonic_ns()

        if now - self.checked < _check_interval_ns:
            return True

        if not path_dependencies_unchanged(self.dependencies):
            return False

        self.checked = now
        return True


_OPEN_FILE_CACHE: Final[Cache[_OpenFileKey, _OpenFileEntry]] = Cache(maxsize=32, on_evict=lambda _, entry: entry.state.evict())
_OPEN_FILE_KEYS: Final[KeyedLock[_OpenFileKey]] = KeyedLock()


@contextlib.contextmanager
def __of_lock(key: _OpenFileKey) -> Generator[None, None, None]:
    '''Hold the re-entrant construction lock for the given open_file() cache key.'''
    with _OPEN_FILE_KEYS.hold(key):
        yield


class _HeldFiles:
    '''The open_file() cache entries kept open by a hold_open_files() block.

       Each entry is kept usable by an open view of its state, so that it
       can still be reused after it has been evicted from the open_file()
       cache, until the block ends.

       Instances are shared by every thread that runs code within the
       block with its context, so access to them is synchronized.'''
    __slots__ = ('__entries', '__lock', '__views')

    def __init__(self: Self) -> None:
        self.__lock = Lock()
        self.__entries: dict[_OpenFileKey, _OpenFileEntry] = {}
        self.__views: list[FileObjectInfo] = []

    def get(self: Self, key: _OpenFileKey) -> _OpenFileEntry | None:
        '''Return the entry held for the given key, if any.'''
        with self.__lock:
            return self.__entries.get(key)

    def add(self: Self, key: _OpenFileKey, entry: _OpenFileEntry, view: FileObjectInfo) -> None:
        '''Hold an entry, kept open by the given view until close() is called.'''
        with self.__lock:
            self.__entries[key] = entry
            self.__views.append(view)

    def discard(self: Self, key: _OpenFileKey) -> None:
        '''Stop reusing the entry held for the given key, if any, such as because its file has changed.'''
        with self.__lock:
            self.__entries.pop(key, None)

    def close(self: Self) -> None:
        '''Close the views keeping the held entries open, and stop holding them.'''
        with self.__lock:
            views = self.__views
            self.__views = []
            self.__entries.clear()

        for view in views:
            view.close()


_HELD_FILES: Final[ContextVar[_HeldFiles | None]] = ContextVar('_HELD_FILES', default=None)


@contextlib.contextmanager
def hold_open_files() -> Generator[None, None, None]:
    '''Keep every file opened by open_file() within the block available for reuse until the block ends.

       open_file() normally only reuses the data it opened while it
       remains in its small LRU cache. Code that opens more files than
       fit in that cache over and over again, such as format autodetection
       checking every format against every member of a large archive,
       would otherwise open each of them again every time. Within the
       block, data evicted from the cache stays open and is reused under
       the same conditions as cached data, at the cost of keeping the
       streams of every file opened in the block open until it ends.

       Within an enclosing block, the files are held until the enclosing
       block ends.'''
    if _HELD_FILES.get() is not None:
        yield
        return

    held = _HeldFiles()
    token = _HELD_FILES.set(held)

    try:
        yield
    finally:
        _HELD_FILES.reset(token)
        held.close()


def open_file(
    filename: Path,
    /, *,
    patches: Sequence[str | Path | patch.Patch] = (),
    autopatch: bool = False,
    skip_patch_formats: Collection[str] = (),
    skip_container_formats: Collection[str] = (),
    patch_limits: patch.PatchLimits = patch.DEFAULT_LIMITS,
) -> FileObjectInfo:
    '''Open a file, processing patches and containers as requested.

       This uses a small internal LRU cache of the opened and patched
       data to avoid having to handle the processing overhead for
       frequently opened files. Cached data is reused only while every
       path looked up when opening it, including patch files and the
       softpatch files looked for, appears unchanged, as recorded by
       frit.core.util.track_path_dependencies(). To keep repeated
       accesses cheap, those paths are checked at most once per interval
       set by set_change_check_interval() for each cache entry, by
       default every 10 milliseconds, so changes made within that time
       of the last check may not be noticed until it passes. The
       paths are recorded again for any enclosing tracking when the data
       is reused. Within a hold_open_files() block, data opened in the
       block is also reused
       after it has left the cache. Each call returns a new FileObjectInfo
       with its own SharedFileView objects, so callers can read, seek,
       and close each view independently, including from
       different threads.

       Patch formats with their ID or an alias listed in
       `skip_patch_formats` are never used: softpatch files that would
       be autopatched in such a format are treated as if they did not
       exist, and patch files given by path are not detected as such a
       format.

       Container formats with their ID or an alias listed in
       `skip_container_formats` are never used, as described for
       frit.core.file.node.get_node(), both for the file itself and for
       patch files given by path.

       `patch_limits` specifies the resource limits used when loading
       patches for autopatching or from paths in `patches`.'''
    skip = frozenset(skip_patch_formats)
    skip_containers = frozenset(skip_container_formats)
    key = (
        filename,
        tuple(patches),
        autopatch,
        skip,
        skip_containers,
        patch_limits,
        get_max_expanded_size(),
    )

    held = _HELD_FILES.get()

    with __of_lock(key):
        cached = _OPEN_FILE_CACHE.get(key)

        if cached is None and held is not None:
            cached = held.get(key)

        if cached is not None and cached.unchanged():
            try:
                ret = _new_info(cached.state, filename, cached.node)
            except ValueError:
                # Another thread may have evicted the entry, closing its
                # streams, after it was looked up.
                pass
            else:
                for path, recorded in cached.dependencies:
                    record_path_dependency(path, recorded)

                return ret

        if cached is not None:
            with contextlib.suppress(KeyError):
                del _OPEN_FILE_CACHE[key]

            if held is not None:
                held.discard(key)

        checked = time.monotonic_ns()

        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            opened, state = _open_file(filename, patches, autopatch, skip, skip_containers, patch_limits)

        entry = _OpenFileEntry(state, opened.node, frozenset(dependencies), checked, failed=errors.found)
        _OPEN_FILE_CACHE[key] = entry

        if held is not None:
            held.add(key, entry, _new_info(state, filename, opened.node))

        return opened


type _SizeKey = tuple[Path, frozenset[str]]

_SIZE_CACHE: Final[Cache[_SizeKey, tuple[frozenset[PathDependency], int]]] = Cache(maxsize=1024)
'''The sizes of the unpatched data of files opened by open_file(), with the paths they depend on.

   Entries are keyed by the path opened and the container formats
   excluded, and are only used while every path that was looked up when
   resolving the node of the file still has the fingerprint recorded for
   it. This outlives the open_file() cache, so that opening the same
   file again with different patches, or after it has been evicted, does
   not have to determine the size of its data again, which for streams
   that decompress their data on the fly means decompressing all of it.'''


def _unpatched_size(filename: Path, skip_containers: frozenset[str], node: FileBase, file: ROBinaryFile,
                    dependencies: frozenset[PathDependency]) -> int:
    '''Determine the size of the data of `file`, opened from `node`, reusing the size cached in _SIZE_CACHE if valid.

       `dependencies` are the paths looked up when resolving `node`. The
       size is not cached when there are none, as nothing would show when
       it becomes stale, nor for regular files, as seeking to their end
       is cheaper than checking whether a cached size is still valid.
       Concurrent callers may each determine the size
       and store it; whichever is stored last is still only used while
       the paths it was determined from are unchanged.'''
    key = (filename, skip_containers)
    cacheable = bool(dependencies) and not isinstance(node, File)

    if cacheable and (cached := _SIZE_CACHE.get(key)) is not None and path_dependencies_unchanged(cached[0]):
        return cached[1]

    # Seeking to the end of a stream that decompresses its data on the fly decompresses all of it, so the size the
    # format records is used instead when there is one.
    size = node.recorded_size()

    if size is None:
        size = file.seek(0, os.SEEK_END)

    if cacheable:
        _SIZE_CACHE[key] = (dependencies, size)

    return size


def _open_file(
    filename: Path,
    patches: Sequence[str | Path | patch.Patch],
    autopatch: bool,
    skip: frozenset[str],
    skip_containers: frozenset[str],
    patch_limits: patch.PatchLimits,
) -> tuple[FileObjectInfo, _OpenFileState]:
    '''Open a file as described for open_file(), without using its cache.'''
    with track_path_dependencies() as node_dependencies:
        node = get_node(filename, skip_container_formats=skip_containers)

        if isinstance(node, FileBase):
            file = node.open('r')
        else:
            raise InvalidPath

    fingerprint = path_fingerprint(filename)

    applied_autopatches: tuple[patch.Patch, ...] = ()
    applied_patches: list[patch.Patch] = []
    owned_patches: list[patch.Patch] = []
    patched = file

    # Nothing owns the streams and patches opened so far until the state is created, so they MUST be closed here if
    # anything fails before that. Patches given as objects belong to the caller, and are left open.
    try:
        unpatched_size = _unpatched_size(filename, skip_containers, node, file, frozenset(node_dependencies))

        if autopatch:
            applied_autopatches, patched = patch.apply_autopatches(
                node,
                file,
                tempfile.SpooledCompressedTempFile,
                skip,
                limits=patch_limits,
            )
            applied_patches.extend(applied_autopatches)
            owned_patches.extend(applied_autopatches)

        if patches:
            for p in patches:
                match p:
                    case str() | Path():
                        if isinstance(p, str):
                            p = Path(p)

                        # Patches copy their data, so the patch file is only needed while loading.
                        with open_file(p, autopatch=False, skip_container_formats=skip_containers) as foi:
                            match patch.REGISTRY.detect_format(foi, skip_formats=skip):
                                case []:
                                    raise SoftPatchFailed(f'Could not determine format of {p} patch file')
                                case [(fmt, _)]:
                                    loaded = patch.load_patch(foi, fmt, limits=patch_limits)
                                    applied_patches.append(loaded)
                                    owned_patches.append(loaded)
                                case _:
                                    raise SoftPatchFailed(f'Multiple patch formats match {p}')
                    case patch.Patch():
                        applied_patches.append(p)
                    case _:
                        raise SoftPatchFailed(f'Invalid patch specification: {p!r}')

                new_data = tempfile.SpooledCompressedTempFile()
                _LOGGER.info(f'Softpatching {filename} with {applied_patches[-1].name}')

                try:
                    with patch.patch_stage('patching'):
                        applied_patches[-1].apply(patched, new_data)
                except BaseException:
                    new_data.close()
                    raise

                # The patched data has been copied, so an intermediate result is no longer needed.
                if patched is not file:
                    patched.close()

                patched = new_data
                patched.seek(0)

        size = unpatched_size if patched is file else patched.seek(0, os.SEEK_END)
    except BaseException:
        _close_streams(patched, file, owned_patches)
        raise

    state = _OpenFileState(
        file=patched,
        unpatched_file=file,
        patches=applied_patches,
        autopatches=applied_autopatches,
        owned_patches=owned_patches,
        source=(filename, fingerprint, tuple(patches), autopatch, skip, skip_containers),
        unpatched_source=(filename, fingerprint, (), False, frozenset(), skip_containers),
        size=size,
        unpatched_size=unpatched_size,
    )
    return _new_info(state, filename, node), state


__all__: Final = (
    'container',
    'DEFAULT_CHANGE_CHECK_INTERVAL',
    'file_source',
    'FileObjectInfo',
    'FileSource',
    'get_change_check_interval',
    'hold_open_files',
    'open_file',
    'patch',
    'retain_loaded_resources',
    'retain_opened_file',
    'set_change_check_interval',
    'SharedFileView',
    'SourcedFile',
    'tempfile',
)
