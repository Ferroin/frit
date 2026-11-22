# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM report command for frit CLI.'''

import logging

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
lazy import csv
lazy import io
lazy import json
lazy import os

lazy from collections import deque
lazy from concurrent.futures import FIRST_COMPLETED, wait

import click

from frit.core.types.format import FormatMatch
lazy from frit.core.file.node import Archive, Directory, DirectoryBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.flat import FlatROM
lazy from frit.core.types.exceptions import FRITException

from .util import EXCLUDE_ROM_FORMATS
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..util import autopatch_option, dump_yaml, emit_output, get_config, get_executor, log_message, new_output

if TYPE_CHECKING:
    from collections.abc import Sequence
    from concurrent.futures import Executor, Future
    from typing import Final, Self

    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM

_LOGGER: Final = logging.getLogger(__name__)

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
)

#: Formats a report can be written in, which are also the extensions of the default report names.
REPORT_FORMATS: Final = ('csv', 'yaml', 'json')

#: Name of the report, without its extension, when no path is given for it.
DEFAULT_REPORT_NAME: Final = 'frit-rom-report'

_MATCH_LEVEL_TYPE: Final = click.Choice(tuple(m.name for m in FormatMatch if m is not FormatMatch.UNDETECTABLE), case_sensitive=False)

type _Row = tuple[str | int | bool | None, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Options:
    '''Options for scanning a path, which are sent to worker processes along with it.'''
    root: Path
    min_match: FormatMatch
    autopatch: bool
    skip_formats: tuple[str, ...]
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits


@dataclass(frozen=True, slots=True, kw_only=True)
class _Result:
    '''The result of scanning a path with _scan().

       At most one of `row`, `ignored`, and `error` is set. If none
       are, the path is a directory or archive that did not match as a
       ROM, `children` lists the paths in it to scan, and `directory`
       identifies it by its device and inode numbers if it is a
       directory on the filesystem.'''
    row: _Row | None = None
    ignored: bool = False
    error: str | None = None
    children: tuple[Path, ...] = ()
    directory: tuple[int, int] | None = None


def _best_formats(results: Sequence[tuple[type[ROM], FormatMatch]]) -> tuple[FormatMatch | None, tuple[type[ROM], ...]]:
    '''Return the best match level among the detection results for a path, and the formats with that level.

       FormatMatch.UNDETECTABLE results are left out. As for format
       autodetection, fallback formats are only considered if no other
       format matched better than FormatMatch.NO_MATCH. The formats are
       ordered by their registered priority, so the format autodetection
       would choose comes first.'''
    usable = tuple(r for r in results if r[1] is not FormatMatch.UNDETECTABLE)
    candidates = tuple(r for r in usable if not r[0].META.fallback)

    if not candidates or max(m for _, m in candidates) <= FormatMatch.NO_MATCH:
        candidates = usable

    if not candidates:
        return None, ()

    level = max(m for _, m in candidates)

    return level, tuple(sorted((f for f, m in candidates if m == level), key=FORMAT_REGISTRY.priority))


def _describe(path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], options: _Options) -> _Row:
    '''Load the ROM at a path and return its row of the report.

       The formats are tried in order, and the first that the ROM can be
       loaded as is used. If it cannot be loaded as any of them, the error
       from the first format is raised.'''
    error: FRITException | None = None
    rom: ROM | None = None

    for fmt in formats:
        try:
            rom = fmt(
                path,
                autopatch=options.autopatch,
                skip_patch_formats=options.skip_patch_formats,
                skip_container_formats=options.skip_container_formats,
                patch_limits=options.patch_limits,
            )
            break
        except FRITException as exc:
            error = exc if error is None else error

    if rom is None:
        raise error if error is not None else FRITException(f'No format to load {path} as')

    hashes = rom.hashes

    return (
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
    )


def _scan(path: Path, options: _Options) -> _Result:
    '''Check a path, describing it if it is a ROM, or listing its children if it is a directory or archive that is not.

       Archives are only checked against multi-file formats, so that an
       archive is only treated as a ROM if it holds a ROM consisting of
       its files together, and every member of any other archive is
       checked on its own. Directories and archives are only treated as
       ROMs when they match at least as well as
       FormatMatch.POSSIBLE_MATCH, even when the minimum match level is
       lower, so that they are still scanned when only the match levels
       that every file has are required.

       Only directories and regular files are listed as children of a
       directory, so that special files are never opened.'''
    try:
        node = get_node(path, skip_container_formats=options.skip_container_formats)
        skip_formats = options.skip_formats

        if isinstance(node, Archive):
            skip_formats += tuple(fmt_id for fmt_id, fmt in FORMAT_REGISTRY.formats.items() if not fmt.META.multi_file)

        level, formats = _best_formats(FORMAT_REGISTRY.detect_format(
            path,
            return_all=True,
            skip_formats=skip_formats,
            autopatch=options.autopatch,
            skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats,
            patch_limits=options.patch_limits,
        ))
        is_directory = isinstance(node, DirectoryBase)
        minimum = max(options.min_match, FormatMatch.POSSIBLE_MATCH) if is_directory else options.min_match

        if level is not None and level >= minimum:
            return _Result(row=_describe(path, level, formats, options))

        if not isinstance(node, DirectoryBase):
            return _Result(ignored=True)

        if isinstance(node, Directory):
            stat = path.stat()
            children = tuple(sorted(filter(lambda x: x.is_dir() or x.is_file(), path.iterdir())))
            return _Result(children=children, directory=(stat.st_dev, stat.st_ino))

        return _Result(children=tuple(sorted(child.path for child in node.children)))
    except (FRITException, OSError, ValueError) as exc:
        return _Result(error=f'Failed to process {path}: {exc}')


