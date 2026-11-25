# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support for commands of frit CLI that scan a directory of ROMs and write a report about them.'''

import logging

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
lazy import csv
lazy import io
lazy import json
lazy import os
lazy import sys

lazy from collections import deque
lazy from concurrent.futures import FIRST_COMPLETED, wait

import click

lazy from rich.progress import MofNCompleteColumn

from frit.core.types.format import FormatMatch
lazy from frit.core.file.node import Archive, Directory, DirectoryBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException

from .util import OutputFormat, dump_yaml, get_output_format, log_message, make_progress, new_output, processing_status

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Executor, Future
    from typing import Final, Self

    from frit.core.file.patch import PatchLimits
    from frit.core.rom.base import ROM

_LOGGER: Final = logging.getLogger(__name__)

#: Formats a report can be written in, which are also the extensions of the default report names.
REPORT_FORMATS: Final = ('csv', 'yaml', 'json')

#: Decorator adding the `--report-format` option to a command.
REPORT_FORMAT_OPTION: Final = click.option(
    '--report-format', 'report_format', default='csv',
    type=click.Choice(REPORT_FORMATS, case_sensitive=False),
    help='Format to write the report in.',
)

type Row = tuple[str | int | bool | None, ...]

#: Function describing a path that matched as a ROM, given the path, its best match level, and the formats with that level.
#: It returns the items to report for the ROM, or an empty tuple if the path is to be ignored.
type Describe[T] = Callable[[Path, FormatMatch, tuple[type[ROM], ...]], tuple[T, ...]]


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanOptions:
    '''Options for loading the ROMs found while scanning, which are sent to worker processes along with each path.'''
    root: Path
    autopatch: bool
    skip_formats: tuple[str, ...]
    skip_patch_formats: tuple[str, ...]
    skip_container_formats: tuple[str, ...]
    patch_limits: PatchLimits


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanResult[T]:
    '''The result of scanning a path with scan_path().

       At most one of `items`, `ignored`, and `error` is set. If none
       are, the path is a directory or archive that did not match as a
       ROM, `children` lists the paths in it to scan, and `directory`
       identifies it by its device and inode numbers if it is a
       directory on the filesystem.'''
    items: tuple[T, ...] = ()
    ignored: bool = False
    error: str | None = None
    children: tuple[Path, ...] = ()
    directory: tuple[int, int] | None = None


def best_formats(results: Sequence[tuple[type[ROM], FormatMatch]]) -> tuple[FormatMatch | None, tuple[type[ROM], ...]]:
    '''Return the best match level among the detection results for a path, and the formats with that level.

       FormatMatch.UNDETECTABLE results are left out. As for format
       autodetection, fallback formats are only considered if no other
       format matched better than FormatMatch.NO_MATCH. The formats are
       ordered by their registered priority, lowest value first. Formats
       with the same priority may be in any order.'''
    usable = tuple(r for r in results if r[1] is not FormatMatch.UNDETECTABLE)
    candidates = tuple(r for r in usable if not r[0].META.fallback)

    if not candidates or max(m for _, m in candidates) <= FormatMatch.NO_MATCH:
        candidates = usable

    if not candidates:
        return None, ()

    level = max(m for _, m in candidates)

    return level, tuple(sorted((f for f, m in candidates if m == level), key=FORMAT_REGISTRY.priority))


def load_rom(path: Path, formats: tuple[type[ROM], ...], options: ScanOptions) -> ROM:
    '''Load the ROM at a path as the first of the formats that it can be loaded as.

       If it cannot be loaded as any of them, the error from the first
       format is raised.'''
    error: FRITException | None = None

    for fmt in formats:
        try:
            return fmt(
                path,
                autopatch=options.autopatch,
                skip_patch_formats=options.skip_patch_formats,
                skip_container_formats=options.skip_container_formats,
                patch_limits=options.patch_limits,
            )
        except FRITException as exc:
            error = exc if error is None else error

    raise error if error is not None else FRITException(f'No format to load {path} as')


def scan_path[T](path: Path, options: ScanOptions, minimum: FormatMatch, describe: Describe[T]) -> ScanResult[T]:
    '''Check a path, describing it if it is a ROM, or listing its children if it is a directory or archive that is not.

       A path is a ROM if its best matching format matches at least as
       well as `minimum`, and is then described by `describe`, which
       decides whether it is reported or ignored. Archives are only
       checked against multi-file formats, so that an archive is only
       treated as a ROM if it holds a ROM consisting of its files
       together, and every member of any other archive is checked on its
       own. Directories and archives are only treated as ROMs when they
       match at least as well as FormatMatch.POSSIBLE_MATCH, even when
       `minimum` is lower, so that they are still scanned when only the
       match levels that every file has are required.

       Only directories and regular files are listed as children of a
       directory, so that special files are never opened.'''
    try:
        node = get_node(path, skip_container_formats=options.skip_container_formats)
        skip_formats = options.skip_formats

        if isinstance(node, Archive):
            skip_formats += tuple(fmt_id for fmt_id, fmt in FORMAT_REGISTRY.formats.items() if not fmt.META.multi_file)

        level, formats = best_formats(FORMAT_REGISTRY.detect_format(
            path,
            return_all=True,
            skip_formats=skip_formats,
            autopatch=options.autopatch,
            skip_patch_formats=options.skip_patch_formats,
            skip_container_formats=options.skip_container_formats,
            patch_limits=options.patch_limits,
        ))
        is_directory = isinstance(node, DirectoryBase)
        threshold = max(minimum, FormatMatch.POSSIBLE_MATCH) if is_directory else minimum

        if level is not None and level >= threshold:
            items = describe(path, level, formats)
            return ScanResult(items=items) if items else ScanResult(ignored=True)

        if not isinstance(node, DirectoryBase):
            return ScanResult(ignored=True)

        if isinstance(node, Directory):
            stat = path.stat()
            children = tuple(sorted(filter(lambda x: x.is_dir() or x.is_file(), path.iterdir())))
            return ScanResult(children=children, directory=(stat.st_dev, stat.st_ino))

        return ScanResult(children=tuple(sorted(child.path for child in node.children)))
    except (FRITException, OSError, ValueError) as exc:
        return ScanResult(error=f'Failed to process {path}: {exc}')


