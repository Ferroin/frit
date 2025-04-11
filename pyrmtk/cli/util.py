# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utilities for pyrmtk CLI commands.'''

from __future__ import annotations

import logging
import logging.config

from enum import IntEnum, unique
from typing import TYPE_CHECKING, Final

import click

from ..formats import FORMAT_MAP, BaseROM, detect_format
from ..types.exceptions import PyRMTKException

if TYPE_CHECKING:
    from pathlib import Path

_logger: Final = logging.getLogger(__name__)

ROM_ID_TYPE: Final = click.Choice(sorted(list(FORMAT_MAP.keys())), case_sensitive=False)


@unique
class ExitStatus(IntEnum):
    '''Enumerable of exit statuses, to make it easier to understand code.'''
    SUCCESS = 0
    BAD_ARGUMENTS = 1
    FAILED_TO_OPEN_FILE = 2
    AUTODETECTION_FAILED = 3
    BAD_ROM = 4
    INVALID_FORMAT = 5


def get_rom(ctx: click.Context, path: Path, fmt: str | None = None) -> BaseROM:
    '''Get a BaseROM instance for the given path.

       fmt should be a format ID for the format to try to use for the
       ROM. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats.

       If autodetection fails or the ROM can't be parsed as a given
       format, exit.'''
    if fmt is not None:
        if fmt in FORMAT_MAP:
            try:
                return FORMAT_MAP[fmt](path)
            except (OSError, IOError):
                click.echo(f'Failed to open file {path}', err=True)
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except PyRMTKException:
                click.echo(f'Parsing {path} as {fmt} ROM failed', err=True)
                ctx.exit(ExitStatus.BAD_ROM)
        else:
            click.echo(f'{fmt} is not a recognized ROM format', err=True)
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match detect_format(path):
            case []:
                click.echo(f'Could not determine format of {path}', err=True)
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(Format, _)]:
                f = Format
            case formats:
                click.echo(f'Multiple ROM formats detected: {" ".join([x[0].META.id for x in formats])}')
                f = FORMAT_MAP[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted([x[0].META.id for x in formats]), case_sensitive=False),
                    show_choices=True,
                )]

        try:
            return f(path)
        except PyRMTKException:
            click.echo(f'Parsing {path} as {fmt} ROM failed', err=True)
            ctx.exit(ExitStatus.BAD_ROM)
    except (OSError, IOError):
        click.echo(f'Failed to open file {path}', err=True)
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
