# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fetch libretro database files.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from functools import partial

import rich_click as click

lazy from rich.progress import DownloadColumn, MofNCompleteColumn, ProgressColumn

lazy from frit.core.dat.libretro import fetch_database
lazy from frit.core.dat.plugin import ProgressUnit
lazy from frit.core.types.exceptions import FRITException

from ..util import progress_option
lazy from ..util import ExitStatus, get_config, log_message, make_progress, show_progress

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self, TextIO

    from rich.progress import Progress, TaskID

    from frit.core.dat.plugin import FetchProgress, ProgressStep

_LOGGER: Final = logging.getLogger(__name__)


class _Step:
    '''A progress step shown as a task of a progress display.'''
    __slots__ = ('__display', '__task')

    def __init__(self: Self, display: Progress, task: TaskID) -> None:
        self.__display = display
        self.__task = task

    def advance(self: Self, count: int = 1, /) -> None:
        self.__display.update(self.__task, advance=count, refresh=True)

    def update(self: Self, completed: int, total: int | None, /) -> None:
        self.__display.update(self.__task, completed=completed, total=total, refresh=True)


@contextmanager
def _progress(stdout: TextIO, label: str, total: int | None, unit: ProgressUnit) -> Iterator[ProgressStep]:
    counter: ProgressColumn = DownloadColumn() if unit is ProgressUnit.BYTES else MofNCompleteColumn()
    with make_progress(stdout, counter) as display:
        yield _Step(display, display.add_task(label, total=total))


@click.command()
@progress_option()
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
    stdout = sys.stdout
    progress: FetchProgress | None = None
    if show_progress(stdout):
        progress = partial(_progress, stdout)
    try:
        fetch_database(config.db_source, target, connection_retries=3, progress=progress)
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Libretro database fetch failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
