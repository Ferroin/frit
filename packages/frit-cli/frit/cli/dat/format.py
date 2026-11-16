# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT format commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.container.util',
    'frit.cli.dat.util',
    'frit.cli.util',
    'logging',
    'pathlib',
    'typing',
)

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.dat.registry import DATABASE_REGISTRY

from .util import DAT_ID_TYPE, EXCLUDE_DAT_FORMATS
from .._group import Group
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..util import ExitStatus, dump_yaml, emit_output, log_message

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
    aliases: bool = False,
) -> None:
    '''List supported DAT formats.'''
    formats = set(DATABASE_REGISTRY.keys())

    if aliases:
        formats |= set(DATABASE_REGISTRY.aliases.keys())

    output = sorted(tuple(formats))
    emit_output(output, dump_yaml(output))


@click.command('info')
@click.argument('format_id')
@click.pass_context
def format_info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    if format_id not in DATABASE_REGISTRY:
        log_message(_LOGGER, logging.ERROR, f'{format_id} is not a recognized format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    meta = DATABASE_REGISTRY[format_id].META
    emit_output(meta.serializable_info, meta.yaml)


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=(),
    type=DAT_ID_TYPE, metavar='FORMAT',
    help='Only run detection for the specified format. If listed multiple times, all requested formats will be checked.',
)
@click.option(
    '--all', 'include_all', is_flag=True, default=False,
    help='Show all format detection status, not just the best detected matches.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Only use exit code to indicate if the DAT is recognized as one of the requested formats.',
)
@click.option(
    '--ignore-extensions', is_flag=True, default=False,
    help='Ignore file extensions during format detection.',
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
def detect(
    ctx: click.Context,
    datfile: Path,
    fmt: Sequence[str] = (),
    include_all: bool = False,
    quiet: bool = False,
    ignore_extensions: bool = False,
    exclude_dat_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Run DAT format autodetection.

       Scans the contents of DATFILE to determine what format it is.

       Output is a mapping keyed by format ID, with match and name
       fields for each format, in the selected output format.'''
    try:
        detected = DATABASE_REGISTRY.detect_format(
            file=datfile,
            formats=fmt,
            skip_formats=exclude_dat_formats,
            skip_container_formats=exclude_container_formats,
            return_all=include_all,
            ignore_extensions=ignore_extensions,
        )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    if not quiet:
        if detected:
            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            emit_output(output, dump_yaml(output))
        else:
            log_message(_LOGGER, logging.ERROR, f'No known DAT formats detected for {datfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


def cb(ctx: click.Context) -> None:
    pass


FORMAT_CMD: Final = Group(
    name='format',
    help='Commands for querying DAT format information',
    callback=cb,
    commands=(
        detect,
        format_info,
        format_list,
    ),
)
