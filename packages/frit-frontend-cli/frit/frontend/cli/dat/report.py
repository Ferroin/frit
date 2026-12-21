# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT report command for frit CLI.'''

import functools
import logging

from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, cast

import rich_click as click

from frit.core.dat.flags import EntryFlag
from frit.core.dat.match import MatchKind
from frit.core.types.format import FormatMatch
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.flags import entry_flags
lazy from frit.core.dat.lru import LRUCache
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.types.exceptions import FRITException

from .util import DAT_ID_TYPE, DATABASE_OPTION, EXCLUDE_DAT_FORMATS, dat_disk_cache, dat_filter_options, database_collections, resolve_dat_path
from .._paths import ArchivePath
from .._report import REPORT_FORMAT_OPTION, ScanOptions, ScanResult, load_rom, report_output, run_scan, scan_path, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import ExitStatus, autopatch_option, emit_output, get_config, get_executor, log_message, progress_option
lazy from .util import dat_load_progress

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import FilteredMatches
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.types import DatabaseEntry
    from frit.core.rom.base import ROM

    from .._report import Row, ScanRequest

_LOGGER: Final = logging.getLogger(__name__)
_BATCH_SIZE: Final = 8

#: Names of the columns of a CSV report, and of the keys of the ROM objects of YAML and JSON reports, in order.
COLUMNS: Final = ('dat', 'game', 'status', 'path', *(flag.value for flag in EntryFlag))

#: Name of the report, without its extension, when no path is given for it.
DEFAULT_REPORT_NAME: Final = 'frit-dat-report'

#: Minimum match level that also lists the entries of the DATs that no ROM matched, which is also their status.
MISSING: Final = 'MISSING'

_MATCH_LEVEL_TYPE: Final = click.Choice((MISSING, *(m.name for m in MatchKind)), case_sensitive=False)

#: A matched entry, identified by the index of its DAT in the collection and its index in the DAT, with its row of the report.
type _Found = tuple[tuple[int, int], Row]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Sources:
    '''The DATs to match against, which worker processes load to match the ROMs they scan.

       `databases` lists the path and format ID of each DAT, in the order
       of the collection they were loaded into. `disk_cache` is the
       directory and largest number of entries of the DAT disk cache, or
       None if the DATs are loaded directly. `entry_filter` is the filter
       of the collection, if any.'''
    databases: tuple[tuple[Path, str], ...]
    skip_container_formats: tuple[str, ...]
    mem_entries: int | None
    disk_cache: tuple[Path, int] | None
    entry_filter: EntryFilter | None = None


_WORKER_LOCK: Final = Lock()
_WORKER_COLLECTION: Final[dict[_Sources, DatabaseCollection]] = {}


def _load_collection(sources: _Sources) -> DatabaseCollection:
    '''Load the DATs listed by `sources` into a new collection, in order, raising the error if any of them cannot be loaded.'''
    cache = None if sources.disk_cache is None else DiskCache(sources.disk_cache[0], max_entries=sources.disk_cache[1])
    entry_cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] | None = None if sources.mem_entries is None else LRUCache(sources.mem_entries)
    skip = sources.skip_container_formats
    databases = []

    for path, fmt_id in sources.databases:
        fmt = DATABASE_REGISTRY[fmt_id]

        if cache is None:
            databases.append(fmt(path, skip_container_formats=skip, entry_cache=entry_cache, mem_entries=sources.mem_entries))
        else:
            databases.append(cache.load(path, fmt, skip_container_formats=skip, entry_cache=entry_cache, mem_entries=sources.mem_entries))

    if cache is not None:
        try:
            cache.flush()
        except OSError as exc:
            _LOGGER.warning(f'Could not update the DAT cache in {cache.directory}: {exc}')

    return DatabaseCollection(databases, entry_filter=sources.entry_filter)


def _worker_collection(sources: _Sources) -> DatabaseCollection:
    '''Return the collection of the DATs listed by `sources` for this process, loading it the first time it is needed.

       Only the collection last loaded is kept.'''
    with _WORKER_LOCK:
        collection = _WORKER_COLLECTION.get(sources)

        if collection is None:
            collection = _load_collection(sources)
            _WORKER_COLLECTION.clear()
            _WORKER_COLLECTION[sources] = collection

        return collection


