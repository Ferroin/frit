# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Jobs of the frit MCP server frontend, which outlive the tool call that started them.

   A JobManager runs one job at a time in a thread of the server process,
   and keeps the last one, so that later calls can ask for its state.'''

import logging

from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Protocol
lazy from threading import Condition, Thread
lazy from uuid import uuid4

from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.write import StopReason

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Final, Self


_LOGGER: Final = logging.getLogger(__name__)


@unique
class JobState(StrEnum):
    '''The state of a job. All but the first two are final.'''
    RUNNING = 'running'
    CANCELLING = 'cancelling'
    CANCELLED = 'cancelled'
    FAILED = 'failed'
    DONE = 'done'


@unique
class JobPhase(StrEnum):
    '''What a job is doing. Loading the DATs is part of the scan. Not every job has all phases.'''
    SCAN = 'scan'
    HASH = 'hash'
    WRITE = 'write'
    CACHE = 'cache'


class JobSummary(Protocol):
    '''What the function that does the work of a job returns.'''
    __slots__ = ()

    @property
    def data(self: Self) -> dict[str, object]:
        '''The summary as plain data for the result of a tool.'''

    @property
    def stopped(self: Self) -> StopReason | None:
        '''Why the work ended early, or None if it did not.'''


class JobError(FRITException):
    '''Raised when a job cannot be started, or is not known.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class JobStatus:
    '''The state of a job at one moment.

       `reason` says why the job was cancelled or failed. `completed` and
       `total` count files, ROMs, or DATs in the current phase, and `total`
       is None if it is not known. `earlier` is the sum of the final counts
       of all earlier phases. `summary` is what the job did, once it
       has ended, or None if an error left no summary.'''
    job_id: str
    state: JobState
    reason: str | None
    phase: JobPhase
    completed: int
    total: int | None
    earlier: int
    summary: JobSummary | None

    @property
    def ended(self: Self) -> bool:
        '''Whether the state of the job is final.'''
        return self.state not in {JobState.RUNNING, JobState.CANCELLING}

    @property
    def overall(self: Self) -> tuple[int, int | None]:
        '''The progress and total over all phases so far. Unlike `completed`, the progress never decreases, as MCP requires.'''
        return self.earlier + self.completed, None if self.total is None else self.earlier + self.total

    @property
    def data(self: Self) -> dict[str, object]:
        '''The status as plain data for the result of a tool.'''
        return {
            'job_id': self.job_id,
            'state': self.state.value,
            'reason': self.reason,
            'phase': self.phase.value,
            'completed': self.completed,
            'total': self.total,
            'summary': None if self.summary is None else self.summary.data,
        }


class Job:
    '''A job of a JobManager, whose lock guards its state.

       The function that does the work of the job reports its progress with
       begin() and advance(), and stops when `cancelled` is True. All
       methods are safe for concurrent use from multiple threads.'''
    __slots__ = (
        '__changed',
        '__completed',
        '__on_cancel',
        '__phase',
        '__reason',
        '__earlier',
        '__state',
        '__summary',
        '__total',
        'job_id',
    )

    def __init__(self: Self, changed: Condition) -> None:
        self.job_id = uuid4().hex
        self.__changed = changed
        self.__completed = 0
        self.__on_cancel: Callable[[], None] | None = None
        self.__phase = JobPhase.SCAN
        self.__reason: str | None = None
        self.__earlier = 0
        self.__state = JobState.RUNNING
        self.__summary: JobSummary | None = None
        self.__total: int | None = None

    @property
    def status(self: Self) -> JobStatus:
        '''The current state of the job.'''
        with self.__changed:
            return JobStatus(
                job_id=self.job_id, state=self.__state, reason=self.__reason, phase=self.__phase, completed=self.__completed,
                total=self.__total, earlier=self.__earlier, summary=self.__summary,
            )

    @property
    def cancelled(self: Self) -> bool:
        '''Whether the job has to stop.'''
        with self.__changed:
            return self.__state is JobState.CANCELLING

    def begin(self: Self, phase: JobPhase, total: int) -> None:
        '''Start a phase after the scan, in which `total` things are counted.'''
        with self.__changed:
            self.__earlier += self.__completed
            self.__phase, self.__completed, self.__total = phase, 0, total

    def advance(self: Self) -> None:
        '''Count one more file in the current phase.'''
        with self.__changed:
            self.__completed += 1

    def on_cancel(self: Self, function: Callable[[], None]) -> None:
        '''Set the function to call when the job is cancelled, which is called at once if it already was.

           It is called without holding a lock, and may be called from any thread.'''
        with self.__changed:
            self.__on_cancel = function
            cancelled = self.__state is JobState.CANCELLING

        if cancelled:
            function()

    def cancel(self: Self, reason: str) -> None:
        '''Tell the job to stop, without waiting for it. This does nothing if it was told so before, or has ended.'''
        with self.__changed:
            if self.__state is not JobState.RUNNING:
                return

            self.__state, self.__reason = JobState.CANCELLING, reason
            function = self.__on_cancel

        if function is not None:
            function()

    def end(self: Self, state: JobState, reason: str | None = None, summary: JobSummary | None = None) -> None:
        '''Set the final state of the job. A job that was cancelled keeps the reason for that.'''
        with self.__changed:
            if state is not JobState.CANCELLED:
                self.__reason = reason

            self.__state, self.__summary = state, summary
            self.__on_cancel = None
            self.__changed.notify_all()

    def wait(self: Self, timeout: float | None = None) -> JobStatus:
        '''Wait until the job ends, or for `timeout` seconds, and return its state then.'''
        with self.__changed:
            self.__changed.wait_for(lambda: self.status.ended, timeout)
            return self.status


