# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''What the tools that start jobs have in common, and the tools that control jobs.

   Unlike the other tools, these run in the server process, which holds
   the state of the jobs, and are asynchronous. They are therefore not
   passed through wrap_tool(), and check for themselves whether local
   files are enabled. job_status and job_cancel do not wait for the
   configuration lock, so that they answer at any time.'''

import logging

from typing import TYPE_CHECKING, Any
lazy from functools import partial

lazy import anyio

from frit.frontend._common.scan import ScanObserver
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection, parse_dat_source
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._context import _database
lazy from .._jobs import JobPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable
    from pathlib import Path
    from typing import Final, Self

    from frit.config import Config
    from frit.frontend._common.dat_source import DatSource

    from ._context import ToolContext
    from .._dispatch import ToolState
    from .._jobs import Job, JobStatus

#: The number of seconds between the progress notifications of a call that waits for its job.
_PROGRESS_INTERVAL: Final = 1.0

# Messages keep the logger of the tools module, which logging configurations may name.
_LOGGER: Final = logging.getLogger('frit.frontend.mcp.tools')


class ScanProgress(ScanObserver):
    '''Counts the paths scanned as the progress of a job.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def advance(self: Self, found: int, /) -> None:
        self.__job.advance()


class StepProgress:
    '''Counts the steps of a phase as the progress of a job, and logs errors, for use as a base class with an observer.'''
    __slots__ = ('__job', '__verb')

    def __init__(self: Self, job: Job, verb: str) -> None:
        self.__job = job
        self.__verb = verb

    def advance(self: Self) -> None:
        self.__job.advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        _LOGGER.error(f'Failed to {self.__verb} {path}: {error}')


def _progress_message(status: JobStatus, /) -> str:
    match status.phase:
        case JobPhase.SCAN:
            return f'Scanning the source: {status.completed} paths checked'
        case JobPhase.HASH:
            return f'Hashing ROMs: {status.completed} of {status.total} done'
        case JobPhase.CACHE:
            return f'Pre-loading ROM cache: {status.completed} of {status.total} done'
        case JobPhase.WRITE:
            return f'Writing files: {status.completed} of {status.total} done'


def check_local_files(state: ToolState, name: str, /) -> None:
    '''Raise ToolError if the tool `name` cannot be used because local files are disabled.'''
    if not state.snapshot.local_files:
        raise ToolError(f'{name} requires mcp.local-files')


async def start_job(state: ToolState, name: str, start: Callable[[], Job], /) -> Job:
    '''Return the job that `start` starts for the tool `name`.

       `start` is called in a thread while the configuration cannot change.
       Its errors are reported as those of the call.'''
    def run() -> Job:
        with state.read_lock():
            check_local_files(state, name)

            try:
                return start()
            except (FRITException, OSError, ValueError) as error:
                raise ToolError(str(error)) from error

    return await anyio.to_thread.run_sync(run)


def dat_sources(context: ToolContext, dats: Iterable[str] | None, db_ids: Iterable[str] | None, /) -> tuple[DatSource, ...]:
    '''Return the DATs to use for the arguments `dats` and `db_ids` of a tool, whose paths MUST exist.'''
    if dats and db_ids:
        raise ToolError('dats and db_ids cannot be given together')

    sources: list[DatSource] = [DatabaseID(id=db_id) for db_id in db_ids or ()]

    for value in dats or ():
        source = parse_dat_source(value, allow_none=True)

        if not isinstance(source, (DatabaseID, DatSelection)):
            source = context.inputs.local_path(value)

            if not source.exists():
                raise ToolError(f'No such file or directory: {source}')

        sources.append(source)

    return tuple(sources)


def check_databases(sources: Iterable[DatSource], /) -> None:
    '''Raise ToolError if the ID of a managed database is not known, which would otherwise only be found by the job.'''
    for source in sources:
        if isinstance(source, DatabaseID):
            _database(source.id)


def uses_configured_dats(dats: tuple[DatSource, ...], config: Config, /) -> bool:
    '''Return whether a job with the given DATs uses the configured ones, and so has to wait until these are cached.'''
    return DatSelection.DEFAULT in dats or (not dats and config.dats is not None)


async def job_result(ctx: Context[Any, Any], job: Job, /, *, wait: bool) -> dict[str, Any]:
    '''Return the result of the call that started a job, once the job has ended if `wait` is True.'''
    if not wait:
        return {'result': job.status.data}

    reported = 0

    while True:
        # The thread is left behind if the client gives up, and ends by itself.
        status = await anyio.to_thread.run_sync(partial(job.wait, _PROGRESS_INTERVAL), abandon_on_cancel=True)

        if status.ended:
            return {'result': status.data}

        progress, total = status.overall

        # MCP requires that the progress increases with each notification.
        if progress > reported:
            reported = progress
            await ctx.report_progress(progress, total, _progress_message(status))


def control_tools(context: ToolContext, /) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Return the tools that control jobs, using the state of `context`.'''
    state = context.state

    def find(job_id: str) -> Job:
        try:
            return state.jobs.get(job_id)
        except FRITException as error:
            raise ToolError(str(error)) from error

    async def job_status(job_id: str) -> dict[str, Any]:
        '''Return the state of a job started with manage, dat_generate, or dat_fixdat, and its summary once it has ended.

        state is running, cancelling, cancelled, failed, or done. done means that the job ended by itself, also if some
        files could not be read or written, so check errors and stopped in summary. reason says why the job was cancelled
        or failed: job-cancel, reload when the server reloaded its configuration, shutdown, or an error message. phase is
        scan, hash (only for dat_generate), write, or cache (for full pre-loading in manage). completed and total count
        files, ROMs, or DATs in the current phase. total is
        null during the scan. To complete a job that did not finish, call its tool again with the same arguments.

        stopped in summary is cancelled, worker-lost, or for manage also disk-full if the job ended early. The
        descriptions of dat_generate and dat_fixdat explain the rest of their summaries. In that of manage, skipped
        counts the files of source that were not used by reason, incomplete lists the games with missing files, and
        clashes lists the paths that several games needed for different data.
        cache_preloaded counts ROMs added to the cache and cache_reused counts those that reused results.
        Auxiliary file counts include auxiliary_written, auxiliary_replaced, auxiliary_present, auxiliary_not_attempted,
        and auxiliary_skipped.
        auxiliary_warnings says why those in the last one were left out. Only the last job is kept, and jobs are lost
        when the server stops.
        '''
        check_local_files(state, 'job_status')
        return {'result': find(job_id).status.data}

    async def job_cancel(job_id: str) -> dict[str, Any]:
        '''Stop a job started with manage, dat_generate, or dat_fixdat, returning at once.

        Its state is cancelling until it has stopped. Nothing has been written if the job is stopped during the scan.
        The writing of DATs by dat_generate and dat_fixdat cannot be stopped any more, and a ROM that is being hashed
        is finished first. For manage, the files that are finished are kept, the file being written is deleted, and
        the old files of a game that was being replaced are put back. An archive that is being created or a ROM that
        is being converted is finished first. Stopping in the cache phase keeps the completed writes. Call job_status
        to see when the job has stopped and to get the summary. A
        job that has ended is not changed.
        '''
        check_local_files(state, 'job_cancel')
        job = find(job_id)
        job.cancel('job-cancel')
        return {'result': job.status.data}

    return {'job_status': job_status, 'job_cancel': job_cancel}


__all__: Final = (
    'ScanProgress',
    'StepProgress',
    'check_databases',
    'check_local_files',
    'control_tools',
    'dat_sources',
    'job_result',
    'start_job',
    'uses_configured_dats',
)
