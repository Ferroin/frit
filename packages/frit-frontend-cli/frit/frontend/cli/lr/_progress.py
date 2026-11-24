# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Terminal progress for loading libretro databases.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import sys

lazy from rich.progress import MofNCompleteColumn

lazy from ..util import OutputFormat, get_output_format, make_progress, processing_status

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


@contextmanager
def database_load_progress() -> Iterator[Callable[[int, int], None] | None]:
    '''Show database loading progress for human output on a terminal.'''
    stdout = sys.stdout
    if get_output_format() is not OutputFormat.HUMAN or stdout is None or not stdout.isatty():
        with processing_status('Querying libretro database'):
            yield None
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        task = display.add_task('Loading database files', total=None)
        display.refresh()

        def update(completed: int, total: int) -> None:
            display.update(task, completed=completed, total=total, refresh=True)

        yield update
