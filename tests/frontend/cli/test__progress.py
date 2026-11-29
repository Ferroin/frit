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


def _rendered(display: object) -> list[str]:
    '''Render the rows of a progress display as plain text.'''
    from rich.console import Console

    from frit.frontend.cli._progress import ReportingProgress as Shown

    console = Console(file=io.StringIO(), width=100, color_system=None)
    with console.capture() as capture:
        for renderable in cast('Shown', display).get_renderables():
            console.print(renderable)
    return [line.rstrip() for line in capture.get().splitlines()]


def test_grouped_progress_order() -> None:
    '''Tasks MUST be shown together by group in the order of the groups, then tasks without a known group.'''
    from rich.progress import TextColumn

    from frit.frontend.cli._progress import GroupedProgress

    display = GroupedProgress(TextColumn('{task.description}'), groups=('a', 'b'), console=None, status=None)
    display.add_task('b1', group='b')
    display.add_task('none')
    first = display.add_task('a1', group='a')
    display.add_task('other', group='c')
    display.add_task('b2', group='b')
    display.add_task('a2', group='a')
    assert _rendered(display) == ['a1', 'a2', 'b1', 'b2', 'none', 'other']
    display.remove_task(first)
    display.add_task('a3', group='a')
    assert _rendered(display) == ['a2', 'a3', 'b1', 'b2', 'none', 'other']


def test_unit_count_column() -> None:
    '''Tasks counting bytes MUST be shown as sizes, and other tasks as items done out of the total.'''
    from rich.progress import TextColumn

    from frit.frontend.cli._progress import UnitCountColumn

    display = ReportingProgress(TextColumn('{task.description}'), UnitCountColumn(), console=None, status=None)
    display.add_task('bytes', total=4_000_000, completed=2_000_000, unit='bytes')
    display.add_task('items', total=20, completed=5, unit='items')
    display.add_task('plain', total=3, completed=1)
    assert [line.split() for line in _rendered(display)] == [['bytes', '2.0/4.0', 'MB'], ['items', '5/20'], ['plain', '1/3']]


def test_make_progress_groups_and_redirect() -> None:
    '''make_progress() MUST group tasks when given groups, and redirect stderr only when asked to.'''
    import frit.frontend.cli.util as util_module

    from frit.frontend.cli._progress import GroupedProgress

    grouped = util_module.make_progress(io.StringIO(), MofNCompleteColumn(), groups=('a',), redirect_stderr=True)
    assert isinstance(grouped, GroupedProgress)
    assert grouped.live._redirect_stderr is True
    plain = util_module.make_progress(io.StringIO(), MofNCompleteColumn())
    assert not isinstance(plain, GroupedProgress)
    assert plain.live._redirect_stderr is False
