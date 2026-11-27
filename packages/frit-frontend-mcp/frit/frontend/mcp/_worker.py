# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The work the tools of the frit MCP server do on submitted files.

   The tools in frit.frontend.mcp.tools store submitted files and then run
   one of the task functions of this module on them, either in a worker
   process of a concurrent.futures.ProcessPoolExecutor or in the server
   process itself, as selected by `concurrency.workers`. Task functions
   take the ROMCache of the process they run in as their first argument,
   followed by arguments that MUST be picklable, and return the result of
   the tool or raise ToolError.

   Worker processes are prepared by initialize(), and run task functions
   through call(), which supplies the ROMCache of the worker process.'''

import contextlib
import logging

from threading import Lock
from typing import TYPE_CHECKING, Any
lazy import base64
lazy import os

lazy from logging.handlers import QueueHandler
lazy from threading import RLock

from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.config import load_plugin_modules
lazy from frit.core.file import set_change_check_interval
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY, UnreadablePatch, load_patch
lazy from frit.core.formats._playlist import PlaylistROM
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSFile
lazy from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
lazy from frit.core.rom.hash import set_verify_recorded_hashes
lazy from frit.core.threads import set_max_threads
lazy from frit.core.types.cache import Cache, KeyedLock
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_dependencies_unchanged, record_path_dependency, track_path_dependencies
lazy from frit.core.verify import failed_rom_verification, failed_verification, verify_container, verify_rom
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .submissions import safe_filename

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from multiprocessing.queues import Queue
    from pathlib import Path
    from typing import Final, Literal, Self

    from frit.config import Config
    from frit.core.file.node import Container
    from frit.core.file.patch import Patch, PatchLimits
    from frit.core.rom.base import ROM, _CompoundROMMeta
    from frit.core.types.format import CompoundFormat
    from frit.core.util import PathDependency

#: Options a ROM is loaded from a submitted file with: the format, and the ROM and container format IDs to exclude.
type ROMOptions = tuple[str | None, tuple[str, ...], tuple[str, ...]]
#: Key identifying a ROM loaded from a submitted file: the path of the file, then the options it was loaded with.
type _ROMKey = tuple[Path, str | None, tuple[str, ...], tuple[str, ...]]
#: The kinds of formats detect() detects.
type FormatKind = Literal['rom', 'patch', 'container', 'dat']


class _CachedROM:
    '''A ROM held by a ROMCache, with the lock serializing its use and the paths its data depends on.

       `dependencies` holds the paths recorded by
       frit.core.util.track_path_dependencies() while the ROM was loaded
       and used. It is only accessed while holding `lock`.'''
    __slots__ = ('dependencies', 'lock', 'rom')

    def __init__(self: Self, rom: ROM, dependencies: set[PathDependency]) -> None:
        self.lock = RLock()
        self.rom = rom
        self.dependencies = dependencies


class ROMCache:
    '''ROMs loaded from submitted files in this process, reused by later calls with the same file and options.

       Reusing them also reuses values they compute on demand, such as
       hashes. A ROM is reused only while every path looked up when loading
       it, or while it was used, appears unchanged on disk, as recorded by
       frit.core.util.track_path_dependencies(), so that a file that was
       deleted and stored again, or a file it reads alongside it that has
       changed, makes it be loaded again. Up to `maxsize` ROMs are kept,
       least recently used first out.

       ROMs are not safe for concurrent use, so use() holds the lock of a
       ROM while it is used. All methods are safe for concurrent use from
       multiple threads.'''
    __slots__ = ('__cache', '__loading')

    def __init__(self: Self, maxsize: int) -> None:
        self.__cache: Cache[_ROMKey, _CachedROM] = Cache(maxsize=max(maxsize, 1))
        self.__loading: KeyedLock[_ROMKey] = KeyedLock()

    @contextlib.contextmanager
    def use(self: Self, path: Path, options: ROMOptions, load: Callable[[], ROM]) -> Generator[ROM, None, None]:
        '''Provide the ROM loaded from `path` with `options`, loading it with `load` if it is not cached or is stale.'''
        key: _ROMKey = (path, *options)

        with self.__loading.hold(key):
            cached = self.__cache.get(key, None)

            if cached is not None:
                with cached.lock:
                    if not path_dependencies_unchanged(cached.dependencies):
                        cached = None

            if cached is None:
                with track_path_dependencies() as dependencies:
                    # The file itself is recorded even if loading does not look it up, such as when it fails early.
                    record_path_dependency(path)
                    rom = load()

                cached = self.__cache[key] = _CachedROM(rom, dependencies)

        with cached.lock, track_path_dependencies() as used:
            try:
                yield cached.rom
            finally:
                # Data read on demand, such as other files of the ROM, is only looked up while the ROM is used.
                cached.dependencies |= used


_ROMS: ROMCache | None = None
_ROMS_LOCK: Final = Lock()


def initialize(config: Config, log_queue: Queue[logging.LogRecord] | None, log_level: int, rom_cache_size: int) -> None:
    '''Prepare a worker process to run task functions for a server using `config`.

       Log records of at least `log_level` are sent to `log_queue`, so that
       the server process can handle them, the plugin modules selected by
       the configuration are loaded, and `concurrency.readers` is applied.
       Up to `rom_cache_size` loaded ROMs are kept.'''
    global _ROMS

    root = logging.getLogger()

    for handler in tuple(root.handlers):
        root.removeHandler(handler)

    if log_queue is not None:
        root.addHandler(QueueHandler(log_queue))

    root.setLevel(log_level)
    load_plugin_modules(config)
    set_max_threads(config.concurrency.reader_threads)
    set_change_check_interval(config.cache.file_check_seconds)
    set_verify_recorded_hashes(config.verify_container_hashes)

    with _ROMS_LOCK:
        _ROMS = ROMCache(rom_cache_size)


def call[R](function: Callable[..., R], /, *args: Any) -> R:
    '''Run a task function in a worker process prepared by initialize(), with the ROMCache of the process.'''
    with _ROMS_LOCK:
        roms = _ROMS

    if roms is None:
        raise RuntimeError('The worker process was not initialized')

    return function(roms, *args)


def sanitize_paths(obj: Any, client_filename: str) -> Any:
    '''Replace the paths of submitted files in serializable metadata dictionaries with the client filename.'''
    if isinstance(obj, dict):
        new_dict: dict[str, Any] = {}
        for k, v in obj.items():
            if k == 'path' and isinstance(v, str):
                new_dict[k] = client_filename
            elif k == 'name' and isinstance(v, str) and (client_filename in v or v.endswith(client_filename)):
                new_dict[k] = client_filename
            else:
                new_dict[k] = sanitize_paths(v, client_filename)
        return new_dict
    elif isinstance(obj, list):
        return [sanitize_paths(item, client_filename) for item in obj]
    return obj


def _registry(kind: FormatKind) -> Any:
    '''Return the registry of a kind of format.'''
    match kind:
        case 'rom':
            return FORMAT_REGISTRY
        case 'patch':
            return PATCH_REGISTRY
        case 'container':
            return CONTAINER_REGISTRY

    from frit.core.dat.registry import DATABASE_REGISTRY

    return DATABASE_REGISTRY


def detect(
    _roms: ROMCache,
    kind: FormatKind,
    path: Path,
    filename: str,
    formats: tuple[str, ...],
    kwargs: dict[str, Any],
) -> dict[str, Any]:
    '''Run format detection for a kind of format on a submitted file, with additional keyword arguments for detect_format().'''
    try:
        detected = _registry(kind).detect_format(file=path, formats=formats, **kwargs)
    except OSError as e:
        raise ToolError(f'Failed to open file {filename}: {e}') from e

    return {'result': {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}}


def _load_rom(
    path: Path, filename: str, options: ROMOptions, patches: tuple[Patch, ...] = (), limits: PatchLimits = DEFAULT_LIMITS,
) -> ROM:
    '''Load a ROM from a submitted file, converting errors to ToolError.'''
    format, skip_rom, skip_container = options

    def load(rom_cls: type[ROM] | CompoundFormat[ROM, _CompoundROMMeta]) -> ROM:
        if isinstance(rom_cls, type) and issubclass(rom_cls, PlaylistROM):
            if patches:
                raise ToolError('Playlist ROMs do not support submitted patches')
            return rom_cls(path, skip_container_formats=skip_container, follow_playlist_targets=False)
        if patches:
            return rom_cls(path, patches=patches, autopatch=False, skip_container_formats=skip_container, patch_limits=limits)
        return rom_cls(path, autopatch=False, skip_container_formats=skip_container)

    if format is not None:
        if format not in FORMAT_REGISTRY:
            raise ToolError(f'{format} is not a recognized ROM format ID')
        rom_cls = FORMAT_REGISTRY[format]
        try:
            return load(rom_cls)
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e
        except FRITException as e:
            raise ToolError(f'Parsing {filename} as {format} ROM failed: {e}') from e

    try:
        if patches:
            detected = FORMAT_REGISTRY.detect_format(
                path, patches=patches, autopatch=False, skip_formats=skip_rom, skip_container_formats=skip_container, patch_limits=limits,
            )
        else:
            detected = FORMAT_REGISTRY.detect_format(path, skip_formats=skip_rom, skip_container_formats=skip_container)
    except OSError as e:
        raise ToolError(f'Failed to open file {filename}: {e}') from e

    match detected:
        case []:
            raise ToolError(f'Could not determine format of {filename}')
        case [(matched_fmt, _)]:
            try:
                return load(matched_fmt)
            except OSError as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e
            except FRITException as e:
                raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} ROM failed: {e}') from e
        case formats:
            format_ids = ', '.join(x[0].META.id for x in formats)
            raise ToolError(f'Multiple ROM formats detected for {filename}: {format_ids}. Please specify a format.')


def _rom(roms: ROMCache, path: Path, filename: str, options: ROMOptions) -> contextlib.AbstractContextManager[ROM]:
    '''Provide the ROM loaded from a submitted file without enabling access to adjacent local files.

       ROMs are reused by later calls in the same process with the same
       file and options, and calls using the same ROM are serialized.'''
    return roms.use(path, options, lambda: _load_rom(path, filename, options))


def rom_info(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    skip_hashes: bool,
    hashes: tuple[str, ...],
) -> dict[str, Any]:
    '''Dump all information about a ROM, reporting only the hashes named in `hashes`, or none if `skip_hashes` is true.'''
    with _rom(roms, path, filename, options) as rom:
        info = rom.serializable_info_without_hashes() if skip_hashes else rom.serializable_info_with_hashes(hashes)
        return {'result': sanitize_paths(info, safe_filename(filename))}


def lr_crc(roms: ROMCache, path: Path, filename: str, options: ROMOptions) -> dict[str, Any]:
    '''Return the libretro CRC identifier of a ROM.'''
    with _rom(roms, path, filename, options) as rom:
        try:
            return {'result': rom.hashes['libretro_crc']}
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error


def lr_lookup(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    local_db: Path,
    mem_entries: int,
    disk_cache: tuple[Path, int],
) -> dict[str, Any]:
    '''Look up a ROM in the configured local libretro database.'''
    from frit.core.dat.diskcache import DiskCache
    from frit.core.dat.libretro import load_database

    try:
        collection = load_database(
            local_db=local_db,
            skip_container_formats=options[2],
            mem_entries=mem_entries,
            disk_cache=DiskCache(disk_cache[0], max_entries=disk_cache[1]),
        )
    except (FRITException, OSError, ValueError) as error:
        raise ToolError(f'Could not load the local libretro database (libretro.local-db): {error}') from error

    if not collection:
        raise ToolError('No usable local libretro database found. Set libretro.local-db to a directory containing libretro RDB files.')

    with _rom(roms, path, filename, options) as rom:
        try:
            matches = collection.match(rom)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Libretro lookup failed: {error}') from error

    return {'result': {
        'matched': bool(matches),
        'matches': [match.serializable_info for match in matches],
        'errors': [error.serializable_info for error in collection.errors],
    }}


def ra_hash(roms: ROMCache, path: Path, filename: str, options: ROMOptions) -> dict[str, Any]:
    '''Return the RetroAchievements hash of a ROM.'''
    with _rom(roms, path, filename, options) as rom:
        if rom.META.ra_hash.NAME == 'Not Supported':
            raise ToolError(f'{rom.META.name} ROMs are not supported by RetroAchievements')
        try:
            return {'result': rom.hashes['retroachievements_hash']}
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error


def ra_lookup(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    local_db: Path,
    source: str | None,
    api_key: str | None,
    console: int | None = None,
) -> dict[str, Any]:
    '''Look up a ROM in RetroAchievements.'''
    from frit.core.dat.retroachievements.lookup import lookup
    from frit.core.dat.retroachievements.snapshot import INDEX

    with _rom(roms, path, filename, options) as rom:
        try:
            if not api_key and source in (None, 'local') and not (
                local_db.is_dir() and any(p.name.isdecimal() and (p / INDEX).is_file() for p in local_db.iterdir())
            ):
                raise ToolError(
                    'No local RetroAchievements database or web API key is available. '
                    'Populate retroachievements.local-db with frit ra offline, or set retroachievements.api-key '
                    'or pass api_key to ra_lookup for remote access.',
                )
            matches = lookup(rom, local_db=local_db, source=source, api_key=api_key, console=console)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error

        return {'result': {'matched': bool(matches), 'matches': [m.serializable_info for m in matches], 'errors': []}}


def rom_fs_list(roms: ROMCache, path: Path, filename: str, options: ROMOptions, fs_path: str) -> dict[str, Any]:
    '''List the entries of a path in the filesystem of a ROM.'''
    with _rom(roms, path, filename, options) as rom:
        try:
            name, entry = resolve_path(rom, fs_path, follow=False)
            return {'result': list_entries(name, entry)}
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise ToolError(str(error)) from error


def rom_fs_stat(roms: ROMCache, path: Path, filename: str, options: ROMOptions, fs_path: str) -> dict[str, Any]:
    '''Return the metadata of a path in the filesystem of a ROM.'''
    with _rom(roms, path, filename, options) as rom:
        try:
            name, entry = resolve_path(rom, fs_path, follow=False)
            return {'result': stat_entry(name, entry)}
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise ToolError(str(error)) from error


def rom_fs_cat(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    fs_path: str,
    offset: int,
    length: int | None,
    max_cat_size: int | None,
) -> dict[str, Any]:
    '''Return a range of the bytes of a file in the filesystem of a ROM as Base64.'''
    with _rom(roms, path, filename, options) as rom:
        try:
            _, entry = resolve_path(rom, fs_path)
            if not isinstance(entry, ROMFSFile):
                raise ToolError(f'Is a directory: {fs_path}')
            count = max(entry.seek(0, os.SEEK_END) - offset, 0)
            count = count if length is None else min(count, length)
            if max_cat_size is not None and count > max_cat_size:
                raise ToolError(
                    f'Reading {count} bytes exceeds the limit of {max_cat_size} bytes; use offset and length to read in parts',
                )
            entry.seek(offset)
            return {'result': base64.b64encode(entry.read(count)).decode('ascii')}
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise ToolError(str(error)) from error


def _load_patch(path: Path, filename: str, format: str | None, skip_patch: tuple[str, ...], limits: PatchLimits) -> Patch:
    '''Load a submitted patch, converting errors to ToolError.'''
    if format is not None:
        if format not in PATCH_REGISTRY:
            raise ToolError(f'{format} is not a recognized patch format ID')
        try:
            patch = load_patch(path, PATCH_REGISTRY[format], limits=limits)
        except UnreadablePatch as e:
            raise ToolError(str(e)) from e
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e
        except (FRITException, ValueError) as e:
            raise ToolError(f'Parsing {filename} as {format} patch failed: {e}') from e
    else:
        try:
            detected = PATCH_REGISTRY.detect_format(path, skip_formats=skip_patch)
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e

        match detected:
            case []:
                raise ToolError(f'Could not determine format of {filename}')
            case [(matched_fmt, _)]:
                try:
                    patch = load_patch(path, matched_fmt, limits=limits)
                except UnreadablePatch as e:
                    raise ToolError(str(e)) from e
                except OSError as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e
                except (FRITException, ValueError) as e:
                    raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} patch failed: {e}') from e
            case formats:
                format_ids = ', '.join(x[0].META.id for x in formats)
                raise ToolError(f'Multiple patch formats detected for {filename}: {format_ids}. Please specify a format.')

    return patch


def patch_info(_roms: ROMCache, path: Path, filename: str, format: str | None, skip_patch: tuple[str, ...], limits: PatchLimits) -> dict[str, Any]:
    '''Dump information about a patch.'''
    patch = _load_patch(path, filename, format, skip_patch, limits)
    return {'result': sanitize_paths(patch.serializable_info, safe_filename(filename))}


def _load_container(
    path: Path, filename: str, format: str | None, skip_container: tuple[str, ...], *, check_structure: bool = True,
) -> Container:
    if format is not None:
        if format not in CONTAINER_REGISTRY:
            raise ToolError(f'{format} is not a recognized container format ID')
        fmt = CONTAINER_REGISTRY[format]
        try:
            if check_structure and not fmt.check_structure(path):
                raise ToolError(f'Parsing {filename} as {format} container failed')
            container = fmt(path)
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(f'Parsing {filename} as {format} container failed: {e}') from e
    else:
        try:
            detected = CONTAINER_REGISTRY.detect_format(path, skip_formats=skip_container)
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e

        match detected:
            case []:
                raise ToolError(f'Could not determine format of {filename}')
            case [(matched_fmt, _)]:
                try:
                    if check_structure and not matched_fmt.check_structure(path):
                        raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed')
                    container = matched_fmt(path)
                except ToolError:
                    raise
                except Exception as e:
                    raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed: {e}') from e
            case formats:
                format_ids = ', '.join(x[0].META.id for x in formats)
                raise ToolError(f'Multiple container formats detected for {filename}: {format_ids}. Please specify a format.')

    return container


def container_info(_roms: ROMCache, path: Path, filename: str, format: str | None, skip_container: tuple[str, ...]) -> dict[str, Any]:
    '''Dump information about a container.'''
    container = _load_container(path, filename, format, skip_container)
    return {'result': sanitize_paths(container.serializable_info, safe_filename(filename))}


def container_verify(_roms: ROMCache, path: Path, filename: str, format: str | None, skip_container: tuple[str, ...]) -> dict[str, Any]:
    '''Verify a submitted container.'''
    try:
        container = _load_container(path, filename, format, skip_container, check_structure=False)
    except ToolError as error:
        report = failed_verification(format, str(error))
    else:
        report = verify_container(container)
    for check in report['checks']:
        check['detail'] = check['detail'].replace(str(path), safe_filename(filename))
    return {'result': report}


def rom_verify(
    _roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    patch_files: tuple[tuple[Path, str], ...],
    patch_format: str | None,
    skip_patch: tuple[str, ...],
    limits: PatchLimits,
) -> dict[str, Any]:
    '''Verify a submitted ROM, optionally applying submitted patches.'''
    try:
        patches = tuple(_load_patch(p, name, patch_format, skip_patch, limits) for p, name in patch_files)
        rom = _load_rom(path, filename, options, patches, limits)
    except ToolError as error:
        report = failed_rom_verification(options[0], error)
    else:
        report = verify_rom(rom, submitted_path=path)
    for check in report['checks']:
        for submitted_path, name in ((path, filename), *patch_files):
            check['detail'] = check['detail'].replace(str(submitted_path), safe_filename(name))
    return {'result': report}


def dat_info(
    _roms: ROMCache,
    path: Path,
    filename: str,
    format: str | None,
    skip_dat: tuple[str, ...],
    skip_container: tuple[str, ...],
) -> dict[str, Any]:
    '''Dump information about a DAT file.'''
    from frit.core.dat.registry import DATABASE_REGISTRY

    if format is not None:
        if format not in DATABASE_REGISTRY:
            raise ToolError(f'{format} is not a recognized DAT format ID')
        try:
            dat = DATABASE_REGISTRY[format](path, skip_container_formats=skip_container)
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e
        except (FRITException, ValueError, IndexError) as e:
            raise ToolError(f'Parsing {filename} as {format} DAT failed: {e}') from e
    else:
        try:
            detected = DATABASE_REGISTRY.detect_format(path, skip_formats=skip_dat, skip_container_formats=skip_container)
        except OSError as e:
            raise ToolError(f'Failed to open file {filename}: {e}') from e

        match detected:
            case []:
                raise ToolError(f'Could not determine format of {filename}')
            case [(matched_fmt, _)]:
                try:
                    dat = matched_fmt(path, skip_container_formats=skip_container)
                except OSError as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e
                except (FRITException, ValueError, IndexError) as e:
                    raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} DAT failed: {e}') from e
            case formats:
                format_ids = ', '.join(x[0].META.id for x in formats)
                raise ToolError(f'Multiple DAT formats detected for {filename}: {format_ids}. Please specify a format.')

    return {'result': sanitize_paths(dat.serializable_info, safe_filename(filename))}


def dat_match(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    dat_path: Path,
    dat_label: str,
    dat_filename: str | None,
    scan: dict[str, Any],
    disk_cache: tuple[Path, int] | None,
    min_match: str,
) -> dict[str, Any]:
    '''Match a ROM against the DATs at `dat_path`.

       `scan` holds keyword arguments for DatabaseCollection.scan(), and
       `disk_cache` the directory and largest number of entries of the DAT
       disk cache to use, if any. `dat_filename` is the filename of a
       submitted DAT, whose path is replaced with it in the result.'''
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.diskcache import DiskCache
    from frit.core.dat.match import MatchKind

    cache = DiskCache(disk_cache[0], max_entries=disk_cache[1]) if disk_cache is not None else None

    try:
        collection = DatabaseCollection.scan(dat_path, disk_cache=cache, **scan)
    except (FRITException, OSError, ValueError) as e:
        raise ToolError(f'Failed to load DATs from {dat_label}: {e}') from e

    # Concurrent calls in one process share the threads they may use through frit.core.threads.reserve_threads().
    with _rom(roms, path, filename, options) as rom:
        matches = collection.match(rom, minimum=MatchKind[min_match])

    output: dict[str, Any] = {
        'matched': bool(matches),
        'matches': [m.serializable_info for m in matches],
        'errors': [e.serializable_info for e in collection.errors],
    }

    if dat_filename is not None:
        output = sanitize_paths(output, safe_filename(dat_filename))

    return {'result': output}


__all__: Final = (
    'FormatKind',
    'ROMCache',
    'ROMOptions',
    'call',
    'container_info',
    'container_verify',
    'dat_info',
    'dat_match',
    'detect',
    'initialize',
    'lr_crc',
    'lr_lookup',
    'patch_info',
    'ra_hash',
    'ra_lookup',
    'rom_fs_cat',
    'rom_fs_list',
    'rom_fs_stat',
    'rom_info',
    'rom_verify',
    'sanitize_paths',
)
