# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fetch libretro database files.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

lazy from functools import partial

import click

lazy from rich.progress import DownloadColumn, MofNCompleteColumn, ProgressColumn

lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.libretro import fetch_database

lazy from ..util import ExitStatus, OutputFormat, get_config, get_output_format, log_message, make_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, TextIO

    from frit.dat.libretro import FetchProgress, FetchStage

_LOGGER: Final = logging.getLogger(__name__)


@contextmanager
def _progress(stdout: TextIO, stage: FetchStage, total: int | None) -> Iterator[Callable[[int], None]]:
    counter: ProgressColumn
    if stage == 'download':
        label, counter = 'Downloading database archive', DownloadColumn()
    else:
        label, counter = 'Extracting database archive', MofNCompleteColumn()
    with make_progress(stdout, counter) as display:
        task = display.add_task(label, total=total)

        def advance(count: int) -> None:
            display.update(task, advance=count, refresh=True)

        yield advance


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
    stdout = sys.stdout
    progress: FetchProgress | None = None
    if get_output_format() is OutputFormat.HUMAN and stdout is not None and stdout.isatty():
        progress = partial(_progress, stdout)
    try:
        fetch_database(config.db_source, target, connection_retries=3, progress=progress)
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Libretro database fetch failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
