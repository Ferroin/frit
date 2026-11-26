# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Prepare an offline RetroAchievements database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from contextlib import nullcontext
lazy from threading import Lock

import click

from rich.progress import ProgressColumn
lazy from rich.progress import DownloadColumn, MofNCompleteColumn, Progress, TaskID, TransferSpeedColumn
lazy from rich.text import Text

from frit.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.retroachievements.lookup import client
lazy from frit.dat.retroachievements.snapshot import prepare_dump

lazy from ..util import ExitStatus, OutputFormat, get_config, get_output_format, log_message, make_progress

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from rich.progress import Task

    from frit.dat.retroachievements.api import Console, DownloadProgress

_LOGGER: Final = logging.getLogger(__name__)


def _printable(text: str) -> str:
    return ''.join(character if character.isprintable() else ' ' for character in text)


class _CounterColumn(ProgressColumn):
    '''Show the bytes received for download tasks, and the completed and total counts for other tasks.'''

    __slots__ = ('_count', '_download')

    def __init__(self: Self) -> None:
        super().__init__()
        self._count = MofNCompleteColumn()
        self._download = DownloadColumn()

    def render(self: Self, task: Task) -> Text:
        return (self._download if task.fields.get('download') else self._count).render(task)


class _SpeedColumn(ProgressColumn):
    '''Show the transfer speed for download tasks, and nothing for other tasks.'''

    __slots__ = ('_speed',)

    def __init__(self: Self) -> None:
        super().__init__()
        self._speed = TransferSpeedColumn()

    def render(self: Self, task: Task) -> Text:
        return self._speed.render(task) if task.fields.get('download') else Text()


class _Download:
    '''Show the progress of one response body as its own bar.'''

    __slots__ = ('_display', '_lock', '_task')

    def __init__(self: Self, display: Progress, lock: Lock, label: str) -> None:
        self._display = display
        self._lock = lock
        with lock:
            self._task: TaskID | None = display.add_task(label, total=None, download=True)
            display.refresh()

    def update(self: Self, received: int, total: int | None) -> None:
        with self._lock:
            if self._task is not None:
                self._display.update(self._task, completed=received, total=total, refresh=True)

    def finished(self: Self) -> None:
        with self._lock:
            if self._task is not None:
                self._display.remove_task(self._task)
                self._task = None
                self._display.refresh()


class _OfflineProgress:
    '''Keep the overall bar, one game bar per active console, and one bar per active download on stdout.'''

    __slots__ = ('_active', '_consoles', '_display', '_lock', '_names')

    def __init__(self: Self, display: Progress) -> None:
        self._active: dict[int, TaskID] = {}
        self._consoles = display.add_task('Consoles', total=None, visible=False)
        self._display = display
        self._lock = Lock()
        self._names: dict[int, str] = {}

    def started(self: Self, endpoint: str, params: Mapping[str, str]) -> DownloadProgress:
        with self._lock:
            item = params.get('i', '')
            match endpoint:
                case 'API_GetConsoleIDs.php':
                    label = 'Downloading console list'
                case 'API_GetGameList.php':
                    label = f'Downloading game list for {self._names.get(int(item), f"console {item}") if item.isdecimal() else item}'
                case 'API_GetGameHashes.php':
                    label = f'Downloading hashes for game {item}'
                case _:
                    label = f'Downloading {endpoint}'
        return _Download(self._display, self._lock, _printable(label))

    def consoles(self: Self, handled: int, total: int, finished: Console | None = None) -> None:
        with self._lock:
            if finished is not None:
                self._display.remove_task(self._active.pop(finished.id))
            self._display.update(self._consoles, completed=handled, total=total, visible=True, refresh=True)

    def games(self: Self, console: Console, handled: int, total: int | None) -> None:
        with self._lock:
            task = self._active.get(console.id)
            if task is None:
                self._names[console.id] = console.name
                self._active[console.id] = self._display.add_task(_printable(console.name), completed=handled, total=total)
            else:
                self._display.update(task, completed=handled, total=total, refresh=True)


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
    stdout = sys.stdout
    try:
        remote = client(config.api_key if api_key is None else api_key, shared_limit=False, connection_retries=3)
        display = None
        if get_output_format() is OutputFormat.HUMAN and stdout is not None and stdout.isatty():
            display = make_progress(stdout, _CounterColumn(), _SpeedColumn())
        observer = _OfflineProgress(display) if display is not None else None
        if observer is not None:
            remote = remote.with_download_observer(observer)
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
