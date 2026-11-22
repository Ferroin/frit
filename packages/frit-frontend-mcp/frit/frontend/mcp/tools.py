# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool implementations for the frit MCP server frontend.'''

import contextlib

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
lazy import base64
lazy import functools
lazy import hashlib
lazy import importlib.util
lazy import os
lazy import tempfile

lazy from collections import OrderedDict
lazy from pathlib import Path
lazy from threading import Condition, Lock, RLock

from frit.config.model import MAX_CAT_SIZE, SUBMISSION_CACHE_SIZE
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSFile
lazy from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
lazy from frit.core.threads import set_max_threads
lazy from frit.core.types.exceptions import FRITException
lazy from mcp.server.mcpserver.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator
    from typing import Final, Self

    from frit.config import Config
    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM
    from frit.core.types.format import AutodetectionRegistry, LiteAutodetectionRegistry

#: A format registry whose excluded format IDs can be normalized.
type _ExclusionRegistry = AutodetectionRegistry[Any, Any] | LiteAutodetectionRegistry[Any]


#: Number of Base64 characters decoded at once by _decode_chunks() and hashed at once by _text_digest(), which MUST be a multiple
#: of four.
DECODE_CHUNK_SIZE: Final = 4 << 20


def _decode_chunks(data: str) -> Iterator[bytes]:
    '''Decode a Base64 string in chunks, never holding the whole decoded data in memory.

       This accepts exactly the input base64.b64decode() accepts with
       `validate=True`. Padding is only valid in the last chunk, since
       nothing may follow it.'''
    for start in range(0, len(data), DECODE_CHUNK_SIZE):
        chunk = data[start:start + DECODE_CHUNK_SIZE]
        try:
            if '=' in chunk and start + DECODE_CHUNK_SIZE < len(data):
                raise ValueError('Excess data after padding')
            yield base64.b64decode(chunk, validate=True)
        except Exception as e:
            raise ToolError(f'Invalid base64-encoded file data: {e}') from e


def _text_digest(data: str) -> bytes:
    '''Return the SHA-256 digest of the ASCII text of Base64 `data`, encoding it in chunks.

       Text that is not ASCII is rejected, as it cannot be valid Base64.'''
    digest = hashlib.sha256()

    for start in range(0, len(data), DECODE_CHUNK_SIZE):
        try:
            digest.update(data[start:start + DECODE_CHUNK_SIZE].encode('ascii'))
        except UnicodeEncodeError as e:
            raise ToolError(f'Invalid base64-encoded file data: {e}') from e

    return digest.digest()


def _safe_filename(filename: str) -> str:
    '''Sanitize filename to a secure basename.'''
    name = Path(filename).name.strip()
    if not name:
        raise ToolError('A valid, non-empty filename must be specified')
    return name


class _Submission:
    '''A submitted file, stored in a private temporary directory.

       `users` counts the calls currently using the file, and `evicted`
       is set once it has left its store. The directory is removed once
       both are true.

       `roms` holds the ROMs loaded from the file, keyed by the options
       they were loaded with, so that values they compute on demand, such
       as hashes, are reused by later calls. `lock` MUST be held while
       accessing `roms` or using a ROM from it, as ROMs are not safe for
       concurrent use.'''
    __slots__ = ('directory', 'evicted', 'lock', 'path', 'roms', 'users')

    def __init__(self: Self, directory: tempfile.TemporaryDirectory[str], path: Path) -> None:
        self.directory = directory
        self.path = path
        self.users = 0
        self.evicted = False
        self.lock = RLock()
        self.roms: dict[tuple[str | None, tuple[str, ...], tuple[str, ...]], tuple[RLock, ROM]] = {}


