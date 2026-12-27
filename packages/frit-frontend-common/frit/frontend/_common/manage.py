# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Copying of ROMs from a directory into an organized one, shared by the frontends.

   run_manage() loads the DATs, scans the source, plans the files to write,
   and writes them. A ManageOptions holds the options of the command, and
   frontends subclass ManageFrontend for the functions that differ between
   them: how to load managed databases, how to choose between formats that
   match equally well, and how to show progress and warnings.'''

import logging
import os

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy from functools import partial
lazy from pathlib import Path, PurePath

from frit.core.dat.types import FILE_HASHES
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.filter import parse_regex
lazy from frit.core.dat.formats.frit_cache import DATCache
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.core.file.node import get_node, join_archive_member
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import CompoundFormat

from .output_path import GameSubdir
from .write import Overwrite, Reflink, WriteObserver
lazy from .archive_output import CopyContainers, Packer, archive_format, glob_pattern
lazy from .auxiliary import parse_auxiliary_files
lazy from .dat_load import DatSources, database_collection
lazy from .dat_source import DatSelection, resolve_dat_sources
lazy from .match_hashes import match_hash_warnings
lazy from .output_path import PathLayout, UnsafePath, member_paths, name_characters, portable_rules, probe_target
lazy from .path_template import DAT_TOKENS, PathTemplate, PathToken
lazy from .plan import make_plan
lazy from .scan import RunCancelled, ScanOptions, describe_error
lazy from .selection import DatChanged, disk_folders, select_by_detection, select_with_dats
lazy from .write import ManageSummary, StopReason, WriteError, WriteOptions, check_directories, hash_source, run_plan

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.base import FileDatabase
    from frit.core.dat.filter import EntryFilter
    from frit.core.file.node import CreateFlagValue

    from .auxiliary import AuxiliaryFilter
    from .dat_source import DatSource, ResolvedDatSource
    from .output_path import TargetRules
    from .scan import ChooseFormat, ScanFailure, ScanObserver
    from .selection import FindArchive, SelectedGame, SelectionResult, SourceRef

_LOGGER: Final = logging.getLogger(__name__)

#: The largest number of letters in the name of a letter folder, as no supported filesystem has longer names.
MAX_LETTER_COUNT: Final = 255


class ManageUsageError(FRITException):
    '''Raised when the options of a run cannot be used, before anything is scanned.'''


class ManageDatError(FRITException):
    '''Raised when a DAT cannot be loaded, changes during the scan, or was selected but does not exist.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class ManageOptions:
    '''The options of a run.

       `dats` holds the DATs in the order they were given. If it is empty,
       the DATs at the configured path are used, or none if there is no
       such path. `raw_fallback` is None if the option was not given, so
       that the configuration applies if there are DATs, and unrecognized
       files are left out if there are none. The options that start with
       `dir` select the folders of the games, as described for PathLayout.
       `dir_template` is the text of a PathTemplate. `dir_dat_name` is None
       if it was not given, which stands for True unless there is a
       template.
       `dir_letter_count` is None if it was not given, which stands for 1
       if `dir_letter` is True.

       `container` is the name of the format of the archives to write, as
       for archive_format(), or None to write loose files. The other options
       that start with `container`, and `copy_containers`, can only be given
       with it. `container_flags` holds creation flags.
       `copy_containers` is None if it was not given, which stands for
       CopyContainers.VALID. Games with a file whose name matches one of the
       globs in `container_exclude`, or of the regular expressions in
       `container_exclude_regex`, as for frit.core.dat.filter.parse_regex(),
       are written as loose files.

       `convert` maps IDs or aliases of ROM formats to those of the formats
       that ROMs in them are converted to. `reflink` applies to files that
       are copied without any change, including archives, and to all further
       copies of a game that the template gives several folders.

       `auxiliary_files` selects the auxiliary files to copy with the ROMs,
       as described for parse_auxiliary_files(). It is None if it was not
       given, which selects those that are not patches.

       `entry_filter` selects the games, and
       `dat_only_filters` names those of its options that need data from a
       DAT, as given by dat_only_filters(), in the spelling of the
       frontend. `option_name` returns the spelling of the frontend for the
       name of a field, which is used in the messages of usage errors.'''
    source: Path
    target: Path
    dats: tuple[DatSource, ...] = ()
    match_hashes: tuple[str, ...] = FILE_HASHES
    overwrite: Overwrite = Overwrite.NEVER
    dir_template: str | None = None
    dir_mirror: bool = False
    dir_dat_mirror: bool = False
    dir_dat_name: bool | None = None
    dir_dat_description: bool = False
    dir_letter: bool = False
    dir_letter_count: int | None = None
    dir_game_subdir: GameSubdir = GameSubdir.MULTIPLE
    container: str | None = None
    container_flags: Mapping[str, CreateFlagValue] = frozendict()
    copy_containers: CopyContainers | None = None
    container_exclude: tuple[str, ...] = ()
    container_exclude_regex: tuple[str, ...] = ()
    convert: Mapping[str, str] = frozendict()
    auxiliary_files: tuple[str, ...] | None = None
    raw_fallback: bool | None = None
    autopatch: bool = True
    portable_names: bool = False
    reflink: Reflink = Reflink.AUTO
    space_check: bool = True
    entry_filter: EntryFilter | None = None
    dat_only_filters: tuple[str, ...] = ()
    option_name: Callable[[str], str] = str
    exclude_rom_formats: tuple[str, ...] = ()
    exclude_patch_formats: tuple[str, ...] = ()
    exclude_container_formats: tuple[str, ...] = ()
    exclude_dat_formats: tuple[str, ...] = ()


