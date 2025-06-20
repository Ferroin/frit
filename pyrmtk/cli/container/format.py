# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container format commands for pyrmtk.'''

from __future__ import annotations

import logging

from pathlib import Path
from typing import Final

import click

from .util import CONTAINER_ID_TYPE
from .._group import Group
from ..util import ExitStatus, dump_yaml, log_message
from ...file.container import REGISTRY

_logger: Final = logging.getLogger(__name__)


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

    click.echo(dump_yaml(sorted([x for x in formats])))


@click.command('info')
@click.argument('format_id')
@click.pass_context
def format_info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    if format_id not in REGISTRY:
        log_message(_logger, logging.ERROR, f'{format_id} is not a recognized container format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    click.echo(REGISTRY[format_id].META.yaml)


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Only run detection for the specified format. If listed multiple times, all requested formats will be checked.',
)
@click.option(
    '--all', 'include_all', is_flag=True, default=False,
    help='Show all format detection status, not just the best detected matches.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Only use exit code to indicate if the ROM is recognized as one of the requested formats.',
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
def detect(
    ctx: click.Context,
    file: Path,
    fmt: list[str] = [],
    include_all: bool = False,
    quiet: bool = False,
) -> None:
    '''Run format autodetection.

       Scans the contents of FILE to determine what format it is.'''
    try:
        detected = REGISTRY.detect_format(
            path=file,
            formats=fmt,
            return_all=include_all,
        )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    if not quiet:
        if detected:
            click.echo(dump_yaml({
                x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected
            }))
        else:
            log_message(_logger, logging.ERROR, f'No known container formats detected for {file}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


format_cmd: Final = Group(
    name='format',
    help='Commands for querying information about container formats''',
    callback=lambda x: None,
    commands=(
        detect,
        format_info,
        format_list,
    ),
)
