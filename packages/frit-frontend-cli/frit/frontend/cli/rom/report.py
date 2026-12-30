# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM report command for frit CLI.'''

import functools

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

from frit.core.types.format import FormatMatch
lazy from frit.core.rom.flat import FlatROM
lazy from frit.frontend._common.scan import SCAN_BATCH_SIZE, ScanOptions, load_rom, scan_batch

from .util import EXCLUDE_ROM_FORMATS
from .._paths import ArchivePath
from .._report import REPORT_FORMAT_OPTION, report_output, run_scan, write_report
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..util import autopatch_option, emit_output, get_config, get_executor, progress_option

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.rom.base import ROM

    from .._report import Row

#: Names of the columns of a CSV report, and of the keys of the ROM objects of YAML and JSON reports, in order.
COLUMNS: Final = (
    'path',
    'match',
    'formats',
    'autopatched',
    'media',
    'size',
    'crc32',
    'md5',
    'sha1',
    'sha256',
    'retroachievements_hash',
    'libretro_id',
    'libretro_derived_id',
)

#: Name of the report, without its extension, when no path is given for it.
DEFAULT_REPORT_NAME: Final = 'frit-rom-report'

_MATCH_LEVEL_TYPE: Final = click.Choice(tuple(m.name for m in FormatMatch if m is not FormatMatch.UNDETECTABLE), case_sensitive=False)


def _describe(
    path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], options: ScanOptions, *, chosen: str | None,
) -> tuple[Row]:
    '''Load the ROM at a path and return its row of the report, as described for frit.frontend._common.scan.load_rom().'''
    rom = load_rom(path, formats, options, chosen=chosen)
    hashes = rom.hashes

    return ((
        str(path.relative_to(options.root)),
        level.name,
        ':'.join(f.META.id for f in formats),
        isinstance(rom, FlatROM) and bool(rom.patches),
        str(rom.media),
        rom.size,
        hashes['crc32'],
        hashes['md5'],
        hashes['sha1'],
        hashes['sha256'],
        hashes['retroachievements_hash'],
        hashes['libretro_crc'],
        hashes['libretro_derived_id'],
    ),)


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
@click.argument('DIRECTORY', type=ArchivePath(
    exists=True,
    file_okay=False,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('REPORTFILE', required=False, default=None, type=click.Path(
    dir_okay=False,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def report(
    ctx: click.Context,
    directory: Path,
    reportfile: Path | None = None,
    report_format: str = 'csv',
    min_match: str = FormatMatch.POSSIBLE_MATCH.name,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Write a report of the ROMs found by recursively scanning a directory.

       Every file under DIRECTORY, including the members of archives, is
       checked against the ROM formats, and is listed in the report if
       the best matching format matches at least as well as the minimum
       match level, as one row of a CSV report or one object of the
       top-level array of a YAML or JSON report. A directory, or an
       archive that matches a format whose ROMs may consist of more than
       one file, that matches as a ROM itself is listed as one ROM, and
       its contents are not scanned. The members of other archives are
       each checked on their own. The other files of a ROM made up of
       several files, such as the tracks named by a CUE sheet, are not
       listed or counted on their own.

       When several formats match a ROM better than NO_MATCH and equally
       well at the same priority, the command asks which of them to load
       it as, and uses the answer for every ROM the same formats tie for.
       This needs human output and a terminal on stdin; otherwise, such
       ROMs are counted as files that could not be processed. Formats
       that tie at NO_MATCH or worse are resolved by using the format
       with the lexically first ID.

       The report is written to REPORTFILE, which must not exist. If it
       is omitted, the report is written to `frit-rom-report.csv`,
       `frit-rom-report.yaml`, or `frit-rom-report.json` in the current
       directory, depending on the report format.

       The command prints the number of ROMs listed in the report, the
       number of files ignored because they did not match well enough,
       and the number of files that could not be processed.

       Files are processed by the worker processes configured by the
       `concurrency.workers` configuration key.

       For a list of supported ROM formats, run `frit rom format list`.'''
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
        # The report lists every format that matches best.
        all_formats=True,
    )
    describe = functools.partial(_describe, options=options)
    scan = functools.partial(scan_batch, options=options, minimum=FormatMatch[min_match.upper()], describe=describe)
    result = run_scan(
        directory, None, get_executor(), scan_batch=scan, batch_size=SCAN_BATCH_SIZE,
        max_pending=max(1, 4 * config.concurrency.worker_processes),
    )
    rows = sorted(result.items, key=lambda x: str(x[0]))
    write_report(output, report_format, COLUMNS, rows)
    summary = {'matched': len(rows), 'ignored': result.ignored, 'errors': len(result.errors)}
    emit_output(summary)
