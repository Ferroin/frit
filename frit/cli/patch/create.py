# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch creation commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.patch.util',
    'frit.cli.util',
    'frit.util',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

import click

from .util import PATCH_ID_TYPE, get_creatable_patch, get_patch
from ..util import new_output
from ...util import write_all


@click.command('create')
@click.argument('fmt', metavar='FORMAT', type=PATCH_ID_TYPE)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def create(
    ctx: click.Context,
    fmt: str,
    inputfile: Path,
    outputfile: Path,
    patchfile: Path,
) -> None:
    '''Create a patch.

       Create a patch with the given format from INPUTFILE and OUTPUTFILE, and write it to PATCHFILE.
       PATCHFILE must not already exist.

       For a list of supported patch formats, run `frit patch format list`.'''
    with inputfile.open('rb') as f1, outputfile.open('rb') as f2:
        data = get_creatable_patch(ctx, fmt).generate(f1, f2)

    with new_output(patchfile) as output:
        write_all(output, data)


@click.command('convert')
@click.option(
    '--source-format', 'sfmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the source patch is the specified format instead of attempting to auto-detect.',
)
@click.argument('fmt', metavar='FORMAT', type=PATCH_ID_TYPE)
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
def convert(
    ctx: click.Context,
    fmt: str,
    sfmt: str,
    inputfile: Path,
    patchfile: Path,
    outputfile: Path,
) -> None:
    '''Convert a patch file from one format to another.

       Convert PATCHFILE for INPUTFILE to the specified FORMAT, and write the new patch to OUTPUTFILE.
       OUTPUTFILE must not already exist.

       For a list of supported patch formats, run `frit patch format list`.'''
    patch = get_patch(ctx, patchfile, sfmt)

    with inputfile.open('rb') as f:
        patch = patch.with_source(f)

        data = get_creatable_patch(ctx, fmt).convert(patch)

    with new_output(outputfile) as output:
        write_all(output, data)
