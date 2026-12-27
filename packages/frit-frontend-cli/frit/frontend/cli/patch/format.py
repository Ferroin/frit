# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch format commands for frit.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy from dataclasses import replace

import rich_click as click

lazy from frit.core.file.patch import REGISTRY

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from .._group import Group
from .._paths import ArchivePath, patch_input
lazy from ..format_id import resolve_format_id
lazy from ..util import ExitStatus, emit_output

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command('list')
@click.option(
    '--aliases/--no-aliases',
    default=False,
    help='Control whether format ID aliases are listed or not.',
)
def format_list(
    aliases: bool = False
) -> None:
    '''List supported patch formats.'''
    formats = set(REGISTRY.keys())

    if aliases:
        formats |= set(REGISTRY.aliases.keys())

    output = sorted(tuple(formats))
    emit_output(output)


@click.command('info')
@click.argument('format_id')
@click.pass_context
def format_info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    format_id = resolve_format_id(REGISTRY, format_id)

    if format_id not in REGISTRY:
        _LOGGER.error(f'{format_id} is not a recognized format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    fmt = REGISTRY[format_id]
    emit_output(replace(fmt.META, preferred_extension=REGISTRY.preferred_extension(fmt)).serializable_info)


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=(),
    type=PATCH_ID_TYPE, metavar='FORMAT',
    help='Only run detection for the specified format. If listed multiple times, all requested formats will be checked.',
)
@click.option(
    '--all', 'include_all', is_flag=True, default=False,
    help='Show all format detection status, not just the best detected matches.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Only use exit code to indicate if the patch is recognized as one of the requested formats.',
)
@click.option(
    '--ignore-extensions', is_flag=True, default=False,
    help='Ignore file extensions during format detection.',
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
def detect(
    ctx: click.Context,
    patchfile: Path,
    fmt: Sequence[str] = (),
    include_all: bool = False,
    quiet: bool = False,
    ignore_extensions: bool = False,
    exclude_patch_formats: Sequence[str] = (),
) -> None:
    '''Run patch format autodetection.

       Scans the contents of PATCHFILE to determine what format it is.

       Output is a mapping keyed by format ID, with match and name
       fields for each format, in the selected output format.'''
    try:
        detected = REGISTRY.detect_format(
            file=patch_input(patchfile, ctx),
            formats=fmt,
            skip_formats=exclude_patch_formats,
            return_all=include_all,
            ignore_extensions=ignore_extensions,
        )
    except (OSError, IOError) as e:
        _LOGGER.error(f'Failed to open file {patchfile}: {e.strerror or e}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    if not quiet:
        if detected:
            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            emit_output(output)
        else:
            _LOGGER.error(f'No known patch formats detected for {patchfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


def cb(ctx: click.Context) -> None:
    pass


FORMAT_CMD: Final = Group(
    name='format',
    help='Commands for querying patch format information',
    callback=cb,
    commands=(
        detect,
        format_info,
        format_list,
    ),
)
