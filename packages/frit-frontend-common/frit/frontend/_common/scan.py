# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Scanning of directories for ROMs, shared by the frontends.

   run_scan() scans a directory with a function such as scan_batch(), either
   itself or with the worker processes of an executor. Formats and hashes
   that the ROM cache knows are taken from it. Frontends pass in
   the functions that differ between them: how to choose between formats
   that match equally well, and how to show progress and errors.'''

import logging

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast
lazy import errno
lazy import os

lazy from collections import deque
lazy from concurrent.futures import FIRST_COMPLETED, wait
lazy from contextlib import nullcontext
lazy from functools import partial
lazy from pathlib import Path

from frit.core.types.exceptions import FRITException, NotFirstVolume
lazy from frit.core.file.node import Archive, Directory, DirectoryBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import PRIORITY_LAST_RESORT, FormatMatch, InvalidFormat
lazy from frit.core.util import path_fingerprint, track_path_dependencies

lazy from .rom_cache import LoadSettings, cached_roms, open_rom_cache

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Executor, Future
    from typing import Final, Self

    from frit.config.model import CacheConfig
    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM

    from .rom_cache import CachedROM, CachedROMs

__all__: Final = (
    'ChooseFormat',
    'Describe',
    'FormatChoiceRequired',
    'RunCancelled',
    'SCAN_BATCH_SIZE',
    'Scan',
    'ScanCache',
    'ScanFailure',
    'ScanObserver',
    'ScanOptions',
    'ScanReport',
    'ScanRequest',
    'ScanResult',
    'best_formats',
    'cached_scan',
    'describe_error',
    'directory_contains',
    'load_rom',
    'raw_fallback_exclusions',
    'run_scan',
    'scan_batch',
    'scan_path',
    'scan_root',
)

_LOGGER: Final = logging.getLogger(__name__)
_RAW_FORMAT: Final = 'unknown-raw'

#: The number of paths that a task of a scan looks up in the ROM cache together.
SCAN_BATCH_SIZE: Final = 8

#: A path to scan, and the ID of the format chosen to load it as, if any.
type ScanRequest = tuple[Path, str | None]

#: The secondary paths of the ROMs loaded by load_rom() during the current call of scan_path(), or None outside it.
_CLAIMS: Final[ContextVar[list[Path] | None]] = ContextVar('_CLAIMS', default=None)

#: What the ROM cache knows about the path that scan_path() scans, which load_rom() uses, or None if there is no cache.
_CACHED: Final[ContextVar[CachedROM | None]] = ContextVar('_CACHED', default=None)


class Describe[T](Protocol):
    '''Function describing a path that matched as a ROM.

       It is given the path, its best match level, the formats with that
       level as returned by best_formats(), and the ID of the format
       chosen to load it as when several of them tie, or None if none was
       chosen, to pass on to load_rom(). It returns the items to report
       for the ROM, or an empty tuple if the path is to be ignored.'''

    def __call__(
        self: Self, path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None,
    ) -> tuple[T, ...]: ...


class Scan[T](Protocol):
    '''Function scanning a path for run_scan(), such as scan_path() with all but its first and last arguments bound.

       `chosen` is the ID of the format chosen to load the path as, after
       an earlier scan of it returned the formats to choose from in
       ScanResult.tied, or None.'''

    def __call__(self: Self, path: Path, /, *, chosen: str | None = None) -> ScanResult[T]: ...


class ChooseFormat(Protocol):
    '''Function choosing the format to load a ROM as when several formats match it equally well.

       It is given the path of the ROM and the sorted IDs of the formats,
       and returns one of them. If it cannot choose one, it raises
       FRITException with a description, which does not name the path, and
       which becomes the error of the path.'''

    def __call__(self: Self, path: Path, formats: tuple[str, ...], /) -> str: ...


class FormatChoiceRequired(FRITException):
    '''Raised by load_rom() when several formats match a ROM equally well at the same priority, and none was chosen.

       `formats` holds the IDs of those formats, sorted.'''
    __slots__ = ('formats',)

    def __init__(self: Self, formats: tuple[str, ...]) -> None:
        super().__init__(f'formats {", ".join(formats)} match it equally well, and one of them has to be chosen interactively')
        self.formats = formats

    def __reduce__(self: Self) -> tuple[type[Self], tuple[tuple[str, ...]], dict[str, object] | None]:
        return type(self), (self.formats,), self.__dict__ or None


class RunCancelled(BaseException):
    '''Raised by run_scan() when the function it was given says that the run was cancelled.

       This does not derive from Exception, so that code handling the errors
       of a single file does not handle it as one.

       `errors` holds the errors found until then.'''
    __slots__ = ('errors',)

    def __init__(self: Self, errors: tuple[ScanFailure, ...] = ()) -> None:
        super().__init__('The run was cancelled')
        self.errors = errors

    def __reduce__(self: Self) -> tuple[type[Self], tuple[tuple[ScanFailure, ...]], dict[str, object] | None]:
        return type(self), (self.errors,), self.__dict__ or None


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanOptions:
    '''Options for loading the ROMs found while scanning, which are sent to worker processes along with each path.

       `excluded` is a directory that is not scanned, together with
       everything in it, even if a symbolic link under `root` leads into
       it, or None. Links to single files in it are still followed.

       `cache` holds the settings of the ROM cache, or is None to not use
       it. `all_formats` MUST be True if the result of the scan depends on
       all formats that match a ROM equally well, and not only on the one
       that it is loaded as.'''
    root: Path
    autopatch: bool
    skip_formats: tuple[str, ...]
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits
    last_resort: bool | None = None
    excluded: Path | None = None
    cache: CacheConfig | None = None
    all_formats: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanResult[T]:
    '''The result of scanning a path with scan_path().

       At most one of `items`, `ignored`, `filtered`, `error`, and `tied`
       is set, and `children` only together with `items`, if the path is a
       ROM only when it is loaded in another way. `filtered` marks a ROM that matched only DAT entries left
       out by a filter, which is otherwise ignored. If none are, the path
       is a directory or archive that did not match as a ROM, `children` lists the paths in it to scan, and `directory`
       identifies it by its device and inode numbers if it is a
       directory on the filesystem. `tied` holds the IDs of the formats
       that the path is a ROM in, as given by FormatChoiceRequired, when
       one of them has to be chosen before it can be loaded. If the path
       was already scanned in some of them, `alternatives` holds their IDs
       and the results, as pairs, and the result for the chosen format is
       used without scanning the path again. Only the chosen format then
       claims paths. `error`
       describes why the path could not be scanned, without naming it.

       `claims` holds the secondary paths of the ROMs that were loaded
       from their primary paths while scanning the path, as given by
       frit.core.rom.base.ROM.secondary_paths. They are files of those
       ROMs, so they are not ROMs of their own and are not reported.'''
    items: tuple[T, ...] = ()
    ignored: bool = False
    filtered: bool = False
    error: str | None = None
    tied: tuple[str, ...] = ()
    alternatives: tuple[tuple[str, ScanResult[T]], ...] = ()
    children: tuple[Path, ...] = ()
    directory: tuple[int, int] | None = None
    claims: tuple[Path, ...] = ()


def directory_contains(directory: Path, path: Path, /) -> bool:
    '''Return whether `path` is `directory`, or is inside it, after resolving symbolic links. Neither has to exist.

       Directories are also compared by their device and inode numbers, so
       that other spellings of the same path are recognized, such as in
       another case on a filesystem that ignores case.'''
    directory, path = directory.resolve(), path.resolve()

    if path.is_relative_to(directory):
        return True

    try:
        expected = directory.stat()
    except OSError:
        return False

    for candidate in (path, *path.parents):
        try:
            state = candidate.stat()
        except OSError:
            continue

        # Filesystems without inode numbers report 0 for every file.
        if state.st_ino and os.path.samestat(state, expected):
            return True

    return False


def scan_root(source: Path, /) -> Path:
    '''Return the absolute path of the source without `..` components.

       The files that belong to a ROM have such paths if another of its
       files gives them by an absolute path. They have to be the same as
       those that the scan finds, or the files are scanned again on their own.'''
    normal, resolved = Path(os.path.abspath(source)), source.resolve()
    # Leaving out `..` gives another directory if it follows a symbolic link.
    return normal if normal.resolve() == resolved else resolved


def raw_fallback_exclusions(skip_formats: Sequence[str], last_resort: bool | None) -> tuple[str, ...]:
    '''Exclude the raw format when a command explicitly disables it.'''

    return (*skip_formats, _RAW_FORMAT) if last_resort is False and _RAW_FORMAT not in skip_formats else tuple(skip_formats)


def best_formats(results: Sequence[tuple[type[ROM], FormatMatch]]) -> tuple[FormatMatch | None, tuple[type[ROM], ...]]:
    '''Return the best match level among the detection results for a path, and the formats with that level.

       FormatMatch.UNDETECTABLE results are left out. As for format
       autodetection, fallback formats are only considered if no other
       format matched better than FormatMatch.NO_MATCH. The formats are
       ordered by their registered priority, lowest value first, and then
       by ID.'''
    usable = tuple(r for r in results if r[1] is not FormatMatch.UNDETECTABLE)
    ordinary = tuple(r for r in usable if FORMAT_REGISTRY.priority(r[0]) < PRIORITY_LAST_RESORT)
    candidates = tuple(r for r in ordinary if not r[0].META.fallback)

    if not candidates or max(m for _, m in candidates) <= FormatMatch.NO_MATCH:
        candidates = ordinary
    if not candidates or max(m for _, m in candidates) <= FormatMatch.NO_MATCH:
        candidates = usable

    if not candidates:
        return None, ()

    level = max(m for _, m in candidates)

    return level, tuple(sorted((f for f, m in candidates if m == level), key=lambda f: (FORMAT_REGISTRY.priority(f), f.META.id)))


def load_rom(path: Path, formats: tuple[type[ROM], ...], options: ScanOptions, *, chosen: str | None = None) -> ROM:
    '''Load the ROM at a path as the first of the formats, ordered as returned by best_formats(), that it can be loaded as.

       If several formats share the lowest registered priority among
       them, one of them has to be chosen by passing its ID as `chosen`,
       and FormatChoiceRequired is raised if none of them is chosen. The
       chosen format is then tried first, followed by the formats with
       other priorities, and the other formats it tied with are not tried.

       A format cannot load the ROM if it raises FRITException or
       ValueError. If none of the formats can load it and
       `options.last_resort` is True, try the raw fallback. If loading
       still fails, raise the error from the first format. When called
       while scan_path() scans a path, the secondary paths of a ROM loaded
       from its primary path are recorded in ScanResult.claims, and the ROM
       gets the hashes that the ROM cache knows.'''
    cached = _CACHED.get()
    top = FORMAT_REGISTRY.priority(formats[0]) if formats else None
    tied = tuple(f for f in formats if FORMAT_REGISTRY.priority(f) == top)

    if len(tied) > 1:
        fmt = next((f for f in tied if f.META.id == chosen), None)

        if fmt is None:
            raise FormatChoiceRequired(tuple(sorted(f.META.id for f in tied)))

        formats = (fmt, *(f for f in formats if f not in tied))

        if cached is not None:
            cached.indefinite()

    if cached is not None:
        return cached.load(lambda: _load_first(path, formats, options, cached))

    return _load_first(path, formats, options, None)


def _load_first(path: Path, formats: tuple[type[ROM], ...], options: ScanOptions, cached: CachedROM | None) -> ROM:
    '''Load the ROM at a path as the first of the formats that it can be loaded as, or as the raw fallback.'''
    error: FRITException | ValueError | None = None

    def load(fmt: type[ROM]) -> ROM:
        rom = fmt(
            path,
            autopatch=options.autopatch,
            skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats,
            patch_limits=options.patch_limits,
        )
        claims = _CLAIMS.get()

        if claims is not None and rom.primary_path == rom.path:
            claims.extend(rom.secondary_paths)

        return rom

    for fmt in formats:
        try:
            return load(fmt)
        except (FRITException, ValueError) as exc:
            error = exc if error is None else error

            if cached is not None:
                cached.indefinite()

    if error is not None and options.last_resort and all(fmt.META.id != _RAW_FORMAT for fmt in formats):
        detected = FORMAT_REGISTRY.detect_format(
            path, formats=(_RAW_FORMAT,), skip_formats=options.skip_formats, skip_container_formats=options.skip_container_formats,
        )
        if detected and detected[0][1] >= FormatMatch.POSSIBLE_MATCH:
            try:
                rom = load(detected[0][0])
            except (FRITException, ValueError):
                pass
            else:
                _LOGGER.info(f'Using {_RAW_FORMAT} for {path} after loading failed: {error}')
                return rom

    raise error if error is not None else InvalidFormat(f'No format to load {path} as')


def describe_error(path: Path, error: Exception, /) -> str:
    '''Return the text for an error with a file, logging where it was raised if it is not of a kind that FRIT raises itself.'''
    if not isinstance(error, (FRITException, OSError, ValueError)):
        _LOGGER.debug(f'Unexpected error for {path}', exc_info=error)

    return str(error) or type(error).__name__


def _detect(
    path: Path, options: ScanOptions, archive: bool, cached: CachedROM | None,
) -> tuple[FormatMatch | None, tuple[type[ROM], ...]]:
    '''Return the best match level for a path and the formats with that level, or only the format from the ROM cache if it is known.'''
    if cached is not None and cached.selection is not None and cached.match_level is not None:
        return FormatMatch(cached.match_level), (cast('type[ROM]', FORMAT_REGISTRY[cached.selection.format_id]),)

    skip_formats = raw_fallback_exclusions(options.skip_formats, options.last_resort)

    if archive:
        skip_formats += tuple(fmt_id for fmt_id, fmt in FORMAT_REGISTRY.formats.items() if not fmt.META.multi_file)

    with nullcontext() if cached is None else cached.track():
        level, formats = best_formats(FORMAT_REGISTRY.detect_format(
            path,
            return_all=True,
            last_resort=options.last_resort is True,
            skip_formats=skip_formats,
            autopatch=options.autopatch,
            skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats,
            patch_limits=options.patch_limits,
        ))

    if cached is not None:
        cached.match_level = level

        if options.all_formats and len(formats) > 1:
            cached.indefinite()

    return level, formats


def _log_left_out(path: Path) -> None:
    '''Log why an entry of a directory that is neither a directory nor a regular file is not scanned.'''
    try:
        path.stat()
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            reason = 'it is a symbolic link that leads back to itself'
        elif isinstance(exc, FileNotFoundError) and path.is_symlink():
            reason = 'it is a broken symbolic link'
        else:
            reason = exc.strerror or str(exc)

        _LOGGER.warning(f'Skipping {path}: {reason}')
    else:
        _LOGGER.info(f'Skipping {path}: it is neither a file nor a directory')


def _read_from_first_volume(path: Path, first: Path | None, options: ScanOptions) -> bool:
    '''Return whether scanning the first volume of a split archive covers a later volume of it, including any error with the archive.'''
    # A volume that is scanned on its own was chosen by the user, so there is no scan of the first volume.
    if first is None or path == options.root:
        return False

    try:
        with track_path_dependencies() as dependencies:
            node = get_node(first, skip_container_formats=options.skip_container_formats)
    except NotFirstVolume:
        return False
    except Exception:  # noqa: BLE001
        # The scan of the first volume fails in the same way, so the error is reported for that. As for scan_path(), it can be of any kind.
        return True

    state = path_fingerprint(path)

    if state is None or not isinstance(node, Archive):
        return False

    # A file left over from another archive is not read. Files are compared by their state, as their names may be spelled differently,
    # but file systems without inode numbers report 0 for every file, so that different volumes can have the same state.
    start = 1 if state[2] else 0
    return any(other is not None and other[start:] == state[start:] for _, other in dependencies)


def scan_path[T](
    path: Path, options: ScanOptions, minimum: FormatMatch, describe: Describe[T], *, chosen: str | None = None,
    cached: CachedROM | None = None,
) -> ScanResult[T]:
    '''Check a path, describing it if it is a ROM, or listing its children if it is a directory or archive that is not.

       A path is a ROM if its best matching format matches at least as
       well as `minimum`, and is then described by `describe`, which
       decides whether it is reported or ignored. Archives are only
       checked against multi-file formats, so that an archive is only
       treated as a ROM if it holds a ROM consisting of its files
       together, and every member of any other archive is checked on its
       own. Directories and archives are only treated as ROMs when they
       match at least as well as FormatMatch.POSSIBLE_MATCH, even when
       `minimum` is lower, so that they are still scanned when only the
       match levels that every file has are required.

       `chosen` is passed on to `describe`. If it raises
       FormatChoiceRequired, the formats to choose from are returned in
       ScanResult.tied when the path matches better than
       FormatMatch.NO_MATCH. Otherwise, the path is described again with
       the format with the lexically first ID chosen, as such weak
       matches are not worth asking about.

       Only directories and regular files are listed as children of a
       directory, so that special files are never opened. Broken symbolic
       links and other entries that cannot be examined are logged as
       warnings, and special files as information. A directory in
       `options.excluded` has no children. The secondary
       paths of the ROMs loaded with load_rom() while describing the path
       are returned in ScanResult.claims.

       A later volume of a split archive is ignored if the archive is read
       from its first volume, which is scanned on its own. It is an error
       if there is no first volume that it belongs to, or if it is
       `options.root` itself.

       `cached` is what cached_scan() provides for the path. If the ROM
       cache knows its format, the format is not detected again, and is
       the only one that `describe` is given.'''
    claims: list[Path] = []
    token = _CLAIMS.set(claims)
    cached_token = _CACHED.set(cached)

    try:
        if options.excluded is not None and path.is_dir() and directory_contains(options.excluded, path):
            _LOGGER.info(f'Skipping excluded directory: {path}')
            return ScanResult()

        node = get_node(path, skip_container_formats=options.skip_container_formats)
        level, formats = _detect(path, options, isinstance(node, Archive), cached)
        is_directory = isinstance(node, DirectoryBase)
        threshold = max(minimum, FormatMatch.POSSIBLE_MATCH) if is_directory else minimum

        if level is not None and level >= threshold:
            try:
                items = describe(path, level, formats, chosen=chosen)
            except FormatChoiceRequired as exc:
                if level > FormatMatch.NO_MATCH:
                    return ScanResult(tied=exc.formats)

                items = describe(path, level, formats, chosen=exc.formats[0])

            return ScanResult(items=items, claims=tuple(claims)) if items else ScanResult(ignored=True, claims=tuple(claims))

        if not isinstance(node, DirectoryBase):
            return ScanResult(ignored=True)

        if isinstance(node, Directory):
            stat = path.stat()
            entries = sorted(path.iterdir())
            children = tuple(entry for entry in entries if entry.is_dir() or entry.is_file())

            if len(children) != len(entries):
                found = frozenset(children)

                for entry in entries:
                    if entry not in found:
                        _log_left_out(entry)

            return ScanResult(children=children, directory=(stat.st_dev, stat.st_ino))

        return ScanResult(children=tuple(sorted(child.path for child in node.children)))
    except NotFirstVolume as exc:
        if _read_from_first_volume(path, exc.first, options):
            _LOGGER.info(f'Skipping {path}: it is read as part of the archive that starts with {exc.first}')
            return ScanResult(ignored=True)

        return ScanResult(error=describe_error(path, exc))
    except Exception as exc:
        # The libraries that read archives and compressed files raise many kinds of errors for damaged data.
        return ScanResult(error=describe_error(path, exc))
    finally:
        _CACHED.reset(cached_token)
        _CLAIMS.reset(token)


class ScanCache:
    '''Provides what the ROM cache knows about the paths that a task scans. Instances are created by cached_scan().'''
    __slots__ = ('__options', '__roms')

    def __init__(self: Self, options: ScanOptions, roms: CachedROMs) -> None:
        self.__options = options
        self.__roms = roms

    def __settings(self: Self, path: Path) -> LoadSettings:
        options = self.__options
        return LoadSettings(
            path=path, skip_formats=frozenset(options.skip_formats), skip_patch_formats=frozenset(options.skip_patch_formats),
            skip_container_formats=frozenset(options.skip_container_formats), autopatch=options.autopatch, patch_limits=options.patch_limits,
            raw_fallback=options.last_resort, scanned=True, all_formats=options.all_formats,
        )

    def look_up(self: Self, requests: Sequence[ScanRequest], /) -> tuple[CachedROM, ...]:
        '''Return what is known about each requested path, to pass on to scan_path().'''
        found = iter(self.__roms.look_up([self.__settings(path) for path, chosen in requests if chosen is None]))
        return tuple(next(found) if chosen is None else self.chosen(path) for path, chosen in requests)

    def chosen(self: Self, path: Path, /) -> CachedROM:
        '''Return what to pass on to scan_path() for a path if a format was chosen for it.'''
        return self.__roms.chosen(self.__settings(path))


@contextmanager
def cached_scan(options: ScanOptions, /) -> Iterator[ScanCache]:
    '''Use the ROM cache for the paths that the block scans, and store what it finds out about them at the end.

       The block can use the ROMs that it finds together, but their hashes
       MUST be computed within it.'''
    cache = None if options.cache is None else open_rom_cache(options.cache)

    with cached_roms(cache) as roms:
        yield ScanCache(options, roms)

    if cache is not None:
        cache.flush()


def scan_batch[T](
    requests: tuple[ScanRequest, ...], /, options: ScanOptions, minimum: FormatMatch, describe: Describe[T],
) -> tuple[ScanResult[T], ...]:
    '''Scan paths with scan_path(), using the ROM cache if `options` has its settings. This can be passed on to run_scan().'''
    with cached_scan(options) as cache:
        return tuple(
            scan_path(path, options, minimum, describe, chosen=chosen, cached=cached)
            for (path, chosen), cached in zip(requests, cache.look_up(requests), strict=True)
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanFailure:
    '''A path that could not be processed, such as one that could not be scanned, and why, in a text that does not name the path.'''
    path: Path
    error: str


class ScanReport[T]:
    '''Collects the results of scanning the paths under a directory.

       Paths claimed by the ROMs found, as given by ScanResult.claims, are
       files of those ROMs, so their results are left out of `items`,
       `ignored`, `filtered`, and `errors`, whether they were scanned
       before or after the ROM claiming them.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__claimed',
        '__results',
        '__seen',
    )

    def __init__(self: Self) -> None:
        self.__claimed: set[Path] = set()
        self.__results: dict[Path, ScanResult[T]] = {}
        self.__seen: set[tuple[int, int]] = set()

    def __counted(self: Self) -> Iterator[ScanResult[T]]:
        return (result for path, result in self.__results.items() if path not in self.__claimed)

    @property
    def items(self: Self) -> list[T]:
        '''The items described for the ROMs found, in the order their paths were added.'''
        return [item for result in self.__counted() for item in result.items]

    @property
    def ignored(self: Self) -> int:
        '''The number of paths ignored.'''
        return sum(1 for result in self.__counted() if result.ignored)

    @property
    def filtered(self: Self) -> int:
        '''The number of paths whose ROMs matched only DAT entries left out by a filter.'''
        return sum(1 for result in self.__counted() if result.filtered)

    @property
    def errors(self: Self) -> tuple[ScanFailure, ...]:
        '''The paths that could not be scanned, in the order they were added.'''
        return tuple(
            ScanFailure(path=path, error=result.error)
            for path, result in self.__results.items() if result.error is not None and path not in self.__claimed
        )

    def claimed(self: Self, path: Path) -> bool:
        '''Whether a path is claimed by a ROM found so far, so that it does not have to be scanned.'''
        return path in self.__claimed

    def defer(self: Self, path: Path) -> None:
        '''Keep the place of a path that has to be scanned again in the order of the results.'''
        self.__results[path] = ScanResult()

    def add(self: Self, path: Path, result: ScanResult[T]) -> tuple[Path, ...]:
        '''Record the result of scanning a path, returning the paths that have to be scanned next.

           The children of a directory that was already scanned, such as
           through a symbolic link, are not scanned again.'''
        self.__claimed.update(result.claims)

        if result.error is not None or result.items or result.ignored or result.filtered:
            self.__results[path] = result

            if not result.children:
                return ()

        if result.directory is not None and result.directory in self.__seen:
            _LOGGER.info(f'Skipping directory already scanned: {result.directory}')
        else:
            if result.directory is not None:
                self.__seen.add(result.directory)

            return result.children

        return ()


