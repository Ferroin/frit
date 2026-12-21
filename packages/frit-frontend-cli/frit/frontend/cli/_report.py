# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support for commands of frit CLI that scan a directory of ROMs and write a report about them.'''

import logging

from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
lazy import csv
lazy import io
lazy import json
lazy import os
lazy import sys

lazy from collections import deque
lazy from concurrent.futures import FIRST_COMPLETED, wait
lazy from functools import partial

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.core.types.format import FormatMatch
lazy from frit.core.file.node import Archive, Directory, DirectoryBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException

from .util import OutputFormat, dump_yaml, get_output_format, log_message, make_progress, new_output, processing_status, show_progress
lazy from ._status import awaiting_input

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
type ScanRequest = tuple[Path, str | None]

#: The secondary paths of the ROMs loaded by load_rom() during the current call of scan_path(), or None outside it.
_CLAIMS: Final[ContextVar[list[Path] | None]] = ContextVar('_CLAIMS', default=None)


class Describe[T](Protocol):
    '''Function describing a path that matched as a ROM.

       It is given the path, its best match level, the formats with that
       level as returned by best_formats(), and the ID of the format
       chosen to load it as when several of them tie, or None if none was
       chosen, to pass on to load_rom(). It returns the items to report
       for the ROM, or an empty tuple if the path is to be ignored.'''

    def __call__(
        self: Self, path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None,
    ) -> tuple[T, ...]: ...


class Scan[T](Protocol):
    '''Function scanning a path for run_scan(), such as scan_path() with all but its first and last arguments bound.

       `chosen` is the ID of the format chosen to load the path as, after
       an earlier scan of it returned the formats to choose from in
       ScanResult.tied, or None.'''

    def __call__(self: Self, path: Path, /, *, chosen: str | None = None) -> ScanResult[T]: ...


class FormatChoiceRequired(Exception):
    '''Raised by load_rom() when several formats match a ROM equally well at the same priority, and none was chosen.

       `formats` holds the IDs of those formats, sorted.'''
    __slots__ = ('formats',)

    def __init__(self: Self, formats: tuple[str, ...]) -> None:
        super().__init__(f'Formats {", ".join(formats)} match equally well')
        self.formats = formats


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

       At most one of `items`, `ignored`, `filtered`, `error`, and `tied`
       is set. `filtered` marks a ROM that matched only DAT entries left
       out by a filter, which is otherwise ignored. If none are, the path
       is a directory or archive that did not match as a ROM, `children` lists the paths in it to scan, and `directory`
       identifies it by its device and inode numbers if it is a
       directory on the filesystem. `tied` holds the IDs of the formats
       that the path is a ROM in, as given by FormatChoiceRequired, when
       one of them has to be chosen before it can be loaded.

       `claims` holds the secondary paths of the ROMs that were loaded
       from their primary paths while scanning the path, as given by
       frit.core.rom.base.ROM.secondary_paths. They are files of those
       ROMs, so they are not ROMs of their own and are not reported.'''
    items: tuple[T, ...] = ()
    ignored: bool = False
    filtered: bool = False
    error: str | None = None
    tied: tuple[str, ...] = ()
    children: tuple[Path, ...] = ()
    directory: tuple[int, int] | None = None
    claims: tuple[Path, ...] = ()


def best_formats(results: Sequence[tuple[type[ROM], FormatMatch]]) -> tuple[FormatMatch | None, tuple[type[ROM], ...]]:
    '''Return the best match level among the detection results for a path, and the formats with that level.

       FormatMatch.UNDETECTABLE results are left out. As for format
       autodetection, fallback formats are only considered if no other
       format matched better than FormatMatch.NO_MATCH. The formats are
       ordered by their registered priority, lowest value first, and then
       by ID.'''
    usable = tuple(r for r in results if r[1] is not FormatMatch.UNDETECTABLE)
    candidates = tuple(r for r in usable if not r[0].META.fallback)

    if not candidates or max(m for _, m in candidates) <= FormatMatch.NO_MATCH:
        candidates = usable

    if not candidates:
        return None, ()

    level = max(m for _, m in candidates)

    return level, tuple(sorted((f for f, m in candidates if m == level), key=lambda f: (FORMAT_REGISTRY.priority(f), f.META.id)))


def load_rom(path: Path, formats: tuple[type[ROM], ...], options: ScanOptions, *, chosen: str | None = None) -> ROM:
    '''Load the ROM at a path as the first of the formats, ordered as returned by best_formats(), that it can be loaded as.

       If several formats share the lowest registered priority among
       them, one of them has to be chosen by passing its ID as `chosen`,
       and FormatChoiceRequired is raised if none of them is chosen. The
       chosen format is then tried first, followed by the formats with
       other priorities, and the other formats it tied with are not tried.

       If the ROM cannot be loaded as any of the formats, the error from
       the first format is raised. When called while scan_path() scans a
       path, the secondary paths of a ROM loaded from its primary path are
       recorded in ScanResult.claims.'''
    error: FRITException | None = None
    top = FORMAT_REGISTRY.priority(formats[0]) if formats else None
    tied = tuple(f for f in formats if FORMAT_REGISTRY.priority(f) == top)

    if len(tied) > 1:
        fmt = next((f for f in tied if f.META.id == chosen), None)

        if fmt is None:
            raise FormatChoiceRequired(tuple(sorted(f.META.id for f in tied)))

        formats = (fmt, *(f for f in formats if f not in tied))

    for fmt in formats:
        try:
            rom = fmt(
                path,
                autopatch=options.autopatch,
                skip_patch_formats=options.skip_patch_formats,
                skip_container_formats=options.skip_container_formats,
                patch_limits=options.patch_limits,
            )
        except FRITException as exc:
            error = exc if error is None else error
        else:
            claims = _CLAIMS.get()

            if claims is not None and rom.primary_path == rom.path:
                claims.extend(rom.secondary_paths)

            return rom

    raise error if error is not None else FRITException(f'No format to load {path} as')


def scan_path[T](
    path: Path, options: ScanOptions, minimum: FormatMatch, describe: Describe[T], *, chosen: str | None = None,
) -> ScanResult[T]:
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

       `chosen` is passed on to `describe`. If it raises
       FormatChoiceRequired, the formats to choose from are returned in
       ScanResult.tied when the path matches better than
       FormatMatch.NO_MATCH. Otherwise, the path is described again with
       the format with the lexically first ID chosen, as such weak
       matches are not worth asking about.

       Only directories and regular files are listed as children of a
       directory, so that special files are never opened. The secondary
       paths of the ROMs loaded with load_rom() while describing the path
       are returned in ScanResult.claims.'''
    claims: list[Path] = []
    token = _CLAIMS.set(claims)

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
            try:
                items = describe(path, level, formats, chosen=chosen)
            except FormatChoiceRequired as exc:
                if level > FormatMatch.NO_MATCH:
                    return ScanResult(tied=exc.formats)

                items = describe(path, level, formats, chosen=exc.formats[0])

            return ScanResult(items=items, claims=tuple(claims)) if items else ScanResult(ignored=True, claims=tuple(claims))

        if not isinstance(node, DirectoryBase):
            return ScanResult(ignored=True)

        if isinstance(node, Directory):
            stat = path.stat()
            children = tuple(sorted(filter(lambda x: x.is_dir() or x.is_file(), path.iterdir())))
            return ScanResult(children=children, directory=(stat.st_dev, stat.st_ino))

        return ScanResult(children=tuple(sorted(child.path for child in node.children)))
    except (FRITException, OSError, ValueError) as exc:
        return ScanResult(error=f'Failed to process {path}: {exc}')
    finally:
        _CLAIMS.reset(token)


