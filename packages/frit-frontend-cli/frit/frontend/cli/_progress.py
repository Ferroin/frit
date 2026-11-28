# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Progress displays that report their progress with the status report of the invocation.'''

from typing import TYPE_CHECKING

from rich.progress import Progress

if TYPE_CHECKING:
    from typing import Any, Self

    from rich.progress import ProgressColumn, TaskID

    from ._status import StatusReport


class ReportingProgress(Progress):
    '''A progress display that also reports its overall progress with the status report of the invocation.

       The progress is reported when the display is refreshed by an
       update or explicitly, or when a task is advanced, but never by
       the thread that Rich starts to redraw the display, so that thread
       does no other work.'''
    __slots__ = ('__status',)

    def __init__(self: Self, *columns: ProgressColumn, status: StatusReport | None, **kwargs: Any) -> None:
        # Any matches the keyword arguments of Progress, which are forwarded unchanged.
        super().__init__(*columns, **kwargs)
        self.__status = status

    def __report(self: Self) -> None:
        if self.__status is None:
            return
        with self._lock:
            tasks = tuple((task.completed, task.total) for task in self._tasks.values() if task.visible)
        total = sum(task_total or 0 for _, task_total in tasks)
        if not tasks or any(task_total is None for _, task_total in tasks) or total <= 0:
            self.__status.progress(None)
            return
        completed = sum(min(task_completed, task_total or 0) for task_completed, task_total in tasks)
        self.__status.progress(max(0, min(100, int(completed * 100 / total))))

    def refresh(self: Self) -> None:
        super().refresh()
        self.__report()

    def advance(self: Self, task_id: TaskID, advance: float = 1) -> None:
        super().advance(task_id, advance)
        self.__report()

    def stop(self: Self) -> None:
        super().stop()
        if self.__status is not None:
            self.__status.progress(None)
