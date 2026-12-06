# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch information commands for frit.'''

from pathlib import Path

import rich_click as click

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, get_patch
from .._paths import ArchivePath
lazy from ..util import emit_output


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
@click.argument('PATCHFILE', type=ArchivePath(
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
    output = patch.serializable_info
    if isinstance(output, dict) and not patchfile.is_file():
        output['name'] = patchfile.as_posix()
    emit_output(output)
