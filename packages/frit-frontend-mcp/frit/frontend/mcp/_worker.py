# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Operations on submitted files shared by the MCP server and its worker processes.'''

import contextlib

from typing import TYPE_CHECKING, Any
lazy import base64
lazy import os
lazy import stat

lazy from threading import RLock

from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY, UnreadablePatch, load_patch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSFile
lazy from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
lazy from frit.core.rom.helpers.playlist import PlaylistROM
lazy from frit.core.types.cache import Cache, KeyedLock
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_fingerprint, record_path_dependency, track_path_dependencies
lazy from frit.core.verify import failed_rom_verification, failed_verification, verify_container, verify_rom
lazy from frit.frontend._common.match_hashes import match_hash_warnings
lazy from frit.frontend._common.rom_cache import LoadSettings, cached_rom, open_rom_cache
lazy from frit.frontend._common.rom_info import rom_info as cached_rom_info
lazy from frit.frontend._common.scan import raw_fallback_exclusions
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .submissions import safe_filename

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Sequence
    from pathlib import Path
    from typing import Final, Literal, Self

    from frit.config.model import CacheConfig
    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.retroachievements.cache import RetroAchievementsCache
    from frit.core.file.node import Container
    from frit.core.file.patch import Patch, PatchLimits
    from frit.core.rom.base import ROM, _CompoundROMMeta
    from frit.core.types.file import ROBinaryFile
    from frit.core.types.format import CompoundFormat
    from frit.core.util import PathDependency
    from frit.frontend._common.rom_cache import CachedROM

#: Options a ROM is loaded from a submitted file with: the format, and the ROM and container format IDs to exclude.
type ROMOptions = tuple[str | None, tuple[str, ...], tuple[str, ...]]
#: Key identifying a ROM loaded from a submitted file: the path of the file, then the options it was loaded with.
type _ROMKey = tuple[Path, str | None, tuple[str, ...], tuple[str, ...], bool, bool | None]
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


def _is_missing_path_fingerprint(path: Path, fingerprint: object) -> bool:
    '''Return True when `fingerprint` represents a missing path (None or an ancestor directory).'''
    if fingerprint is None:
        return True
    assert isinstance(fingerprint, tuple)
    return fingerprint[0] != path and stat.S_ISDIR(fingerprint[3])


def _rom_dependencies_unchanged(dependencies: set[PathDependency]) -> bool:
    '''Check whether cached ROM dependencies are unchanged, ignoring unrelated mtime changes on ancestor directories of missing paths.'''
    for path, recorded in dependencies:
        current = path_fingerprint(path)
        if current == recorded:
            continue
        if _is_missing_path_fingerprint(path, recorded) and _is_missing_path_fingerprint(path, current):
            continue
        return False
    return True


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
    def use(
        self: Self, path: Path, options: ROMOptions, load: Callable[[], ROM], *,
        follow_playlists: bool = False, raw_fallback: bool | None = None,
    ) -> Generator[ROM, None, None]:
        '''Provide the ROM loaded from `path` with `options`, loading it with `load` if it is not cached or is stale.

           ROMs loaded with and without `follow_playlists` are cached separately.'''
        key: _ROMKey = (path, *options, follow_playlists, raw_fallback)

        with self.__loading.hold(key):
            cached = self.__cache.get(key, None)

            if cached is not None:
                with cached.lock:
                    if not _rom_dependencies_unchanged(cached.dependencies):
                        cached = None

            if cached is None:
                with track_path_dependencies() as dependencies:
                    # The file itself is recorded even if loading does not look it up, such as when it fails early.
                    record_path_dependency(path)
                    rom = load()

                cached = self.__cache[key] = _CachedROM(rom, dependencies)

        with cached.lock, track_path_dependencies() as used:
            # What the caller finds out about a ROM that was loaded before depends on these files as well.
            for dependency in {item[0] for item in cached.dependencies}:
                record_path_dependency(dependency)
            try:
                yield cached.rom
            finally:
                # Data read on demand, such as other files of the ROM, is only looked up while the ROM is used.
                cached.dependencies |= used


