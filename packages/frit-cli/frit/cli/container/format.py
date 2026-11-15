# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container format commands for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.container.util',
    'frit.cli.util',
    'frit.core.file.container',
    'logging',
    'pathlib',
    'typing',
)

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.core.file.container import REGISTRY

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS
from .._group import Group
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
    aliases: bool = False
) -> None:
    '''List supported container formats.'''
    formats = set(REGISTRY.keys())

    if aliases:
        formats |= set(REGISTRY.aliases.keys())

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
    if format_id not in REGISTRY:
        log_message(_LOGGER, logging.ERROR, f'{format_id} is not a recognized container format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    meta = REGISTRY[format_id].META
    emit_output(meta.serializable_info, meta.yaml)


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=(),
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Only run detection for the specified format. If listed multiple times, all requested formats will be checked.',
)
@click.option(
    '--all', 'include_all', is_flag=True, default=False,
    help='Show all format detection status, not just the best detected matches.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Only use exit code to indicate if the container is recognized as one of the requested formats.',
)
@click.option(
    '--ignore-extensions', is_flag=True, default=False,
    help='Ignore file extensions during format detection.',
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
def detect(
    ctx: click.Context,
    containerfile: Path,
    fmt: Sequence[str] = (),
    include_all: bool = False,
    quiet: bool = False,
    ignore_extensions: bool = False,
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Run container format autodetection.

       Scans the contents of CONTAINERFILE to determine what format it is.

       Individual format detection lines consist of the format ID
       and detection level separated by a ':', and then the name of
       the format.'''
    try:
        detected = REGISTRY.detect_format(
            file=containerfile,
            formats=fmt,
            skip_formats=exclude_container_formats,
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
            log_message(_LOGGER, logging.ERROR, f'No known container formats detected for {containerfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


def cb(ctx: click.Context) -> None:
    pass


FORMAT_CMD: Final = Group(
    name='format',
    help='Commands for querying container format information',
    callback=cb,
    commands=(
        detect,
        format_info,
        format_list,
    ),
)
