# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch application commands for frit.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from typing import Final, cast

import click

lazy from rich.progress import DownloadColumn

lazy from frit.core.file.patch import ApplyFailed, InvalidSource
lazy from frit.core.types.file import ROBinaryFile, RWBinaryFile

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, get_patch
lazy from ..util import ExitStatus, OutputFormat, get_output_format, log_message, make_progress, new_output

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import IO, Self

_LOGGER: Final = logging.getLogger(__name__)


class _CountingOutput:
    '''Forward to a binary output file, reporting how many bytes it holds after each change.

       The count is the size of the file as written so far: data written
       over bytes that were already written is not counted again, and
       truncation reduces the count. `report` is called with the new
       count whenever it changes. Instances MUST NOT be used from several
       threads at once.'''
    __slots__ = ('_file', '_report', '_written')

    def __init__(self: Self, file: IO[bytes], report: Callable[[int], None]) -> None:
        self._file = file
        self._report = report
        self._written = 0

    def _update(self: Self, written: int) -> None:
        if written != self._written:
            self._written = written
            self._report(written)

    def write(self: Self, data: bytes) -> int:
        count = self._file.write(data)
        self._update(max(self._written, self._file.tell()))
        return count

    def truncate(self: Self, size: int | None = None, /) -> int:
        result = self._file.truncate(size)
        self._update(result)
        return result

    def __getattr__(self: Self, name: str) -> object:
        return getattr(self._file, name)


@contextmanager
def _write_progress(total: int | None) -> Iterator[Callable[[int], None] | None]:
    '''Show the bytes written out of `total` on stderr for human output on a terminal.'''
    stderr = sys.stderr
    if get_output_format() is not OutputFormat.HUMAN or stderr is None or not stderr.isatty():
        yield None
        return

    with make_progress(stderr, DownloadColumn()) as display:
        task = display.add_task('Applying Patch', total=total)
        display.refresh()

        def update(written: int) -> None:
            display.update(task, completed=written, refresh=True)

        yield update


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def apply(
    ctx: click.Context,
    inputfile: Path,
    patchfile: Path,
    outputfile: Path,
    fmt: str | None = None,
    exclude_patch_formats: tuple[str, ...] = (),
) -> None:
    '''Apply a patch to a file.

       On success, this command prints nothing to standard output.

       Apply PATCHFILE to INPUTFILE and write the result to OUTPUTFILE.
       OUTPUTFILE must not already exist.

       If the patch embeds information about the expected properties
       of the input file, then INPUTFILE will be verified against those
       properties prior to applying the patch. Similarly, if the patch
       embeds information about the expected state of the output file,
       it will be verified prior to the command exiting.

       For human output on a terminal, a progress bar on standard error
       shows the number of bytes written to OUTPUTFILE. The total is shown
       when the size of the patched file can be determined in advance.

       For a list of supported patch formats, run `frit patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt, exclude_patch_formats)

    with inputfile.open('rb') as infile, new_output(outputfile) as outfile:
        try:
            total = patch.size

            # Some formats can only determine the patched size once the source is known.
            if total is None:
                with patch.with_source(cast(ROBinaryFile, infile)) as attached:
                    total = attached.size

            with _write_progress(total) as progress:
                target = outfile if progress is None else _CountingOutput(outfile, progress)
                patch.apply(
                    cast(ROBinaryFile, infile),
                    cast(RWBinaryFile, target),
                )
        except InvalidSource:
            log_message(_LOGGER, logging.ERROR, 'Source file is not valid for patch')
            ctx.exit(ExitStatus.INVALID_SOURCE)
        except ApplyFailed:
            log_message(_LOGGER, logging.ERROR, 'Failed to apply patch correctly')
            ctx.exit(ExitStatus.PATCH_FAILED)