class _Report:
    '''Collects the results of scanning the paths under a directory.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        'errors',
        'ignored',
        'rows',
        '__seen',
    )

    def __init__(self: Self) -> None:
        self.rows: list[_Row] = []
        self.ignored = 0
        self.errors = 0
        self.__seen: set[tuple[int, int]] = set()

    def add(self: Self, result: _Result) -> tuple[Path, ...]:
        '''Record the result of scanning a path, returning the paths that have to be scanned next.

           The children of a directory that was already scanned, such as
           through a symbolic link, are not scanned again.'''
        if result.error is not None:
            self.errors += 1
            log_message(_LOGGER, logging.ERROR, result.error)
        elif result.row is not None:
            self.rows.append(result.row)
        elif result.ignored:
            self.ignored += 1
        elif result.directory in self.__seen:
            _LOGGER.info(f'Skipping directory already scanned: {result.directory}')
        else:
            if result.directory is not None:
                self.__seen.add(result.directory)

            return result.children

        return ()


def _run(root: Path, options: _Options, executor: Executor | None) -> _Report:
    '''Scan the paths under a directory, starting with the directory itself, with `executor` if one is given.'''
    report = _Report()

    if executor is None:
        queue = deque((root,))

        while queue:
            queue.extend(report.add(_scan(queue.popleft(), options)))
    else:
        pending: set[Future[_Result]] = {executor.submit(_scan, root, options)}

        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)

            for future in done:
                pending.update(executor.submit(_scan, child, options) for child in report.add(future.result()))

    report.rows.sort(key=lambda x: str(x[0]))

    return report


def _write_report(output: Path, report_format: str, rows: Sequence[_Row]) -> None:
    '''Write the rows of a report to a new file in the given format.'''
    with new_output(output) as stream:
        match report_format:
            case 'csv':
                text = io.TextIOWrapper(stream, encoding='utf-8', errors='surrogateescape', newline='')
                writer = csv.writer(text, dialect='excel')
                writer.writerow(COLUMNS)
                writer.writerows(rows)
                text.flush()
                text.detach()
            case 'yaml':
                stream.write(dump_yaml([dict(zip(COLUMNS, row)) for row in rows]).encode('utf-8', 'surrogateescape'))
            case _:
                stream.write(f'{json.dumps([dict(zip(COLUMNS, row)) for row in rows], indent=2)}\n'.encode('utf-8'))


@click.command()
@click.option(
    '--report-format', 'report_format', default='csv',
    type=click.Choice(REPORT_FORMATS, case_sensitive=False),
    help='Format to write the report in.',
)
@click.option(
    '--min-match', 'min_match', default=FormatMatch.POSSIBLE_MATCH.name,
    type=_MATCH_LEVEL_TYPE,
    help='Minimum match level of the best matching format for a file to be listed in the report.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('DIRECTORY', type=click.Path(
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
       each checked on their own.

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
    output = Path(f'{DEFAULT_REPORT_NAME}.{report_format}') if reportfile is None else reportfile

    if os.path.lexists(output):
        raise click.ClickException(f'Output already exists: {output}')

    if not output.parent.is_dir():
        raise click.ClickException(f'Output directory does not exist: {output.parent}')

    options = _Options(
        root=directory,
        min_match=FormatMatch[min_match.upper()],
        autopatch=autopatch,
        skip_formats=tuple(exclude_rom_formats),
        skip_patch_formats=tuple(exclude_patch_formats),
        skip_container_formats=tuple(exclude_container_formats),
        patch_limits=get_config().limits.patch.to_patch_limits(),
    )
    result = _run(directory, options, get_executor())
    _write_report(output, report_format, result.rows)
    summary = {'matched': len(result.rows), 'ignored': result.ignored, 'errors': result.errors}
    emit_output(summary, lambda: dump_yaml(summary))