class _SubmissionStore:
    '''Temporary files for submitted data, reused for identical submissions.

       Files are identified by the SHA-256 digest of their Base64-encoded
       contents and their sanitized filename, so that finding a stored
       file does not require decoding the data. Identical contents that
       are encoded differently are stored separately, which is harmless.
       Up to SUBMISSION_CACHE_SIZE files are
       kept after the calls using them return, so later calls with the
       same file get the same path, and with it the caches of frit.core
       that are keyed on paths, such as that of open_file(). The files
       are never modified once written, so a reused path always holds
       the submitted data. Files are removed once evicted and unused, or
       when the process exits.

       All methods are safe for concurrent use from multiple threads.'''
    __slots__ = ('__entries', '__lock', '__maxsize')

    def __init__(self: Self, maxsize: int = SUBMISSION_CACHE_SIZE) -> None:
        self.__entries: OrderedDict[tuple[bytes, str], _Submission] = OrderedDict()
        self.__lock = Lock()
        self.__maxsize = maxsize

    @staticmethod
    def __remove(entry: _Submission) -> None:
        entry.directory.cleanup()

    def __lookup(self: Self, key: tuple[bytes, str]) -> _Submission | None:
        '''Return the entry for a key, marked as used, or None if there is none.'''
        with self.__lock:
            entry = self.__entries.get(key)

            if entry is not None:
                self.__entries.move_to_end(key)
                entry.users += 1

            return entry

    def __add(self: Self, key: tuple[bytes, str], new: _Submission) -> tuple[_Submission, list[_Submission]]:
        '''Add an entry unless another thread added one first, returning the used entry and the entries to remove.'''
        with self.__lock:
            entry = self.__entries.get(key)

            if entry is not None:
                self.__entries.move_to_end(key)
                entry.users += 1
                removed = [new]
            else:
                entry = self.__entries[key] = new
                entry.users += 1
                removed = []

                while len(self.__entries) > self.__maxsize:
                    _, old = self.__entries.popitem(last=False)
                    old.evicted = True
                    if not old.users:
                        removed.append(old)

        return entry, removed

    @contextlib.contextmanager
    def file(self: Self, data: str, filename: str) -> Generator[Path, None, None]:
        '''Provide the path of a temporary file holding the Base64 `data`, named after `filename`.'''
        with self.submission(data, filename) as entry:
            yield entry.path

    @contextlib.contextmanager
    def submission(self: Self, data: str, filename: str) -> Generator[_Submission, None, None]:
        '''Provide the stored submission of the Base64 `data`, named after `filename`.

           The data is identified without decoding it, and is decoded in
           chunks while writing it if it is not already stored.'''
        name = _safe_filename(filename)
        key = (_text_digest(data), name)
        entry = self.__lookup(key)

        if entry is None:
            directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)

            try:
                path = Path(directory.name) / name

                with path.open('xb') as output:
                    for chunk in _decode_chunks(data):
                        output.write(chunk)
            except BaseException:
                directory.cleanup()
                raise

            entry, removed = self.__add(key, _Submission(directory, path))

            for old in removed:
                self.__remove(old)

        try:
            yield entry
        finally:
            with self.__lock:
                entry.users -= 1
                remove = entry.evicted and not entry.users

            if remove:
                self.__remove(entry)

    def set_maxsize(self: Self, maxsize: int) -> None:
        '''Update the maximum number of cached submissions, evicting any excess unused entries.'''
        with self.__lock:
            self.__maxsize = maxsize
            removed: list[_Submission] = []

            while len(self.__entries) > self.__maxsize:
                _, old = self.__entries.popitem(last=False)
                old.evicted = True
                if not old.users:
                    removed.append(old)

        for entry in removed:
            self.__remove(entry)

    def clear(self: Self) -> None:
        '''Evict all stored submissions, removing unused ones immediately.'''
        with self.__lock:
            evicted = list(self.__entries.values())
            self.__entries.clear()
            removed: list[_Submission] = []

            for entry in evicted:
                entry.evicted = True
                if not entry.users:
                    removed.append(entry)

        for entry in removed:
            self.__remove(entry)


