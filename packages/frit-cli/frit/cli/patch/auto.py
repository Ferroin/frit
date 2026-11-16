# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Autopatching commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.container.util',
    'frit.cli.patch.util',
    'frit.cli.util',
    'frit.core.file.patch',
    'frit.core.file.tempfile',
    'frit.core.util',
    'logging',
    'pathlib',
    'typing',
)

import logging

from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import click

from frit.core.file.patch import apply_autopatches, get_autopatches
from frit.core.file.tempfile import SpooledCompressedTempFile
from frit.core.util import copy_file_data

from .util import EXCLUDE_PATCH_FORMATS
from .._group import Group
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..util import ExitStatus, dump_yaml, emit_output, get_config, log_message, new_output

if TYPE_CHECKING:
    from frit.core.types.file import ROBinaryFile

_LOGGER: Final = logging.getLogger(__name__)


@click.command('list')
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def auto_list(
    ctx: click.Context,
    inputfile: Path,
    exclude_patch_formats: tuple[str, ...] = (),
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''List patches that would be used for automatic softpatching.

       This searches for patches that would be used for automatic
       softpatching of INPUTFILE and prints a list of those patches in
       the order they would be applied.'''
    autopatches = get_autopatches(inputfile, exclude_patch_formats, skip_container_formats=exclude_container_formats)
    output = [str(x) for x in autopatches]
    emit_output(output, dump_yaml(output))


@click.command('apply')
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUTFILE', type=click.Path(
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
def auto_apply(
    ctx: click.Context,
    inputfile: Path,
    outputfile: Path,
    exclude_patch_formats: tuple[str, ...] = (),
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Automatically apply patches.

       On success, this command prints nothing to standard output.

       Detect patches for INPUTFILE, apply them, and then write the result to OUTPUTFILE.
       OUTPUTFILE must not already exist.

       If no patches are detected, this command will exit with a non-zero exit status.

       This uses the same logic as frit's automatic softpatching. You
       can list the patches that would be applied using the `patch auto
       list` command.'''
    if not get_autopatches(inputfile, exclude_patch_formats, skip_container_formats=exclude_container_formats):
        log_message(_LOGGER, logging.ERROR, f'No patches found for {inputfile}')
        ctx.exit(ExitStatus.NO_PATCHES)

    with inputfile.open('rb') as infile:
        applied, result = apply_autopatches(
            inputfile,
            cast('ROBinaryFile', infile),
            SpooledCompressedTempFile,
            exclude_patch_formats,
            skip_container_formats=exclude_container_formats,
            limits=get_config().limits.patch.to_patch_limits(),
        )

    if not applied:
        log_message(_LOGGER, logging.ERROR, f'None of the patches found for {inputfile} could be applied')
        ctx.exit(ExitStatus.PATCH_FAILED)

    try:
        with new_output(outputfile) as outfile:
            copy_file_data(result, outfile)
    finally:
        result.close()

        for p in applied:
            p.close()


def cb(_ctx: click.Context) -> None:
    pass


AUTO_CMD: Final = Group(
    name='auto',
    help='Commands for working with automatic softpatching',
    callback=cb,
    commands=(
        auto_list,
        auto_apply,
    ),
)
