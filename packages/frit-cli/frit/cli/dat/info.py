# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT information commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.container.util',
    'frit.cli.dat.util',
    'frit.cli.util',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

import click

from .util import DAT_ID_TYPE, EXCLUDE_DAT_FORMATS, get_dat
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..util import emit_output

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=DAT_ID_TYPE,
    help='Assume the DAT is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_DAT_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('DATFILE', type=click.Path(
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
    datfile: Path,
    fmt: str | None = None,
    exclude_dat_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Dump information about a DAT file.

       For a list of supported DAT formats, run `frit dat format list`.'''
    dat = get_dat(ctx, datfile, fmt, exclude_dat_formats, exclude_container_formats)
    emit_output(dat.serializable_info, dat.yaml)
