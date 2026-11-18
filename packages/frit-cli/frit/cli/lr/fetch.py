# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fetch libretro database files.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.libretro import fetch_database

lazy from ..util import ExitStatus, get_config, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.option('--force', is_flag=True, default=False, help='Update existing database files without prompting.')
@click.argument('path', required=False, type=click.Path(file_okay=False, path_type=Path))
@click.pass_context
def fetch(ctx: click.Context, path: Path | None = None, force: bool = False) -> None:
    '''Download the libretro database files to the local database directory.

       PATH defaults to libretro.local-db from configuration. Files are
       downloaded from libretro.db-source.'''
    config = get_config().libretro
    target = config.local_db if path is None else path
    if target.is_dir() and any(target.iterdir()) and not force:
        if not click.confirm(f'Libretro database files already exist in {target}. Update existing files?', default=False):
            return
    try:
        fetch_database(config.db_source, target)
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Libretro database fetch failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