def _run(job: Job, function: Callable[[Job], JobSummary]) -> None:
    '''Run a job in the current thread, and record how it ended.'''
    try:
        summary = function(job)
    except FRITException as error:
        job.end(JobState.FAILED, str(error))
    except BaseException as error:
        # Nothing handles exceptions of the thread, and a job that never ends would block all others.
        _LOGGER.exception(f'Unexpected error in job {job.job_id}')
        job.end(JobState.FAILED, f'Unexpected error: {str(error) or type(error).__name__}')
    else:
        match summary.stopped:
            case StopReason.CANCELLED:
                job.end(JobState.CANCELLED, summary=summary)
            case StopReason.WORKER_LOST:
                job.end(JobState.FAILED, 'A worker process stopped unexpectedly', summary)
            case _:
                job.end(JobState.DONE, summary=summary)


class JobManager:
    '''Runs one job at a time, and keeps the last one until another is started.

       All methods are safe for concurrent use from multiple threads.'''
    __slots__ = ('__changed', '__closed', '__job', '__paused')

    def __init__(self: Self) -> None:
        # The lock of this condition is reentrant, and guards the state of the jobs as well.
        self.__changed = Condition()
        self.__closed = False
        self.__job: Job | None = None
        self.__paused = 0

    def start(self: Self, function: Callable[[Job], JobSummary]) -> Job:
        '''Start a job that calls `function` in a new thread.

           Raises JobError if another job is running, or while no jobs can
           be started because of paused() or close().'''
        with self.__changed:
            if self.__closed:
                raise JobError('The server is stopping')
            if self.__paused:
                raise JobError('The configuration is being reloaded; try again later')
            if self.__job is not None and not self.__job.status.ended:
                raise JobError(f'Job {self.__job.job_id} is still running; wait for it to end, or cancel it with job_cancel')

            job = Job(self.__changed)
            Thread(target=_run, args=(job, function), name='frit-job', daemon=True).start()
            self.__job = job
            return job

    def get(self: Self, job_id: str) -> Job:
        '''Return the job with the given ID, or raise JobError if it is not the last one that was started.'''
        with self.__changed:
            if self.__job is None or self.__job.job_id != job_id:
                raise JobError(f'Unknown job: {job_id}')

            return self.__job

    def __stop(self: Self, reason: str) -> None:
        '''Cancel the running job, if there is one, and wait until it has ended.'''
        with self.__changed:
            job = self.__job

        if job is not None:
            job.cancel(reason)
            job.wait()

    @contextmanager
    def paused(self: Self, reason: str) -> Iterator[None]:
        '''Return a context manager in which no job runs. It cancels the running job for `reason`, and waits until it has ended.'''
        with self.__changed:
            self.__paused += 1

        try:
            self.__stop(reason)
            yield
        finally:
            with self.__changed:
                self.__paused -= 1

    def close(self: Self) -> None:
        '''Cancel the running job because the server stops, wait until it has ended, and refuse to start others.'''
        with self.__changed:
            self.__closed = True

        self.__stop('shutdown')


__all__: Final = (
    'Job',
    'JobError',
    'JobManager',
    'JobPhase',
    'JobState',
    'JobStatus',
)