def _path_layout(options: ManageOptions, /) -> PathLayout:
    '''Return the layout that the options select. Raises ManageUsageError if they cannot be combined.'''
    if options.dir_mirror and options.dir_dat_mirror:
        raise ManageUsageError(f'{options.option_name("dir_mirror")} and {options.option_name("dir_dat_mirror")} cannot be used together')

    count, count_name = options.dir_letter_count, options.option_name('dir_letter_count')

    if count is not None and not options.dir_letter:
        raise ManageUsageError(f'{count_name} cannot be used without {options.option_name("dir_letter")}')
    if count is not None and not 1 <= count <= MAX_LETTER_COUNT:
        raise ManageUsageError(f'{count_name} has to be between 1 and {MAX_LETTER_COUNT}')

    try:
        template = None if options.dir_template is None else PathTemplate.parse(options.dir_template)
    except ValueError as error:
        raise ManageUsageError(f'{options.option_name("dir_template")}: {error}') from error

    return PathLayout(
        template=template,
        mirror=options.dir_mirror,
        dat_mirror=options.dir_dat_mirror,
        dat_name=template is None if options.dir_dat_name is None else options.dir_dat_name,
        dat_description=options.dir_dat_description,
        letter_count=(1 if count is None else count) if options.dir_letter else 0,
        game_subdir=options.dir_game_subdir,
    )


def _packer(options: ManageOptions, /, cancelled: Callable[[], bool] | None = None) -> Packer | None:
    '''Return what packs games, or None if they are written as loose files. Raises ManageUsageError for options that cannot be used.'''
    if options.container is None:
        dependent = {
            'container_flags': options.container_flags, 'copy_containers': options.copy_containers,
            'container_exclude': options.container_exclude, 'container_exclude_regex': options.container_exclude_regex,
        }

        if given := tuple(options.option_name(name) for name, value in dependent.items() if value):
            raise ManageUsageError(f'{", ".join(given)} cannot be used without {options.option_name("container")}')

        return None

    try:
        fmt = archive_format(options.container, options.container_flags)
        exclude = (*map(glob_pattern, options.container_exclude), *map(parse_regex, options.container_exclude_regex))
    except ValueError as error:
        raise ManageUsageError(str(error)) from error

    return Packer(
        fmt, copy=options.copy_containers or CopyContainers.VALID, exclude=exclude, skip_container_formats=options.exclude_container_formats,
        check=lambda: _check_cancelled(cancelled),
    )