class ScanReport[T]:
    '''Collects the results of scanning the paths under a directory.

       Paths claimed by the ROMs found, as given by ScanResult.claims, are
       files of those ROMs, so their results are left out of `items`,
       `ignored`, `filtered`, and `errors`, whether they were scanned before or after
       the ROM claiming them. Errors are still logged as they are added.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '__claimed',
        '__results',
        '__seen',
    )

    def __init__(self: Self) -> None:
        self.__claimed: set[Path] = set()
        self.__results: dict[Path, ScanResult[T]] = {}
        self.__seen: set[tuple[int, int]] = set()

    def __counted(self: Self) -> Iterator[ScanResult[T]]:
        return (result for path, result in self.__results.items() if path not in self.__claimed)

    @property
    def items(self: Self) -> list[T]:
        '''The items described for the ROMs found, in the order their paths were added.'''
        return [item for result in self.__counted() for item in result.items]

    @property
    def ignored(self: Self) -> int:
        '''The number of paths ignored.'''
        return sum(1 for result in self.__counted() if result.ignored)

    @property
    def filtered(self: Self) -> int:
        '''The number of paths whose ROMs matched only DAT entries left out by a filter.'''
        return sum(1 for result in self.__counted() if result.filtered)

    @property
    def errors(self: Self) -> int:
        '''The number of paths that could not be scanned.'''
        return sum(1 for result in self.__counted() if result.error is not None)

    def claimed(self: Self, path: Path) -> bool:
        '''Whether a path is claimed by a ROM found so far, so that it does not have to be scanned.'''
        return path in self.__claimed

    def add(self: Self, path: Path, result: ScanResult[T]) -> tuple[Path, ...]:
        '''Record the result of scanning a path, returning the paths that have to be scanned next.

           The children of a directory that was already scanned, such as
           through a symbolic link, are not scanned again.'''
        self.__claimed.update(result.claims)

        if result.error is not None:
            log_message(_LOGGER, logging.ERROR, result.error)

        if result.error is not None or result.items or result.ignored or result.filtered:
            self.__results[path] = result
        elif result.directory in self.__seen:
            _LOGGER.info(f'Skipping directory already scanned: {result.directory}')
        else:
            if result.directory is not None:
                self.__seen.add(result.directory)

            return result.children

        return ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _ScanDisplay:
    '''The display of the progress of a scan.

       `advance` is called after each path is scanned with the number of
       new paths found to scan under it, and `paused` returns a context
       manager hiding the display while it is active, so that the user
       can be prompted. Neither is meant to be called from several
       threads at once.'''
    advance: Callable[[int], None]
    paused: Callable[[], AbstractContextManager[None]]


@contextmanager
def _scan_progress(description: str) -> Iterator[_ScanDisplay]:
    '''Yield the display of the progress of a scan.

       When show_progress() allows it for stderr, a progress bar on
       stderr shows how many paths have been scanned out of how many
       have been found so far, starting with one path for the directory
       being scanned, and its total grows as new paths are found.
       Otherwise, human output shows a status instead when stderr is a terminal.'''
    stderr = sys.stderr

    if not show_progress(stderr):
        with processing_status('Generating Report') as status:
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

    def choose(self: Self, path: Path, formats: tuple[str, ...]) -> str | None:
        '''Return the ID of the format to load the ROM at a path as, out of the IDs of the tied formats.

           The user is prompted for it with the display of the scan paused,
           unless a format was already chosen for the same formats. None is
           returned if no format was chosen before and the user cannot be
           prompted, as stdin is not a terminal or human output is not
           selected.'''
        if formats in self.__chosen:
            return self.__chosen[formats]

        stdin = sys.stdin

        if get_output_format() is not OutputFormat.HUMAN or stdin is None or not stdin.isatty():
            return None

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


def _scan_requests[T](scan: Scan[T], requests: tuple[ScanRequest, ...], /) -> tuple[ScanResult[T], ...]:
    return tuple(scan(path, chosen=chosen) for path, chosen in requests)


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
    '''Scan the paths under a directory with `scan`, starting with the directory itself.

       If `executor` is given, the paths are scanned as tasks of it, so
       `scan` MUST be picklable if it is a process pool, and at most
       `max_pending` tasks are submitted at once. A caller may supply
       `scan_batch` in place of `scan` to receive up to `batch_size`
       requests per task and return results in the same order. When human
       output is written to a terminal, the progress of the scan is
       shown as described for _scan_progress().

       When the scan of a path returns several formats in
       ScanResult.tied, the format to use is chosen as described for
       _FormatChooser.choose(), and the path is scanned again with it. If
       none can be chosen, the path is counted as an error.'''
    if batch_size < 1 or (executor is not None and max_pending < 1):
        raise ValueError('Scan batch size and pending task limit must be positive')
    if scan_batch is None:
        assert scan is not None
        scan_batch = partial(_scan_requests, scan)
    report: ScanReport[T] = ScanReport()

    with _scan_progress(description) as display:
        chooser = _FormatChooser(display)

        def record(path: Path, result: ScanResult[T]) -> tuple[tuple[Path, ...], str | None]:
            '''Record the result of scanning a path, returning the paths to scan next and the format to scan it again with.'''
            if result.tied:
                chosen = chooser.choose(path, result.tied)

                if chosen is not None:
                    return (), chosen

                result = ScanResult(error=(
                    f'Failed to process {path}: formats {", ".join(result.tied)} match it equally well, '
                    'and one of them has to be chosen interactively'
                ))

            children = report.add(path, result)
            display.advance(len(children))
            return children, None

        queue: deque[ScanRequest] = deque(((root, None),))

        def take_batch(slots: int = 1) -> tuple[ScanRequest, ...]:
            # Keep workers supplied even when a directory has fewer paths than a full batch per slot.
            count = min(batch_size, (len(queue) + slots - 1) // slots)
            requests: list[ScanRequest] = []

            while queue and len(requests) < count:
                request = queue.popleft()

                # Paths claimed by the ROMs found so far are files of those ROMs, so they are not scanned.
                if report.claimed(request[0]):
                    display.advance(0)
                else:
                    requests.append(request)

            return tuple(requests)

        def record_batch(requests: tuple[ScanRequest, ...], results: tuple[ScanResult[T], ...]) -> None:
            for (path, _), result in zip(requests, results, strict=True):
                children, chosen = record(path, result)
                if chosen is not None:
                    queue.appendleft((path, chosen))
                queue.extend((child, None) for child in children)

        if executor is None:
            while queue:
                if requests := take_batch():
                    record_batch(requests, scan_batch(requests))
        else:
            futures: dict[Future[tuple[ScanResult[T], ...]], tuple[ScanRequest, ...]] = {}

            try:
                while queue or futures:
                    while queue and len(futures) < max_pending:
                        if requests := take_batch(max_pending - len(futures)):
                            futures[executor.submit(scan_batch, requests)] = requests

                    done, _ = wait(futures, return_when=FIRST_COMPLETED)
                    for future in done:
                        record_batch(futures.pop(future), future.result())
            finally:
                for future in futures:
                    future.cancel()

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
