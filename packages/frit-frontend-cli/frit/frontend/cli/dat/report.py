# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT report command for frit CLI.'''

import functools
import logging

from pathlib import Path
from typing import TYPE_CHECKING, cast

import rich_click as click

from frit.core.dat.flags import EntryFlag
from frit.core.dat.match import DEFAULT_MIN_MATCH, MatchKind
from frit.core.dat.types import FILE_HASHES
from frit.core.types.format import FormatMatch
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.flags import entry_flags
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_load import DatSources, worker_collection
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection
lazy from frit.frontend._common.scan import SCAN_BATCH_SIZE, ScanOptions, ScanResult, cached_scan, load_rom, scan_path

from .util import (
    DAT_ID_TYPE,
    DATABASE_OPTION,
    DATPATH_TYPE,
    EXCLUDE_DAT_FORMATS,
    dat_disk_cache,
    dat_filter_options,
    database_collections,
    resolve_dat_path,
)
from .._paths import ArchivePath
from .._report import REPORT_FORMAT_OPTION, report_output, run_scan, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import (
    ExitStatus,
    autopatch_option,
    emit_output,
    get_config,
    get_executor,
    match_hashes_option,
    progress_option,
    raw_fallback_option,
    warn_match_hashes,
)
lazy from .util import dat_load_progress

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Literal

    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import FilteredMatches
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.match import DatabaseMatch
    from frit.core.dat.types import DatabaseEntry
    from frit.core.rom.base import ROM
    from frit.frontend._common.dat_source import DatSource
    from frit.frontend._common.scan import ScanRequest

    from .._report import Row

_LOGGER: Final = logging.getLogger(__name__)

#: Names of the columns of a CSV report, and of the keys of the ROM objects of YAML and JSON reports, in order.
COLUMNS: Final = ('dat', 'game', 'status', 'path', *(flag.value for flag in EntryFlag), 'stored_size', 'full_size', 'padding_byte')

#: Name of the report, without its extension, when no path is given for it.
DEFAULT_REPORT_NAME: Final = 'frit-dat-report'

#: Minimum match level that also lists the entries of the DATs that no ROM matched, which is also their status.
MISSING: Final = 'MISSING'

_MATCH_LEVEL_TYPE: Final = click.Choice((MISSING, *(m.name for m in MatchKind)), case_sensitive=False)

#: A matched entry, identified by the index of its DAT in the collection and its index in the DAT, with its row of the report.
type _Found = tuple[tuple[int, int], Row]


def _row(dat: str, entry: DatabaseEntry, status: str, path: str, match: DatabaseMatch | None = None) -> Row:
    '''Return the row of the report for an entry of a DAT with the given status and path, and the match of the ROM at the path.'''
    flags = entry_flags(entry)
    trimmed: Row = (None, None, None)

    for view in () if match is None else (found.view for found in match.items):
        if view is not None and view.padding is not None:
            trimmed = (view.stored_size, view.padding.size, view.padding.byte)
            break

    return (dat, entry.name, status, path, *(flag in flags for flag in EntryFlag), *trimmed)


