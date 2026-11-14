# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch creation commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.patch.util',
    'frit.cli.util',
    'frit.core.util',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

import click

from frit.core.util import write_all

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, get_creatable_patch, get_patch, parse_generate_flags
from ..util import new_output


@click.command('create')
@click.option(
    '--flag', 'flags', multiple=True, default=(), metavar='NAME[=VALUE]',
    help='Set a generation flag for the patch format. May be given multiple times. '
         'Run `frit patch format info FORMAT` to list the flags a format supports.',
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
    flags: tuple[str, ...] = (),
) -> None:
    '''Create a patch.

       On success, this command prints nothing to standard output.

       Create a patch with the given format from INPUTFILE and OUTPUTFILE, and write it to PATCHFILE.
       PATCHFILE must not already exist.

       Generation flags for the format may be set with --flag. Choosing the xdelta3 alias of
       the VCDIFF format sets its xdelta3 flag unless that flag is given explicitly.

       For a list of supported patch formats, run `frit patch format list`.'''
    cls = get_creatable_patch(ctx, fmt)
    options = parse_generate_flags(cls, fmt, flags)

    with inputfile.open('rb') as f1, outputfile.open('rb') as f2:
        data = cls.generate(f1, f2, options)

    with new_output(patchfile) as output:
        write_all(output, data)


@click.command('convert')
@click.option(
    '--flag', 'flags', multiple=True, default=(), metavar='NAME[=VALUE]',
    help='Set a generation flag for the patch format. May be given multiple times. '
         'Run `frit patch format info FORMAT` to list the flags a format supports.',
)
@click.option(
    '--source-format', 'sfmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the source patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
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
    flags: tuple[str, ...] = (),
    exclude_patch_formats: tuple[str, ...] = (),
) -> None:
    '''Convert a patch file from one format to another.

       On success, this command prints nothing to standard output.

       Convert PATCHFILE for INPUTFILE to the specified FORMAT, and write the new patch to OUTPUTFILE.
       OUTPUTFILE must not already exist.

       Generation flags for the target format may be set with --flag, as for `frit patch create`.

       For a list of supported patch formats, run `frit patch format list`.'''
    cls = get_creatable_patch(ctx, fmt)
    options = parse_generate_flags(cls, fmt, flags)
    patch = get_patch(ctx, patchfile, sfmt, exclude_patch_formats)

    with inputfile.open('rb') as f:
        patch = patch.with_source(f)

        data = cls.convert(patch, options)

    with new_output(outputfile) as output:
        write_all(output, data)
