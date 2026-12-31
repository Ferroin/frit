# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the jobs of the MCP server, and for running them with its worker processes.'''

from typing import TYPE_CHECKING
lazy import pickle

lazy from concurrent.futures import CancelledError, ThreadPoolExecutor
lazy from concurrent.futures.process import BrokenProcessPool
lazy from threading import Event, Thread

import pytest

from frit.core.types.exceptions import FRITException
lazy import frit.frontend.mcp._dispatch as dispatch_module

lazy from frit.config import Config
lazy from frit.frontend._common.manage import ManageOptions, run_manage
lazy from frit.frontend._common.write import ManageSummary, StopReason
lazy from frit.frontend.mcp._dispatch import ToolState
lazy from frit.frontend.mcp._jobs import JobError, JobManager, JobPhase, JobState
lazy from tests.frontend.mcp.helpers import TIMEOUT, CopyGate, gate_workers
lazy from tests.frontend.rom_library import Library

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from concurrent.futures import Executor
    from multiprocessing.synchronize import Event as ProcessEvent
    from pathlib import Path
    from typing import Any, Final, Self

    from frit.frontend.mcp._jobs import Job


def _summary(stopped: StopReason | None = None) -> ManageSummary:
    return ManageSummary(
        games_written=1, files_written=1, files_replaced=0, files_present=0, files_not_attempted=0, skipped=frozendict(), incomplete=(),
        clashes=(), header_only_disks=0, not_converted=0, errors=(), stopped=stopped,
    )


class Work:
    '''The work of a job, which waits until `release` is set, or until the job is cancelled.'''
    __slots__ = ('release', 'started')

    def __init__(self: Self) -> None:
        self.started = Event()
        self.release = Event()

    def __call__(self: Self, job: Job) -> ManageSummary:
        self.started.set()
        job.on_cancel(self.release.set)
        assert self.release.wait(TIMEOUT)
        return _summary(StopReason.CANCELLED if job.cancelled else None)


@pytest.fixture
def jobs() -> Iterator[JobManager]:
    manager = JobManager()
    yield manager
    manager.close()


def test_states(jobs: JobManager) -> None:
    '''A job MUST be running until it ends, and MUST then have its summary and no reason.'''
    work = Work()
    job = jobs.start(work)
    assert jobs.get(job.job_id) is job
    assert job.status.data == {
        'job_id': job.job_id, 'state': 'running', 'reason': None, 'phase': 'scan', 'completed': 0, 'total': None, 'summary': None,
    }
    assert not job.wait(0).ended

    work.release.set()
    status = job.wait(TIMEOUT)
    assert (status.state, status.reason, status.ended) == (JobState.DONE, None, True)
    assert status.data['summary'] == _summary().data


def test_progress(jobs: JobManager) -> None:
    '''Progress MUST be counted for each phase, while the overall progress MUST never decrease.'''
    work = Work()
    job = jobs.start(work)
    overall = [job.status.overall]

    for _ in range(3):
        job.advance()
        overall.append(job.status.overall)

    job.begin(JobPhase.WRITE, 2)
    assert (job.status.phase, job.status.completed, job.status.total) == (JobPhase.WRITE, 0, 2)
    overall.append(job.status.overall)
    job.advance()
    assert (job.status.completed, job.status.total) == (1, 2)
    overall.append(job.status.overall)
    assert overall == [(0, None), (1, None), (2, None), (3, None), (3, 5), (4, 5)]

    # The counts of all earlier phases are added up.
    job.begin(JobPhase.HASH, 4)
    assert (job.status.data['phase'], job.status.overall) == ('hash', (4, 8))


def test_cache_progress_message(jobs: JobManager) -> None:
    '''Cache preloading has a distinct progress message.'''
    from frit.frontend.mcp.tools._job import _progress_message

    work = Work()
    job = jobs.start(work)
    job.begin(JobPhase.CACHE, 3)
    job.advance()
    assert _progress_message(job.status) == 'Pre-loading ROM cache: 1 of 3 done'
    work.release.set()
    assert job.wait(TIMEOUT).ended


def test_one_job(jobs: JobManager) -> None:
    '''Only one job MUST run at a time, and the last one MUST be kept until another is started.'''
    work = Work()
    first = jobs.start(work)

    with pytest.raises(JobError, match=first.job_id):
        jobs.start(Work())

    work.release.set()
    first.wait(TIMEOUT)
    assert jobs.get(first.job_id) is first

    second = jobs.start(Work())
    assert second.job_id != first.job_id
    with pytest.raises(JobError, match='Unknown job'):
        jobs.get(first.job_id)