def sanitize_paths(obj: Any, source_path: Path, client_filename: str) -> Any:
    '''Show the source path using its display filename in response metadata.'''
    source = str(source_path)
    display = safe_filename(client_filename)

    def sanitize(value: Any) -> Any:
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for key, item in value.items():
                if key == 'path' and isinstance(item, str):
                    if item == source:
                        item = display
                    elif item.startswith(source + os.sep):
                        item = display + item[len(source):]
                elif key == 'error' and isinstance(item, str):
                    item = item.replace(source, display)
                result[key] = sanitize(item)
            return result
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        return value

    return sanitize(obj)


def relative_paths(obj: Any, root: Path) -> Any:
    '''Show paths at or beneath `root` without the server directories holding it, for when local files are disabled.

       Paths beneath `root` become relative to it, and `root` itself becomes its name, in `path` values and in `error`
       messages.'''
    base = str(root)
    prefix = base + os.sep

    def relative(item: str) -> str:
        return root.name if item == base else item[len(prefix):] if item.startswith(prefix) else item

    def sanitize(value: Any) -> Any:
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for key, item in value.items():
                if key == 'path' and isinstance(item, str):
                    item = relative(item)
                elif key == 'error' and isinstance(item, str):
                    item = item.replace(prefix, '').replace(base, root.name)
                result[key] = sanitize(item)
            return result
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        return value

    return sanitize(obj)


def format_id(registry: Any, value: str, /) -> str:
    '''Return the ID or alias of a format in `registry` as it was registered, matching `value` ignoring case, as the CLI does.

       `value` is returned unchanged if it does not match any of them, for the caller to report.'''
    lookup: dict[str, str] = {str(x).lower(): str(x) for x in (*registry, *registry.aliases)}
    return lookup.get(value.lower(), value)


def format_ids(registry: Any, values: Iterable[str] | None, /) -> tuple[str, ...]:
    '''Return `values` resolved with format_id(), or no IDs for None.'''
    return tuple(format_id(registry, value) for value in values or ())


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
        registry = _registry(kind)
        detected = registry.detect_format(file=path, formats=format_ids(registry, formats), **kwargs)
    except OSError as e:
        raise ToolError(f'Failed to open file {filename}: {e}') from e

    return {'result': {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}}


def _load_rom(
    path: Path, filename: str, options: ROMOptions, patches: tuple[Patch, ...] = (), limits: PatchLimits = DEFAULT_LIMITS,
    *, follow_playlists: bool = False, raw_fallback: bool | None = None,
) -> ROM:
    '''Load a ROM from a submitted file, converting errors to ToolError.

       Playlists only open the files they name with `follow_playlists`,
       which is only for server-local files.'''
    format, skip_rom, skip_container = options
    skip_rom = raw_fallback_exclusions(skip_rom, raw_fallback)

    def load(rom_cls: type[ROM] | CompoundFormat[ROM, _CompoundROMMeta]) -> ROM:
        if isinstance(rom_cls, type) and issubclass(rom_cls, PlaylistROM):
            if patches:
                raise ToolError('Playlist ROMs do not support submitted patches')
            return rom_cls(path, skip_container_formats=skip_container, follow_playlist_targets=follow_playlists)
        if patches:
            return rom_cls(path, patches=patches, autopatch=False, skip_container_formats=skip_container, patch_limits=limits)
        return rom_cls(path, autopatch=False, skip_container_formats=skip_container)

    if format is not None:
        format = format_id(FORMAT_REGISTRY, format)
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
                path, patches=patches, autopatch=False, skip_formats=skip_rom, skip_container_formats=skip_container,
                patch_limits=limits, last_resort=raw_fallback is True,
            )
        else:
            detected = FORMAT_REGISTRY.detect_format(
                path, skip_formats=skip_rom, skip_container_formats=skip_container, last_resort=raw_fallback is True,
            )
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


def _rom(
    roms: ROMCache, path: Path, filename: str, options: ROMOptions, *, follow_playlists: bool = False, raw_fallback: bool | None = None,
) -> contextlib.AbstractContextManager[ROM]:
    '''Provide the ROM loaded from a submitted file, opening the files a playlist names only with `follow_playlists`.

       ROMs are reused by later calls in the same process with the same
       file and options, and calls using the same ROM are serialized.'''
    return roms.use(
        path, options, lambda: _load_rom(path, filename, options, follow_playlists=follow_playlists, raw_fallback=raw_fallback),
        follow_playlists=follow_playlists, raw_fallback=raw_fallback,
    )