class ScanObserver:
    '''Follows the progress of run_scan(), which calls the methods from the thread it was called from.

       The methods do nothing by default, so that subclasses only have to
       define those they need.'''
    __slots__ = ()

    def start(self: Self) -> None:
        '''The scan starts, with the directory being scanned as the only path found so far.'''

    def advance(self: Self, found: int, /) -> None:
        '''A path was scanned or skipped, and `found` new paths to scan were found in it.'''

    def error(self: Self, path: Path, error: str, /) -> None:
        '''A path could not be scanned, as described by `error`, which does not name the path.

           This is also called for a path that a ROM found later claims,
           which is then left out of ScanReport.errors.'''

    def finish(self: Self) -> None:
        '''The scan ended, which is also called when it was stopped by an exception.'''


def _scan_requests[T](scan: Scan[T], requests: tuple[ScanRequest, ...], /) -> tuple[ScanResult[T], ...]:
    return tuple(scan(path, chosen=chosen) for path, chosen in requests)


def run_scan[T](
    root: Path,
    scan: Scan[T] | None,
    executor: Executor | None,
    *,
    choose_format: ChooseFormat,
    observer: ScanObserver | None = None,
    max_pending: int = 16,
    scan_batch: Callable[[tuple[ScanRequest, ...]], tuple[ScanResult[T], ...]] | None = None,
    batch_size: int = 1,
    cancelled: Callable[[], bool] | None = None,
) -> ScanReport[T]:
    '''Scan the paths under a directory with `scan`, starting with the directory itself.

       If `executor` is given, the paths are scanned as tasks of it, so
       `scan` MUST be picklable if it is a process pool, and at most
       `max_pending` tasks are submitted at once. A caller may supply
       `scan_batch` in place of `scan` to receive up to `batch_size`
       requests per task and return results in the same order.
       `observer` is told about the progress of the scan and its errors.

       When the scan of a path returns several formats in
       ScanResult.tied, `choose_format` chooses the format to use, and the
       path is scanned again with it, unless ScanResult.alternatives already
       holds the result for it. If it raises FRITException, the path is
       counted as an error.

       The result of a path that a ROM claims while the path is being
       scanned is dropped, as if the path had not been scanned.

       `cancelled` is called before each task, and again when tasks end.
       When it returns True, RunCancelled is raised. If `cancelled` is
       given, `executor` MAY cancel its tasks once it returns True. When
       this raises any exception, the tasks that have not started are
       cancelled, and the others have ended.'''
    if batch_size < 1 or (executor is not None and max_pending < 1):
        raise ValueError('Scan batch size and pending task limit must be positive')
    if scan_batch is None:
        assert scan is not None
        scan_batch = partial(_scan_requests, scan)
    report: ScanReport[T] = ScanReport()

    if observer is None:
        observer = ScanObserver()

    observer.start()

    try:
        def record(path: Path, result: ScanResult[T]) -> tuple[tuple[Path, ...], str | None]:
            '''Record the result of scanning a path, returning the paths to scan next and the format to scan it again with.'''
            # A ROM recorded while this path was being scanned may have claimed it, so it is skipped like those claimed before.
            if report.claimed(path):
                observer.advance(0)
                return (), None

            if result.tied:
                try:
                    chosen = choose_format(path, result.tied)
                except FRITException as exc:
                    result = ScanResult(error=str(exc))
                else:
                    alternative = dict(result.alternatives).get(chosen)

                    if alternative is None:
                        report.defer(path)
                        return (), chosen

                    result = alternative

            children = report.add(path, result)

            if result.error is not None:
                observer.error(path, result.error)

            observer.advance(len(children))
            return children, None

        def check() -> None:
            if cancelled is not None and cancelled():
                raise RunCancelled(report.errors)

        queue: deque[ScanRequest] = deque(((root, None),))

        def take_batch(slots: int = 1) -> tuple[ScanRequest, ...]:
            # Keep workers supplied even when a directory has fewer paths than a full batch per slot.
            count = min(batch_size, (len(queue) + slots - 1) // slots)
            requests: list[ScanRequest] = []

            while queue and len(requests) < count:
                request = queue.popleft()

                # Paths claimed by the ROMs found so far are files of those ROMs, so they are not scanned.
                if report.claimed(request[0]):
                    observer.advance(0)
                else:
                    requests.append(request)

            return tuple(requests)

        def record_batch(requests: tuple[ScanRequest, ...], results: tuple[ScanResult[T], ...]) -> None:
            for (path, _), result in zip(requests, results, strict=True):
                children, chosen = record(path, result)
                if chosen is not None:
                    queue.appendleft((path, chosen))
                queue.extend((child, None) for child in children)

        if executor is None:
            while queue:
                check()

                if requests := take_batch():
                    record_batch(requests, scan_batch(requests))
        else:
            futures: dict[Future[tuple[ScanResult[T], ...]], tuple[ScanRequest, ...]] = {}

            try:
                while queue or futures:
                    while queue and len(futures) < max_pending:
                        check()

                        if requests := take_batch(max_pending - len(futures)):
                            futures[executor.submit(scan_batch, requests)] = requests

                    done, _ = wait(futures, return_when=FIRST_COMPLETED)
                    # The tasks may have ended because they were cancelled.
                    check()

                    for future in done:
                        record_batch(futures.pop(future), future.result())
            finally:
                # Tasks that cannot be cancelled still read the files, which the caller may change once this returns.
                wait(tuple(future for future in futures if not future.cancel()))
    finally:
        observer.finish()

    return report
