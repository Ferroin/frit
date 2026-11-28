# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for progress displays that report their progress with OSC 7501.'''

import io

from typing import TYPE_CHECKING, Self, cast
lazy import threading

import pytest

lazy from rich.progress import MofNCompleteColumn

lazy from frit.frontend.cli._progress import ReportingProgress

if TYPE_CHECKING:
    from frit.frontend.cli._status import StatusReport


class _Status:
    '''Records the progress reported to it.'''
    __slots__ = ('reported', 'threads')

    def __init__(self: Self) -> None:
        self.reported: list[int | None] = []
        self.threads: set[threading.Thread] = set()

    def progress(self: Self, percent: int | None) -> None:
        self.reported.append(percent)
        self.threads.add(threading.current_thread())


def _changes(reported: list[int | None]) -> list[int | None]:
    '''Return `reported` without consecutive repeats, as Rich refreshes the display more often than it changes.'''
    return [value for index, value in enumerate(reported) if not index or reported[index - 1] != value]


def _display(status: _Status | None) -> ReportingProgress:
    return ReportingProgress(
        MofNCompleteColumn(), console=None, status=cast('StatusReport', status), auto_refresh=True, refresh_per_second=50,
    )


@pytest.mark.parametrize(('tasks', 'expected'), (
    ((), None),
    (((1, 4),), 25),
    (((1, 4), (3, 4)), 50),
    (((5, 4),), 100),
    (((1, None),), None),
    (((0, 0),), None),
    (((1, 4), (1, None)), None),
))
def test_overall_progress(tasks: tuple[tuple[int, int | None], ...], expected: int | None) -> None:
    '''The overall progress MUST be reported only when the total of every task shown is known.'''
    status = _Status()
    display = _display(status)
    for completed, total in tasks:
        display.add_task('Work', completed=completed, total=total)
    display.add_task('Hidden', completed=0, total=100, visible=False)
    display.refresh()
    assert status.reported[-1] == expected


def test_progress_updates() -> None:
    '''Updates, advances, and stopping MUST be reported, and the redrawing thread MUST NOT report.'''
    status = _Status()
    with _display(status) as display:
        task = display.add_task('Work', total=4)
        display.update(task, advance=1, refresh=True)
        display.advance(task)
        # The thread redrawing the display gets a chance to run, but does not report anything.
        threading.Event().wait(0.1)
        assert _changes(status.reported) == [0, 25, 50]
    assert _changes(status.reported) == [0, 25, 50, None]
    assert status.threads == {threading.current_thread()}


def test_without_status() -> None:
    '''Displays without a status report MUST still work.'''
    with ReportingProgress(MofNCompleteColumn(), console=None, status=None) as display:
        task = display.add_task('Work', total=2)
        display.advance(task)
        display.refresh()
    assert display.tasks[0].completed == 1


def test_make_progress_uses_status(monkeypatch: pytest.MonkeyPatch) -> None:
    '''make_progress() MUST report with the status report of the invocation.'''
    import frit.frontend.cli.util as util_module

    status = _Status()
    monkeypatch.setattr(util_module, 'get_status', lambda: cast('StatusReport', status))
    with util_module.make_progress(io.StringIO(), MofNCompleteColumn()) as display:
        display.advance(display.add_task('Work', total=2))
    assert _changes(status.reported) == [0, 50, None]