def _row(dat: str, entry: DatabaseEntry, status: str, path: str) -> Row:
    '''Return the row of the report for an entry of a DAT with the given status and path.'''
    flags = entry_flags(entry)
    return (dat, entry.name, status, path, *(flag in flags for flag in EntryFlag))


def _scan_batch(
    requests: tuple[ScanRequest, ...],
    /,
    *,
    options: ScanOptions,
    sources: _Sources,
    minimum: MatchKind,
    collection: DatabaseCollection | None,
) -> tuple[ScanResult[_Found], ...]:
    '''Load ROMs and match them together in this process, preserving per-path scan errors.'''
    def prepare(path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[MatchSubject, ...]:
        return (MatchSubject(load_rom(path, formats, options, chosen=chosen)),)

    scanned = tuple(
        scan_path(path, options, FormatMatch.POSSIBLE_MATCH, prepare, chosen=chosen) for path, chosen in requests
    )
    subjects = tuple(result.items[0] for result in scanned if result.items)
    positions: dict[int, int] = {}

    def match_batch() -> tuple[FilteredMatches | Exception, ...]:
        if not subjects:
            return ()
        try:
            databases = _worker_collection(sources) if collection is None else collection
        except (FRITException, OSError, ValueError) as exc:
            return (exc,) * len(subjects)

        positions.update((id(database), index) for index, database in enumerate(databases))
        try:
            return databases.match_subjects_filtered(subjects, minimum=minimum)
        except (FRITException, OSError, ValueError):
            # A bad ROM or DAT chunk must not suppress the other results in its batch.
            matches: list[FilteredMatches | Exception] = []
            for subject in subjects:
                try:
                    matches.append(databases.match_subject_filtered(subject, minimum=minimum))
                except (FRITException, OSError, ValueError) as exc:
                    matches.append(exc)
            return tuple(matches)

    matches = iter(match_batch())
    results: list[ScanResult[_Found]] = []
    for (path, _), scanned_path in zip(requests, scanned, strict=True):
        if not scanned_path.items:
            results.append(ScanResult(
                ignored=scanned_path.ignored, error=scanned_path.error, tied=scanned_path.tied,
                children=scanned_path.children, directory=scanned_path.directory, claims=scanned_path.claims,
            ))
            continue

        result = next(matches)
        claims = scanned_path.claims
        if isinstance(result, Exception):
            results.append(ScanResult(error=f'Failed to process {path}: {result}', claims=claims))
        elif not result.matches:
            results.append(ScanResult(filtered=True, claims=claims) if result.filtered else ScanResult(ignored=True, claims=claims))
        else:
            found = result.matches
            try:
                relative = str(path.relative_to(options.root))
                items = tuple(
                    ((positions[id(m.database)], m.index), _row(m.database.name, m.entry, m.kind.name, relative))
                    for m in found if m.kind == found[0].kind
                )
            except (FRITException, OSError, ValueError) as exc:
                results.append(ScanResult(error=f'Failed to process {path}: {exc}', claims=claims))
            else:
                results.append(ScanResult(items=items, claims=claims))
    return tuple(results)


def _missing(collection: DatabaseCollection, found: set[tuple[int, int]] | None) -> tuple[list[Row], int]:
    '''Return the rows of the report for the entries of the DATs that are missing, and the number of entries the filter rejects.

       The missing entries are those that pass the filter and are not in
       `found`, and are only listed if `found` is not None. The entries are
       only checked if they are listed or there is a filter.'''
    rows: list[Row] = []
    rejected = 0

    if found is None and collection.entry_filter is None:
        return rows, rejected

    for position, index, entry, passed in collection.entries():
        if not passed:
            rejected += 1
        elif found is not None and (position, index) not in found:
            rows.append(_row(collection[position].name, entry, MISSING, ''))

    return rows, rejected


_DATPATH_TYPE: Final = ArchivePath(exists=True, file_okay=True, dir_okay=True, readable=True, allow_dash=False, path_type=Path)
_DIRECTORY_TYPE: Final = ArchivePath(exists=True, file_okay=False, dir_okay=True, readable=True, allow_dash=False, path_type=Path)
_REPORTFILE_TYPE: Final = click.Path(dir_okay=False, allow_dash=False, path_type=Path)


def _paths(
    ctx: click.Context, args: tuple[str, ...], databases: bool, default_dats: bool,
) -> tuple[Path | None, Path, Path | None, bool]:
    '''Split the arguments of the command into DATPATH, DIRECTORY, and REPORTFILE, and check them.

       DATPATH is None with `--db` and when the configured DATs are used, which the last item of the result says. They
       are used with `--default-dats`, or when DIRECTORY is the only argument.'''
    if databases and default_dats:
        raise click.UsageError('--db and --default-dats cannot be used together', ctx=ctx)

    default_dats = default_dats or (not databases and len(args) == 1)
    names = ('DIRECTORY', 'REPORTFILE') if databases or default_dats else ('DATPATH', 'DIRECTORY', 'REPORTFILE')

    if len(args) > len(names):
        raise click.UsageError(f'Got unexpected extra arguments ({", ".join(args[len(names):])})', ctx=ctx)

    if len(args) < len(names) - 1:
        raise click.UsageError(f"Missing argument '{names[len(args)]}'.", ctx=ctx)

    values = dict(zip(names, args, strict=False))
    types = {'DATPATH': _DATPATH_TYPE, 'DIRECTORY': _DIRECTORY_TYPE, 'REPORTFILE': _REPORTFILE_TYPE}
    paths = {name: cast(Path, types[name].convert(value, None, ctx)) for name, value in values.items()}
    return paths.get('DATPATH'), paths['DIRECTORY'], paths.get('REPORTFILE'), default_dats


@click.command()
@progress_option()
@REPORT_FORMAT_OPTION
@click.option(
    '--min-match', 'min_match', default=MatchKind.IDENTIFIER.name,
    type=_MATCH_LEVEL_TYPE,
    help=f'Minimum match strength for a ROM to be listed in the report. {MISSING} also lists the DAT entries that no ROM matched.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.option(
    '--dat-format', 'dat_fmt', multiple=True, default=(),
    type=DAT_ID_TYPE, metavar='FORMAT',
    help='Only check for the specified DAT format when scanning. If listed multiple times, all requested formats will be checked.',
)
@EXCLUDE_DAT_FORMATS
@DATABASE_OPTION
@dat_filter_options()
@click.option(
    '--default-dats', 'default_dats', is_flag=True, default=False,
    help='Match against the DATs at the configured `dats` path, and omit DATPATH. This is the default when DIRECTORY is '
         'the only argument.',
)
@click.argument('ARGS', nargs=-1, metavar='[DATPATH] DIRECTORY [REPORTFILE]')
@click.pass_context
def report(
    ctx: click.Context,
    args: tuple[str, ...],
    report_format: str = 'csv',
    min_match: str = MatchKind.IDENTIFIER.name,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    dat_fmt: Sequence[str] = (),
    exclude_dat_formats: Sequence[str] = (),
    db_ids: Sequence[str] = (),
    default_dats: bool = False,
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Write a report of the ROMs under a directory that match a DAT file or directory of DAT files.

       Every file under DIRECTORY, including the members of archives,
       whose best matching ROM format matches at least as well as
       POSSIBLE_MATCH is matched against the DATs found in DATPATH, which
       are scanned recursively if it is a directory. With `--db`, they are
       matched against the given databases that FRIT manages instead, as
       listed by `frit db list`, and DATPATH must be omitted. With
       `--default-dats`, or when DIRECTORY is the only argument, they are
       matched against the DATs at the configured `dats` path, and DATPATH
       must be omitted as well. Each DAT entry that a ROM matches
       at least as strongly as the minimum match strength is listed, as
       one row of a CSV report or one object of the top-level array of a
       YAML or JSON report. When a ROM matches several entries, only the
       entries it matches most strongly are listed. With a minimum match
       strength of MISSING, the entries of the DATs that no listed ROM
       matched are listed as well, without a path.

       A directory, or an archive that matches a ROM format whose ROMs may
       consist of more than one file, that matches a ROM format itself is
       matched as one ROM, and its contents are not scanned. The members
       of other archives are each matched on their own. The other files
       of a ROM made up of several files, such as the tracks named by a
       CUE sheet, are not matched or counted on their own.

       When several formats match a ROM better than NO_MATCH and equally
       well at the same priority, the command asks which of them to load
       it as, and uses the answer for every ROM the same formats tie for.
       This needs human output and a terminal on stdin; otherwise, such
       ROMs are counted as files that could not be processed. Formats
       that tie at NO_MATCH or worse are resolved by using the format
       with the lexically first ID.

       The report is written to REPORTFILE, which must not exist. If it
       is omitted, the report is written to `frit-dat-report.csv`,
       `frit-dat-report.yaml`, or `frit-dat-report.json` in the current
       directory, depending on the report format.

       The ROM filtering options select the DAT entries that ROMs are
       matched against and that are listed as missing, as the options of
       the same names of igir do; see https://igir.io/roms/filtering/.
       Regular expressions use Python syntax.

       The command prints the number of ROMs listed in the report, the
       number of files ignored because they did not match well enough,
       the number of files ignored because they only matched DAT entries
       left out by the ROM filtering options, the number of DAT entries
       left out by them, the number of DAT entries listed as missing, and
       the number of files that could not be processed.

       DATs in a directory and the files under DIRECTORY are processed by
       the worker processes configured by the `concurrency.workers`
       configuration key.

       For a list of supported DAT formats, run `frit dat format list`.

       For a list of supported ROM formats, run `frit rom format list`.'''
    datpath, directory, reportfile, use_default = _paths(ctx, args, bool(db_ids), default_dats)
    if use_default:
        datpath = resolve_dat_path(ctx, None)
    report_format = report_format.lower()
    output = report_output(reportfile, DEFAULT_REPORT_NAME, report_format)
    config = get_config()
    disk_cache = dat_disk_cache()
    executor = get_executor()

    if datpath is None:
        collection = database_collections(ctx, db_ids)
    else:
        try:
            with dat_load_progress() as progress:
                collection = DatabaseCollection.scan(
                    datpath,
                    formats=dat_fmt,
                    skip_formats=exclude_dat_formats,
                    skip_container_formats=exclude_container_formats,
                    mem_entries=config.cache.dat.mem_entries,
                    disk_cache=disk_cache,
                    executor=executor if datpath.is_dir() else None,
                    progress=progress,
                )
        except (FRITException, OSError, ValueError) as exc:
            log_message(_LOGGER, logging.ERROR, f'Failed to load DATs from {datpath}: {exc}')
            ctx.exit(ExitStatus.BAD_DAT)

    if not collection:
        log_message(_LOGGER, logging.WARNING, f'No DATs found in {datpath}' if datpath is not None else 'No databases found')

    collection = collection.with_filter(entry_filter)

    options = ScanOptions(
        root=directory,
        autopatch=autopatch,
        skip_formats=tuple(exclude_rom_formats),
        skip_patch_formats=tuple(exclude_patch_formats),
        skip_container_formats=tuple(exclude_container_formats),
        patch_limits=config.limits.patch.to_patch_limits(),
    )
    sources = _Sources(
        databases=tuple((database.path, database.META.id) for database in cast('Sequence[FileDatabase]', collection)),
        skip_container_formats=tuple(exclude_container_formats),
        mem_entries=config.cache.dat.mem_entries,
        # The parsed data of managed databases is loaded directly, since it is already in the frit DAT cache format.
        disk_cache=(disk_cache.directory, disk_cache.max_entries) if disk_cache.max_entries > 0 and datpath is not None else None,
        entry_filter=collection.entry_filter,
    )
    min_match = min_match.upper()
    minimum = MatchKind.NAME if min_match == MISSING else MatchKind[min_match]
    scan = functools.partial(
        _scan_batch, options=options, sources=sources, minimum=minimum, collection=None if executor is not None else collection,
    )
    result = run_scan(
        directory, None, executor, scan_batch=scan, batch_size=_BATCH_SIZE, max_pending=max(1, 4 * config.concurrency.worker_processes),
    )
    rows = [row for _, row in result.items]
    matched = len({row[3] for row in rows})
    missing, filtered_entries = _missing(collection, {key for key, _ in result.items} if min_match == MISSING else None)
    rows.extend(missing)
    rows.sort(key=lambda x: (str(x[0]), str(x[1]), str(x[3])))
    write_report(output, report_format, COLUMNS, rows)
    summary = {
        'matched': matched,
        'ignored': result.ignored,
        'filtered': result.filtered,
        'filtered_entries': filtered_entries,
        'missing': len(missing),
        'errors': result.errors,
    }
    emit_output(summary)