def _conversions(options: ManageOptions, /) -> frozendict[str, str]:
    '''Return the formats to convert ROMs to by the formats to convert, all by ID. Raises ManageUsageError for those FRIT cannot convert.'''
    known = {name.lower(): name for name in (*FORMAT_REGISTRY, *FORMAT_REGISTRY.aliases)}
    conversions: dict[str, str] = {}

    for pair in options.convert.items():
        for name in pair:
            if name.lower() not in known:
                raise ManageUsageError(f'Unknown ROM format: {name!r}')

        source, target = (FORMAT_REGISTRY.resolve(known[name.lower()]) for name in pair)
        fmt = FORMAT_REGISTRY[target]

        if isinstance(fmt, CompoundFormat) or fmt.META.converter is None or source not in fmt.META.converter.formats:
            raise ManageUsageError(f'Conversion from {source} to {target} is not supported')
        if conversions.setdefault(source, target) != target:
            raise ManageUsageError(f'ROMs in the format {source} can only be converted to one format')

    return frozendict(conversions)


def _auxiliary_filter(options: ManageOptions, /) -> AuxiliaryFilter:
    '''Return which auxiliary files are copied. Raises ManageUsageError if the selection is not valid.'''
    try:
        return parse_auxiliary_files(options.auxiliary_files, skip_patch_formats=options.exclude_patch_formats)
    except ValueError as error:
        raise ManageUsageError(f'{options.option_name("auxiliary_files")}: {error}') from error


class _Observer(WriteObserver):
    '''Passes everything on to the observer of a frontend, if it has one, and warnings to the frontend as well.'''
    __slots__ = ('__frontend', '__observer')

    def __init__(self: Self, frontend: ManageFrontend, observer: WriteObserver | None) -> None:
        self.__frontend = frontend
        self.__observer = WriteObserver() if observer is None else observer

    def advance(self: Self) -> None:
        self.__observer.advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        self.__observer.error(path, error)

    def warn(self: Self, message: str, /) -> None:
        self.__observer.warn(message)
        self.__frontend.warn(message)


def first_format(_path: Path, formats: tuple[str, ...], /) -> str:
    '''Choose the format whose ID sorts first, for frontends that cannot ask the user.'''
    return min(formats)


class ManageFrontend:
    '''The parts of a run that depend on the frontend.

       The defaults show nothing, and use the format whose ID sorts first
       when several match a file equally well. The methods are called from
       the thread that called run_manage().'''
    __slots__ = ()

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        '''Return the collection of a managed database, or raise FRITException if it is not available.'''
        return database_collection(
            database_plugin(db_id),
            outdated=lambda error: self.warn(f'The previously parsed data of the {db_id} database is used: {error}'),
            incomplete=lambda failed: self.warn(f'{failed} files of the {db_id} database could not be parsed'),
        )

    def loading(self: Self) -> AbstractContextManager[Callable[[int, int], None] | None]:
        '''Return a context manager for loading the DATs at one path, yielding a progress callback for DatabaseCollection.scan().'''
        return nullcontext()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        '''Return a context manager for the scan, yielding the function that chooses formats and the observer of the scan.'''
        return nullcontext((first_format, None))

    def writing(self: Self, total: int, /) -> AbstractContextManager[WriteObserver | None]:
        '''Return a context manager for writing up to `total` files, including auxiliary files, yielding the observer.

           Warnings are also given to warn(), so the observer does not have to show them.'''
        return nullcontext()

    def warn(self: Self, message: str, /) -> None:
        '''Show a warning that the user has to see, such as a clash between two games.'''
        _LOGGER.warning(message)


