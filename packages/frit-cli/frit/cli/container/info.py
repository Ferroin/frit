# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container information commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.container.util',
    'frit.cli.util',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

import click

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
from ..util import emit_output

if TYPE_CHECKING:
    from typing import Final


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=CONTAINER_ID_TYPE,
    help='Assume the container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('CONTAINERFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def info(
    ctx: click.Context,
    containerfile: Path,
    fmt: str | None = None,
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Dump information about a container.

       For a list of supported container formats, run `frit container format list`.'''
    container = get_container(ctx, containerfile, fmt, exclude_container_formats)
    emit_output(container.serializable_info, container.yaml)
