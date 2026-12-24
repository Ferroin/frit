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
lazy from frit.core.dat.retroachievements.lookup import console_database
lazy from frit.core.dat.types import SupportStatus
lazy from frit.core.rom.helpers.playlist import retroachievements_target
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.scan import SCAN_BATCH_SIZE, ScanOptions, load_rom, scan_batch

from .._paths import ArchivePath
from .._report import REPORT_FORMAT_OPTION, report_output, run_scan, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..dat.util import dat_filter_options
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import autopatch_option, emit_output, get_config, get_executor, progress_option
lazy from .._databases import get_database
lazy from ..util import make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from typing import Final

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.match import DatabaseMatch
    from frit.core.dat.retroachievements.cache import RetroAchievementsCache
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

    # The hash of a playlist is that of its target, and the ROM cache only knows the hashes of the playlist.
    md5 = rom.hashes[HASH]
    return ((str(path.relative_to(options.root)), target.META.platform, target.META.id, None if md5 in INVALID_IDENTIFIERS else md5),)


@contextmanager
def _query_progress(roms: Sequence[_HashedROM]) -> Iterator[Iterable[_HashedROM]]:
    '''Track ROMs processed during database matching when human output goes to a terminal.'''
    stderr = sys.stderr
    if not roms or not show_progress(stderr):
        label = 'Querying RetroAchievements'
        with processing_status(label, quiet=not roms):
            yield roms
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        yield display.track(roms, description='Querying RetroAchievements database')


def _rows(
    roms: Iterable[_HashedROM], cache: RetroAchievementsCache, consoles: tuple[int, ...] | None, entry_filter: EntryFilter | None = None,
) -> tuple[list[Row], int, int]:
    '''Match the scanned hashes with one database per console, and count the ROMs with matches.

       Matches of games that `entry_filter` rejects are left out, and the
       ROMs that only matched such games are counted as well.'''
    databases: dict[int, RetroAchievementsDatabase | None] = {}
    rows: list[Row] = []
    matched = 0
    filtered = 0

    for path, platform, format_id, md5 in roms:
        matches: list[DatabaseMatch] = []

        if md5 is not None:
            for console in console_ids(platform, format_id=format_id):
                if consoles is not None and console not in consoles:
                    continue
                if console not in databases:
                    databases[console] = console_database(cache, console, platform)

                database = databases[console]
                if database is not None and database.console.id == console:
                    matches.extend(database.match_hash(md5))

        if entry_filter is not None and matches:
            matches = [match for match in matches if entry_filter(match.entry)]

            if not matches:
                filtered += 1

        if matches:
            matched += 1
            rows.extend(
                (path, md5, match.support.value, cast('int', match.details['game_id']), cast('bool', match.details['patch_required']))
                for match in matches
            )
        else:
            rows.append((path, md5, SupportStatus.UNVERIFIED.value, None, None))

    return rows, matched, filtered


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
@click.option('--api-key', default=None, help='RetroAchievements web API key. Overrides configuration.')
@dat_filter_options(name_only=True)
@click.argument('DIRECTORY', type=ArchivePath(exists=True, file_okay=False, readable=True, path_type=Path))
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
    api_key: str | None = None,
    entry_filter: EntryFilter | None = None,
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

       --filter-regex and --filter-regex-exclude select the games that
       ROMs are matched against by their titles, as the options of the
       same names of igir select DAT entries by their names; see
       https://igir.io/roms/filtering/. Regular expressions use Python
       syntax. ROMs that only match games they leave out are listed as
       unverified.

       The cache and credentials work as in ra lookup. ROMs are
       scanned by the configured worker processes, and the main process
       handles database requests. The command prints the counts of ROMs
       listed, ROMs with matches, ROMs that only matched games left out by
       the filtering options, paths ignored, and scan errors.'''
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
    describe = functools.partial(_describe, options=options)
    scan = functools.partial(scan_batch, options=options, minimum=FormatMatch[min_match.upper()], describe=describe)

    try:
        plugin = cast('RetroAchievementsDatabasePlugin', get_database('retroachievements'))
        cache = plugin.cache(api_key=api_key)
        result = run_scan(
            directory, None, get_executor(), description='Scanning paths and hashing ROMs', scan_batch=scan, batch_size=SCAN_BATCH_SIZE,
        )
        with _query_progress(sorted(result.items, key=lambda rom: rom[0])) as roms:
            rows, matched, filtered = _rows(roms, cache, plugin.config.consoles, entry_filter)
    except (FRITException, OSError, ValueError) as exc:
        raise click.ClickException(f'RetroAchievements report failed: {exc}') from exc

    write_report(output, report_format, COLUMNS, rows)
    summary = {'reported': len(result.items), 'matched': matched, 'filtered': filtered, 'ignored': result.ignored, 'errors': len(result.errors)}
    emit_output(summary)
