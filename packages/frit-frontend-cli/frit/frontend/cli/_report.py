# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support for commands of frit CLI that scan a directory of ROMs and write a report about them.'''

import logging

from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import csv
lazy import io
lazy import json
lazy import os
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.frontend._common.scan import ScanObserver
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common import scan as shared_scan
lazy from frit.frontend._common.rom_cache import close_rom_caches

from .util import OutputFormat, dump_yaml, get_output_format, log_message, make_progress, new_output, processing_status, show_progress
lazy from ._status import awaiting_input

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from concurrent.futures import Executor
    from typing import Final, Self

    from frit.frontend._common.scan import ChooseFormat, Scan, ScanReport, ScanRequest, ScanResult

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

class _ScanDisplay(ScanObserver):
    '''The display of the progress of a scan, which also logs its errors.

       `advance` is called after each path is scanned with the number of
       new paths found to scan under it, and `paused` returns a context
       manager hiding the display while it is active, so that the user
       can be prompted. Neither is meant to be called from several
       threads at once.'''
    __slots__ = ('__advance', 'paused')

    def __init__(self: Self, *, advance: Callable[[int], None], paused: Callable[[], AbstractContextManager[None]]) -> None:
        self.__advance = advance
        self.paused = paused

    def advance(self: Self, found: int, /) -> None:
        self.__advance(found)

    def error(self: Self, path: Path, error: str, /) -> None:
        log_message(_LOGGER, logging.ERROR, f'Failed to process {path}: {error}')


@contextmanager
def _scan_progress(description: str, status_text: str = 'Generating Report') -> Iterator[_ScanDisplay]:
    '''Yield the display of the progress of a scan.

       When show_progress() allows it for stderr, a progress bar on
       stderr shows how many paths have been scanned out of how many
       have been found so far, starting with one path for the directory
       being scanned, and its total grows as new paths are found.
       Otherwise, human output shows `status_text` as a status instead when
       stderr is a terminal.'''
    stderr = sys.stderr

    if not show_progress(stderr):
        with processing_status(status_text) as status:
            @contextmanager
            def paused_status() -> Iterator[None]:
                if status is None:
                    yield
                    return

                status.stop()

                try:
                    yield
                finally:
                    status.start()

            yield _ScanDisplay(advance=lambda found: None, paused=paused_status)
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        task = display.add_task(description, total=1)
        total = 1

        def advance(found: int) -> None:
            nonlocal total
            total += found
            display.update(task, total=total, advance=1, refresh=True)

        @contextmanager
        def paused_progress() -> Iterator[None]:
            display.stop()

            try:
                yield
            finally:
                display.start()

        yield _ScanDisplay(advance=advance, paused=paused_progress)


class _FormatChooser:
    '''Asks the user which format to load ROMs as when several formats match them equally well.

       The format chosen for a set of tied formats is remembered, and used
       for every other ROM that the same formats tie for. Instances are not
       meant to be used from several threads at once.'''
    __slots__ = ('__chosen', '__display')

    def __init__(self: Self, display: _ScanDisplay) -> None:
        self.__chosen: dict[tuple[str, ...], str] = {}
        self.__display = display

    def choose(self: Self, path: Path, formats: tuple[str, ...], /) -> str:
        '''Return the ID of the format to load the ROM at a path as, out of the IDs of the tied formats.

           The user is prompted for it with the display of the scan paused,
           unless a format was already chosen for the same formats.
           FRITException is raised if no format was chosen before and the
           user cannot be prompted, as stdin is not a terminal or human
           output is not selected.'''
        if formats in self.__chosen:
            return self.__chosen[formats]

        stdin = sys.stdin

        if get_output_format() is not OutputFormat.HUMAN or stdin is None or not stdin.isatty():
            raise FRITException(
                f'formats {", ".join(formats)} match it equally well, and one of them has to be chosen interactively',
            )

        with self.__display.paused(), awaiting_input():
            click.echo(f'Formats {", ".join(formats)} match {path} equally well.', err=True)
            chosen: str = click.prompt(
                'Select the format to use for every ROM these formats match equally well',
                type=click.Choice(formats, case_sensitive=False),
                show_choices=True,
                err=True,
            )

        self.__chosen[formats] = chosen
        return chosen


@contextmanager
def scan_display(description: str, status_text: str) -> Iterator[tuple[ChooseFormat, ScanObserver]]:
    '''Yield the functions that a scan needs from the CLI: the one choosing formats, and the observer of its progress and errors.

       The progress is shown as described for _scan_progress(), and the
       formats are chosen as described for _FormatChooser.choose().'''
    with _scan_progress(description, status_text) as display:
        yield _FormatChooser(display).choose, display


def run_scan[T](
    root: Path,
    scan: Scan[T] | None,
    executor: Executor | None,
    *,
    description: str = 'Scanning paths',
    max_pending: int = 16,
    scan_batch: Callable[[tuple[ScanRequest, ...]], tuple[ScanResult[T], ...]] | None = None,
    batch_size: int = 1,
) -> ScanReport[T]:
    '''Scan the paths under a directory as frit.frontend._common.scan.run_scan() does, showing the progress and logging errors.

       When human output is written to a terminal, the progress of the scan
       is shown, and formats are chosen, as described for scan_display().'''
    with scan_display(description, 'Generating Report') as (choose_format, observer):
        try:
            return shared_scan.run_scan(
                root, scan, executor, choose_format=choose_format, observer=observer,
                max_pending=max_pending, scan_batch=scan_batch, batch_size=batch_size,
            )
        finally:
            # They are only open in this process if there are no worker processes.
            close_rom_caches()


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
