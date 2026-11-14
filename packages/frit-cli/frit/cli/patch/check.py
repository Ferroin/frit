# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch check command for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.patch.util',
    'frit.cli.util',
    'frit.core.types.file',
    'logging',
    'pathlib',
    'typing',
)

import logging

from pathlib import Path
from typing import Final, cast

import click

from frit.core.types.file import ROBinaryFile

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, get_patch
from ..util import ExitStatus, log_message

_LOGGER: Final = logging.getLogger(__name__)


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
@click.pass_context
def check(
    ctx: click.Context,
    inputfile: Path,
    patchfile: Path,
    fmt: str | None = None,
    exclude_patch_formats: tuple[str, ...] = (),
) -> None:
    '''Check if a patch can be applied to a file.

       On success, this command prints nothing to standard output.

       This performs verification of INPUTFILE based on information
       embedded in PATCHFILE (usually this checks the size and checksum
       of the file).

       For a list of supported patch formats, run `frit patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt, exclude_patch_formats)

    with inputfile.open('rb') as infile:
        if patch.verify(
            cast(ROBinaryFile, infile),
        ):
            log_message(_LOGGER, logging.INFO, f'{inputfile} is a valid input file for {patchfile}')
            ctx.exit(ExitStatus.SUCCESS)
        else:
            log_message(_LOGGER, logging.ERROR, f'{inputfile} is not a valid input file for {patchfile}')
            ctx.exit(ExitStatus.PATCH_FAILED)
