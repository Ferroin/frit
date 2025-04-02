# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format commands for pyrmtk CLI.'''

from __future__ import annotations

import logging
import logging.config

from pathlib import Path
from typing import Final

import click

from .util import ROM_ID_TYPE, ExitStatus
from ..formats import FORMAT_MAP, detect_format

_logger: Final = logging.getLogger(__name__)


@click.group('format')
def format_cmd() -> None:
    '''Commands for handling ROM formats.'''
    pass


@format_cmd.command('list')
@click.option(
    '--short',
    is_flag=True,
    default=False,
    help='List only the format IDs, not the ID and name.',
)
def format_list(
    short: bool = False
) -> None:
    '''List supported ROM formats.'''
    for fmt_id in sorted(list(FORMAT_MAP.keys())):
        if short:
            click.echo(fmt_id)
        else:
            click.echo(f'{fmt_id}: {FORMAT_MAP[fmt_id].INFO.name}')


@format_cmd.command()
@click.argument('format_id')
@click.pass_context
def info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    if format_id not in FORMAT_MAP:
        click.echo(f'{format_id} is not a recognized format ID', err=True)
        ctx.exit(ExitStatus.INVALID_FORMAT)

    click.echo(str(FORMAT_MAP[format_id].INFO))


@format_cmd.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=ROM_ID_TYPE,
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
@click.argument('ROMFILE', type=Path)
@click.pass_context
def detect(
    ctx: click.Context,
    romfile: Path,
    fmt: list[str] = [],
    include_all: bool = False,
    quiet: bool = False,
) -> None:
    '''Run format autodetection.

       Scans the contents of ROMFILE to determine what format it is.

       Individual format detection lines consist of the format ID
       and detection level separated by a ':', and then the name of
       the format.'''
    try:
        detected = detect_format(
            path=romfile,
            formats=fmt,
            return_all=include_all,
        )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    if not quiet:
        if detected:
            click.echo(f'Detected ROM formats for {romfile}:')

            for f, m in detected:
                click.echo(f'{f.INFO.id}:{m.name} {f.INFO.name}')
        else:
            click.echo(f'No ROM formats detected for {romfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


COMMANDS: Final = (
    format_cmd,
)
