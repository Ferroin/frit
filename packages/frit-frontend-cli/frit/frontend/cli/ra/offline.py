# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Prepare an offline RetroAchievements database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.retroachievements.lookup import client
lazy from frit.dat.retroachievements.snapshot import prepare_dump

lazy from ..util import ExitStatus, get_config, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.option('--api-key', default=None, help='RetroAchievements web API key; overrides configuration.')
@click.option('--max-outstanding-requests', type=click.IntRange(min=1), help='Maximum outstanding API requests; overrides configuration.')
@click.option('--requests-per-second', type=click.FloatRange(min=0, max=MAX_REQUEST_RATE, min_open=True),
              help='Maximum API request starts per second; overrides configuration.')
@click.argument('path', required=False, type=click.Path(file_okay=False, path_type=Path))
@click.pass_context
def offline(
    ctx: click.Context, path: Path | None = None, api_key: str | None = None,
    max_outstanding_requests: int | None = None, requests_per_second: float | None = None,
) -> None:
    '''Dump the RetroAchievements database for offline lookup.

       PATH defaults to retroachievements.local-db from configuration.
       Existing console snapshots are replaced. Requests are rate limited.'''
    config = get_config().retroachievements
    try:
        remote = client(config.api_key if api_key is None else api_key, shared_limit=False)
        prepare_dump(
            remote, config.local_db if path is None else path, hash_details=True,
            rate=config.requests_per_second if requests_per_second is None else requests_per_second,
            concurrency=config.max_outstanding_requests if max_outstanding_requests is None else max_outstanding_requests,
        )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements dump failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