def test_one_job_from_threads(jobs: JobManager) -> None:
    '''Of several threads that start a job at once, exactly one MUST succeed.'''
    from threading import Barrier

    barrier = Barrier(8, timeout=TIMEOUT)
    results: list[Job | JobError] = []

    def start() -> None:
        barrier.wait()
        try:
            results.append(jobs.start(Work()))
        except JobError as error:
            results.append(error)

    threads = [Thread(target=start) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT)

    assert len(results) == 8
    assert sum(not isinstance(result, JobError) for result in results) == 1


def test_cancel(jobs: JobManager) -> None:
    '''Cancelling MUST return before the job has stopped, and only the first reason MUST be kept.'''
    cancelled = Event()
    stop = Event()

    def work(job: Job) -> ManageSummary:
        job.on_cancel(cancelled.set)
        assert stop.wait(TIMEOUT)
        # The function MUST be called at once for a job that was already cancelled.
        cancelled.clear()
        job.on_cancel(cancelled.set)
        assert cancelled.is_set()
        return _summary(StopReason.CANCELLED)

    job = jobs.start(work)
    job.cancel('job-cancel')
    job.cancel('reload')
    assert (job.status.state, job.status.reason, job.cancelled) == (JobState.CANCELLING, 'job-cancel', True)
    stop.set()
    status = job.wait(TIMEOUT)
    assert (status.state, status.reason) == (JobState.CANCELLED, 'job-cancel')
    assert isinstance(status.summary, ManageSummary)

    job.cancel('reload')
    assert job.status == status


def test_cancel_too_late(jobs: JobManager) -> None:
    '''A job that completes its work although it was cancelled MUST be done, without a reason.'''
    stop = Event()

    def work(_job: Job) -> ManageSummary:
        assert stop.wait(TIMEOUT)
        return _summary()

    job = jobs.start(work)
    job.cancel('job-cancel')
    stop.set()
    assert (job.wait(TIMEOUT).state, job.status.reason) == (JobState.DONE, None)


@pytest.mark.parametrize(('error', 'reason'), (
    (FRITException('Bad DAT'), 'Bad DAT'),
    (RuntimeError('bug'), 'Unexpected error: bug'),
    (SystemExit(), 'Unexpected error: SystemExit'),
))
def test_failure(error: BaseException, reason: str, jobs: JobManager, caplog: pytest.LogCaptureFixture) -> None:
    '''Any error MUST end the job, so that others can start, and only unexpected ones MUST be logged.'''
    def fail(_job: Job) -> ManageSummary:
        raise error

    status = jobs.start(fail).wait(TIMEOUT)
    assert (status.state, status.reason, status.summary) == (JobState.FAILED, reason, None)
    assert ('Unexpected error in job' in caplog.text) is reason.startswith('Unexpected')
    jobs.start(Work())


def test_disk_full(jobs: JobManager) -> None:
    '''A job that stops because the disk is full MUST be done, with the reason in its summary.'''
    status = jobs.start(lambda _job: _summary(StopReason.DISK_FULL)).wait(TIMEOUT)
    assert (status.state, status.reason) == (JobState.DONE, None)
    assert status.summary is not None and status.summary.stopped is StopReason.DISK_FULL


def test_paused(jobs: JobManager) -> None:
    '''Pausing MUST cancel the job and wait for it, refuse others, and answer status requests in the meantime.'''
    entered = Event()
    leave = Event()
    stopping = Event()
    stop = Event()

    def work(job: Job) -> ManageSummary:
        job.on_cancel(stopping.set)
        assert stop.wait(TIMEOUT)
        return _summary(StopReason.CANCELLED)

    def pause() -> None:
        with jobs.paused('reload'):
            entered.set()
            assert leave.wait(TIMEOUT)

    job = jobs.start(work)
    thread = Thread(target=pause)
    thread.start()
    assert stopping.wait(TIMEOUT)
    assert not entered.is_set()
    assert (jobs.get(job.job_id).status.state, job.status.reason) == (JobState.CANCELLING, 'reload')
    with pytest.raises(JobError, match='being reloaded'):
        jobs.start(Work())

    stop.set()
    assert entered.wait(TIMEOUT)
    assert job.status.state is JobState.CANCELLED
    with pytest.raises(JobError, match='being reloaded'):
        jobs.start(Work())

    leave.set()
    thread.join(TIMEOUT)
    jobs.start(Work())


def test_close(jobs: JobManager) -> None:
    '''Closing MUST cancel the job, wait for it, and refuse others.'''
    job = jobs.start(Work())
    jobs.close()
    assert (job.status.state, job.status.reason) == (JobState.CANCELLED, 'shutdown')
    with pytest.raises(JobError, match='stopping'):
        jobs.start(Work())
    jobs.close()


