# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container list commands for pyrmtk.'''

from __future__ import annotations

from pathlib import Path

import click

from .util import CONTAINER_ID_TYPE, select_container_format
from ..util import dump_yaml


@click.command('list')
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Assume the container is the specified format instead of attempting to autodetect.',
)
@click.argument('FILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def list_members(
    ctx: click.Context,
    file: Path,
    fmt: str | None = None,
) -> None:
    '''List the contents of the container FILE.

       If the container is an archive, this will list all members of
       the archive.

       If the container is not an archive, this will either produce an
       empty list (if the container does not store the filename of the
       file it contains) or a list with a single entry (if the container
       does store the filename of the file it contains).

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = select_container_format(ctx, file, fmt)
    dump_yaml(container.members(file))