@contextlib.contextmanager
def _local_rom(
    roms: ROMCache, path: Path, filename: str, options: ROMOptions, cache: CacheConfig | None, *, follow_playlists: bool = False,
    raw_fallback: bool | None = None,
) -> Generator[ROM, None, None]:
    '''Provide a ROM as _rom() does, taking the hashes that are known from the ROM cache if its settings are given.

       `cache` MUST be None for files that a client submitted. The hashes
       that the block computes are added to the cache, unless it raises an
       exception.'''
    opened = None if cache is None else open_rom_cache(cache)

    if opened is None:
        with _rom(roms, path, filename, options, follow_playlists=follow_playlists, raw_fallback=raw_fallback) as rom:
            yield rom
        return

    format, skip_rom, skip_container = options

    def load(known: str | None) -> contextlib.AbstractContextManager[ROM]:
        chosen = (format if known is None else known, skip_rom, skip_container)
        return _rom(roms, path, filename, chosen, follow_playlists=follow_playlists, raw_fallback=raw_fallback)

    settings = _load_settings(path, options, follow_playlists=follow_playlists, raw_fallback=raw_fallback)

    try:
        with cached_rom(opened, settings, load) as cached:
            yield cached.rom()
    finally:
        opened.flush()


def _load_settings(path: Path, options: ROMOptions, *, follow_playlists: bool, raw_fallback: bool | None) -> LoadSettings:
    '''Return the settings that the ROM cache identifies a ROM loaded by _load_rom() with.'''
    format, skip_rom, skip_container = options
    return LoadSettings(
        path=path, format=format, skip_formats=frozenset(skip_rom), skip_container_formats=frozenset(skip_container),
        follow_playlists=follow_playlists, raw_fallback=raw_fallback,
    )


def rom_info(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    skip_hashes: bool,
    hashes: tuple[str, ...],
    *,
    raw_fallback: bool,
    cache: CacheConfig | None = None,
) -> dict[str, Any]:
    '''Dump all information about a ROM, reporting only the hashes named in `hashes`, or none if `skip_hashes` is true.'''
    opened = None if cache is None else open_rom_cache(cache)
    if opened is None:
        with _rom(roms, path, filename, options, raw_fallback=raw_fallback) as rom:
            info = rom.serializable_info_without_hashes() if skip_hashes else rom.serializable_info_with_hashes(hashes)
    else:
        format, skip_rom, skip_container = options
        settings = _load_settings(path, options, follow_playlists=False, raw_fallback=raw_fallback)

        def load(_cached: CachedROM, known: str | None) -> contextlib.AbstractContextManager[ROM]:
            chosen = format if known is None else known
            return contextlib.nullcontext(_load_rom(path, filename, (chosen, skip_rom, skip_container), raw_fallback=raw_fallback))

        try:
            info = cached_rom_info(opened, settings, load, hashes=None if skip_hashes else hashes)
        finally:
            opened.flush()
    return {'result': sanitize_paths(info, path, filename)}


def lr_crc(
    roms: ROMCache, path: Path, filename: str, options: ROMOptions, *, cache: CacheConfig | None = None, derived: bool = False,
) -> dict[str, Any]:
    '''Return the libretro CRC identifier of a ROM, or its derived one if `derived` is set.'''
    with _local_rom(roms, path, filename, options, cache) as rom:
        try:
            return {'result': rom.hashes['libretro_derived_id' if derived else 'libretro_crc']}
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error