class Runner:
    '''Runs manage as jobs of a ToolState, copying a library with three games in one file each and one in two files.'''
    __slots__ = ('entered', 'library', 'release', 'state', 'target')

    def __init__(self: Self, directory: Path, state: ToolState, entered: Event | ProcessEvent, release: Event | ProcessEvent) -> None:
        self.library = Library(directory)
        games = {'A': {'a': b'1'}, 'B': {'b': b'2'}, 'C': {'c': b'3'}, 'D': {'x': b'4', 'y': b'5'}}
        self.library.dat('dat', games)
        for items in games.values():
            for data in items.values():
                self.library.write(data.decode(), data)
        self.target = directory / 'target'
        self.state = state
        self.entered = entered
        self.release = release

    def start(self: Self) -> Job:
        options = ManageOptions(source=self.library.roms, target=self.target, dats=(self.library.dats,))

        def run(_job: Job, executor: Executor | None, cancelled: Callable[[], bool]) -> ManageSummary:
            assert (executor is None) is (self.state.workers == 0)
            return run_manage(options, config=self.state.snapshot.config, executor=executor, cancelled=cancelled, shared=True)

        with self.state.read_lock():
            return self.state.start_job(run)

    def files(self: Self) -> list[str]:
        return sorted(path.name for path in self.target.rglob('*') if path.is_file())


type MakeRunner = Callable[[int, bool], Runner]


@pytest.fixture
def make_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MakeRunner]:
    states: list[ToolState] = []

    def make(workers: int, crash: bool) -> Runner:
        state = ToolState(Config.model_validate({
            'version': 1, 'concurrency': {'workers': workers}, 'cache': {'path': str(tmp_path / 'cache')},
        }))
        states.append(state)

        if workers == 0:
            gate = CopyGate(monkeypatch)
            return Runner(tmp_path, state, gate.entered, gate.release)

        return Runner(tmp_path, state, *gate_workers(monkeypatch, crash=crash))

    yield make
    for state in states:
        state.close()


_WORKERS: Final[tuple[object, ...]] = (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe))


@pytest.mark.parametrize('workers', _WORKERS)
def test_run(workers: int, make_runner: MakeRunner) -> None:
    '''A job MUST do its work in worker processes, which it starts if it is the first to need them, or in this one without any.'''
    runner = make_runner(workers, False)
    runner.release.set()
    status = runner.start().wait(TIMEOUT)
    assert isinstance(status.summary, ManageSummary)
    assert (status.state, status.reason, status.summary.files_written) == (JobState.DONE, None, 5)
    assert runner.files() == ['a', 'b', 'c', 'x', 'y']


@pytest.mark.parametrize('workers', _WORKERS)
def test_cancel_copy(workers: int, make_runner: MakeRunner) -> None:
    '''Cancelling MUST stop a copy that is running, and the next job MUST not be affected by it.'''
    runner = make_runner(workers, False)
    job = runner.start()
    assert runner.entered.wait(TIMEOUT)
    job.cancel('job-cancel')
    status = job.wait(TIMEOUT)
    assert (status.state, status.reason) == (JobState.CANCELLED, 'job-cancel')
    assert isinstance(status.summary, ManageSummary)
    assert (status.summary.files_written, status.summary.files_not_attempted, status.summary.errors) == (0, 5, ())
    assert runner.files() == []

    runner.release.set()
    status = runner.start().wait(TIMEOUT)
    assert status.state is JobState.DONE
    assert runner.files() == ['a', 'b', 'c', 'x', 'y']


@pytest.mark.parametrize('workers', _WORKERS)
def test_shutdown(workers: int, make_runner: MakeRunner) -> None:
    '''Closing the state of the server MUST stop the job before the worker processes, and leave no temporary files.'''
    runner = make_runner(workers, False)
    job = runner.start()
    assert runner.entered.wait(TIMEOUT)
    runner.state.close()
    assert (job.status.state, job.status.reason) == (JobState.CANCELLED, 'shutdown')
    assert runner.files() == []


@pytest.mark.sandbox_unsafe
def test_crash(make_runner: MakeRunner) -> None:
    '''A job MUST fail with its summary so far if a worker process dies, and MUST complete the work with new ones when repeated.'''
    runner = make_runner(1, True)
    status = runner.start().wait(TIMEOUT)
    assert runner.entered.is_set()
    assert (status.state, status.reason) == (JobState.FAILED, 'A worker process stopped unexpectedly')
    assert isinstance(status.summary, ManageSummary)
    assert (status.summary.files_not_attempted, status.summary.stopped) == (5, StopReason.WORKER_LOST)

    runner.release.set()
    assert runner.start().wait(TIMEOUT).state is JobState.DONE
    assert {'a', 'b', 'c', 'x', 'y'} <= set(runner.files())


