# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container create commands for pyrmtk.'''

from __future__ import annotations

from pathlib import Path

import click

from .util import CONTAINER_ID_TYPE, get_container, select_writable_container_format


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Create a container of the specified format instead of inferring from the file extension.',
)
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('INPUTFILE', nargs=-1, type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def create(
    ctx: click.Context,
    outputfile: Path,
    inputfiles: tuple[Path, ...],
    fmt: str | None = None,
) -> None:
    '''Create a new container file.

       Packs INPUTFILE into a container named OUTPUTFILE. If a format
       is not explicitly specified, the format will be inferred from
       the file extension of OUTPUTFILE.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    C = select_writable_container_format(ctx, outputfile, fmt)
    C.create(inputfiles, outputfile)


@click.command()
@click.option(
    '--input-format', 'ifmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='INPUT_FORMAT',
    help='Assume the input container is the specified format instead of attempting to autodetect.',
)
@click.option(
    '--output-format', 'ofmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='OUTPUT_FORMAT',
    help='Create a container of the specified format instead of inferring from the file extension.',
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
def convert(
    ctx: click.Context,
    inputfile: Path,
    outputfile: Path,
    ifmt: str | None = None,
    ofmt: str | None = None,
) -> None:
    '''Convert from one container format to another.

       This extracts the the ROM file from INPUTFILE and then packs it into
       a new container named OUTPUTFILE.

       If a format is not explicitly specified for INPUTFILE, it will be
       autodetected. If a format is not explicitly specified for OUTPUTFILE,
       it will be inferred from the file extension.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = get_container(ctx, inputfile, ifmt)
    C = select_writable_container_format(ctx, outputfile, ofmt)
    C.convert(container, outputfile)