def _scan_batch(
    requests: tuple[ScanRequest, ...],
    /,
    *,
    options: ScanOptions,
    sources: DatSources,
    minimum: MatchKind,
    match_hashes: Sequence[str],
    match_headered: bool = True,
    collection: DatabaseCollection | None,
) -> tuple[ScanResult[_Found], ...]:
    '''Load ROMs and match them together in this process, preserving per-path scan errors.'''
    def prepare(path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[MatchSubject, ...]:
        return (MatchSubject(load_rom(path, formats, options, chosen=chosen), match_hashes, match_headered=match_headered),)

    positions: dict[int, int] = {}

    def match_batch(subjects: tuple[MatchSubject, ...]) -> tuple[FilteredMatches | Exception, ...]:
        if not subjects:
            return ()
        try:
            databases = worker_collection(sources) if collection is None else collection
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

    with cached_scan(options) as cache:
        scanned = tuple(
            scan_path(path, options, FormatMatch.POSSIBLE_MATCH, prepare, chosen=chosen, cached=cached)
            for (path, chosen), cached in zip(requests, cache.look_up(requests), strict=True)
        )
        matches = iter(match_batch(tuple(result.items[0] for result in scanned if result.items)))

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
            results.append(ScanResult(error=str(result), claims=claims))
        elif not result.matches:
            results.append(ScanResult(filtered=True, claims=claims) if result.filtered else ScanResult(ignored=True, claims=claims))
        else:
            found = result.matches
            try:
                relative = str(path.relative_to(options.root))
                items = tuple(
                    ((positions[id(m.database)], m.index), _row(m.database.name, m.entry, m.kind.name, relative, m))
                    for m in found if m.kind == found[0].kind
                )
            except (FRITException, OSError, ValueError) as exc:
                results.append(ScanResult(error=str(exc), claims=claims))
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


_DIRECTORY_TYPE: Final = ArchivePath(exists=True, file_okay=False, dir_okay=True, readable=True, allow_dash=False, path_type=Path)
_REPORTFILE_TYPE: Final = click.Path(dir_okay=False, allow_dash=False, path_type=Path)


def _paths(ctx: click.Context, args: tuple[str, ...], databases: bool) -> tuple[DatSource | None, Path, Path | None]:
    '''Assign positions and convert each argument according to its role.'''
    names = ('DIRECTORY', 'REPORTFILE') if databases or len(args) == 1 else ('DATPATH', 'DIRECTORY', 'REPORTFILE')

    if len(args) > len(names):
        raise click.UsageError(f'Got unexpected extra arguments ({", ".join(args[len(names):])})', ctx=ctx)

    if len(args) < len(names) - 1:
        raise click.UsageError(f"Missing argument '{names[len(args)]}'.", ctx=ctx)

    if names[0] == 'DATPATH':
        datpath = DATPATH_TYPE.convert(args[0], None, ctx)
        directory, *rest = args[1:]
    else:
        datpath = None
        directory, *rest = args

    return (
        datpath,
        _DIRECTORY_TYPE.convert(directory, None, ctx),
        _REPORTFILE_TYPE.convert(rest[0], None, ctx) if rest else None,
    )


@click.command()
@progress_option()
@REPORT_FORMAT_OPTION
@click.option(
    '--min-match', 'min_match', default=DEFAULT_MIN_MATCH.name,
    type=_MATCH_LEVEL_TYPE,
    help='Minimum match strength for a ROM to be listed in the report. IDENTIFIER leaves out ROMs that libretro databases only have '
         f'in another format. {MISSING} also lists the DAT entries that no ROM matched.',
)
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
)
@match_hashes_option()
@autopatch_option()
@raw_fallback_option()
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
@click.argument('ARGS', nargs=-1, metavar='[DATPATH] DIRECTORY [REPORTFILE]')
@click.pass_context
def report(
    ctx: click.Context,
    args: tuple[str, ...],
    report_format: str = 'csv',
    min_match: str = DEFAULT_MIN_MATCH.name,
    match_hashes: Sequence[str] = FILE_HASHES,
    match_headered: bool = True,
    autopatch: bool = True,
    raw_fallback: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    dat_fmt: Sequence[str] = (),
    exclude_dat_formats: Sequence[str] = (),
    db_ids: Sequence[DatabaseID] = (),
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Write a report of the ROMs under a directory that match a DAT file or directory of DAT files.

       Every file under DIRECTORY, including the members of archives,
       whose best matching ROM format matches at least as well as
       POSSIBLE_MATCH is matched against the DATs selected by DATPATH.
       DATPATH accepts a path, `default` for the configured `dats` path,
       `db:ID` for one managed database, or `db:all` for all available
       managed databases. Use a path such as `./default` to select a file
       with a reserved name. Directories are scanned recursively.

       With `--db`, omit DATPATH and use the given managed database IDs
       from `frit db list`. If DIRECTORY is the only argument and `--db`
       is omitted, the configured `dats` path is used. Databases can
       overlap, so the same ROM may appear for entries in several databases.

       Each DAT entry that a ROM matches
       at least as strongly as the minimum match strength is listed, as
       one row of a CSV report or one object of the top-level array of a
       YAML or JSON report. When a ROM matches several entries, only the
       entries it matches most strongly are listed. With a minimum match
       strength of MISSING, the entries of the DATs that no listed ROM
       matched are listed as well, without a path.

       A file matches if every hash selected by the --match-hashes option
       that a DAT records for it is equal, and it records at least one of
       them. A logged warning names each DAT that records none of
       them.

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

       A trimmed ROM of a format with known cartridge sizes matches as
       DERIVED if the DAT has a strong hash, such as SHA-1, of the full
       dump. Its size, the size of the full dump, and the value of the
       byte that pads it are in the columns `stored_size`, `full_size`,
       and `padding_byte`, which are empty for other ROMs.

       A ROM listed as DERIVED may have a sheet, such as a CUE sheet, that
       could not be checked. `frit dat match` names these files.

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
    source, directory, reportfile = _paths(ctx, args, bool(db_ids))
    database_sources: Sequence[DatabaseID | Literal[DatSelection.ALL]] = db_ids
    if isinstance(source, DatabaseID) or source is DatSelection.ALL:
        database_sources = (source,)
        datpath = None
    else:
        datpath = None if db_ids else resolve_dat_path(ctx, source)
    report_format = report_format.lower()
    output = report_output(reportfile, DEFAULT_REPORT_NAME, report_format)
    config = get_config()
    disk_cache = dat_disk_cache()
    executor = get_executor()

    if datpath is None:
        collection = database_collections(ctx, database_sources)
    else:
        try:
            with dat_load_progress() as progress:
                collection = DatabaseCollection.scan(
                    datpath,
                    formats=dat_fmt,
                    skip_formats=exclude_dat_formats,
                    skip_container_formats=exclude_container_formats,
                    read_entries=True,
                    mem_entries=config.cache.dat.mem_entries,
                    disk_cache=disk_cache,
                    executor=executor if datpath.is_dir() else None,
                    progress=progress,
                )
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.error(f'Failed to load DATs from {datpath}: {exc}')
            ctx.exit(ExitStatus.BAD_DAT)

    if not collection:
        _LOGGER.warning(f'No DATs found in {datpath}' if datpath is not None else 'No databases found')

    warn_match_hashes(collection, match_hashes)
    collection = collection.with_filter(entry_filter)

    options = ScanOptions(
        root=directory,
        autopatch=autopatch,
        last_resort=raw_fallback,
        skip_formats=tuple(exclude_rom_formats),
        skip_patch_formats=tuple(exclude_patch_formats),
        skip_container_formats=tuple(exclude_container_formats),
        patch_limits=config.limits.patch.to_patch_limits(),
        cache=config.cache,
    )
    sources = DatSources(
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
        _scan_batch, options=options, sources=sources, minimum=minimum, match_hashes=match_hashes, match_headered=match_headered,
        collection=None if executor is not None else collection,
    )
    result = run_scan(
        directory, None, executor, scan_batch=scan, batch_size=SCAN_BATCH_SIZE, max_pending=max(1, 4 * config.concurrency.worker_processes),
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
        'errors': len(result.errors),
    }
    emit_output(summary)