def _excluded(registry: _ExclusionRegistry, ids: list[str] | None, default: tuple[str, ...]) -> tuple[str, ...]:
    '''Return the format IDs to exclude, given by a tool call or else taken from the configuration, normalized by the registry.

    Normalizing loads the plugins providing formats for the registry, and logs a warning for and drops unknown IDs.
    '''
    return registry.normalize_excluded(default if ids is None else ids)


def _sanitize_paths(obj: Any, client_filename: str) -> Any:
    '''Replace temporary paths in serializable metadata dictionaries with the client filename.'''
    if isinstance(obj, dict):
        new_dict: dict[str, Any] = {}
        for k, v in obj.items():
            if k == 'path' and isinstance(v, str):
                new_dict[k] = client_filename
            elif k == 'name' and isinstance(v, str) and (client_filename in v or v.endswith(client_filename)):
                new_dict[k] = client_filename
            else:
                new_dict[k] = _sanitize_paths(v, client_filename)
        return new_dict
    elif isinstance(obj, list):
        return [_sanitize_paths(item, client_filename) for item in obj]
    return obj


@dataclass(frozen=True, kw_only=True, slots=True)
class _ToolSnapshot:
    '''Immutable snapshot of configuration values used by MCP tools.'''

    config: Config
    default_exclude_rom: tuple[str, ...]
    default_exclude_patch: tuple[str, ...]
    default_exclude_container: tuple[str, ...]
    default_exclude_dat: tuple[str, ...]
    patch_limits: PatchLimits
    max_cat_size: int | None

    @classmethod
    def from_config(cls: type[_ToolSnapshot], config: Config) -> _ToolSnapshot:
        '''Build a _ToolSnapshot from `config`.'''
        return cls(
            config=config,
            default_exclude_rom=config.exclude_formats.rom,
            default_exclude_patch=config.exclude_formats.patch,
            default_exclude_container=config.exclude_formats.container,
            default_exclude_dat=config.exclude_formats.dat,
            patch_limits=config.limits.patch.to_patch_limits(),
            max_cat_size=config.mcp.max_cat_size if config.mcp is not None else MAX_CAT_SIZE,
        )


class _RWLock:
    '''Writer-preferring reader-writer lock coordinating concurrent tool calls with live reloads.'''

    __slots__ = ('__cond', '__readers', '__writers_waiting', '__writing')

    def __init__(self: Self) -> None:
        self.__cond = Condition(Lock())
        self.__readers = 0
        self.__writers_waiting = 0
        self.__writing = False

    @contextlib.contextmanager
    def read(self: Self) -> Generator[None, None, None]:
        with self.__cond:
            self.__cond.wait_for(lambda: not self.__writing and self.__writers_waiting == 0)
            self.__readers += 1

        try:
            yield
        finally:
            with self.__cond:
                self.__readers -= 1

                if self.__readers == 0:
                    self.__cond.notify_all()

    @contextlib.contextmanager
    def write(self: Self) -> Generator[None, None, None]:
        with self.__cond:
            self.__writers_waiting += 1

            try:
                self.__cond.wait_for(lambda: not self.__writing and self.__readers == 0)
                self.__writing = True
            finally:
                self.__writers_waiting -= 1

        try:
            yield
        finally:
            with self.__cond:
                self.__writing = False
                self.__cond.notify_all()


