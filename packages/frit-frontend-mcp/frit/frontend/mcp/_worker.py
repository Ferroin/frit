# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Operations on submitted files shared by the MCP server and its worker processes.'''

import contextlib

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
lazy import base64
lazy import os

lazy from functools import partial
lazy from io import UnsupportedOperation
lazy from threading import RLock

from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.node import Archive, CompressedFile
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY, UnreadablePatch, load_patch
lazy from frit.core.formats._playlist import PlaylistROM
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSFile
lazy from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
lazy from frit.core.types.cache import Cache, KeyedLock
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import path_dependencies_unchanged, record_path_dependency, track_path_dependencies
lazy from frit.core.verify import failed_rom_verification, failed_verification, verify_container, verify_rom
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .submissions import safe_filename

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path
    from typing import Final, Literal, Self

    from frit.core.file.node import Container
    from frit.core.file.patch import Patch, PatchLimits
    from frit.core.rom.base import ROM, _CompoundROMMeta
    from frit.core.types.file import ROBinaryFile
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


def database_match(
    roms: ROMCache,
    path: Path,
    filename: str,
    options: ROMOptions,
    caches: tuple[Path, ...],
    mem_entries: int,
    label: str,
    min_match: str = 'IDENTIFIER',
) -> dict[str, Any]:
    '''Match a ROM against the parsed data of managed databases, given as the headers of their frit DAT caches.

       `label` names the databases in errors.'''
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.formats.frit_cache import DATCache
    from frit.core.dat.match import MatchKind

    try:
        collection = DatabaseCollection(DATCache(cache, mem_entries=mem_entries) for cache in caches)
    except (FRITException, OSError, ValueError) as error:
        raise ToolError(f'Could not load the {label}: {error}') from error

    with _rom(roms, path, filename, options) as rom:
        try:
            matches = collection.match(rom, minimum=MatchKind[min_match])
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Matching against the {label} failed: {error}') from error

    return {'result': {
        'matched': bool(matches),
        'matches': [match.serializable_info for match in matches],
        'errors': [],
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
    base_url: str | None = None,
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
                    'No local RetroAchievements database or web API key is available. Fetch the database with the '
                    'db_update tool, or set the api_key option of the retroachievements database plugin or pass api_key '
                    'to ra_lookup for remote access.',
                )
            matches = lookup(rom, local_db=local_db, source=source, api_key=api_key, console=console, base_url=base_url)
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
    'container_info',
    'container_verify',
    'dat_info',
    'dat_match',
    'database_match',
    'detect',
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


@dataclass(frozen=True, slots=True, kw_only=True)
class ContainerFile:
    '''A file whose uncompressed contents can be opened independently.'''

    opener: Callable[[], contextlib.AbstractContextManager[ROBinaryFile]]
    recorded_size: Callable[[], int | None] | None = None
    '''Returns the size recorded by the container format, or None if it does not record one.'''

    def size(self: Self) -> int:
        '''Measure the uncompressed size, including for streams without end-relative seeks.

           The size recorded by the container format is used when there is
           one, so that the data does not have to be decompressed.'''
        if self.recorded_size is not None and (recorded := self.recorded_size()) is not None:
            return recorded

        with self.opener() as stream:
            try:
                return stream.seek(0, os.SEEK_END)
            except (UnsupportedOperation, NotImplementedError):
                return sum(map(len, iter(lambda: stream.read(1024 * 1024), b'')))


type ContainerDirectory = dict[str, ContainerDirectory | ContainerFile]
type ContainerEntry = ContainerDirectory | ContainerFile


def container_root(container: Container) -> ContainerDirectory:
    '''Build a directory tree without opening member data.'''
    if isinstance(container, CompressedFile):
        return {container.file_name or container.name: ContainerFile(opener=lambda: container.open('r'), recorded_size=container.recorded_size)}
    if not isinstance(container, Archive):
        raise ToolError(f'Cannot access the contents of {container.path}')

    root: ContainerDirectory = {}
    for member in container.members:
        path = member.replace(os.sep, '/')
        parts = tuple(part for part in path.split('/') if part and part != '.')
        if path.startswith('/') or not parts or '..' in parts or '\0' in path:
            continue
        is_directory = path.endswith('/')
        directory = root
        for part in parts if is_directory else parts[:-1]:
            child = directory.setdefault(part, {})
            if isinstance(child, ContainerFile):
                raise ValueError(f'Conflicting archive paths: {member}')
            directory = child
        if not is_directory:
            if parts[-1] in directory and isinstance(directory[parts[-1]], dict):
                raise ValueError(f'Conflicting archive paths: {member}')
            directory[parts[-1]] = ContainerFile(
                opener=partial(container.open_member, member),
                recorded_size=partial(container.member_recorded_size, member),
            )
    return root


def resolve_container_entry(root: ContainerDirectory, path: str) -> tuple[str, ContainerEntry]:
    '''Resolve a POSIX path beneath the container root.'''
    entries: list[tuple[str, ContainerEntry]] = [('/', root)]
    for component in path.split('/'):
        if not component:
            continue
        name, entry = entries[-1]
        if isinstance(entry, ContainerFile):
            raise NotADirectoryError(f'Not a directory: {name}')
        if component == '..':
            if len(entries) == 1:
                raise ValueError('Path escapes the container root')
            entries.pop()
        elif component != '.':
            if component not in entry:
                raise FileNotFoundError(f'No such container path: {path}')
            entries.append((component, entry[component]))
    if path.endswith('/') and isinstance(entries[-1][1], ContainerFile):
        raise NotADirectoryError(f'Not a directory: {path}')
    return entries[-1]

@contextlib.contextmanager
def rom_file_reader(entry: ROMFSFile) -> Generator[ROBinaryFile, None, None]:
    '''Read an entry owned by the ROM without closing it.'''
    from typing import cast

    entry.seek(0)
    yield cast('ROBinaryFile', entry)