def database_match(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    collection: DatabaseCollection,
    label: str,
    min_match: str = 'DERIVED_IDENTIFIER',
    entry_filter: EntryFilter | None = None,
    match_hashes: Sequence[str] | None = None,
    match_headered: bool = True,
    *,
    raw_fallback: bool | None = None,
    cache: CacheConfig | None = None,
) -> dict[str, Any]:
    '''Match a ROM against the parsed collections of managed databases.

       The collection is the one kept by the database plugins of the
       calling process, so the connections to the match indexes of its
       caches are reused across calls. `label` names the databases in
       errors. Matches of entries that `entry_filter` rejects are only
       counted. If `match_hashes` is given, it names the hashes to match
       files by instead of the FILE_HASHES, and the result has a list of
       `warnings` naming the databases that record none of them.'''
    from frit.core.dat.match import MatchKind, MatchSubject
    from frit.core.dat.types import FILE_HASHES

    with _local_rom(roms, path, filename, options, cache, raw_fallback=raw_fallback) as rom:
        try:
            subject = MatchSubject(rom, FILE_HASHES if match_hashes is None else match_hashes, match_headered=match_headered)
            result = collection.with_filter(entry_filter).match_subject_filtered(subject, minimum=MatchKind[min_match])
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Matching against the {label} failed: {error}') from error

    output: dict[str, Any] = {
        'matched': bool(result.matches),
        'matches': [match.serializable_info for match in result.matches],
        'filtered': len(result.filtered),
        'errors': [],
    }

    if match_hashes is not None:
        output['warnings'] = list(match_hash_warnings(collection, match_hashes))

    return {'result': output}


def ra_hash(
    roms: ROMCache, path: Path, filename: str, options: ROMOptions, *, follow_playlists: bool = False, cache: CacheConfig | None = None,
) -> dict[str, Any]:
    '''Return the RetroAchievements hash of a ROM, following playlists only with `follow_playlists`.'''
    with _local_rom(roms, path, filename, options, cache, follow_playlists=follow_playlists) as rom:
        if rom.META.ra_hash.NAME == 'Not Supported':
            raise ToolError(f'{rom.META.name} ROMs are not supported by RetroAchievements')
        try:
            value = rom.hashes['retroachievements_hash']
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error
        if not value:
            if isinstance(rom, PlaylistROM) and not follow_playlists:
                raise ToolError(f'{filename} is a playlist; submit the media named by its first entry instead')
            raise ToolError(f'No RetroAchievements hash could be computed for {filename}')
        return {'result': value}


def ra_lookup(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    cache: RetroAchievementsCache,
    console: int | None = None,
    consoles: tuple[int, ...] | None = None,
    *,
    follow_playlists: bool = False,
    entry_filter: EntryFilter | None = None,
    rom_cache: CacheConfig | None = None,
) -> dict[str, Any]:
    '''Look up a ROM in RetroAchievements, following playlists only with `follow_playlists`.

       Matches of games that `entry_filter` rejects are only counted.'''
    from frit.core.dat.retroachievements.lookup import lookup

    with _local_rom(roms, path, filename, options, rom_cache, follow_playlists=follow_playlists) as rom:
        try:
            matches = lookup(rom, cache=cache, console=console, consoles=consoles)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(str(error)) from error

        kept = [match for match in matches if entry_filter is None or entry_filter(match.entry)]
        return {'result': {
            'matched': bool(kept),
            'matches': [m.serializable_info for m in kept],
            'filtered': len(matches) - len(kept),
            'errors': [],
        }}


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


def check_cat_size(count: int, limit: int) -> None:
    '''Reject an oversized range of a file requested through a cat tool.'''
    if count > limit:
        raise ToolError(f'Reading {count} bytes exceeds the limit of {limit} bytes; use offset and length to read in parts')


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
            if max_cat_size is not None:
                check_cat_size(count, max_cat_size)
            entry.seek(offset)
            return {'result': base64.b64encode(entry.read(count)).decode('ascii')}
        except (OSError, ValueError, FRITException, NotImplementedError) as error:
            raise ToolError(str(error)) from error


def _load_patch(path: Path, filename: str, format: str | None, skip_patch: tuple[str, ...], limits: PatchLimits) -> Patch:
    '''Load a submitted patch, converting errors to ToolError.'''
    if format is not None:
        format = format_id(PATCH_REGISTRY, format)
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


def patch_info(
    _roms: ROMCache, path: Path, filename: str, format: str | None, skip_patch: tuple[str, ...], limits: PatchLimits,
) -> dict[str, Any]:
    '''Dump information about a patch.'''
    patch = _load_patch(path, filename, format, skip_patch, limits)
    info = patch.serializable_info
    if isinstance(info, dict) and info.get('name') == str(path):
        info['name'] = safe_filename(filename)
    return {'result': sanitize_paths(info, path, filename)}


