# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch information commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.patch.util',
    'frit.cli.util',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

import click

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, get_patch
from ..util import emit_output


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
@click.argument('PATCHFILE', type=click.Path(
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
    patchfile: Path,
    fmt: str | None = None,
    exclude_patch_formats: tuple[str, ...] = (),
) -> None:
    '''Dump information about a patch.

       For a list of supported patch formats, run `frit patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt, exclude_patch_formats)
    emit_output(patch.serializable_info, patch.yaml)
