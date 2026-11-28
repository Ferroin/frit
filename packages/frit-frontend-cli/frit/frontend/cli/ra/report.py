# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RetroAchievements report command for frit CLI.'''

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import functools
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.core.dat.retroachievements.database import HASH
from frit.core.types.format import FormatMatch
lazy from frit.core.dat.match import INVALID_IDENTIFIERS
lazy from frit.core.dat.retroachievements.consoles import console_ids
lazy from frit.core.dat.retroachievements.lookup import console_database, default_source
lazy from frit.core.dat.types import SupportStatus
lazy from frit.core.formats._playlist import retroachievements_target
lazy from frit.core.types.exceptions import FRITException

from .._report import REPORT_FORMAT_OPTION, ScanOptions, load_rom, report_output, run_scan, scan_path, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import autopatch_option, emit_output, get_config, get_executor, progress_option
lazy from .._databases import get_database
lazy from ..util import make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from typing import Final

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.match import DatabaseMatch
    from frit.core.dat.retroachievements.api import RetroAchievementsClient
    from frit.core.dat.retroachievements.database import RetroAchievementsDatabase
    from frit.core.rom.base import ROM

    from .._report import Row

COLUMNS: Final = ('path', HASH, 'status', 'game_id', 'patch_required')
DEFAULT_REPORT_NAME: Final = 'frit-ra-report'
_MATCH_LEVEL_TYPE: Final = click.Choice(tuple(m.name for m in FormatMatch if m is not FormatMatch.UNDETECTABLE), case_sensitive=False)

type _HashedROM = tuple[str, str, str, str | None]


def _describe(
    path: Path, _level: FormatMatch, formats: tuple[type[ROM], ...], options: ScanOptions, *, chosen: str | None,
) -> tuple[_HashedROM]:
    '''Return the relative path, platform, and usable RetroAchievements hash of the ROM.'''
    rom = load_rom(path, formats, options, chosen=chosen)
    target = retroachievements_target(rom)
    if target is None:
        return ((str(path.relative_to(options.root)), rom.META.platform, rom.META.id, None),)

    md5 = target.hashes[HASH]
    return ((str(path.relative_to(options.root)), target.META.platform, target.META.id, None if md5 in INVALID_IDENTIFIERS else md5),)


@contextmanager
def _query_progress(roms: Sequence[_HashedROM], *, web: bool) -> Iterator[Iterable[_HashedROM]]:
    '''Track ROMs processed during database matching when human output goes to a terminal.'''
    stdout = sys.stdout
    if not roms or not show_progress(stdout):
        label = 'Querying RetroAchievements (web)' if web else 'Querying RetroAchievements (local)'
        with processing_status(label, quiet=not roms):
            yield roms
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        yield display.track(roms, description='Querying RetroAchievements database')


def _rows(
    roms: Iterable[_HashedROM], local_db: Path, remote: RetroAchievementsClient | None,
) -> tuple[list[Row], int]:
    '''Match the scanned hashes with one database per console and count the ROMs with matches.'''
    databases: dict[int, RetroAchievementsDatabase | None] = {}
    rows: list[Row] = []
    matched = 0

    for path, platform, format_id, md5 in roms:
        matches: list[DatabaseMatch] = []

        if md5 is not None:
            for console in console_ids(platform, format_id=format_id):
                if console not in databases:
                    databases[console] = console_database(console, platform, local_db=local_db, remote=remote)

                database = databases[console]
                if database is not None and database.console.id == console:
                    matches.extend(database.match_hash(md5))

        if matches:
            matched += 1
            rows.extend(
                (path, md5, match.support.value, cast('int', match.details['game_id']), cast('bool', match.details['patch_required']))
                for match in matches
            )
        else:
            rows.append((path, md5, SupportStatus.UNVERIFIED.value, None, None))

    return rows, matched


@click.command()
@progress_option()
@REPORT_FORMAT_OPTION
@click.option(
    '--min-match', 'min_match', default=FormatMatch.POSSIBLE_MATCH.name,
    type=_MATCH_LEVEL_TYPE,
    help='Minimum match level of the best matching format for a file to be listed in the report.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.option('--source', type=click.Choice(('remote', 'local')), default=None,
              help='Database source. Defaults to local when console directories exist, otherwise remote.')
@click.option('--api-key', default=None, help='RetroAchievements web API key. Overrides configuration.')
@click.argument('DIRECTORY', type=click.Path(exists=True, file_okay=False, readable=True, path_type=Path))
@click.argument('REPORTFILE', required=False, type=click.Path(dir_okay=False, path_type=Path))
def report(
    directory: Path,
    reportfile: Path | None = None,
    report_format: str = 'csv',
    min_match: str = FormatMatch.POSSIBLE_MATCH.name,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    source: str | None = None,
    api_key: str | None = None,
) -> None:
    '''Report RetroAchievements support for the ROMs found by recursively scanning DIRECTORY.

       Scans files and archive members, and asks which format to load
       ROMs as when several match equally well, as rom report does. Each
       ROM is listed with its relative path, RetroAchievements hash,
       support status, game ID, and whether a patch is required. ROMs
       without a match are listed as unverified with no game ID or patch
       status.

       The report is written to REPORTFILE, which must not exist, or to
       frit-ra-report in the current directory with the selected format
       as its extension.

       Source selection and credentials work as in ra lookup. ROMs are
       scanned by the configured worker processes, and the main process
       handles database requests. The command prints the counts of ROMs
       listed, ROMs with matches, paths ignored, and scan errors.'''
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
    )
    describe = functools.partial(_describe, options=options)
    scan = functools.partial(scan_path, options=options, minimum=FormatMatch[min_match.upper()], describe=describe)

    try:
        plugin = cast('RetroAchievementsDatabasePlugin', get_database('retroachievements'))
        with plugin.snapshot_sources() as local_db:
            source = default_source(local_db) if source is None else source
            remote = None
            if source == 'remote':
                remote = plugin.client(api_key=api_key, connection_retries=3)

            if remote is None and not local_db.is_dir():
                raise ValueError(f'Local RetroAchievements database directory does not exist: {local_db}')

            result = run_scan(directory, scan, get_executor(), description='Scanning paths and hashing ROMs')
            with _query_progress(sorted(result.items, key=lambda rom: rom[0]), web=remote is not None) as roms:
                rows, matched = _rows(roms, local_db, remote)
    except (FRITException, OSError, ValueError) as exc:
        raise click.ClickException(f'RetroAchievements report failed: {exc}') from exc

    write_report(output, report_format, COLUMNS, rows)
    summary = {'reported': len(result.items), 'matched': matched, 'ignored': result.ignored, 'errors': result.errors}
    emit_output(summary)