@pytest.mark.sandbox_unsafe
def test_changed_dat(make_runner: MakeRunner) -> None:
    '''Worker processes that matched against a DAT for one job MUST load it again for the next one if it was changed.'''
    runner = make_runner(1, False)
    runner.release.set()
    assert runner.start().wait(TIMEOUT).state is JobState.DONE

    # The entries are at other positions, and the size of the file is different.
    runner.library.dat('dat', {'New': {'missing': b'0'}, 'Y': {'second': b'2'}, 'Z': {'first': b'1'}})
    runner.target = runner.target.with_name('other')
    status = runner.start().wait(TIMEOUT)
    assert status.state is JobState.DONE
    assert {name: (runner.target / 'dat' / name).read_bytes() for name in runner.files()} == {'first': b'1', 'second': b'2'}


def test_cancelled_function(monkeypatch: pytest.MonkeyPatch, jobs: JobManager) -> None:
    '''The function given to a job MUST read the state of the job here, and the shared flag where it is sent to.'''
    from multiprocessing.sharedctypes import RawValue

    job = jobs.start(Work())
    cancelled = dispatch_module._JobCancelled(job)
    data = pickle.dumps(cancelled)
    monkeypatch.setattr(dispatch_module, '_WORKER_CANCEL_FLAG', None)
    with pytest.raises(RuntimeError, match='not initialized'):
        pickle.loads(data)  # nosec B301

    flag = RawValue('b', 0)
    monkeypatch.setattr(dispatch_module, '_WORKER_CANCEL_FLAG', flag)
    received = pickle.loads(data)  # nosec B301
    assert (cancelled(), received()) == (False, False)
    flag.value = 1
    assert (cancelled(), received()) == (False, True)
    flag.value = 0
    job.cancel('job-cancel')
    assert (cancelled(), received()) == (True, False)


@pytest.fixture
def thread_pools(monkeypatch: pytest.MonkeyPatch) -> list[ThreadPoolExecutor]:
    '''Replace the worker processes with threads, returning the list of the pools that are created.'''
    pools: list[ThreadPoolExecutor] = []

    def create(max_workers: int, **_: Any) -> ThreadPoolExecutor:
        pools.append(ThreadPoolExecutor(max_workers))
        return pools[-1]

    monkeypatch.setattr(dispatch_module, 'ProcessPoolExecutor', create)
    return pools


@pytest.mark.parametrize('cancel', (True, False))
def test_waits_for_tasks(cancel: bool, thread_pools: list[ThreadPoolExecutor]) -> None:
    '''A job MUST NOT end before the tasks it left running have, however it ends, and those waiting MUST be cancelled.'''
    state = ToolState(Config.model_validate({'version': 1, 'concurrency': {'workers': 1}}))
    entered, release, left, ran = Event(), Event(), Event(), Event()

    def task() -> None:
        entered.set()
        assert release.wait(TIMEOUT)

    def run(job: Job, executor: Executor | None, _cancelled: Callable[[], bool]) -> ManageSummary:
        assert executor is not None
        executor.submit(task)
        executor.submit(ran.set)
        assert entered.wait(TIMEOUT)

        if cancel:
            job.cancel('job-cancel')

        left.set()
        if not cancel:
            raise FRITException('Failed')
        return _summary(StopReason.CANCELLED)

    try:
        with state.read_lock():
            job = state.start_job(run)

        assert left.wait(TIMEOUT)
        assert not job.wait(0.2).ended
        release.set()
        assert job.wait(TIMEOUT).state is (JobState.CANCELLED if cancel else JobState.FAILED)
    finally:
        release.set()
        state.close()

    assert not ran.is_set()
    assert len(thread_pools) == 1


def test_broken_pool(thread_pools: list[ThreadPoolExecutor]) -> None:
    '''Worker processes MUST be replaced after a job that lets the error of a broken pool through.'''
    state = ToolState(Config.model_validate({'version': 1, 'concurrency': {'workers': 1}}))

    def run(_job: Job, _executor: Executor | None, _cancelled: Callable[[], bool]) -> ManageSummary:
        if len(thread_pools) == 1:
            raise BrokenProcessPool('Lost')
        return _summary()

    try:
        for expected in (JobState.FAILED, JobState.DONE):
            with state.read_lock():
                job = state.start_job(run)
            assert job.wait(TIMEOUT).state is expected
    finally:
        state.close()

    assert len(thread_pools) == 2


def test_wait_for_dats_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job that waits for DATs to be cached MUST stop waiting when it is cancelled.'''
    import frit.core.dat.collection as collection_module

    release = Event()

    def populate(*_: object, **__: object) -> None:
        release.wait(TIMEOUT)
        raise CancelledError

    monkeypatch.setattr(collection_module, 'populate_cache', populate)
    state = ToolState(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'dats': str(tmp_path), 'cache': {'path': str(tmp_path / 'cache')},
    }))
    checks = iter((False, False, True))
    state.start_caching_dats()
    try:
        state.wait_for_dats(lambda: next(checks))
        assert next(checks, None) is None
    finally:
        release.set()
        state.close()
    state.wait_for_dats(lambda: pytest.fail('Nothing to wait for'))