class ToolState:
    '''Mutable state shared by MCP tool functions, supporting atomic live configuration updates.'''

    __slots__ = ('__rwlock', 'snapshot', 'submissions')

    def __init__(self: Self, config: Config) -> None:
        cache_size = config.mcp.submission_cache_size if config.mcp is not None else SUBMISSION_CACHE_SIZE
        self.__rwlock = _RWLock()
        self.submissions = _SubmissionStore(maxsize=cache_size)
        self.snapshot = _ToolSnapshot.from_config(config)
        set_max_threads(config.concurrency.reader_threads)

    def read_lock(self: Self) -> contextlib.AbstractContextManager[None]:
        '''Acquire the shared reader lock for executing an MCP tool call.'''
        return self.__rwlock.read()

    def write_lock(self: Self) -> contextlib.AbstractContextManager[None]:
        '''Acquire the exclusive writer lock for applying a live configuration/plugin reload.'''
        return self.__rwlock.write()

    def update(self: Self, config: Config) -> None:
        '''Apply `config` to core settings and tool snapshots, and clear cached submissions.'''
        set_max_threads(config.concurrency.reader_threads)
        cache_size = config.mcp.submission_cache_size if config.mcp is not None else SUBMISSION_CACHE_SIZE
        self.snapshot = _ToolSnapshot.from_config(config)
        self.submissions.set_maxsize(cache_size)
        self.submissions.clear()