def _load_container(
    path: Path, filename: str, format: str | None, skip_container: tuple[str, ...], *, check_structure: bool = True,
) -> Container:
    if format is not None:
        format = format_id(CONTAINER_REGISTRY, format)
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


def container_info(
    _roms: ROMCache, path: Path, filename: str, format: str | None, skip_container: tuple[str, ...],
) -> dict[str, Any]:
    '''Dump information about a container.'''
    container = _load_container(path, filename, format, skip_container)
    info = container.serializable_info
    return {'result': sanitize_paths(info, path, filename)}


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


def load_dat(
    path: Path, filename: str, format: str | None, skip_dat: tuple[str, ...], skip_container: tuple[str, ...],
) -> FileDatabase:
    '''Load a DAT file as `format`, or as the one format detected for it, raising ToolError if that fails.'''
    from frit.core.dat.registry import DATABASE_REGISTRY

    if format is not None:
        format = format_id(DATABASE_REGISTRY, format)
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


    return dat


def dat_info(
    _roms: ROMCache,
    path: Path,
    filename: str,
    format: str | None,
    skip_dat: tuple[str, ...],
    skip_container: tuple[str, ...],
) -> dict[str, Any]:
    '''Dump information about a DAT file.'''
    dat = load_dat(path, filename, format, skip_dat, skip_container)
    info = dat.serializable_info
    return {'result': sanitize_paths(info, path, filename)}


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
    match_hashes: Sequence[str],
    *,
    match_headered: bool = True,
    raw_fallback: bool,
    hide_root: bool = False,
    entry_filter: EntryFilter | None = None,
    rom_cache: CacheConfig | None = None,
) -> dict[str, Any]:
    '''Match a ROM against the DATs at `dat_path`, only counting matches of entries that `entry_filter` rejects.

       `scan` holds keyword arguments for DatabaseCollection.scan(), and
       `disk_cache` the directory and largest number of entries of the DAT
       disk cache to use, if any. `match_hashes` names the hashes to match
       files by. `dat_filename` is the filename of a
       submitted DAT, whose path is replaced with it in the result. With
       `hide_root`, paths are shown relative to `dat_path`, or as its name
       when it is a file, as described for relative_paths().'''
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.diskcache import DiskCache
    from frit.core.dat.match import MatchKind, MatchSubject

    cache = DiskCache(disk_cache[0], max_entries=disk_cache[1]) if disk_cache is not None else None

    try:
        collection = DatabaseCollection.scan(dat_path, disk_cache=cache, read_entries=True, **scan).with_filter(entry_filter)
    except (FRITException, OSError, ValueError) as e:
        message = f'Failed to load DATs from {dat_label}: {e}'
        raise ToolError(relative_paths({'error': message}, dat_path)['error'] if hide_root else message) from e

    # Concurrent calls in one process share the threads they may use through frit.core.threads.reserve_threads().
    with _local_rom(roms, path, filename, options, rom_cache, raw_fallback=raw_fallback) as rom:
        result = collection.match_subject_filtered(MatchSubject(rom, match_hashes, match_headered=match_headered), minimum=MatchKind[min_match])

    output: dict[str, Any] = {
        'matched': bool(result.matches),
        'matches': [m.serializable_info for m in result.matches],
        'filtered': len(result.filtered),
        'errors': [e.serializable_info for e in collection.errors],
        'warnings': list(match_hash_warnings(collection, match_hashes)),
    }

    if dat_filename is not None:
        output = sanitize_paths(output, dat_path, dat_filename)
    elif hide_root:
        output = relative_paths(output, dat_path)

    return {'result': output}


__all__: Final = (
    'FormatKind',
    'ROMCache',
    'ROMOptions',
    'container_info',
    'container_verify',
    'dat_info',
    'dat_match',
    'database_match',
    'detect',
    'load_dat',
    'lr_crc',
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


@contextlib.contextmanager
def rom_file_reader(entry: ROMFSFile) -> Generator[ROBinaryFile, None, None]:
    '''Read an entry owned by the ROM without closing it.'''
    from typing import cast

    entry.seek(0)
    yield cast('ROBinaryFile', entry)
