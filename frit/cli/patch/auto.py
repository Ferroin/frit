# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Autopatching commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.patch.util',
    'frit.cli.util',
    'frit.file.patch',
    'frit.types.file',
    'logging',
    'pathlib',
    'typing',
    'yaml',
)

import logging

from pathlib import Path
from typing import Final, cast

import click
import yaml

from .util import get_patch
from .._group import Group
from ..util import ExitStatus, log_message, new_output
from ...file.patch import ApplyFailed, InvalidSource, get_autopatches
from ...types.file import ROBinaryFile, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)


@click.command('list')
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
) -> None:
    '''List patches that would be used for automatic softpatching.

       This searches for patches that would be used for automatic
       softpatching of INPUTFILE and prints a list of those patches in
       the order they would be applied.'''
    autopatches = get_autopatches(inputfile)
    click.echo(yaml.dump(
        autopatches,
        default_flow_style=False,
        sort_keys=False,
    ))


@click.command('apply')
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
) -> None:
    '''Automatically apply patches.

       Detect patches for INPUTFILE, apply them, and then write the result to OUTPUTFILE.
       OUTPUTFILE must not already exist.

       If no patches are detected, this command will exit with a non-zero exit status.

       This uses the same logic as frit's automatic softpatching. You
       can list the patches that would be applied using the `patch auto
       list` command.'''
    autopatches = get_autopatches(inputfile)

    if not autopatches:
        log_message(_LOGGER, logging.ERROR, f'No patches found for {inputfile}')
        ctx.exit(ExitStatus.NO_PATCHES)

    with new_output(outputfile) as outfile:
        with inputfile.open('rb') as infile:
            p = get_patch(ctx, Path(autopatches[0]))
            try:
                p.apply(
                    cast(ROBinaryFile, infile),
                    cast(RWBinaryFile, outfile),
                )
            except InvalidSource:
                log_message(_LOGGER, logging.ERROR, 'Source file is not valid for patch')
                ctx.exit(ExitStatus.INVALID_SOURCE)
            except ApplyFailed:
                log_message(_LOGGER, logging.ERROR, 'Failed to apply patch correctly')
                ctx.exit(ExitStatus.PATCH_FAILED)

        for item in autopatches[1:]:
            p = get_patch(ctx, Path(item))
            try:
                p.apply(
                    cast(RWBinaryFile, outfile),
                )
            except InvalidSource:
                log_message(_LOGGER, logging.ERROR, 'Source file is not valid for patch')
                ctx.exit(ExitStatus.INVALID_SOURCE)
            except ApplyFailed:
                log_message(_LOGGER, logging.ERROR, 'Failed to apply patch correctly')
                ctx.exit(ExitStatus.PATCH_FAILED)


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
