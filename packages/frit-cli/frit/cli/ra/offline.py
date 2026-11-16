# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Prepare an offline RetroAchievements database.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click', 'frit.cli.util', 'frit.core.types.exceptions',
    'frit.dat.retroachievements.lookup', 'frit.dat.retroachievements.snapshot',
    'logging', 'pathlib', 'typing',
)

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.core.types.exceptions import FRITException
from frit.dat.retroachievements.lookup import client
from frit.dat.retroachievements.snapshot import prepare_dump

from ..util import ExitStatus, get_config, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.option('--api-key', default=None, help='RetroAchievements web API key; overrides configuration.')
@click.argument('path', required=False, type=click.Path(file_okay=False, path_type=Path))
@click.pass_context
def offline(ctx: click.Context, path: Path | None = None, api_key: str | None = None) -> None:
    '''Dump the RetroAchievements database for offline lookup.

       PATH defaults to retroachievements.local-db from configuration.
       Existing console snapshots are replaced. Requests are rate limited.'''
    config = get_config().retroachievements
    try:
        remote = client(config.api_key if api_key is None else api_key)
        prepare_dump(remote, config.local_db if path is None else path, hash_details=True)
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements dump failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