def _resolve_dats(options: ManageOptions, default: Path | None) -> tuple[ResolvedDatSource, ...]:
    '''Return the paths and databases to load DATs from, which are none if ROMs are to be identified by their formats.'''
    dats: Sequence[DatSource] = options.dats or (DatSelection.NONE if default is None else DatSelection.DEFAULT,)

    if len(dats) > 1 and DatSelection.NONE in dats:
        raise ManageUsageError('none cannot be combined with other DATs')

    try:
        return resolve_dat_sources(dats, default=default)
    except (FRITException, ValueError) as error:
        raise ManageDatError(str(error)) from error


def check_options(options: ManageOptions, /, *, config: Config) -> tuple[ResolvedDatSource, ...]:
    '''Check what can be checked of the options before a run, returning the paths and databases to load DATs from, if any.

       Raises ManageUsageError and ManageDatError as run_manage() does,
       which calls this itself. Nothing is loaded or written.'''
    try:
        check_directories(options.source, options.target)
    except ValueError as error:
        raise ManageUsageError(str(error)) from error

    template = _path_layout(options).template
    _packer(options)
    _conversions(options)
    _auxiliary_filter(options)
    resolved = _resolve_dats(options, config.dats)

    if not resolved:
        folders = {'dir_dat_mirror': options.dir_dat_mirror, 'dir_dat_description': options.dir_dat_description}

        tokens = () if template is None else tuple(
            f'{token.placeholder} in {options.option_name("dir_template")}' for token in template.tokens if token in DAT_TOKENS
        )

        if needs_dat := (*(options.option_name(name) for name, given in folders.items() if given), *tokens, *options.dat_only_filters):
            raise ManageUsageError(f'{", ".join(needs_dat)} cannot be used without a DAT')

    return resolved


def _check_cancelled(cancelled: Callable[[], bool] | None, errors: tuple[ScanFailure, ...] = ()) -> None:
    '''Raise RunCancelled, with the errors found so far, if the run was cancelled.'''
    if cancelled is not None and cancelled():
        raise RunCancelled(errors)


@dataclass(frozen=True, slots=True, kw_only=True)
class _LoadedDats:
    '''The DATs of a run, with their description for worker processes, and the folder of each below the directory given for it.

       `file_names` holds the name of the file of each without its
       extension, or None if it is not known. It is empty unless the
       template needs these names.'''
    collection: DatabaseCollection
    sources: DatSources
    folders: tuple[str, ...]
    file_names: tuple[str | None, ...] = ()


def _original_path(database: FileDatabase, /) -> Path:
    '''Return the absolute path of the DAT that a database was loaded from, also if that was done through the disk cache.'''
    source = database.source if isinstance(database, DATCache) else None
    recorded = None if source is None else source.get('path')
    return database.path.absolute() if recorded is None else Path(recorded)


def _file_name(database: FileDatabase, managed: bool, options: ManageOptions, /) -> str | None:
    '''Return the name of the file that a DAT was read from, without its extension, or None if parsed data does not have it.'''
    if managed:
        source = database.source if isinstance(database, DATCache) else None
        name = None if source is None else source.get('file_name')
    else:
        # This leaves out the extension of the compression.
        name = get_node(_original_path(database), skip_container_formats=options.exclude_container_formats).file_name

    return None if name is None else PurePath(name).stem


