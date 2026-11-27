# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Progress and output for verification commands.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import sys

lazy from contextlib import nullcontext

lazy from rich.progress import TaskProgressColumn

lazy from frit.core.verify import failed_verification

lazy from .util import ExitStatus, emit_output, make_progress, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from rich.progress import TaskID
    from rich_click import Context

    from frit.core.verify import Step, Verification


@contextmanager
def _progress() -> Iterator[Step]:
    stderr = sys.stderr
    if not show_progress(stderr):
        yield lambda _description: nullcontext()
        return

    with make_progress(stderr, TaskProgressColumn()) as display:
        previous: TaskID | None = None

        @contextmanager
        def step(description: str) -> Iterator[None]:
            nonlocal previous
            if previous is not None:
                display.remove_task(previous)
            task = display.add_task(description, total=1)
            display.refresh()
            try:
                yield
            finally:
                display.update(task, completed=1, refresh=True)
                previous = task

        yield step


def run_verification(
    ctx: Context, format_id: str | None, verify: Callable[[Step], Verification], failure_status: ExitStatus,
) -> None:
    '''Render a verification report and exit unsuccessfully if a check fails.'''
    from click.exceptions import Exit

    try:
        with _progress() as step:
            result = verify(step)
    except Exit as error:
        if error.exit_code in (ExitStatus.BAD_CONTAINER, ExitStatus.BAD_ROM, ExitStatus.AUTODETECTION_FAILED):
            emit_output(failed_verification(format_id, 'Could not detect or read the input structure'))
        raise

    emit_output(result)
    if result['passed'] is not True:
        ctx.exit(failure_status)
