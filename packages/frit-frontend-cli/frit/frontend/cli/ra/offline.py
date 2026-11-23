# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Prepare an offline RetroAchievements database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from shutil import get_terminal_size
lazy from threading import Lock

import click

from frit.dat.retroachievements.api import MAX_REQUEST_RATE
lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.retroachievements.lookup import client
lazy from frit.dat.retroachievements.snapshot import prepare_dump

lazy from ..util import ExitStatus, OutputFormat, get_config, get_output_format, log_message

if TYPE_CHECKING:
    from typing import Final, Self, TextIO

    from frit.dat.retroachievements.api import Console

_LOGGER: Final = logging.getLogger(__name__)


def _bar(label: str, handled: int, total: int | None, columns: int) -> str:
    count = 'loading' if total is None else f'{handled}/{total}'
    width = min(20, max(0, (columns - len(count) - 5) // 2))
    filled = 0 if total is None else width * handled // total if total else width
    bar = f' [{"#" * filled}{"-" * (width - filled)}]' if width else ''
    label = label[:max(0, columns - len(count) - len(bar) - 2)]
    return f'{label}{bar} {count}'


class _OfflineProgress:
    '''Keep the overall bar and one game bar per active console on stdout.'''

    __slots__ = ('_active', '_counts', '_lines', '_lock', '_stdout')

    def __init__(self: Self, stdout: TextIO) -> None:
        self._active: dict[int, tuple[str, int, int | None]] = {}
        self._counts = (0, 0)
        self._lines = 0
        self._lock = Lock()
        self._stdout = stdout

    def consoles(self: Self, handled: int, total: int, finished: Console | None = None) -> None:
        with self._lock:
            self._counts = handled, total
            if finished is not None:
                del self._active[finished.id]
            self._draw()

    def games(self: Self, console: Console, handled: int, total: int | None) -> None:
        label = ''.join(character if character.isprintable() else ' ' for character in console.name)
        with self._lock:
            self._active[console.id] = (label, handled, total)
            self._draw()

    def _draw(self: Self) -> None:
        columns = get_terminal_size().columns
        lines = [_bar('Consoles', *self._counts, columns)]
        lines.extend(_bar(*game, columns) for game in self._active.values())
        clear = '\r\x1b[2K' + '\x1b[1A\r\x1b[2K' * (self._lines - 1) if self._lines else ''
        click.echo(clear + '\n'.join(lines), file=self._stdout, nl=False, color=True)
        self._lines = len(lines)

    def close(self: Self) -> None:
        with self._lock:
            if self._lines:
                click.echo(file=self._stdout)
                self._lines = 0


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
    progress = None
    if get_output_format() is OutputFormat.HUMAN and stdout is not None and stdout.isatty():
        progress = _OfflineProgress(stdout)
        ctx.call_on_close(progress.close)
    try:
        remote = client(config.api_key if api_key is None else api_key, shared_limit=False)
        prepare_dump(
            remote, config.local_db if path is None else path, hash_details=True,
            rate=config.requests_per_second if requests_per_second is None else requests_per_second,
            concurrency=config.max_outstanding_requests if max_outstanding_requests is None else max_outstanding_requests,
            observer=progress,
        )
    except (FRITException, OSError, ValueError) as exc:
        if progress is not None:
            progress.close()
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements dump failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
