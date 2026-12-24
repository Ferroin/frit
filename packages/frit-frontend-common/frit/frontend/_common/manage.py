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

from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy from functools import partial
lazy from pathlib import Path

from frit.core.dat.types import FILE_HASHES
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.plugin import database_plugin

from .write import Overwrite
lazy from .dat_load import DatSources, database_collection
lazy from .dat_source import DatSelection, resolve_dat_sources
lazy from .match_hashes import match_hash_warnings
lazy from .output_path import name_characters, portable_rules, probe_target
lazy from .plan import make_plan
lazy from .scan import ScanOptions
lazy from .selection import DatChanged, select_by_detection, select_with_dats
lazy from .write import WriteOptions, check_directories, hash_source, run_plan

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.base import FileDatabase
    from frit.core.dat.filter import EntryFilter

    from .dat_source import DatSource, ResolvedDatSource
    from .output_path import TargetRules
    from .scan import ChooseFormat, ScanObserver
    from .selection import SelectionResult
    from .write import ManageSummary, WriteObserver

_LOGGER: Final = logging.getLogger(__name__)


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
       files are left out if there are none. `entry_filter` selects the
       games, and `dat_only_filters` names those of its options that need
       data from a DAT, as given by dat_only_filters(), in the spelling of
       the frontend.'''
    source: Path
    target: Path
    dats: tuple[DatSource, ...] = ()
    match_hashes: tuple[str, ...] = FILE_HASHES
    overwrite: Overwrite = Overwrite.NEVER
    dir_dat_name: bool = True
    raw_fallback: bool | None = None
    autopatch: bool = True
    portable_names: bool = False
    space_check: bool = True
    entry_filter: EntryFilter | None = None
    dat_only_filters: tuple[str, ...] = ()
    exclude_rom_formats: tuple[str, ...] = ()
    exclude_patch_formats: tuple[str, ...] = ()
    exclude_container_formats: tuple[str, ...] = ()
    exclude_dat_formats: tuple[str, ...] = ()


def _first_format(_path: Path, formats: tuple[str, ...], /) -> str:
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
        return nullcontext((_first_format, None))

    def writing(self: Self, total: int, /) -> AbstractContextManager[WriteObserver | None]:
        '''Return a context manager for writing up to `total` files, yielding the observer.'''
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


def _load_dats(
    dats: Sequence[ResolvedDatSource], options: ManageOptions, config: Config, frontend: ManageFrontend, executor: Executor | None,
) -> tuple[DatabaseCollection, DatSources]:
    '''Load the DATs, returning them with their description for worker processes. Raises ManageDatError if any of them cannot be loaded.'''
    cache = DiskCache(config.cache.dat_path, max_entries=config.cache.dat.disk_entries)
    databases: list[FileDatabase] = []
    direct: set[Path] = set()

    for source in dats:
        name = str(source) if isinstance(source, Path) else f'the {source.id} database'

        try:
            if isinstance(source, Path):
                with frontend.loading() as progress:
                    found = DatabaseCollection.scan(
                        source,
                        skip_formats=options.exclude_dat_formats,
                        skip_container_formats=options.exclude_container_formats,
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

    collection = DatabaseCollection(databases, entry_filter=options.entry_filter)
    return collection, DatSources(
        databases=tuple((database.path, database.META.id) for database in databases),
        skip_container_formats=options.exclude_container_formats,
        mem_entries=config.cache.dat.mem_entries,
        disk_cache=(cache.directory, cache.max_entries) if cache.max_entries > 0 else None,
        entry_filter=options.entry_filter,
        direct_paths=frozenset(direct),
    )


def _scan_root(source: Path) -> Path:
    '''Return the absolute path of the source without `..` components.

       The files that belong to a ROM have such paths if another of its
       files gives them by an absolute path. They have to be the same as
       those that the scan finds, or the files are scanned again on their own.'''
    normal, resolved = Path(os.path.abspath(source)), source.resolve()
    # Leaving out `..` gives another directory if it follows a symbolic link.
    return normal if normal.resolve() == resolved else resolved


def _select(
    dats: tuple[DatabaseCollection, DatSources] | None, options: ManageOptions, config: Config, frontend: ManageFrontend,
    executor: Executor | None,
) -> SelectionResult:
    '''Scan the source for the games to copy.'''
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
    )
    max_pending = max(1, 4 * config.concurrency.worker_processes)

    with frontend.scanning() as (choose_format, observer):
        if dats is None:
            return select_by_detection(
                options=scan_options, choose_format=choose_format, entry_filter=options.entry_filter, executor=executor, observer=observer,
                max_pending=max_pending,
            )

        collection, sources = dats

        try:
            return select_with_dats(
                collection, options=scan_options, sources=sources, choose_format=choose_format, hashes=options.match_hashes,
                executor=executor, observer=observer, max_pending=max_pending,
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


def run_manage(
    options: ManageOptions, /, *, config: Config, frontend: ManageFrontend | None = None, executor: Executor | None = None,
) -> ManageSummary:
    '''Copy the games found in `options.source` to `options.target`, and return what was done.

       `config` gives the default DATs, whether unrecognized files are
       matched, and the settings of the caches and limits. If `executor` is
       given, the source is scanned in its worker processes.

       Raises ManageUsageError for options that cannot be combined, a
       source and target that overlap, and a target that cannot be written
       to, and ManageDatError for problems with the DATs. No files are
       written then. Errors with single files are listed in the summary
       instead.'''
    if frontend is None:
        frontend = ManageFrontend()

    try:
        check_directories(options.source, options.target)
    except ValueError as error:
        raise ManageUsageError(str(error)) from error

    resolved = _resolve_dats(options, config.dats)
    dats = None

    if resolved:
        dats = _load_dats(resolved, options, config, frontend, executor)

        for message in match_hash_warnings(dats[0], options.match_hashes):
            frontend.warn(message)
    elif options.dat_only_filters:
        raise ManageUsageError(f'{", ".join(options.dat_only_filters)} cannot be used without a DAT')

    rules = _prepare_target(options)
    selection = _select(dats, options, config, frontend, executor)

    if not options.portable_names and (characters := name_characters(selection.games)):
        # Some filesystems only store the characters of one language, which cannot be tested before the names are known.
        rules = _prepare_target(options, characters)

    write_options = WriteOptions(
        source=options.source,
        target=options.target,
        overwrite=options.overwrite,
        space_check=options.space_check,
        skip_patch_formats=options.exclude_patch_formats,
        skip_container_formats=options.exclude_container_formats,
        patch_limits=config.limits.patch.to_patch_limits(),
    )
    plan = make_plan(
        selection, rules, hash_source=partial(hash_source, options=write_options), warn=frontend.warn, dat_name=options.dir_dat_name,
    )

    for reason, paths in plan.skipped.items():
        for path in paths:
            _LOGGER.info(f'Skipped {path}: {reason.value}')

    with frontend.writing(len(plan.outputs)) as writer:
        return run_plan(plan, write_options, writer)


__all__: Final = (
    'ManageDatError',
    'ManageFrontend',
    'ManageOptions',
    'ManageUsageError',
    'run_manage',
)