def _load_dats(
    dats: Sequence[ResolvedDatSource], options: ManageOptions, config: Config, frontend: ManageFrontend, executor: Executor | None,
    cancelled: Callable[[], bool] | None, *, named: bool,
) -> _LoadedDats:
    '''Load the DATs, with the names of their files if they are to be `named`. Raises ManageDatError if any of them cannot be loaded.'''
    cache = DiskCache(config.cache.dat_path, max_entries=config.cache.dat.disk_entries)
    databases: list[FileDatabase] = []
    direct: set[Path] = set()
    folders: list[str] = []
    file_names: list[str | None] = []

    for source in dats:
        _check_cancelled(cancelled)
        name = str(source) if isinstance(source, Path) else f'the {source.id} database'

        try:
            if isinstance(source, Path):
                with frontend.loading() as progress:
                    found = DatabaseCollection.scan(
                        source,
                        skip_formats=options.exclude_dat_formats,
                        skip_container_formats=options.exclude_container_formats,
                        read_entries=True,
                        mem_entries=config.cache.dat.mem_entries,
                        disk_cache=cache,
                        executor=executor if source.is_dir() else None,
                        progress=progress,
                    )
            else:
                found = frontend.load_database(source.id)
        except (FRITException, OSError, ValueError) as error:
            raise ManageDatError(f'Failed to load {name}: {error}') from error

        if found.errors:
            details = '; '.join(f'{failure.path}: {failure.error}' for failure in found.errors)
            raise ManageDatError(f'Failed to load DATs from {name}: {details}')
        if not found:
            raise ManageDatError(f'No DATs found in {name}')

        loaded = cast('Sequence[FileDatabase]', found)
        databases.extend(loaded)

        if not isinstance(source, Path):
            # The parsed data of managed databases is already in the format of the cache.
            direct.update(database.path for database in loaded)

        if isinstance(source, Path) and source.is_dir():
            # The paths recorded in the disk cache are absolute.
            folder = disk_folders(source.absolute())
            folders.extend(folder(_original_path(database)) for database in loaded)
        else:
            folders.extend('' for _ in loaded)

        if named:
            try:
                file_names.extend(_file_name(database, not isinstance(source, Path), options) for database in loaded)
            except (FRITException, OSError, ValueError) as error:
                raise ManageDatError(f'Failed to load {name}: {error}') from error

    collection = DatabaseCollection(databases, entry_filter=options.entry_filter)
    return _LoadedDats(collection=collection, folders=tuple(folders), file_names=tuple(file_names), sources=DatSources(
        databases=tuple((database.path, database.META.id) for database in databases),
        skip_container_formats=options.exclude_container_formats,
        mem_entries=config.cache.dat.mem_entries,
        disk_cache=(cache.directory, cache.max_entries) if cache.max_entries > 0 else None,
        entry_filter=options.entry_filter,
        direct_paths=frozenset(direct),
    ))


def _scan_root(source: Path) -> Path:
    '''Return the absolute path of the source without `..` components.

       The files that belong to a ROM have such paths if another of its
       files gives them by an absolute path. They have to be the same as
       those that the scan finds, or the files are scanned again on their own.'''
    normal, resolved = Path(os.path.abspath(source)), source.resolve()
    # Leaving out `..` gives another directory if it follows a symbolic link.
    return normal if normal.resolve() == resolved else resolved


def _select(
    dats: _LoadedDats | None, options: ManageOptions, config: Config, frontend: ManageFrontend,
    executor: Executor | None, max_pending: int, cancelled: Callable[[], bool] | None,
    archive_finder: Callable[[Sequence[SelectedGame]], FindArchive] | None, tokens: Collection[PathToken],
) -> SelectionResult:
    '''Scan the source for the games to copy, with the values for `tokens`.'''
    convert = _conversions(options)
    aux_filter = _auxiliary_filter(options)
    # Without DATs, unrecognized files are only copied on request, whatever priority their format is configured to have.
    last_resort = bool(options.raw_fallback) if dats is None or options.raw_fallback is not None else config.raw_fallback
    scan_options = ScanOptions(
        root=_scan_root(options.source),
        autopatch=options.autopatch,
        skip_formats=options.exclude_rom_formats,
        skip_patch_formats=options.exclude_patch_formats,
        skip_container_formats=options.exclude_container_formats,
        patch_limits=config.limits.patch.to_patch_limits(),
        last_resort=last_resort,
        excluded=options.target,
        cache=config.cache,
    )

    with frontend.scanning() as (choose_format, observer):
        if dats is None:
            return select_by_detection(
                options=scan_options, choose_format=choose_format, entry_filter=options.entry_filter, executor=executor, observer=observer,
                max_pending=max_pending, cancelled=cancelled, convert=convert, tokens=tokens, aux_filter=aux_filter,
            )

        try:
            return select_with_dats(
                dats.collection, options=scan_options, sources=dats.sources, choose_format=choose_format, dat_folders=dats.folders,
                hashes=options.match_hashes, executor=executor, observer=observer, max_pending=max_pending, cancelled=cancelled,
                archive_finder=archive_finder, convert=convert, tokens=tokens, dat_file_names=dats.file_names,
                aux_filter=aux_filter,
            )
        except (DatChanged, SourceChanged) as error:
            raise ManageDatError(str(error)) from error


