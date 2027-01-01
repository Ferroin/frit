# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libretro report command for frit CLI.'''

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy from functools import partial

import rich_click as click

from frit.core.types.format import FormatMatch
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.libretro import load_database
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.scan import SCAN_BATCH_SIZE, ScanOptions, load_rom, scan_batch

from . import LIBRETRO_KINDS
from .._paths import ArchivePath
from .._report import REPORT_FORMAT_OPTION, report_output, run_scan, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..dat.util import dat_disk_cache, dat_filter_options
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import CLIError, autopatch_option, emit_output, get_config, get_executor, progress_option
lazy from ._progress import database_load_progress
lazy from .._databases import database_collection, get_database

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.filter import EntryFilter
    from frit.core.rom.base import ROM

    from .._report import Row

COLUMNS: Final = ('path', 'libretro_id', 'libretro_derived_id', 'database', 'name', 'rom_name')
DEFAULT_REPORT_NAME: Final = 'frit-lr-report'
_DATABASE_COLUMN: Final = COLUMNS.index('database')
_MATCH_LEVEL_TYPE: Final = click.Choice(tuple(m.name for m in FormatMatch if m is not FormatMatch.UNDETECTABLE), case_sensitive=False)

type _DatabaseOptions = tuple[Path | None, tuple[str, ...], int, Path, int, EntryFilter | None]


@lru_cache(maxsize=1)
def _worker_collection(settings: _DatabaseOptions) -> DatabaseCollection:
    '''Load the libretro databases once in each scan worker of the current invocation.

       Without a database directory, this is the parsed libretro database, which the main process parsed first.'''
    local_db, skip_containers, mem_entries, cache_dir, cache_entries, entry_filter = settings
    if local_db is None:
        return cast('DatabaseCollection', database_plugin('libretro').collection).with_filter(entry_filter)
    return load_database(
        local_db=local_db,
        skip_container_formats=skip_containers,
        mem_entries=mem_entries,
        disk_cache=DiskCache(cache_dir, max_entries=cache_entries) if cache_entries else None,
    ).with_filter(entry_filter)


def _describe(
    path: Path,
    _level: FormatMatch,
    formats: tuple[type[ROM], ...],
    options: ScanOptions,
    settings: _DatabaseOptions,
    collection: DatabaseCollection | None,
    *,
    chosen: str | None,
    match_headered: bool = True,
) -> tuple[Row, ...]:
    '''Return one row per match, or a row with empty database fields.

       Each row has one more field than the report, which is True for the
       row of a ROM whose only matches were left out by the filter of the
       collection.'''
    if collection is None:
        collection = _worker_collection(settings)

    subject = MatchSubject(load_rom(path, formats, options, chosen=chosen), match_headered=match_headered)
    relative = str(path.relative_to(options.root))
    identifiers = (subject.identifier('libretro_crc'), subject.identifier('libretro_derived_id'))
    result = collection.match_subject_filtered(subject)
    matches = result.matches

    if not matches:
        return ((relative, *identifiers, None, None, None, bool(result.filtered)),)

    return tuple(
        (
            relative, *identifiers, match.database.name,
            cast('str | None', match.entry.extra.get('name', match.entry.name)),
            cast('str | None', match.entry.extra.get('rom_name', match.entry.items[0].name if match.entry.items else None)),
            False,
        )
        for match in matches
    )


@click.command()
@progress_option()
@REPORT_FORMAT_OPTION
@click.option(
    '--min-match', default=FormatMatch.POSSIBLE_MATCH.name, type=_MATCH_LEVEL_TYPE,
    help='Minimum match level of the best matching format for a file to be listed in the report.',
)
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.option(
    '--database-path', type=click.Path(exists=True, file_okay=False, readable=True, path_type=Path),
    help='Directory of libretro RDB files to match against instead of the libretro database that FRIT manages.',
)
@dat_filter_options(category=False, kinds=LIBRETRO_KINDS)
@click.argument('DIRECTORY', type=ArchivePath(exists=True, file_okay=False, readable=True, path_type=Path))
@click.argument('REPORTFILE', required=False, type=click.Path(dir_okay=False, path_type=Path))
def report(
    directory: Path,
    reportfile: Path | None = None,
    report_format: str = 'csv',
    min_match: str = FormatMatch.POSSIBLE_MATCH.name,
    autopatch: bool = True,
    match_headered: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    database_path: Path | None = None,
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Report libretro database matches for the ROMs found by recursively scanning DIRECTORY.

       Scans files and archive members, and asks which format to load
       ROMs as when several match equally well, as rom report does. Each
       row lists the ROM's relative path, libretro ID, and derived
       libretro ID, the database name, and the matched record's name and
       rom_name. Multiple matches get one row each. Unavailable IDs and unmatched database fields
       are left empty.

       The report is written to REPORTFILE, which must not exist, or to
       frit-lr-report in the current directory with the selected format
       as its extension.

       The ROM filtering options select the database entries that ROMs are
       matched against, as the options of the same names of igir do; see
       https://igir.io/roms/filtering/. Regular expressions use Python
       syntax. ROMs that only match entries they leave out are reported
       with empty database fields.

       The command prints the counts of ROMs reported, ROMs matched, ROMs
       that only matched entries left out by the ROM filtering options,
       paths ignored, and errors.'''
    report_format = report_format.lower()
    output = report_output(reportfile, DEFAULT_REPORT_NAME, report_format)
    config = get_config()
    options = ScanOptions(
        root=directory,
        autopatch=autopatch,
        skip_formats=tuple(exclude_rom_formats),
        skip_patch_formats=tuple(exclude_patch_formats),
        skip_container_formats=tuple(exclude_container_formats),
        patch_limits=config.limits.patch.to_patch_limits(),
        cache=config.cache,
    )
    cache = dat_disk_cache()
    executor = get_executor()
    mem_entries = config.cache.dat.mem_entries

    try:
        if database_path is None:
            collection = database_collection(get_database('libretro'), label='Parsing libretro database')
        else:
            with database_load_progress() as progress:
                collection = load_database(
                    local_db=database_path,
                    skip_container_formats=options.skip_container_formats,
                    mem_entries=mem_entries,
                    disk_cache=cache if cache.max_entries else None,
                    executor=executor,
                    progress=progress,
                )
        collection = collection.with_filter(entry_filter)
        settings = (database_path, options.skip_container_formats, mem_entries, cache.directory, cache.max_entries, entry_filter)
        describe = partial(
            _describe, options=options, settings=settings, collection=collection if executor is None else None,
            match_headered=match_headered,
        )
        scan = partial(scan_batch, options=options, minimum=FormatMatch[min_match.upper()], describe=describe)
        result = run_scan(directory, None, executor, scan_batch=scan, batch_size=SCAN_BATCH_SIZE)
    except (FRITException, OSError, ValueError) as exc:
        raise CLIError(f'Libretro report failed: {exc}') from exc

    rows = sorted(result.items, key=lambda row: str(row[0]))
    paths = {row[0] for row in rows}
    matched = {row[0] for row in rows if row[_DATABASE_COLUMN] is not None}
    filtered = {row[0] for row in rows if row[-1]}
    write_report(output, report_format, COLUMNS, [row[:-1] for row in rows])
    summary = {
        'reported': len(paths),
        'matched': len(matched),
        'filtered': len(filtered),
        'ignored': result.ignored,
        'errors': len(result.errors) + len(collection.errors),
    }
    emit_output(summary)