def create_tools(config: Config, *, state: ToolState | None = None) -> dict[str, Callable[..., dict[str, Any]]]:
    '''Create all MCP tool functions configured with the provided Config.'''
    state = ToolState(config) if state is None else state
    submissions = state.submissions

    def rom_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported ROM formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(FORMAT_REGISTRY.keys())
        if aliases:
            formats |= set(FORMAT_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def rom_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified ROM format ID.'''
        if format_id not in FORMAT_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized ROM format ID')
        meta = FORMAT_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def rom_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run ROM format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with submissions.file(data, filename) as path:
            snap = state.snapshot
            skip_rom = _excluded(FORMAT_REGISTRY, exclude_rom_formats, snap.default_exclude_rom)
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = FORMAT_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_rom,
                    skip_container_formats=skip_container,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    @contextlib.contextmanager
    def load_rom(
        data: str, filename: str, format: str | None,
        exclude_rom_formats: list[str] | None, exclude_container_formats: list[str] | None,
    ) -> Generator[ROM, None, None]:
        '''Load submitted ROM bytes without enabling access to adjacent local files.

           ROMs are reused by later calls with the same data, filename, and
           options, and calls using the same ROM are serialized.'''
        snap = state.snapshot
        skip_rom = _excluded(FORMAT_REGISTRY, exclude_rom_formats, snap.default_exclude_rom)
        skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
        key = (format, skip_rom, skip_container)

        with submissions.submission(data, filename) as entry:
            with entry.lock:
                if key not in entry.roms:
                    entry.roms[key] = (RLock(), _load_rom(entry.path, filename, format, skip_rom, skip_container))

                rom_lock, rom = entry.roms[key]

            with rom_lock:
                yield rom

    def _load_rom(path: Path, filename: str, format: str | None, skip_rom: tuple[str, ...], skip_container: tuple[str, ...]) -> ROM:
        '''Load a ROM from a submitted file, converting errors to ToolError.'''
        if format is not None:
            if format not in FORMAT_REGISTRY:
                raise ToolError(f'{format} is not a recognized ROM format ID')
            rom_cls = FORMAT_REGISTRY[format]
            try:
                rom = rom_cls(path, autopatch=False, skip_container_formats=skip_container)
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e
            except FRITException as e:
                raise ToolError(f'Parsing {filename} as {format} ROM failed: {e}') from e
        else:
            try:
                detected = FORMAT_REGISTRY.detect_format(
                    path,
                    skip_formats=skip_rom,
                    skip_container_formats=skip_container,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            match detected:
                case []:
                    raise ToolError(f'Could not determine format of {filename}')
                case [(matched_fmt, _)]:
                    try:
                        rom = matched_fmt(path, autopatch=False, skip_container_formats=skip_container)
                    except (OSError, IOError) as e:
                        raise ToolError(f'Failed to open file {filename}: {e}') from e
                    except FRITException as e:
                        raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} ROM failed: {e}') from e
                case formats:
                    format_ids = ', '.join(x[0].META.id for x in formats)
                    raise ToolError(f'Multiple ROM formats detected for {filename}: {format_ids}. Please specify a format.')

        return rom

    def rom_info_dump(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump all information about a ROM from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            info = _sanitize_paths(rom.serializable_info, _safe_filename(filename))
            return {'result': info}

    def ra_hash(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Return the RetroAchievements hash of submitted ROM bytes.

        data must be Base64 file content; filename is required.
        Automatic patch discovery is disabled, as for rom_info_dump.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            if rom.META.ra_hash.NAME == 'Not Supported':
                raise ToolError(f'{rom.META.name} ROMs are not supported by RetroAchievements')
            try:
                return {'result': rom.hashes['retroachievements_hash']}
            except (FRITException, OSError, ValueError) as error:
                raise ToolError(str(error)) from error

    def rom_fs_list(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, object]:
        '''List ROM filesystem entries as name/type mappings (the CLI rom fs ls command).

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses POSIX separators beneath a virtual root containing all named filesystem parts.
        A leading / is accepted; / or . selects the root. Directories list immediate children;
        file paths list only the file itself. Paths cannot escape the virtual root.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                name, entry = resolve_path(rom, path, follow=False)
                return {'result': list_entries(name, entry)}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

    def rom_fs_stat(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, object]:
        '''Return ROM entry metadata, including name, type, size, and recorded timestamps.

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        Unknown directory sizes are null. Additional metadata depends on the filesystem;
        valid recorded timestamps use ISO 8601 strings, retaining timezone and date-only precision.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                name, entry = resolve_path(rom, path, follow=False)
                return {'result': stat_entry(name, entry)}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

    def rom_fs_cat(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        offset: int = 0,
        length: int | None = None,
    ) -> dict[str, object]:
        '''Return a ROM file's exact bytes as a Base64 string in result; directories are errors.

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        offset and length select a byte range, by default the whole file; a range past the end is shortened.
        Reads larger than the configured mcp.max-cat-size are errors, so large files must be read in ranges.
        The result is always Base64 binary data, without text decoding or an added newline.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')

        snap = state.snapshot

        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                _, entry = resolve_path(rom, path)
                if not isinstance(entry, ROMFSFile):
                    raise ToolError(f'Is a directory: {path}')
                count = max(entry.seek(0, os.SEEK_END) - offset, 0)
                count = count if length is None else min(count, length)
                max_cat_size = snap.max_cat_size
                if max_cat_size is not None and count > max_cat_size:
                    raise ToolError(
                        f'Reading {count} bytes exceeds the limit of {max_cat_size} bytes; use offset and length to read in parts',
                    )
                entry.seek(offset)
                return {'result': base64.b64encode(entry.read(count)).decode('ascii')}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

    def patch_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported patch formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(PATCH_REGISTRY.keys())
        if aliases:
            formats |= set(PATCH_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def patch_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified patch format ID.'''
        if format_id not in PATCH_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized patch format ID')
        meta = PATCH_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def patch_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run patch format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with submissions.file(data, filename) as path:
            skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, state.snapshot.default_exclude_patch)
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = PATCH_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_patch,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    def patch_info(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a patch from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with submissions.file(data, filename) as path:
            snap = state.snapshot
            skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
            if format is not None:
                if format not in PATCH_REGISTRY:
                    raise ToolError(f'{format} is not a recognized patch format ID')
                try:
                    patch = PATCH_REGISTRY[format](path, limits=snap.patch_limits)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e
                except (FRITException, ValueError) as e:
                    raise ToolError(f'Parsing {filename} as {format} patch failed: {e}') from e
            else:
                try:
                    detected = PATCH_REGISTRY.detect_format(path, skip_formats=skip_patch)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                match detected:
                    case []:
                        raise ToolError(f'Could not determine format of {filename}')
                    case [(matched_fmt, _)]:
                        try:
                            patch = matched_fmt(path, limits=snap.patch_limits)
                        except (OSError, IOError) as e:
                            raise ToolError(f'Failed to open file {filename}: {e}') from e
                        except (FRITException, ValueError) as e:
                            raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} patch failed: {e}') from e
                    case formats:
                        format_ids = ', '.join(x[0].META.id for x in formats)
                        raise ToolError(f'Multiple patch formats detected for {filename}: {format_ids}. Please specify a format.')

            info = _sanitize_paths(patch.serializable_info, _safe_filename(filename))
            return {'result': info}

    def container_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported container formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(CONTAINER_REGISTRY.keys())
        if aliases:
            formats |= set(CONTAINER_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def container_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified container format ID.'''
        if format_id not in CONTAINER_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized container format ID')
        meta = CONTAINER_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def container_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run container format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with submissions.file(data, filename) as path:
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = CONTAINER_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_container,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    def container_info(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a container from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with submissions.file(data, filename) as path:
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)

            if format is not None:
                if format not in CONTAINER_REGISTRY:
                    raise ToolError(f'{format} is not a recognized container format ID')
                fmt = CONTAINER_REGISTRY[format]
                try:
                    if not fmt.check_structure(path):
                        raise ToolError(f'Parsing {filename} as {format} container failed')
                    container = fmt(path)
                except ToolError:
                    raise
                except Exception as e:
                    raise ToolError(f'Parsing {filename} as {format} container failed: {e}') from e
            else:
                try:
                    detected = CONTAINER_REGISTRY.detect_format(path, skip_formats=skip_container)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                match detected:
                    case []:
                        raise ToolError(f'Could not determine format of {filename}')
                    case [(matched_fmt, _)]:
                        try:
                            if not matched_fmt.check_structure(path):
                                raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed')
                            container = matched_fmt(path)
                        except ToolError:
                            raise
                        except Exception as e:
                            raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed: {e}') from e
                    case formats:
                        format_ids = ', '.join(x[0].META.id for x in formats)
                        raise ToolError(f'Multiple container formats detected for {filename}: {format_ids}. Please specify a format.')

            info = _sanitize_paths(container.serializable_info, _safe_filename(filename))
            return {'result': info}

    tools: dict[str, Callable[..., dict[str, Any]]] = {
        'rom_format_list': rom_format_list,
        'rom_format_info': rom_format_info,
        'rom_format_detect': rom_format_detect,
        'rom_info_dump': rom_info_dump,
        'ra_hash': ra_hash,
        'rom_fs_list': rom_fs_list,
        'rom_fs_stat': rom_fs_stat,
        'rom_fs_cat': rom_fs_cat,
        'patch_format_list': patch_format_list,
        'patch_format_info': patch_format_info,
        'patch_format_detect': patch_format_detect,
        'patch_info': patch_info,
        'container_format_list': container_format_list,
        'container_format_info': container_format_info,
        'container_format_detect': container_format_detect,
        'container_info': container_info,
    }

    if importlib.util.find_spec('frit.dat') is not None:
        from frit.dat.collection import DatabaseCollection
        from frit.dat.diskcache import DiskCache
        from frit.dat.match import MatchKind
        from frit.dat.registry import DATABASE_REGISTRY
        from frit.dat.retroachievements.lookup import lookup as lookup_ra

        def ra_lookup(
            data: str,
            filename: str,
            format: str | None = None,
            exclude_rom_formats: list[str] | None = None,
            exclude_container_formats: list[str] | None = None,
            source: str | None = None,
            api_key: str | None = None,
        ) -> dict[str, Any]:
            '''Look up submitted ROM bytes in RetroAchievements.

            data must be Base64 file content; filename is required.
            source accepts local or remote, defaulting to local when the
            configured database contains console directories, otherwise remote.
            api_key overrides retroachievements.api-key for remote access.
            Local access uses only the configured retroachievements.local-db.
            Automatic patch discovery is disabled, as for rom_info_dump.
            '''
            with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
                ra_cfg = state.snapshot.config.retroachievements
                try:
                    matches = lookup_ra(
                        rom, local_db=ra_cfg.local_db, source=source,
                        api_key=ra_cfg.api_key if api_key is None else api_key,
                    )
                    return {'result': {'matched': bool(matches), 'matches': [m.serializable_info for m in matches], 'errors': []}}
                except (FRITException, OSError, ValueError) as error:
                    raise ToolError(str(error)) from error

        def dat_format_list(aliases: bool = False) -> dict[str, Any]:
            '''List supported DAT formats.

            Set aliases to True to also include format ID aliases.
            '''
            formats = set(DATABASE_REGISTRY.keys())
            if aliases:
                formats |= set(DATABASE_REGISTRY.aliases.keys())
            return {'result': sorted(formats)}

        def dat_format_info(format_id: str) -> dict[str, Any]:
            '''Print information about the specified DAT format ID.'''
            if format_id not in DATABASE_REGISTRY:
                raise ToolError(f'{format_id} is not a recognized DAT format ID')
            meta = DATABASE_REGISTRY[format_id].META
            return {'result': meta.serializable_info}

        def dat_format_detect(
            data: str,
            filename: str,
            formats: list[str] | None = None,
            include_all: bool = False,
            ignore_extensions: bool = False,
            exclude_dat_formats: list[str] | None = None,
            exclude_container_formats: list[str] | None = None,
        ) -> dict[str, Any]:
            '''Run DAT format autodetection on submitted file data.

            data must be a base64-encoded file representation. filename is required.
            '''
            with submissions.file(data, filename) as path:
                snap = state.snapshot
                skip_dat = _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat)
                skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
                fmt_seq = tuple(formats) if formats is not None else ()
                try:
                    detected = DATABASE_REGISTRY.detect_format(
                        file=path,
                        formats=fmt_seq,
                        skip_formats=skip_dat,
                        skip_container_formats=skip_container,
                        return_all=include_all,
                        ignore_extensions=ignore_extensions,
                    )
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
                return {'result': output}

        def dat_info(
            data: str,
            filename: str,
            format: str | None = None,
            exclude_dat_formats: list[str] | None = None,
            exclude_container_formats: list[str] | None = None,
        ) -> dict[str, Any]:
            '''Dump information about a DAT file from submitted file data.

            data must be a base64-encoded file representation. filename is required.
            '''
            with submissions.file(data, filename) as path:
                snap = state.snapshot
                skip_dat = _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat)
                skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)

                if format is not None:
                    if format not in DATABASE_REGISTRY:
                        raise ToolError(f'{format} is not a recognized DAT format ID')
                    try:
                        dat = DATABASE_REGISTRY[format](path, skip_container_formats=skip_container)
                    except (OSError, IOError) as e:
                        raise ToolError(f'Failed to open file {filename}: {e}') from e
                    except (FRITException, ValueError, IndexError) as e:
                        raise ToolError(f'Parsing {filename} as {format} DAT failed: {e}') from e
                else:
                    try:
                        detected = DATABASE_REGISTRY.detect_format(
                            path,
                            skip_formats=skip_dat,
                            skip_container_formats=skip_container,
                        )
                    except (OSError, IOError) as e:
                        raise ToolError(f'Failed to open file {filename}: {e}') from e

                    match detected:
                        case []:
                            raise ToolError(f'Could not determine format of {filename}')
                        case [(matched_fmt, _)]:
                            try:
                                dat = matched_fmt(path, skip_container_formats=skip_container)
                            except (OSError, IOError) as e:
                                raise ToolError(f'Failed to open file {filename}: {e}') from e
                            except (FRITException, ValueError, IndexError) as e:
                                raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} DAT failed: {e}') from e
                        case formats:
                            format_ids = ', '.join(x[0].META.id for x in formats)
                            raise ToolError(f'Multiple DAT formats detected for {filename}: {format_ids}. Please specify a format.')

                info = _sanitize_paths(dat.serializable_info, _safe_filename(filename))
                return {'result': info}

        def dat_match(
            data: str,
            filename: str,
            dat_data: str | None = None,
            dat_filename: str | None = None,
            format: str | None = None,
            exclude_rom_formats: list[str] | None = None,
            exclude_container_formats: list[str] | None = None,
            dat_formats: list[str] | None = None,
            exclude_dat_formats: list[str] | None = None,
            minimum: str = 'IDENTIFIER',
            recursive: bool = True,
            strict: bool = False,
        ) -> dict[str, Any]:
            '''Match a ROM from submitted file data against a submitted DAT file or the configured dats path.

            data must be a base64-encoded ROM representation and filename is required.
            To match against a custom DAT file, provide both dat_data (base64-encoded) and dat_filename.
            If both are omitted, the configured `dats` path is used instead, and the DAT files under it are cached on disk.
            '''
            if (dat_data is None) != (dat_filename is None):
                raise ToolError('Both dat_data and dat_filename must be specified when providing a custom DAT file')

            normalized_min = minimum.upper()
            if normalized_min not in MatchKind.__members__:
                raise ToolError(f'{minimum} is not a recognized match kind')
            match_kind = MatchKind[normalized_min]

            snap = state.snapshot
            cfg = snap.config
            skip_dat = _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat)
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
            dat_fmt_seq = tuple(dat_formats) if dat_formats is not None else ()

            with contextlib.ExitStack() as stack:
                disk_cache: DiskCache | None = None

                if dat_data is not None and dat_filename is not None:
                    dat_path = stack.enter_context(submissions.file(dat_data, dat_filename))
                    dat_label = dat_filename
                else:
                    if cfg.dats is None:
                        raise ToolError('No DAT file specified and no default `dats` path configured')
                    if not cfg.dats.exists():
                        raise ToolError(f'Configured DAT path {cfg.dats} does not exist')
                    if not os.access(cfg.dats, os.R_OK):
                        raise ToolError(f'Configured DAT path {cfg.dats} is not readable')
                    dat_path = cfg.dats
                    dat_label = str(cfg.dats)
                    disk_cache = DiskCache(cfg.cache.dat_path, max_entries=cfg.cache.dat.disk_entries)

                try:
                    collection = DatabaseCollection.scan(
                        dat_path,
                        recursive=recursive,
                        formats=dat_fmt_seq,
                        skip_formats=skip_dat,
                        skip_container_formats=skip_container,
                        strict=strict,
                        mem_entries=cfg.cache.dat.mem_entries,
                        disk_cache=disk_cache,
                    )
                except (FRITException, OSError, ValueError) as e:
                    raise ToolError(f'Failed to load DATs from {dat_label}: {e}') from e

                # Concurrent calls share the threads they may use through frit.core.threads.reserve_threads().
                with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
                    matches = collection.match(rom, minimum=match_kind)

                output: dict[str, Any] = {
                    'matched': bool(matches),
                    'matches': [m.serializable_info for m in matches],
                    'errors': [e.serializable_info for e in collection.errors],
                }
                if dat_filename is not None:
                    output = _sanitize_paths(output, _safe_filename(dat_filename))
                return {'result': output}

        tools.update({
            'dat_format_list': dat_format_list,
            'dat_format_info': dat_format_info,
            'dat_format_detect': dat_format_detect,
            'dat_info': dat_info,
            'dat_match': dat_match,
            'ra_lookup': ra_lookup,
        })

    def _wrap_tool(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        @functools.wraps(fn)
        def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with state.read_lock():
                return fn(*args, **kwargs)

        return wrapped

    return {name: _wrap_tool(fn) for name, fn in tools.items()}
