# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Terminal progress for loading libretro databases.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import sys

lazy from rich.progress import MofNCompleteColumn

lazy from ..util import make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


@contextmanager
def database_load_progress() -> Iterator[Callable[[int, int], None] | None]:
    '''Show database loading progress when show_progress() allows it.'''
    stdout = sys.stdout
    if not show_progress(stdout):
        with processing_status('Querying libretro database'):
            yield None
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        task = display.add_task('Loading database files', total=None)
        display.refresh()

        def update(completed: int, total: int) -> None:
            display.update(task, completed=completed, total=total, refresh=True)

        yield update
