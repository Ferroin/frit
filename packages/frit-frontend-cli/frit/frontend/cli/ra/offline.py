# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Prepare an offline RetroAchievements database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from contextlib import nullcontext
lazy from threading import Lock

import rich_click as click

lazy from rich.progress import MofNCompleteColumn, Progress, TaskID

from frit.core.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.dat.retroachievements.lookup import client
lazy from frit.core.dat.retroachievements.snapshot import prepare_dump
lazy from frit.core.types.exceptions import FRITException

from ..util import progress_option
lazy from ..util import ExitStatus, get_config, log_message, make_progress, show_progress

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.dat.retroachievements.api import Console

_LOGGER: Final = logging.getLogger(__name__)


class _OfflineProgress:
    '''Keep the overall bar and one game bar per active console on stdout.'''

    __slots__ = ('_active', '_consoles', '_display', '_lock')

    def __init__(self: Self, display: Progress) -> None:
        self._active: dict[int, TaskID] = {}
        self._consoles = display.add_task('Consoles', total=None, visible=False)
        self._display = display
        self._lock = Lock()

    def consoles(self: Self, handled: int, total: int, finished: Console | None = None) -> None:
        with self._lock:
            if finished is not None:
                self._display.remove_task(self._active.pop(finished.id))
            self._display.update(self._consoles, completed=handled, total=total, visible=True, refresh=True)

    def games(self: Self, console: Console, handled: int, total: int | None) -> None:
        with self._lock:
            task = self._active.get(console.id)
            if task is None:
                label = ''.join(character if character.isprintable() else ' ' for character in console.name)
                self._active[console.id] = self._display.add_task(label, completed=handled, total=total)
            else:
                self._display.update(task, completed=handled, total=total, refresh=True)


@click.command()
@progress_option()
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
    stdout = sys.stdout
    try:
        remote = client(config.api_key if api_key is None else api_key, shared_limit=False, connection_retries=3)
        display = None
        if show_progress(stdout):
            display = make_progress(stdout, MofNCompleteColumn())
        observer = _OfflineProgress(display) if display is not None else None
        with display if display is not None else nullcontext():
            prepare_dump(
                remote, config.local_db if path is None else path, hash_details=True,
                rate=config.requests_per_second if requests_per_second is None else requests_per_second,
                concurrency=config.max_outstanding_requests if max_outstanding_requests is None else max_outstanding_requests,
                observer=observer,
            )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements dump failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
