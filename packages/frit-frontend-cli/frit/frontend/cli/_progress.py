# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Progress displays that report their progress with the status report of the invocation.'''

from typing import TYPE_CHECKING

from rich.progress import DownloadColumn, MofNCompleteColumn, Progress, ProgressColumn

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import Any, Self

    from rich.console import RenderableType
    from rich.progress import Task, TaskID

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


class UnitCountColumn(ProgressColumn):
    '''A column counting the progress of a task in the unit given by its `unit` field.

       Tasks whose unit is `bytes` are counted as sizes, as by
       DownloadColumn, and other tasks as items done out of the total, as
       by MofNCompleteColumn.'''
    __slots__ = ('__bytes', '__items')

    def __init__(self: Self) -> None:
        super().__init__()
        self.__bytes = DownloadColumn()
        self.__items = MofNCompleteColumn()

    def render(self: Self, task: Task) -> RenderableType:
        return (self.__bytes if task.fields.get('unit') == 'bytes' else self.__items).render(task)


class GroupedProgress(ReportingProgress):
    '''A reporting progress display that keeps the tasks of each group together, in the order of the groups.

       A task belongs to the group named by its `group` field. The groups
       are shown in the order of `groups`, each with its tasks in the order
       they were added, followed by the tasks without a known group, so the
       rows of a group stay in place as its tasks start and end.'''
    __slots__ = ('__order',)

    def __init__(self: Self, *columns: ProgressColumn, groups: Sequence[str], **kwargs: Any) -> None:
        # Any matches the keyword arguments of ReportingProgress, which are forwarded unchanged.
        super().__init__(*columns, **kwargs)
        self.__order = {group: index for index, group in enumerate(groups)}

    def __position(self: Self, task: Task) -> tuple[int, int]:
        group = task.fields.get('group')
        order = self.__order
        return (order.get(group, len(order)) if isinstance(group, str) else len(order)), task.id

    def get_renderables(self: Self) -> Iterable[RenderableType]:
        yield self.make_tasks_table(sorted(self.tasks, key=self.__position))
