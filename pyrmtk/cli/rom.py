# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM information commands for pyrmtk.'''

from __future__ import annotations

import logging
import logging.config

from pathlib import Path
from typing import Final

import click

from .util import ROM_ID_TYPE, get_rom

_logger: Final = logging.getLogger(__name__)


@click.group()
def rom() -> None:
    '''Commands for querying ROM information.'''
    pass


@rom.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE,
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.argument('ROMFILE', type=Path)
@click.pass_context
def info(
    ctx: click.Context,
    romfile: Path,
    fmt: str | None = None,
) -> None:
    '''Dump information about a ROM.'''
    rom = get_rom(ctx, romfile, fmt)
    click.echo(str(rom))


COMMANDS: Final = (
    rom,
)
