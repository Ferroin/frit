# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of ROMs through the disk cache of their formats, hashes, and metadata, shared by the frontends.

   cached_rom() looks up what is known about a ROM, only loads the ROM if
   something is missing, and stores what was found out. cached_roms() does
   the same for several ROMs that are used together. LoadSettings builds
   the keys of the cache from everything that affects how a ROM is loaded,
   so commands that load the same data share its hashes.'''

import json
import logging

from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from threading import Lock
from typing import TYPE_CHECKING, Any
lazy import os
lazy import shutil

lazy from contextlib import suppress
lazy from hashlib import blake2b
lazy from pathlib import Path

from frit.core.file.patch import DEFAULT_LIMITS
from frit.core.rom.hash import get_verify_recorded_hashes
lazy from frit.core.file.patch import autopatch_names
lazy from frit.core.filelock import FileLock
lazy from frit.core.registry import FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.rom.cache import LookupRequest, ROMDiskCache, ROMResult, Selection, is_playlist
lazy from frit.core.rom.flat import FlatROM
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import PRIORITY_LAST_RESORT
lazy from frit.core.util import ReadErrors, bytes_to_iec, record_path_dependency, track_path_dependencies, track_read_errors

lazy from .rom_environment import check_environment, current_environment, record_environment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config.model import CacheConfig, ROMCacheSettings
    from frit.core.file.patch import PatchLimits
    from frit.core.registry import ROMAutodetectionRegistry
    from frit.core.rom.base import ROM
    from frit.core.rom.cache import HashValue, LookupResult
    from frit.core.types.format import AutodetectionRegistry
    from frit.core.types.info import SafeInfoProp
    from frit.core.util import PathDependency

_LOGGER: Final = logging.getLogger(__name__)


def nearest_existing(path: Path) -> Path:
    '''Return `path` if it exists, or else its nearest existing ancestor.'''
    current = path.absolute()

    while not current.exists() and current.parent != current:
        current = current.parent

    return current


# Keys


def _digest(*values: object) -> bytes:
    return blake2b(json.dumps(values, sort_keys=True).encode(), digest_size=16).digest()


def _split_member(path: Path) -> tuple[Path, str | None]:
    '''Split an absolute path that leads into an archive into those of the archive and of the member, without opening the archive.'''
    existing = nearest_existing(path)
    if existing == path or not existing.is_file():
        return path, None
    return existing, path.relative_to(existing).as_posix()


def _canonical_id(registry: ROMAutodetectionRegistry | AutodetectionRegistry[Any, Any], name: str | None) -> str | None:
    '''Replace an alias of a format by its ID. Unknown names are kept, as loading the ROM reports them.'''
    if name is None:
        return None
    fmt = registry.get(name)
    return name if fmt is None else fmt.META.id


@dataclass(frozen=True, kw_only=True, slots=True)
class LoadSettings:
    '''Everything that a command passes on to load a ROM, which decides what it can use from the cache.

       A new argument that can change the format, archive member, or patches
       that are found, or the data that is loaded, MUST be added here.'''
    path: Path
    '''The path as typed, which can lead into an archive.'''
    format: str | None = None
    '''The ID or alias of the format, which can be that of a compound format, or None to detect it.'''
    skip_formats: frozenset[str] = frozenset()
    skip_patch_formats: frozenset[str] = frozenset()
    skip_container_formats: frozenset[str] = frozenset()
    patches: tuple[Path, ...] = ()
    '''The paths of the patches to apply, as typed.'''
    patch_format: str | None = None
    autopatch: bool = False
    patch_limits: PatchLimits = DEFAULT_LIMITS
    follow_playlists: bool = True
    raw_fallback: bool | None = None
    '''Whether to treat a file in an unknown format as plain data, or None if this was not given.'''
    verify_recorded: bool = field(default_factory=get_verify_recorded_hashes)
    scanned: bool = False
    '''Whether the format is chosen as for frit.frontend._common.scan.scan_path(), which also uses formats that match badly.'''
    all_formats: bool = False
    '''Whether the selection is only of use if no other format matches equally well, as the command lists all of them.'''

    @property
    def source(self: Self) -> Path:
        '''The absolute path of the file, or of the archive that `path` leads into. Symbolic links are not followed.'''
        return _split_member(self.path.absolute())[0]

    @property
    def selection_key(self: Self) -> bytes:
        '''The key of the record that says what these settings lead to.'''
        return _digest(
            'selection', str(self.path.absolute()), _canonical_id(FORMAT_REGISTRY, self.format), sorted(self.skip_formats),
            sorted(self.skip_patch_formats), sorted(self.skip_container_formats), [str(path.absolute()) for path in self.patches],
            _canonical_id(PATCH_REGISTRY, self.patch_format), self.autopatch, asdict(self.patch_limits), self.follow_playlists,
            self.raw_fallback, self.verify_recorded, self.scanned, self.all_formats,
        )

    def content_key(self: Self, selection: Selection, /) -> bytes:
        '''The key of the record for the data that a selection leads to, which other settings can lead to as well.'''
        return _digest(
            'content', str(self.source), selection.member, selection.format_id,
            [(str(path.absolute()), patch_format) for path, patch_format in selection.patches], sorted(self.skip_container_formats),
            self.follow_playlists if is_playlist(selection.format_id) else None, self.verify_recorded,
            asdict(self.patch_limits) if selection.patches else None,
        )

    @property
    def variant(self: Self) -> bytes:
        '''Identifies what changes the metadata but not the data.

           Reports show normalized paths and the patches that were found,
           and list the results of filename parsers in the order of their
           priorities.'''
        return _digest(
            'variant', os.path.abspath(self.path), [os.path.abspath(path) for path in self.patches],
            self.autopatch, sorted(self.skip_patch_formats),
            asdict(self.patch_limits), current_environment().name_parsers,
        )


# Opening the cache


# The open caches by the path of their database, with the settings that they were opened with.
_CACHES: Final[dict[Path, tuple[ROMCacheSettings, ROMDiskCache]]] = {}
_CACHES_LOCK: Final = Lock()
# The warnings about settings that were already logged.
_WARNED: Final[set[tuple[str, ...]]] = set()


@lru_cache(maxsize=16)
def _filesystem_size(path: Path) -> int:
    '''Return the size of the filesystem for `path`, which is kept, as it changes all the time on filesystems that share their space.'''
    return shutil.disk_usage(nearest_existing(path)).total


def _settings(config: CacheConfig) -> ROMCacheSettings:
    try:
        size = _filesystem_size(config.rom_path)
    except OSError:
        # The smallest default is used.
        size = 0
    return config.rom_settings(size)


def _new_cache(path: Path, settings: ROMCacheSettings, on_cleanup: Callable[[bool], None] | None = None) -> ROMDiskCache:
    return ROMDiskCache(
        path, max_size=settings.max_size, min_hash_size=settings.min_hash_size, compression=settings.compression,
        check_environment=check_environment, on_cleanup=on_cleanup,
    )


@contextmanager
def maintained_rom_cache(config: CacheConfig, /) -> Iterator[ROMDiskCache]:
    '''Provide the ROM cache for ROMDiskCache.stat() and ROMDiskCache.prune(), even if it is turned off.'''
    cache = _new_cache(config.rom_path, _settings(config))
    try:
        yield cache
    finally:
        cache.close()


def open_rom_cache(config: CacheConfig, /) -> ROMDiskCache | None:
    '''Return the ROM cache, or None if it is turned off.

       The same object is returned as long as the settings are the same. A
       warning about old settings that have no effect is logged once. The
       start of a cleanup is logged as a warning too, as it can take a while.

       ROMDiskCache.flush() MUST be called when a command or tool call
       ends, and in a worker process at the end of each batch.'''
    path = config.rom_path.absolute()
    settings = _settings(config)

    def report_cleanup(started: bool) -> None:
        if started:
            _LOGGER.warning(
                f'{path}: Cleaning up the ROM cache, as it has reached its limit of {bytes_to_iec(settings.max_size)}, which is set by '
                'cache.rom.max-size. Run `frit cache prune` to make the file smaller as well.',
            )

    with _CACHES_LOCK:
        if settings.ignored and settings.ignored not in _WARNED:
            _WARNED.add(settings.ignored)
            _LOGGER.warning(f'Ignoring settings that were replaced by those of cache.rom: {", ".join(settings.ignored)}')
        opened = _CACHES.get(path)
        if opened is not None and opened[0] == settings:
            return opened[1]
        # Other threads may still be using the old object, which works until they are done.
        if opened is not None:
            del _CACHES[path]
        cache = None
        if settings.max_size > 0:
            cache = _new_cache(path, settings, report_cleanup)
            _CACHES[path] = (settings, cache)
    if opened is not None:
        opened[1].close()
    return cache


def close_rom_caches() -> None:
    '''Close every cache that open_rom_cache() has returned, which writes everything that is kept in memory.'''
    with _CACHES_LOCK:
        caches = [cache for _, cache in _CACHES.values()]
        _CACHES.clear()
    for cache in caches:
        cache.close()


def delete_old_rom_cache(config: CacheConfig, /) -> tuple[bool | None, int]:
    '''Delete the database that older versions of FRIT kept ROM reports in, unless something is using it.

       Returns True if it was deleted, False if it is in use, or None if
       there is none, and the number of bytes freed. Raises OSError if it
       cannot be deleted. The lock file stays, as an older version may be
       waiting for it.'''
    path = config.rom_info_path
    if not path.is_file():
        return None, 0

    lock = FileLock(path.with_suffix('.lock'))
    if not lock.acquire(blocking=False):
        return False, 0
    freed = 0
    try:
        # The journal is deleted last, as the database cannot be used without it.
        for suffix in ('', '-shm', '-wal', '-journal'):
            file = path.with_name(path.name + suffix)
            with suppress(FileNotFoundError):
                size = file.stat().st_size
                file.unlink()
                freed += size
    except PermissionError:
        # Windows does not delete files that are open, which is possible without the lock while they are only read.
        if os.name != 'nt':
            raise
        return False, freed
    finally:
        lock.release()
    return True, freed


def rom_cache_stats(config: CacheConfig, /) -> dict[str, Any]:
    '''Return what the frontends report about the ROM cache. Raises OSError or sqlite3.Error if it cannot be read.'''
    with maintained_rom_cache(config) as cache:
        stats = cache.stat()
    return {
        'path': str(config.rom_path.parent), 'entries': stats.selection + stats.content + stats.metadata, 'selection': stats.selection,
        'content': stats.content, 'metadata': stats.metadata, 'size': stats.size, 'file-size': stats.file_size, 'max-size': stats.max_size,
    }


def prune_rom_cache(config: CacheConfig, /, *, check: bool = False) -> dict[str, Any]:
    '''Prune the ROM cache, delete that of older versions of FRIT, and return what the frontends report about it.

       Raises OSError or sqlite3.Error if one of them cannot be pruned or
       deleted.'''
    with maintained_rom_cache(config) as cache:
        result = cache.prune(check=check)
    deleted, freed = delete_old_rom_cache(config)
    return {
        'removed': result.selection + result.content + result.metadata, 'freed': result.freed + freed, 'selection': result.selection,
        'content': result.content, 'metadata': result.metadata, 'compacted': result.compacted, 'old-database': deleted,
    }


# Loading ROMs


def selection_allowed(settings: LoadSettings, fmt: type[ROM], /) -> bool:
    '''Whether the detection of this format may be recorded.'''
    return settings.format is not None or FORMAT_REGISTRY.priority(fmt) != PRIORITY_LAST_RESORT


def selection_patch_names(settings: LoadSettings, path: Path, /) -> frozenset[Path]:
    '''Paths that may affect automatic patch selection for a ROM.'''
    return autopatch_names(path, skip_container_formats=settings.skip_container_formats)


class CachedROM:
    '''What is known about a ROM, which is loaded when it is needed. Instances are created by cached_rom() and CachedROMs.

       Instances are not safe for concurrent use.'''
    __slots__ = (
        '__cache', '__content_key', '__definite', '__dependencies', '__errors', '__extra', '__found', '__hashes', '__load',
        '__readonly', '__load_dependencies', '__load_failed', '__new_report', '__report', '__rom', '__settings', '__stack',
        '__variant', 'match_level',
    )

    match_level: int | None
    '''How well the format matches. This SHOULD be set after the format was detected within the block, if it is known.'''

    def __init__(
        self: Self, cache: ROMDiskCache | None, settings: LoadSettings, stack: ExitStack[bool | None], *,
        load: Callable[[str | None], AbstractContextManager[ROM]] | None = None, variant: bytes | None = None,
        result: LookupResult | None = None, readonly: bool = False,
        dependencies: set[PathDependency] | None = None, errors: ReadErrors | None = None,
    ) -> None:
        self.__cache = cache
        self.__settings = settings
        self.__readonly = readonly
        self.__load = load
        self.__stack = stack
        # What was recorded and noted in the track() blocks, or in all of the block of cached_rom() if it passes them.
        self.__dependencies: set[PathDependency] = set() if dependencies is None else dependencies
        self.__errors = ReadErrors() if errors is None else errors
        self.__rom: ROM | None = None
        self.__load_dependencies: frozenset[PathDependency] = frozenset()
        self.__load_failed = False
        self.__definite = True
        self.__extra: tuple[HashValue, ...] = ()
        self.__new_report = False
        self.__found: Selection | None = None
        self.__content_key: bytes | None = None
        self.__hashes: tuple[HashValue, ...] = ()
        self.__report: SafeInfoProp | None = None
        self.__variant = variant
        self.match_level = None

        if result is not None and result.selection is not None:
            self.__found = result.selection
            self.__content_key = settings.content_key(result.selection)
            self.__hashes = result.hashes
            self.__report = result.report
            self.match_level = result.selection.match_level

    @property
    def selection(self: Self) -> Selection | None:
        '''The format, archive member, and patches that the settings lead to, or None if the ROM has to be loaded to tell.'''
        return self.__found

    @property
    def hashes(self: Self) -> tuple[HashValue, ...]:
        '''The hashes from the cache.'''
        return self.__hashes

    @property
    def report(self: Self) -> SafeInfoProp | None:
        '''The metadata from the cache. A new report is stored if it is assigned to this after loading the ROM.'''
        return self.__report

    @report.setter
    def report(self: Self, value: SafeInfoProp) -> None:
        self.__report = value
        self.__new_report = True

    def add_hashes(self: Self, values: Iterable[HashValue], /) -> None:
        '''Store other hashes than those that ROM.hashes knows, such as those of files that only the report has.'''
        self.__extra += tuple(values)

    def indefinite(self: Self) -> None:
        '''Do not store the selection, as detecting the format again can give another result.

           This MUST be called if the user has to choose a format, or if a
           format that matched better could not load the file.'''
        self.__definite = False

    @contextmanager
    def track(self: Self) -> Iterator[None]:
        '''Record the files that the block uses, and errors that occur when reading them, as what the results for this ROM depend on.

           This is done by rom() and load(), and whenever a hash of the ROM
           is computed. It is only needed for other code that affects what
           is stored, such as the detection of the format.'''
        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            try:
                yield
            finally:
                self.__dependencies.update(dependencies)
                self.__errors.found = self.__errors.found or errors.found

    def rom(self: Self) -> ROM:
        '''Return the ROM, which is loaded by the first call, and which knows the hashes from the cache.'''
        if self.__rom is not None:
            return self.__rom

        load = self.__load
        if load is None:
            raise RuntimeError('The ROM was not loaded')
        found = None if self.__cache is None else self.__found
        return self.load(lambda: self.__stack.enter_context(load(None if found is None else found.format_id)))

    def load(self: Self, load: Callable[[], ROM], /) -> ROM:
        '''Load the ROM with a function, and give it the hashes from the cache.

           The function MUST load the ROM in the format of `selection` if it
           is not None. If the format was detected in a track() block
           before, the selection also depends on the files used there.'''
        if self.__cache is None:
            self.__rom = load()
            return self.__rom

        settings = self.__settings
        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            record_path_dependency(settings.path)
            rom = load()
            for path in (rom.primary_path, *rom.secondary_paths):
                record_path_dependency(path)
        self.__rom = rom
        # Only errors that occur after this affect the hashes. This one is noted again at the end for enclosing blocks.
        self.__load_failed = errors.found or self.__errors.found
        self.__errors.found = False
        self.__dependencies.update(dependencies)
        self.__load_dependencies = frozenset(self.__dependencies)
        self.__stack.enter_context(rom.hashes.compute_within(self.track))

        selection = self.__selection(rom)
        content_key = settings.content_key(selection)
        if content_key != self.__content_key:
            # The data may be known from a command with other settings.
            self.__content_key = content_key
            result = self.__cache.lookup(LookupRequest(
                path=settings.source, selection_key=None, content_key=content_key, variant=self.__variant,
            ), readonly=self.__readonly)
            self.__hashes = result.hashes
            self.__report = result.report
        if self.__hashes:
            # The hashes of a ROM that the loader has used already are only computed if they are not known.
            with suppress(RuntimeError):
                rom.hashes.preload(self.__hashes)
        return rom

    def __selection(self: Self, rom: ROM) -> Selection:
        _, member = _split_member(rom.path.absolute())
        patches = tuple((patch.path, patch.META.id) for patch in rom.patches) if isinstance(rom, FlatROM) else ()
        return Selection(format_id=rom.META.id, member=member, match_level=self.match_level, patches=patches)

    def _result(self: Self) -> ROMResult | None:
        '''Return what was found out and is not in the cache yet, or None if there is nothing to store.'''
        used_failed = self.__errors.found
        self.__errors.found = used_failed or self.__load_failed
        rom = self.__rom
        if self.__cache is None or rom is None or self.__content_key is None:
            return None

        settings = self.__settings
        selection = self.__selection(rom)
        # The ROM was loaded without a selection from the cache. Otherwise, there only is a new one if the block has detected
        # the format again to find the match level, which can depend on all files that were used.
        detected = self.__found is None
        definite = (
            self.__definite and not self.__load_failed
            and (self.__found is None or (self.match_level != self.__found.match_level and not used_failed))
            and selection_allowed(settings, type(rom))
        )
        dependencies = frozenset(self.__dependencies)
        hashes: tuple[HashValue, ...] = ()
        if not used_failed:
            # Working out the size of a component can fail for a damaged ROM.
            with suppress(FRITException, OSError, ValueError):
                hashes = (*rom.hashes.known(), *self.__extra)
        # An error may have led to a report that lacks something.
        report = self.__report if self.__new_report and not used_failed and not self.__load_failed else None
        stored = {(value.view, value.algorithm) for value in self.__hashes}
        if not definite and report is None and all((value.view, value.algorithm) in stored for value in hashes):
            return None
        return ROMResult(
            path=settings.source, environment=record_environment(current_environment()), format_id=selection.format_id,
            content_key=self.__content_key, dependencies=self.__content_dependencies(rom, selection, dependencies), hashes=hashes,
            selection_key=settings.selection_key if definite else None, selection=selection if definite else None,
            selection_dependencies=tuple(self.__load_dependencies if detected else dependencies),
            variant=self.__variant, report=report, report_dependencies=tuple(dependencies),
        )

    def __content_dependencies(
        self: Self, rom: ROM, selection: Selection, dependencies: Iterable[PathDependency],
    ) -> tuple[PathDependency, ...]:
        '''Leave out files that were only looked at to find patches, as their paths are part of the key if they are applied.'''
        try:
            names = selection_patch_names(self.__settings, rom.path)
        except (FRITException, OSError):
            return tuple(dependencies)
        used = {rom.primary_path, *rom.secondary_paths, *(path for path, _ in selection.patches)}
        return tuple(item for item in dependencies if item[0] not in names or item[0] in used)


@contextmanager
def cached_rom(
    cache: ROMDiskCache | None, settings: LoadSettings, load: Callable[[str | None], AbstractContextManager[ROM]], /, *,
    report: bool = False,
) -> Iterator[CachedROM]:
    '''Provide what the cache knows about a ROM, and store what the block finds out about it.

       `load` is called with the format that the settings are known to lead
       to, or with None if it has to be found out, in which case it MUST use
       the format of the settings if there is one. It loads the ROM as the
       settings say, and is responsible for errors and for the lifetime of the
       ROM.

       Metadata is only looked up if `report` is set. It then depends on
       every file that the block uses. Otherwise, the block MAY use files
       that have nothing to do with the ROM, such as DATs.

       Nothing is stored if the block raises an exception. Without a cache,
       the ROM is always loaded.'''
    variant = settings.variant if report and cache is not None else None
    result = None if cache is None else cache.lookup(_lookup_request(settings, variant))
    with ExitStack() as stack:
        dependencies = stack.enter_context(track_path_dependencies()) if report else None
        errors = stack.enter_context(track_read_errors()) if report else None
        cached = CachedROM(
            cache, settings, stack, load=load, variant=variant, result=result, dependencies=dependencies, errors=errors,
        )
        yield cached
        found = cached._result()
        if cache is not None and found is not None:
            cache.store((found,))


def _lookup_request(settings: LoadSettings, variant: bytes | None = None) -> LookupRequest:
    return LookupRequest(
        path=settings.source, selection_key=settings.selection_key, content_key=settings.content_key, variant=variant,
    )


class CachedROMs:
    '''What is known about ROMs that are used together. Instances are created by cached_roms().'''
    __slots__ = ('__cache', '__readonly', '__roms', '__stack')

    def __init__(self: Self, cache: ROMDiskCache | None, stack: ExitStack[bool | None], *, readonly: bool = False) -> None:
        self.__cache = cache
        self.__readonly = readonly
        self.__stack = stack
        self.__roms: list[CachedROM] = []

    def look_up(self: Self, settings: Sequence[LoadSettings], /) -> tuple[CachedROM, ...]:
        '''Return what the cache knows about several ROMs, in the same order. They MUST be loaded with CachedROM.load().'''
        cache = self.__cache
        variants = tuple(item.variant if self.__readonly else None for item in settings)
        requests = (_lookup_request(item, variant) for item, variant in zip(settings, variants, strict=True))
        results = (None,) * len(settings) if cache is None else cache.lookup_many(requests, readonly=self.__readonly)
        roms = tuple(
            CachedROM(cache, item, self.__stack, result=result, variant=variant, readonly=self.__readonly)
            for item, result, variant in zip(settings, results, variants, strict=True)
        )
        self.__roms.extend(roms)
        return roms

    def chosen(self: Self, settings: LoadSettings, /) -> CachedROM:
        '''Return a ROM whose format was chosen by the caller, so that its selection is neither looked up nor stored.

           Its hashes are looked up once it is loaded.'''
        cached = CachedROM(self.__cache, settings, self.__stack, readonly=self.__readonly)
        cached.indefinite()
        self.__roms.append(cached)
        return cached

    def results(self: Self) -> tuple[ROMResult, ...]:
        '''Collect new records while the loaded ROMs are still open.'''
        return tuple(result for cached in self.__roms if (result := cached._result()) is not None)

    def _store(self: Self) -> None:
        if self.__cache is not None:
            self.__cache.store(self.results())


@contextmanager
def cached_roms(cache: ROMDiskCache | None, /) -> Iterator[CachedROMs]:
    '''Provide what the cache knows about several ROMs, and store what the block finds out about them.

       This looks the ROMs up together, and allows the block to use them
       together, such as to match them. What is found out about each only
       depends on the files used to load it and to compute its hashes, and
       those used in a CachedROM.track() block.

       Nothing is stored if the block raises an exception.'''
    with ExitStack() as stack:
        roms = CachedROMs(cache, stack)
        yield roms
        roms._store()


__all__: Final = (
    'CachedROM',
    'CachedROMs',
    'LoadSettings',
    'cached_rom',
    'cached_roms',
    'close_rom_caches',
    'delete_old_rom_cache',
    'maintained_rom_cache',
    'nearest_existing',
    'open_rom_cache',
    'prune_rom_cache',
    'rom_cache_stats',
)