def _prepare_target(options: ManageOptions, characters: Collection[str] = ()) -> TargetRules:
    '''Create the target if it does not exist, and return the rules for the names in it, also testing the given characters.'''
    try:
        options.target.mkdir(parents=True, exist_ok=True)
        return portable_rules(options.target) if options.portable_names else probe_target(options.target, characters)
    except OSError as error:
        raise ManageUsageError(f'Cannot write to the target {options.target}: {error.strerror or error}') from error


class _TargetNames:
    '''The rules for the names in the target, which is tested for the characters outside of ASCII once they are known to be needed.'''
    __slots__ = ('__characters', '__layout', '__options', 'rules')

    def __init__(self: Self, options: ManageOptions, layout: PathLayout) -> None:
        self.__characters: frozenset[str] = frozenset()
        self.__layout = layout
        self.__options = options
        self.rules = _prepare_target(options)

    def cover(self: Self, games: Sequence[SelectedGame], /) -> None:
        '''Make sure that the rules are right for the names of `games`.

           Some filesystems only store the characters of one language, which
           cannot be tested before the names are known.'''
        if self.__options.portable_names:
            return

        characters = self.__characters.union(name_characters(games, self.__layout))

        if characters != self.__characters:
            self.rules = _prepare_target(self.__options, characters)
            self.__characters = characters


def _archive_finder(games: Sequence[SelectedGame], /, *, packer: Packer, names: _TargetNames) -> FindArchive:
    '''Return the function that finds archives to copy for `games`, using the names that their files will have.'''
    names.cover(games)

    def find(game: SelectedGame, /) -> tuple[Path | None, ...] | None:
        if not packer.packs(game):
            return None

        try:
            members = member_paths(game, names.rules)
        except UnsafePath:
            # The game is skipped later, unless it has another form.
            return None

        source = packer.find_copy(game.files, members)

        if source is None:
            return None

        return tuple(None if member is None else join_archive_member(source.path, str(member)) for member in members)

    return find


def _hash_task(source: SourceRef, options: WriteOptions, /) -> Mapping[str, str] | str:
    '''Return the hashes of the data of a source, or the description of an error, as not every exception can be sent between processes.'''
    try:
        return hash_source(source, options)
    except Exception as error:
        return describe_error(source.path, error)


def _hash_in_worker(
    source: SourceRef, /, *, options: WriteOptions, executor: Executor, cancelled: Callable[[], bool] | None,
) -> Mapping[str, str]:
    '''Return the hashes of the data of a source, computed by a task of an executor.'''
    _check_cancelled(cancelled)
    result = executor.submit(_hash_task, source, options).result()

    if isinstance(result, str):
        raise WriteError(result)

    return result


