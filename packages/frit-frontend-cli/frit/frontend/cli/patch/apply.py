# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch application commands for frit.'''

import logging

from contextlib import nullcontext
from pathlib import Path
lazy from typing import Final, cast

import rich_click as click

lazy from frit.core.file.patch import ApplyFailed, InvalidSource
lazy from frit.core.types.file import RWBinaryFile

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, CountingOutput, get_patch, write_progress
from .._paths import ArchivePath, open_raw_input
from ..util import progress_option
lazy from ..util import ExitStatus, log_message, new_output

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@progress_option()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
@click.argument('INPUTFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=ArchivePath(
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

    with open_raw_input(inputfile) as infile, new_output(outputfile) as outfile:
        try:
            total = patch.size

            # Some formats can only determine the patched size once the source is known.
            if total is None:
                attached = patch.with_source(infile)
                with nullcontext(attached) if attached is patch else attached:
                    total = attached.size

            with write_progress(total) as progress:
                target = outfile if progress is None else CountingOutput(outfile, progress)
                patch.apply(
                    infile,
                    cast(RWBinaryFile, target),
                )
        except InvalidSource:
            log_message(_LOGGER, logging.ERROR, 'Source file is not valid for patch')
            ctx.exit(ExitStatus.INVALID_SOURCE)
        except ApplyFailed:
            log_message(_LOGGER, logging.ERROR, 'Failed to apply patch correctly')
            ctx.exit(ExitStatus.PATCH_FAILED)