class ScanReport[T]:
    '''Collects the results of scanning the paths under a directory.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        'errors',
        'ignored',
        'items',
        '__seen',
    )

    def __init__(self: Self) -> None:
        self.items: list[T] = []
        self.ignored = 0
        self.errors = 0
        self.__seen: set[tuple[int, int]] = set()

    def add(self: Self, result: ScanResult[T]) -> tuple[Path, ...]:
        '''Record the result of scanning a path, returning the paths that have to be scanned next.

           The children of a directory that was already scanned, such as
           through a symbolic link, are not scanned again.'''
        if result.error is not None:
            self.errors += 1
            log_message(_LOGGER, logging.ERROR, result.error)
        elif result.items:
            self.items.extend(result.items)
        elif result.ignored:
            self.ignored += 1
        elif result.directory in self.__seen:
            _LOGGER.info(f'Skipping directory already scanned: {result.directory}')
        else:
            if result.directory is not None:
                self.__seen.add(result.directory)

            return result.children

        return ()


@contextmanager
def _scan_progress(description: str) -> Iterator[Callable[[int], None]]:
    '''Yield a function to call after each path is scanned with the number of new paths found to scan under it.

       When human output is written to a terminal, a progress bar on
       stdout shows how many paths have been scanned out of how many
       have been found so far, starting with one path for the directory
       being scanned, and its total grows as new paths are found.
       When only stderr is a terminal, human output shows a status instead.

       The function is not meant to be called from several threads at
       once.'''
    stdout = sys.stdout

    if get_output_format() is not OutputFormat.HUMAN or stdout is None or not stdout.isatty():
        with processing_status('Generating Report'):
            yield lambda found: None
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        task = display.add_task(description, total=1)
        total = 1

        def advance(found: int) -> None:
            nonlocal total
            total += found
            display.update(task, total=total, advance=1, refresh=True)

        yield advance


def run_scan[T](
    root: Path, scan: Callable[[Path], ScanResult[T]], executor: Executor | None, *, description: str = 'Scanning paths',
) -> ScanReport[T]:
    '''Scan the paths under a directory with `scan`, starting with the directory itself.

       If `executor` is given, the paths are scanned as tasks of it, so
       `scan` MUST be picklable if it is a process pool. When human
       output is written to a terminal, the progress of the scan is
       shown as described for _scan_progress().'''
    report: ScanReport[T] = ScanReport()

    with _scan_progress(description) as advance:
        if executor is None:
            queue = deque((root,))

            while queue:
                children = report.add(scan(queue.popleft()))
                queue.extend(children)
                advance(len(children))
        else:
            pending: set[Future[ScanResult[T]]] = {executor.submit(scan, root)}

            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)

                for future in done:
                    children = report.add(future.result())
                    pending.update(executor.submit(scan, child) for child in children)
                    advance(len(children))

    return report


def report_output(reportfile: Path | None, default_name: str, report_format: str) -> Path:
    '''Return the path to write a report to, which is `reportfile`, or `default_name` with the format as its extension.

       Raises click.ClickException if the path already exists or its
       parent directory does not.'''
    output = Path(f'{default_name}.{report_format}') if reportfile is None else reportfile

    if os.path.lexists(output):
        raise click.ClickException(f'Output already exists: {output}')

    if not output.parent.is_dir():
        raise click.ClickException(f'Output directory does not exist: {output.parent}')

    return output


def write_report(output: Path, report_format: str, columns: tuple[str, ...], rows: Sequence[Row]) -> None:
    '''Write the rows of a report with the given columns to a new file in the given format.

       A CSV report uses the Excel dialect and has a header row. YAML and
       JSON reports hold an array with an object for each row, keyed by
       the column names.'''
    with processing_status('Generating Report'), new_output(output) as stream:
        match report_format:
            case 'csv':
                text = io.TextIOWrapper(stream, encoding='utf-8', errors='surrogateescape', newline='')
                writer = csv.writer(text, dialect='excel')
                writer.writerow(columns)
                writer.writerows(rows)
                text.flush()
                text.detach()
            case 'yaml':
                stream.write(dump_yaml([dict(zip(columns, row)) for row in rows]).encode('utf-8', 'surrogateescape'))
            case _:
                stream.write(f'{json.dumps([dict(zip(columns, row)) for row in rows], indent=2)}\n'.encode('utf-8'))
