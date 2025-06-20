# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container extract commands for pyrmtk.'''

from __future__ import annotations

from pathlib import Path

import click

from .util import CONTAINER_ID_TYPE, select_container_format


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Assume the container is the specified format instead of attempting to autodetect.',
)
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
def extract(
    ctx: click.Context,
    inputfile: Path,
    outputfile: Path,
    fmt: str | None = None,
) -> None:
    '''Extract a given file from a container.

       Extract the file referenced by INPUTFILE from any container file
       it is in and writes the contents to OUTPUTFILE.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = select_container_format(ctx, inputfile, fmt)
    container.extract(inputfile, outputfile)