def _run(
    options: ManageOptions, resolved: tuple[ResolvedDatSource, ...], config: Config, frontend: ManageFrontend, executor: Executor | None,
    cancelled: Callable[[], bool] | None, *, shared: bool,
) -> ManageSummary:
    '''Do the work of run_manage(), raising RunCancelled or CancelledError if the run is cancelled before anything is written.'''
    dats = None
    layout = _path_layout(options)
    packer = _packer(options, cancelled)
    tokens = () if layout.template is None else layout.template.tokens

    if resolved:
        dats = _load_dats(resolved, options, config, frontend, executor, cancelled, named=PathToken.DAT_FILE_NAME in tokens)

        for message in match_hash_warnings(dats.collection, options.match_hashes):
            frontend.warn(message)

    _check_cancelled(cancelled)
    names = _TargetNames(options, layout)
    selection = _select(
        dats, options, config, frontend, executor, max(1, (1 if shared else 4) * config.concurrency.worker_processes), cancelled,
        None if packer is None else partial(_archive_finder, packer=packer, names=names), tokens,
    )
    _check_cancelled(cancelled, selection.errors)

    names.cover(selection.games)
    write_options = WriteOptions(
        source=options.source,
        target=options.target,
        overwrite=options.overwrite,
        reflink=options.reflink,
        space_check=options.space_check,
        skip_patch_formats=options.exclude_patch_formats,
        skip_container_formats=options.exclude_container_formats,
        patch_limits=config.limits.patch.to_patch_limits(),
        archive_format=None if packer is None else packer.format,
        cache=config.cache,
    )
    writers = executor if shared else None
    hash_function = (
        partial(hash_source, options=write_options)
        if writers is None
        else partial(_hash_in_worker, options=write_options, executor=writers, cancelled=cancelled)
    )
    plan = make_plan(selection, names.rules, hash_source=hash_function, warn=frontend.warn, layout=layout, packer=packer)

    for message in plan.auxiliary_warnings:
        frontend.warn(message)

    for reason, paths in plan.skipped.items():
        for path in paths:
            _LOGGER.info(f'Skipped {path}: {reason.value}')

    with frontend.writing(len(plan.outputs) + len(plan.auxiliary_outputs)) as observer:
        return run_plan(plan, write_options, _Observer(frontend, observer), cancelled, writers)


def run_manage(
    options: ManageOptions,
    /,
    *,
    config: Config,
    frontend: ManageFrontend | None = None,
    executor: Executor | None = None,
    cancelled: Callable[[], bool] | None = None,
    shared: bool = False,
) -> ManageSummary:
    '''Copy the games found in `options.source` to `options.target`, and return what was done.

       `config` gives the default DATs, whether unrecognized files are
       matched, and the settings of the caches and limits. If `executor` is
       given, the source is scanned in its worker processes. `shared` says
       that they also do other work. Files are then read and written by
       them as well, and only as many tasks as there are worker processes
       are submitted at once, so that other work can start between them.

       `cancelled` is called before each task, and while files are copied,
       as described for run_scan() and run_plan(). When it returns True,
       the run stops. If a worker process stops unexpectedly, so does the
       run. ManageSummary.stopped gives the reason in both cases.

       Raises ManageUsageError for options that cannot be combined, a
       source and target that overlap, and a target that cannot be written
       to, and ManageDatError for problems with the DATs. No files are
       written then. Errors with single files are listed in the summary
       instead.'''
    if frontend is None:
        frontend = ManageFrontend()

    resolved = check_options(options, config=config)

    try:
        summary = _run(options, resolved, config, frontend, executor, cancelled, shared=shared)
    except (CancelledError, RunCancelled) as error:
        # The executor may have cancelled a task before the run noticed that it was cancelled.
        summary = ManageSummary.unwritten(StopReason.CANCELLED, error.errors if isinstance(error, RunCancelled) else ())
    except BrokenExecutor:
        summary = ManageSummary.unwritten(StopReason.WORKER_LOST)

    if summary.stopped is StopReason.WORKER_LOST:
        frontend.warn('The run was stopped because a worker process stopped unexpectedly')

    return summary


__all__: Final = (
    'MAX_LETTER_COUNT',
    'ManageDatError',
    'ManageFrontend',
    'ManageOptions',
    'ManageUsageError',
    'check_options',
    'first_format',
    'run_manage',
)
