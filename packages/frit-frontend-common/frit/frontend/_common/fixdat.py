# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Generation of fixdats, shared by the frontends.

   A fixdat is a DAT that lists only the files of a source DAT that a
   collection lacks, so that newly found files can be checked on their own.
   run_fixdat() matches everything in a directory against the source DATs
   with collect_records(), finds what is missing from each of their entries
   with GameAssembler.coverage(), and writes one fixdat for each source DAT
   that lacks files. A FixdatOptions holds the options of the command, and
   frontends subclass FixdatFrontend for the functions that differ between
   them.

   If it is not certain that a file is present, it is listed. This is why
   more counts as present here than run_manage() can use, and why files that
   cannot be read are missing. The rules are described in
   doc/designs/fixdat.md.'''

import logging

from concurrent.futures import BrokenExecutor, CancelledError
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy import os

lazy from collections import Counter, defaultdict
lazy from datetime import datetime
lazy from functools import partial
lazy from pathlib import Path

from frit.core.dat.types import FILE_HASHES
from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.assembly import GameAssembler
lazy from frit.core.dat.base import MemoryDatabase, SourceChanged
lazy from frit.core.dat.match import is_checkable, required_items
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.core.dat.types import MATCH_HASHES
lazy from frit.core.dat.write import DATConversionError, LossKind, convert_collection, output_extension, output_name, writable_format
lazy from frit.core.util import refuse_existing_path

from .write import StopReason
lazy from .dat_load import DatLoadError, database_collection, load_dats
lazy from .dat_source import DatSelection, resolve_dat_sources
lazy from .manage import first_format
lazy from .scan import RunCancelled, ScanOptions, directory_contains, scan_root
lazy from .selection import DatChanged, check_dats, collect_records

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.assembly import EntryCoverage
    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.types import DatabaseEntry, DatabaseMetadata
    from frit.core.dat.write import WritableDatabase, WriteReport
    from frit.core.file.node import CreateFlagValue
    from frit.core.types.info import InfoProp

    from .dat_load import LoadedDats
    from .dat_source import DatSource, ResolvedDatSource
    from .scan import ChooseFormat, ScanFailure, ScanObserver
    from .selection import CollectedRecords

_LOGGER: Final = logging.getLogger(__name__)

#: The largest number of bytes in the name of a file on the filesystems that are in common use.
_MAX_NAME_BYTES: Final = 255

#: What is kept free in the name of a file for the number that output_name() adds, and for a character of portable_component().
_NAME_RESERVE: Final = len('-999999_')

#: The fields of the data of an entry that name another entry.
_ENTRY_REFERENCES: Final[tuple[str, ...]] = ('romof', 'sampleof')


class FixdatUsageError(FRITException):
    '''Raised when the options of a run cannot be used, before the collection is read.'''


class FixdatDatError(FRITException):
    '''Raised when a source DAT cannot be loaded, or changes during the run. Nothing is written then.'''


@unique
class DatStatus(StrEnum):
    '''What a run found out about a source DAT.

       A fixdat is only written if the status is `WRITTEN`. `COMPLETE` means
       that nothing is missing, and `UNCHECKED` that the DAT has no file that
       can be checked. `SKIPPED` DATs were left out because no file matched
       them. For `UNWRITABLE` DATs, files are missing, but the format of the
       fixdat can hold none of their hashes.'''
    WRITTEN = 'written'
    COMPLETE = 'complete'
    UNCHECKED = 'unchecked'
    SKIPPED = 'skipped'
    UNWRITABLE = 'unwritable'


@dataclass(frozen=True, slots=True, kw_only=True)
class FixdatOptions:
    '''The options of a run.

       `source` is the directory with the collection, and `output` the
       directory to write the fixdats to. `dats` holds the source DATs in the
       order they were given. If it is empty, the DATs at the configured path
       are used. `dat_format` is the ID of the DAT format to write, and
       `flags` holds its write flags. `match_hashes` selects the hashes that
       files are matched by. `skip_absent_dats` leaves out DATs of which no
       file matched. `raw_fallback` is None to use the configuration.

       `entry_filter` selects the entries whose files can be missing.
       `option_name` returns the spelling of the frontend for the name of a
       field, or for `dat` and `db`, which stand for the ways to give source
       DATs. It is used in messages.'''
    source: Path
    output: Path
    dats: tuple[DatSource, ...] = ()
    dat_format: str = 'fdat'
    flags: Mapping[str, CreateFlagValue] = frozendict()
    match_hashes: tuple[str, ...] = FILE_HASHES
    match_headered: bool = True
    skip_absent_dats: bool = False
    entry_filter: EntryFilter | None = None
    autopatch: bool = True
    raw_fallback: bool | None = None
    exclude_rom_formats: tuple[str, ...] = ()
    exclude_patch_formats: tuple[str, ...] = ()
    exclude_container_formats: tuple[str, ...] = ()
    exclude_dat_formats: tuple[str, ...] = ()
    option_name: Callable[[str], str] = str


@dataclass(frozen=True, slots=True, kw_only=True)
class DatResult:
    '''What a run found out about one source DAT.

       `reason` says why a DAT is `UNCHECKED`. `path` is the fixdat, if one
       was written. `absent` is whether no file matched any selected entry.
       `games_missing` and `files_missing` are the numbers of games that lack
       files and of missing files. `files_uncheckable` is the number of files
       that cannot be checked, and `games_uncheckable` holds the names of
       their games. `files_trimmed` is the number of files that only trimmed
       ROMs supply, which are not missing. `filtered` is the number of entries that the filter left
       out. `unrecordable` holds the missing files, by game, that the format
       could not hold in a way that can be checked. `losses` holds the number
       of other values that it could not hold, by field.'''
    name: str
    version: str | None
    status: DatStatus
    reason: str | None = None
    path: Path | None = None
    absent: bool = False
    games_missing: int = 0
    files_missing: int = 0
    files_uncheckable: int = 0
    games_uncheckable: tuple[str, ...] = ()
    files_trimmed: int = 0
    files_headered: int = 0
    filtered: int = 0
    unrecordable: frozendict[str, tuple[str, ...]] = frozendict()
    losses: frozendict[str, int] = frozendict()

    @property
    def data(self: Self) -> dict[str, object]:
        '''The result as plain data that can be written as YAML or JSON.'''
        return {
            'name': self.name,
            'version': self.version,
            'status': self.status.value,
            'reason': self.reason,
            'path': None if self.path is None else str(self.path),
            'absent': self.absent,
            'games_missing': self.games_missing,
            'files_missing': self.files_missing,
            'files_uncheckable': self.files_uncheckable,
            'games_uncheckable': list(self.games_uncheckable),
            'files_trimmed': self.files_trimmed,
            'files_headered': self.files_headered,
            'filtered': self.filtered,
            'unrecordable': {game: list(files) for game, files in self.unrecordable.items()},
            'losses': dict(self.losses),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class FixdatSummary:
    '''What a run did.

       `errors` holds the paths that could not be read, `dats` the result for
       each source DAT, and `matched` the number of files that matched an
       entry of any of them. `settings` holds the options that were used.
       `stopped` gives the reason if the run ended early. Nothing was written
       then, and `dats` is empty.'''
    errors: tuple[ScanFailure, ...] = ()
    dats: tuple[DatResult, ...] = ()
    matched: int = 0
    warnings: tuple[str, ...] = ()
    settings: frozendict[str, object] = frozendict()
    stopped: StopReason | None = None

    @property
    def unchecked(self: Self) -> bool:
        '''Whether no source DAT could be checked, so that the collection was not read.'''
        return bool(self.dats) and all(dat.status is DatStatus.UNCHECKED for dat in self.dats)

    @property
    def incomplete(self: Self) -> bool:
        '''Whether files could not be read, or missing files could not be recorded.'''
        return bool(self.errors) or any(dat.unrecordable or dat.status is DatStatus.UNWRITABLE for dat in self.dats)

    @property
    def data(self: Self) -> dict[str, object]:
        '''The summary as plain data that can be written as YAML or JSON.'''
        return {
            'errors': [{'path': str(failure.path), 'error': failure.error} for failure in self.errors],
            'dats': [dat.data for dat in self.dats],
            'matched': self.matched,
            'warnings': list(self.warnings),
            'settings': dict(self.settings),
            'stopped': None if self.stopped is None else self.stopped.value,
        }


class FixdatFrontend:
    '''The parts of a run that depend on the frontend.

       The defaults show nothing. The methods are called from the thread that
       called run_fixdat().'''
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
        '''Return a context manager for the scan, yielding the observer of the scan. The function for choosing formats is not used.'''
        return nullcontext((first_format, None))

    def writing(self: Self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]:
        '''Return a context manager for writing `total` fixdats, yielding a function that is called for each of them, or None.'''
        return nullcontext()

    def warn(self: Self, message: str, /) -> None:
        '''Show a warning that the user has to see. The summary holds the warnings as well.'''
        _LOGGER.warning(message)


def _start_time() -> datetime:
    '''Return the local time, which is part of the names of the fixdats.'''
    return datetime.now()


@dataclass(frozen=True, slots=True, kw_only=True)
class CheckedOptions:
    '''What check_options() finds out.

       `format` is the DAT format, `recorded` holds the selected hashes that
       it can hold, and `sources` the paths and databases to load the source
       DATs from. `warnings` holds messages about the hashes.'''
    format: type[WritableDatabase]
    recorded: tuple[str, ...]
    sources: tuple[ResolvedDatSource, ...]
    warnings: tuple[str, ...] = ()


def _check_output(options: FixdatOptions, sources: Iterable[ResolvedDatSource], /) -> None:
    '''Raise FixdatUsageError if fixdats cannot be written to the output, or would be mixed with the collection or the source DATs.'''
    output, name = options.output, options.option_name('output')

    if os.path.lexists(output) and not output.is_dir():
        raise FixdatUsageError(f'{name}: {output} already exists, and is not a directory')

    # The directories that are missing are created when something is written.
    folder = next(parent for parent in (output.absolute(), *output.absolute().parents) if os.path.lexists(parent))

    if not folder.is_dir():
        raise FixdatUsageError(f'{name}: cannot write to {output}, as {folder} is not a directory')
    if not os.access(folder, os.W_OK):
        raise FixdatUsageError(f'{name}: cannot write to {output}, as {folder} is not writable')
    if directory_contains(output, options.source):
        raise FixdatUsageError(f'{name}: {output} is the directory of the collection, or contains it. Use another one, which may be inside it')

    for source in sources:
        if isinstance(source, Path) and source.is_dir() and directory_contains(source, output):
            raise FixdatUsageError(
                f'{name}: {output} is inside {source}, from which source DATs are read, so the next run would use the fixdats as source DATs'
            )


def check_options(options: FixdatOptions, /, *, config: Config) -> CheckedOptions:
    '''Check everything that can be checked without loading a DAT.

       Raises FixdatUsageError and FixdatDatError as run_fixdat() does, which
       calls this itself. Nothing is loaded or written.'''
    try:
        fmt = writable_format(options.dat_format)
        fmt.check_flags(options.flags)
    except (DATConversionError, ValueError) as error:
        raise FixdatUsageError(str(error)) from error

    stored = fmt.stored_hashes()
    selected = tuple(name for name in MATCH_HASHES if name in options.match_hashes)
    recorded = tuple(name for name in selected if name in stored)
    warnings = []

    if not recorded:
        raise FixdatUsageError(
            f'{options.option_name("match_hashes")}: {options.dat_format} DAT files can hold none of the selected hashes '
            f'({", ".join(selected)}), only {", ".join(name for name in MATCH_HASHES if name in stored)}'
        )
    if not set(recorded).intersection(FILE_HASHES):
        warnings.append(
            f'None of the hashes that the fixdats are made for ({", ".join(recorded)}) is used for matching by default, so '
            f'{options.option_name("match_hashes")} is needed to use them'
        )

    if not options.source.is_dir():
        raise FixdatUsageError(f'{options.option_name("source")}: {options.source} is not an existing directory')

    if not options.dats and config.dats is None:
        raise FixdatUsageError(
            f'There are no source DATs. Give them with {options.option_name("dat")} or {options.option_name("db")}, or configure a DAT path'
        )

    try:
        sources = resolve_dat_sources(options.dats or (DatSelection.DEFAULT,), default=config.dats)
    except FRITException as error:
        raise FixdatDatError(str(error)) from error
    except ValueError as error:
        raise FixdatUsageError(str(error)) from error

    if not sources:
        raise FixdatUsageError(f'{options.option_name("dat")}: a source DAT is needed')

    _check_output(options, sources)
    return CheckedOptions(format=fmt, recorded=recorded, sources=sources, warnings=tuple(warnings))


def _file_name(name: str, suffix: str, extension: str, used: set[str], /) -> str:
    '''Return a name for the fixdat of the DAT `name` that is not in `used`, shortening only the part from the DAT.

       It ends with `suffix`, a number if there are several DATs with the
       same name, and `extension`.'''
    size = _MAX_NAME_BYTES - _NAME_RESERVE - len(f'{suffix}{extension}'.encode())
    # A character that is cut in half is left out.
    short = name.encode('utf-8', 'replace')[:size].decode('utf-8', 'ignore')
    return output_name(f'{short}{suffix}', extension, used)


def _comment(metadata: DatabaseMetadata, name: str, errors: int, filtered: bool, /) -> str:
    '''Return the comment of a fixdat, which says all that has to be known to not misunderstand it.'''
    version = '' if metadata.version is None else f', version {metadata.version}'
    parts = [f'Fixdat made by FRIT from {name}{version}. It lists only the files that were missing from a collection.']

    if errors:
        parts.append(f'{errors} paths of the collection could not be read, so files that are in them may be listed.')
    if filtered:
        parts.append('Filters were used, so files of other games may be missing as well.')

    return ' '.join(parts)


def _without(extra: frozendict[str, InfoProp], names: Iterable[str], /) -> frozendict[str, InfoProp]:
    dropped = frozenset(names)
    return frozendict((name, value) for name, value in extra.items() if name not in dropped)


def _resolve_references(entries: Sequence[DatabaseEntry], /) -> tuple[DatabaseEntry, ...]:
    '''Remove what entries say about entries and files that are not among them.'''
    files: defaultdict[str, set[str]] = defaultdict(set)
    ids = {entry.identifiers.get('id') for entry in entries}

    for entry in entries:
        files[entry.name].update(item.name for item in entry.items)

    def resolve(entry: DatabaseEntry) -> DatabaseEntry:
        merged = entry.extra.get('romof') or entry.parent
        present = files.get(merged, ()) if isinstance(merged, str) else ()
        dropped = [name for name in _ENTRY_REFERENCES if name in entry.extra and entry.extra[name] not in files]

        if 'cloneofid' in entry.extra and entry.extra['cloneofid'] not in ids:
            dropped.append('cloneofid')

        return replace(
            entry,
            parent=entry.parent if entry.parent in files else None,
            extra=_without(entry.extra, dropped),
            items=tuple(
                item if item.extra.get('merge') is None or item.extra['merge'] in present
                else replace(item, extra=_without(item.extra, ('merge',)))
                for item in entry.items
            ),
        )

    return tuple(map(resolve, entries))


@dataclass(slots=True, kw_only=True)
class _Findings:
    '''What is known about a source DAT while its entries are gone through.

       `missing` maps the positions of entries to those of their missing
       files. `unrecordable` holds the names of the missing files, by game,
       without any of the hashes that a fixdat can hold, and `recordable` is
       whether there is any other missing file.'''
    missing: dict[int, tuple[int, ...]] = field(default_factory=dict)
    unrecordable: defaultdict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    recordable: bool = False
    files_uncheckable: int = 0
    games_uncheckable: list[str] = field(default_factory=list)
    files_trimmed: int = 0
    files_headered: int = 0
    checked: int = 0
    absent: bool = True

    def add(self: Self, found: EntryCoverage, recorded: Sequence[str], /) -> None:
        '''Add what is missing from an entry, where `recorded` are the selected hashes that a fixdat can hold.'''
        self.checked += 1
        self.absent = self.absent and not found.matched
        self.files_trimmed += len(found.trimmed_only)
        self.files_headered += len(found.headered_only)

        if found.missing:
            self.missing[found.entry] = found.missing
        for item in (found.data.items[position] for position in found.missing):
            if is_checkable(item, recorded):
                self.recordable = True
            else:
                self.unrecordable[found.data.name].append(item.name)
        if found.uncheckable:
            self.files_uncheckable += len(found.uncheckable)
            self.games_uncheckable.append(found.data.name)

    def result(self: Self, database: ROMDatabase, status: DatStatus, /) -> DatResult:
        '''Return the result for the DAT, without what only writing it finds out.'''
        return DatResult(
            name=database.name,
            version=database.metadata.version,
            status=status,
            absent=self.absent,
            games_missing=len(self.missing),
            files_missing=sum(map(len, self.missing.values())),
            files_uncheckable=self.files_uncheckable,
            games_uncheckable=tuple(self.games_uncheckable),
            files_trimmed=self.files_trimmed,
            files_headered=self.files_headered,
            filtered=len(database) - self.checked,
            unrecordable=frozendict(
                (game, tuple(files)) for game, files in self.unrecordable.items()
            ) if status in {DatStatus.WRITTEN, DatStatus.UNWRITABLE} else frozendict(),
        )


def _reduce(database: ROMDatabase, missing: Mapping[int, tuple[int, ...]], recorded: Sequence[str], metadata: DatabaseMetadata, /) -> MemoryDatabase:
    '''Return a fixdat with the missing files of a DAT, leaving out those without any of the hashes that are `recorded`.'''
    entries = []

    for index, entry in enumerate(database.stream()):
        items = tuple(item for item in (entry.items[position] for position in missing.get(index, ())) if is_checkable(item, recorded))

        if items:
            entries.append(replace(entry, items=items))

    return MemoryDatabase(_resolve_references(entries), metadata)


def _written(result: DatResult, report: WriteReport, fixdat: Callable[[], ROMDatabase], /) -> DatResult:
    '''Add what writing a fixdat found out to the result for its source DAT, using `fixdat` to make it again if entries were omitted.'''
    unrecordable = {game: list(files) for game, files in result.unrecordable.items()}
    omitted = {loss.entry for loss in report.losses if loss.kind is LossKind.OMITTED_ENTRY}

    if omitted:
        for entry in fixdat():
            if entry.name in omitted:
                unrecordable.setdefault(entry.name, []).extend(item.name for item in entry.items)

    return replace(
        result,
        path=report.path,
        unrecordable=frozendict((game, tuple(files)) for game, files in unrecordable.items()),
        losses=frozendict(Counter(loss.field for loss in report.losses if loss.kind is not LossKind.OMITTED_ENTRY)),
    )


class _Runner:
    '''Does the work of run_fixdat(), collecting the warnings.'''
    __slots__ = (
        '__cancelled', '__checked', '__config', '__executor', '__frontend', '__max_pending', '__options', '__raw_fallback', '__started', 'warnings',
    )

    def __init__(
        self: Self, options: FixdatOptions, checked: CheckedOptions, config: Config, frontend: FixdatFrontend, executor: Executor | None,
        cancelled: Callable[[], bool] | None, *, shared: bool,
    ) -> None:
        self.__cancelled = cancelled
        self.__checked = checked
        self.__config = config
        self.__executor = executor
        self.__frontend = frontend
        self.__max_pending = max(1, (1 if shared else 4) * config.concurrency.worker_processes)
        self.__options = options
        self.__raw_fallback = config.raw_fallback if options.raw_fallback is None else options.raw_fallback
        self.__started = _start_time()
        self.warnings: list[str] = []

    def warn(self: Self, message: str) -> None:
        self.warnings.append(message)
        self.__frontend.warn(message)

    @property
    def settings(self: Self) -> frozendict[str, object]:
        '''The options that were used, by the names of the fields of FixdatOptions.'''
        options = self.__options
        return frozendict({
            'dat_format': self.__checked.format._meta().id,
            'match_hashes': list(options.match_hashes),
            'skip_absent_dats': options.skip_absent_dats,
            'autopatch': options.autopatch,
            'raw_fallback': self.__raw_fallback,
            'filtered': bool(options.entry_filter),
            'exclude_rom_formats': list(options.exclude_rom_formats),
            'exclude_patch_formats': list(options.exclude_patch_formats),
            'exclude_container_formats': list(options.exclude_container_formats),
            'exclude_dat_formats': list(options.exclude_dat_formats),
        })

    def __check_cancelled(self: Self, errors: tuple[ScanFailure, ...] = ()) -> None:
        if self.__cancelled is not None and self.__cancelled():
            raise RunCancelled(errors)

    def __load(self: Self) -> LoadedDats:
        '''Load the source DATs, each only once, in the place where it was found first.'''
        options = self.__options
        loaded = load_dats(
            self.__checked.sources, config=self.__config, loading=self.__frontend.loading, load_database=self.__frontend.load_database,
            check_cancelled=self.__check_cancelled, executor=self.__executor, entry_filter=options.entry_filter,
            exclude_dat_formats=options.exclude_dat_formats, exclude_container_formats=options.exclude_container_formats,
        )
        first: dict[Path, int] = {}

        for position, path in enumerate(loaded.paths):
            first.setdefault(path.resolve(), position)

        return loaded if len(first) == len(loaded.paths) else loaded.select(first.values())

    def __unchecked(self: Self, database: ROMDatabase) -> DatResult | None:
        '''Return the result for a DAT if none of its selected entries has a file that can be checked, or None if one has.'''
        entry_filter = self.__options.entry_filter
        files = selected = 0
        games = []

        for entry in database.stream():
            if entry_filter is not None and not entry_filter(entry):
                continue

            selected += 1
            items = required_items(entry)

            if any(is_checkable(item, self.__options.match_hashes) for item in items):
                return None
            if items:
                files += len(items)
                games.append(entry.name)

        if not len(database):
            reason = 'It has no entries'
        elif not selected:
            reason = 'The filters leave out all of its entries'
        else:
            reason = f'None of its files has any of the hashes that files are matched by ({", ".join(self.__options.match_hashes)})'

        return DatResult(
            name=database.name, version=database.metadata.version, status=DatStatus.UNCHECKED, reason=reason,
            files_uncheckable=files, games_uncheckable=tuple(games), filtered=len(database) - selected,
        )

    def __assign_names(self: Self, collection: DatabaseCollection) -> tuple[str, ...]:
        '''Return the name of the file for each source DAT, also if it may not get one, so that the names do not depend on the collection.'''
        extension = output_extension(self.__checked.format)
        used: set[str] = set()
        names = tuple(_file_name(database.name, self.__suffix, extension, used) for database in collection)

        for name in names:
            try:
                refuse_existing_path(self.__options.output / name)
            except FileExistsError as error:
                raise FixdatUsageError(f'Output already exists: {self.__options.output / name}') from error

        return names

    @property
    def __suffix(self: Self) -> str:
        return f' (fixdat {self.__started:%Y-%m-%d %H%M%S})'

    def __collect(self: Self, dats: LoadedDats) -> CollectedRecords:
        '''Match the collection against the DATs. Raises OSError if its top directory cannot be read.'''
        options = self.__options
        root = scan_root(options.source)
        scan_options = ScanOptions(
            root=root,
            autopatch=options.autopatch,
            skip_formats=options.exclude_rom_formats,
            skip_patch_formats=options.exclude_patch_formats,
            skip_container_formats=options.exclude_container_formats,
            patch_limits=self.__config.limits.patch.to_patch_limits(),
            last_resort=self.__raw_fallback,
            cache=self.__config.cache,
        )

        with self.__frontend.scanning() as (_, observer):
            found = collect_records(
                dats.collection, options=scan_options, sources=dats.sources, hashes=options.match_hashes,
                match_headered=options.match_headered, executor=self.__executor,
                observer=observer, max_pending=self.__max_pending, cancelled=self.__cancelled,
            )

        if failure := next((failure for failure in found.errors if failure.path == root), None):
            # Nothing was read, so everything would be listed.
            raise OSError(f'Cannot read {root}: {failure.error}')

        return found

    def __header(self: Self, database: ROMDatabase, errors: int) -> DatabaseMetadata:
        '''Return the header of a fixdat, without the data about the authors of the source DAT, as they did not make it.'''
        name = f'{database.name}{self.__suffix}'
        metadata = database.metadata
        return replace(
            metadata, name=name, description=name, date=f'{self.__started:%Y-%m-%d}', author=None, homepage=None, url=None,
            comment=_comment(metadata, database.name, errors, bool(self.__options.entry_filter)),
            extra=_without(metadata.extra, ('email',)),
        )

    def __write(
        self: Self, fixdats: Sequence[Callable[[], ROMDatabase]], names: Sequence[str], check: Callable[[], None],
    ) -> tuple[WriteReport, ...]:
        '''Write all fixdats, which cannot be cancelled.

           Each is only made when it is written, as together they may not fit
           into memory. `check` is called before the files are put in place.'''
        if not fixdats:
            return ()

        with self.__frontend.writing(len(fixdats)) as advance:
            def databases() -> Iterator[ROMDatabase]:
                for fixdat in fixdats:
                    yield fixdat()

                    if advance is not None:
                        advance()

                check()

            return convert_collection(databases(), self.__checked.format, self.__options.output, self.__options.flags, names=names)

    def __finish(self: Self, dats: LoadedDats, found: CollectedRecords, names: Sequence[str]) -> tuple[DatResult, ...]:
        '''Find out what is missing from the DATs, and write the fixdats, whose files get the given names if they are needed.'''
        assembler = GameAssembler(dats.collection)
        assembler.add(found.records)
        findings = tuple(_Findings() for _ in dats.collection)
        recorded = self.__checked.recorded

        for coverage in assembler.coverage(self.__options.match_hashes):
            findings[coverage.database].add(coverage, recorded)

        results: list[DatResult] = []
        fixdats: dict[int, Callable[[], ROMDatabase]] = {}

        for position, (database, finding) in enumerate(zip(dats.collection, findings, strict=True)):
            if not finding.missing:
                status = DatStatus.COMPLETE
            elif finding.absent and self.__options.skip_absent_dats:
                status = DatStatus.SKIPPED
            elif finding.recordable:
                status = DatStatus.WRITTEN
                fixdats[position] = partial(_reduce, database, finding.missing, recorded, self.__header(database, len(found.errors)))
            else:
                status = DatStatus.UNWRITABLE

            results.append(finding.result(database, status))

        check_dats(found.states)
        self.__check_cancelled(found.errors)
        reports = self.__write(
            tuple(fixdats.values()), tuple(names[position] for position in fixdats), partial(check_dats, found.states),
        )

        for (position, fixdat), report in zip(fixdats.items(), reports, strict=True):
            results[position] = _written(results[position], report, fixdat)

        return tuple(results)

    def run(self: Self) -> FixdatSummary:
        for message in self.__checked.warnings:
            self.warn(message)

        loaded = self.__load()
        results = {position: result for position, database in enumerate(loaded.collection) if (result := self.__unchecked(database)) is not None}

        for result in results.values():
            self.warn(f'{result.name} cannot be checked: {result.reason}')

        checked = tuple(position for position in range(len(loaded.collection)) if position not in results)

        if not checked:
            return FixdatSummary(dats=tuple(results.values()), warnings=tuple(self.warnings), settings=self.settings)

        names = self.__assign_names(loaded.collection)

        if not self.__raw_fallback:
            self.warn(
                'Files that no format recognizes are not matched, so files of incomplete discs may be listed although they are present. '
                f'Use {self.__options.option_name("raw_fallback")} to match them'
            )

        dats = loaded.select(checked) if results else loaded
        found = self.__collect(dats)
        self.__check_cancelled(found.errors)

        if not found.matched:
            self.warn(f'No file in {self.__options.source} matched any source DAT, so it may be the wrong directory')

        results.update(zip(checked, self.__finish(dats, found, tuple(names[position] for position in checked)), strict=True))
        return FixdatSummary(
            errors=found.errors,
            dats=tuple(results[position] for position in range(len(loaded.collection))),
            matched=found.matched,
            warnings=tuple(self.warnings),
            settings=self.settings,
        )


def run_fixdat(
    options: FixdatOptions,
    /,
    *,
    config: Config,
    frontend: FixdatFrontend | None = None,
    executor: Executor | None = None,
    cancelled: Callable[[], bool] | None = None,
    shared: bool = False,
) -> FixdatSummary:
    '''Write a fixdat for each source DAT that lists files which `options.source` lacks, and return what was done.

       `config` gives the default source DATs, the settings of the caches,
       and the limits. The other arguments are those of run_generate().

       When `cancelled` returns True before the first fixdat is written, or
       if a worker process stops unexpectedly, the run ends without writing
       anything, and FixdatSummary.stopped gives the reason. Files that
       cannot be read are listed in the summary, and count as missing.

       Raises FixdatUsageError for options that cannot be used, and if a
       fixdat exists, FixdatDatError if a source DAT cannot be loaded or
       changes, OSError if the top directory of the collection cannot be read
       or a fixdat cannot be written, and
       frit.core.dat.write.DATConversionError if the format cannot hold one.
       No fixdat is left behind then.'''
    if frontend is None:
        frontend = FixdatFrontend()

    runner = _Runner(options, check_options(options, config=config), config, frontend, executor, cancelled, shared=shared)

    try:
        return runner.run()
    except (DatLoadError, DatChanged, SourceChanged) as error:
        raise FixdatDatError(str(error)) from error
    except (CancelledError, RunCancelled) as error:
        # The executor may have cancelled a task before the run noticed that it was cancelled.
        failures = error.errors if isinstance(error, RunCancelled) else ()
        stopped = StopReason.CANCELLED
    except BrokenExecutor:
        failures = ()
        stopped = StopReason.WORKER_LOST
        runner.warn('The run was stopped because a worker process stopped unexpectedly')

    return FixdatSummary(errors=failures, warnings=tuple(runner.warnings), settings=runner.settings, stopped=stopped)


__all__: Final = (
    'CheckedOptions',
    'DatResult',
    'DatStatus',
    'FixdatDatError',
    'FixdatFrontend',
    'FixdatOptions',
    'FixdatSummary',
    'FixdatUsageError',
    'check_options',
    'run_fixdat',
)
