# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool state, worker processes, and dispatch of tool calls for the frit MCP server frontend.'''

import contextlib
import logging

from concurrent.futures import CancelledError, Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Any, cast
lazy import functools
lazy import multiprocessing
lazy import os
lazy import re

lazy from concurrent.futures.process import BrokenProcessPool
lazy from inspect import signature
lazy from logging.handlers import QueueListener
lazy from pathlib import Path
lazy from threading import Condition, Event, Thread

from frit.core.rom.hash import available_file_hashes
lazy from frit.config import load_plugin_modules
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from frit.frontend._common.workers import ForwardHandler, apply_core_settings, send_logs_to_queue
lazy from frit.frontend._common.write import StopReason
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._jobs import JobManager
lazy from ._worker import ROMCache
lazy from .submissions import TEMP_PREFIX, SubmissionStore
lazy from .tools import create_tools

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping
    from ctypes import c_byte
    from multiprocessing.queues import Queue
    from typing import Final, Self

    from frit.config import Config
    from frit.core.file.patch import PatchLimits

    from ._jobs import Job, JobSummary


#: Tools that are only available when local files are enabled.
LOCAL_ONLY_TOOLS: Final = frozenset({
    'cache_prune', 'container_cp', 'rom_fs_cp', 'config_get', 'config_set', 'config_setup', 'db_clean', 'db_update',
    'patch_auto_apply', 'patch_auto_list', 'rom_report', 'dat_report', 'lr_report', 'ra_report', 'manage', 'job_status', 'job_cancel',
    'dat_generate', 'dat_fixdat',
})

HASH_TOOL_NAMES: Final = frozendict({f'hash_{name}': name for name in available_file_hashes()})

#: The names of all tools the server provides, including those only available when local files are enabled.
TOOL_NAMES: Final = frozenset({
    *HASH_TOOL_NAMES,
    'cache_prune', 'cache_stat', 'config_dump', 'config_get', 'config_set', 'config_setup', 'container_cat',
    'container_convert', 'container_cp', 'container_create', 'container_format_detect', 'container_format_info',
    'container_format_list', 'container_info', 'container_ls', 'container_stat', 'container_verify', 'dat_cache',
    'dat_convert', 'dat_fixdat', 'dat_format_detect', 'dat_format_info', 'dat_format_list', 'dat_generate', 'dat_info',
    'dat_match', 'dat_report', 'db_clean', 'db_export', 'db_list', 'db_status', 'db_update', 'features', 'job_cancel', 'job_status',
    'lr_crc', 'lr_lookup', 'lr_report', 'manage', 'patch_apply', 'patch_auto_apply', 'patch_auto_list', 'patch_check',
    'patch_convert', 'patch_create', 'patch_format_detect', 'patch_format_info', 'patch_format_list', 'patch_info',
    'plugins', 'ra_hash', 'ra_lookup', 'ra_report', 'rom_convert', 'rom_format_detect', 'rom_format_info',
    'rom_format_list', 'rom_fs_cat', 'rom_fs_cp', 'rom_fs_list', 'rom_fs_stat', 'rom_info', 'rom_report', 'rom_verify',
})

# Messages about tool state keep the logger of the tools module, which logging configurations may name.
_LOGGER: Final = logging.getLogger('frit.frontend.mcp.tools')

#: The number of seconds between checks whether a job that waits for something else was cancelled.
_CANCEL_INTERVAL: Final = 0.1


@dataclass(frozen=True, kw_only=True, slots=True)
class _ToolSnapshot:
    '''Immutable snapshot of configuration values used by MCP tools.'''

    config: Config
    default_exclude_rom: tuple[str, ...]
    default_exclude_patch: tuple[str, ...]
    default_exclude_container: tuple[str, ...]
    default_exclude_dat: tuple[str, ...]
    default_hashes: tuple[str, ...]
    patch_limits: PatchLimits
    max_cat_size: int | None
    local_files: bool

    @classmethod
    def from_config(cls: type[_ToolSnapshot], config: Config) -> _ToolSnapshot:
        '''Build a _ToolSnapshot from `config`.'''
        mcp = config.mcp
        return cls(
            config=config,
            default_exclude_rom=config.exclude_formats.rom,
            default_exclude_patch=config.exclude_formats.patch,
            default_exclude_container=config.exclude_formats.container,
            default_exclude_dat=config.exclude_formats.dat,
            default_hashes=config.hashes,
            patch_limits=config.limits.patch.to_patch_limits(),
            max_cat_size=mcp.max_cat_size,
            local_files=mcp.local_files,
        )


class _RWLock:
    '''Writer-preferring reader-writer lock coordinating concurrent tool calls with live reloads.'''

    __slots__ = ('__cond', '__readers', '__writers_waiting', '__writing')

    def __init__(self: Self) -> None:
        self.__cond = Condition(Lock())
        self.__readers = 0
        self.__writers_waiting = 0
        self.__writing = False

    @contextlib.contextmanager
    def read(self: Self) -> Generator[None, None, None]:
        with self.__cond:
            self.__cond.wait_for(lambda: not self.__writing and self.__writers_waiting == 0)
            self.__readers += 1

        try:
            yield
        finally:
            with self.__cond:
                self.__readers -= 1

                if self.__readers == 0:
                    self.__cond.notify_all()

    @contextlib.contextmanager
    def write(self: Self) -> Generator[None, None, None]:
        with self.__cond:
            self.__writers_waiting += 1

            try:
                self.__cond.wait_for(lambda: not self.__writing and self.__readers == 0)
                self.__writing = True
            finally:
                self.__writers_waiting -= 1

        try:
            yield
        finally:
            with self.__cond:
                self.__writing = False
                self.__cond.notify_all()


class _CancellableExecutor(Executor):
    '''Submits tasks to another executor, and can cancel those that have not started yet.

       Tasks submitted after cancel() are cancelled at once. Shutting this
       executor down does not shut down the other one. Tasks are forgotten
       when they end, so that their results are not kept. All methods are
       safe for concurrent use from multiple threads.'''
    __slots__ = ('__cancelled', '__executor', '__futures', '__lock')

    def __init__(self: Self, executor: Executor) -> None:
        self.__executor = executor
        self.__futures: set[Future[Any]] = set()
        self.__cancelled = False
        self.__lock = Lock()

    def submit[**P, R](self: Self, fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> Future[R]:
        with self.__lock:
            cancelled = self.__cancelled

        if cancelled:
            future: Future[R] = Future()
            future.cancel()
            # Without this, concurrent.futures.wait() would wait for the task forever.
            future.set_running_or_notify_cancel()
            return future

        # The lock is not held here, as a broken process pool calls __forget() while it holds a lock that submit() needs.
        future = self.__executor.submit(fn, *args, **kwargs)

        with self.__lock:
            self.__futures.add(future)
            cancelled = self.__cancelled

        future.add_done_callback(self.__forget)

        if cancelled:
            future.cancel()

        return future

    def __forget(self: Self, future: Future[Any]) -> None:
        with self.__lock:
            self.__futures.discard(future)

    def cancel(self: Self) -> None:
        '''Cancel the submitted tasks that have not started, and every task submitted later.'''
        with self.__lock:
            self.__cancelled = True
            futures = tuple(self.__futures)

        for future in futures:
            future.cancel()

    def finish(self: Self) -> None:
        '''Cancel the tasks as cancel() does, and wait until those that were running have ended.'''
        self.cancel()

        with self.__lock:
            futures = tuple(self.__futures)

        wait(futures)


@dataclass(frozen=True, kw_only=True, slots=True)
class _WorkerPool:
    '''The worker processes, with what they share with this process.

       `cancel_flag` is a byte in shared memory that is not 0 while the
       running job is being cancelled. It is not a multiprocessing.Event,
       because a worker process that is killed while it uses the lock of
       one would block this process forever.'''
    executor: ProcessPoolExecutor
    listener: QueueListener
    log_queue: Queue[logging.LogRecord]
    cancel_flag: c_byte


class _JobCancelled:
    '''Function that returns whether a job was cancelled, also when it is sent to a worker process with a task.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def __call__(self: Self) -> bool:
        return self.__job.cancelled

    def __reduce__(self: Self) -> tuple[Callable[[], Callable[[], bool]], tuple[()]]:
        # Shared memory cannot be sent with a task, so the worker process uses the flag that it was started with.
        return _worker_cancelled_function, ()


class ToolState:
    '''Mutable state shared by MCP tool functions, supporting atomic live configuration updates.

       Complete tool calls run in a pool of worker processes, as many as
       `concurrency.worker_processes` gives, or in a worker thread of this
       process when `concurrency.workers` is 0. The pool is
       started when first needed and replaced on configuration updates.
       Each worker loads the configured plugins and applies the core settings.
       Log records of worker processes are handled in this process. `jobs`
       runs the jobs that outlive a tool call, which are started with
       start_job().'''

    __slots__ = (
        '__config',
        '__dats_done',
        '__dats_job',
        '__in_worker',
        '__pool',
        '__pool_lock',
        '__rwlock',
        'config_file',
        'jobs',
        'roms',
        'snapshot',
        'submissions',
    )

    def __init__(
        self: Self,
        config: Config,
        *,
        config_file: Path | None = None,
        in_worker: bool = False,
    ) -> None:
        self.__in_worker = in_worker
        self.config_file = config_file
        self.__rwlock = _RWLock()
        self.__pool_lock = Lock()
        self.__pool: _WorkerPool | None = None
        self.__dats_job: tuple[Thread, _CancellableExecutor] | None = None
        self.jobs = JobManager()
        self.__apply(config)

    def __apply(self: Self, config: Config) -> None:
        apply_core_settings(config)
        self.__config = config
        self.__dats_done = Event()
        self.__dats_done.set()
        self.snapshot = _ToolSnapshot.from_config(config)
        self.submissions = SubmissionStore.from_config(config)
        self.roms = ROMCache(self.submissions.max_entries)

    @property
    def workers(self: Self) -> int:
        '''The number of worker processes tool calls run their work in, or 0 if they run it on the calling thread.'''
        return 0 if self.__in_worker else self.__config.concurrency.worker_processes

    def read_lock(self: Self) -> contextlib.AbstractContextManager[None]:
        '''Acquire the shared reader lock for executing an MCP tool call.'''
        return self.__rwlock.read()

    def write_lock(self: Self) -> contextlib.AbstractContextManager[None]:
        '''Acquire the exclusive writer lock for applying a live configuration/plugin reload.'''
        return self.__rwlock.write()

    def update(self: Self, config: Config) -> None:
        '''Apply `config` to core settings, tool snapshots, the submission cache, and the worker processes.

           Stored submissions are kept, as they do not depend on the
           configuration, but ROMs are loaded again, as the formats they
           were loaded with may have changed. Caching the configured DATs is
           stopped, and the worker processes are stopped after the calls
           running in them finish, as described for close(), and new ones
           are started when they are next needed. This MUST be called while
           holding write_lock(), and no job may be running, as is the case
           in a block of `jobs.paused()` that was entered before.'''
        self.__stop_workers()
        self.__apply(config)

    def close(self: Self) -> None:
        '''Cancel the running job and wait for it, stop caching the configured DATs, and stop the worker processes.

           The worker processes stop once the calls running in them
           finish. DAT files whose caching has not started yet are skipped,
           and this waits for those whose caching has started. Worker
           processes are started again when next needed, but no more jobs
           can be started. Results for the ROM cache are written.'''
        self.jobs.close()
        self.__stop_workers()
        close_rom_caches()

    def __stop_workers(self: Self) -> None:
        '''Stop caching the configured DATs, and stop the worker processes once the calls running in them finish.'''
        job, self.__dats_job = self.__dats_job, None

        if job is not None:
            job[1].cancel()
            job[0].join()

        with self.__pool_lock:
            pool, self.__pool = self.__pool, None

        if pool is not None:
            self.__stop(pool, wait=True)

    @staticmethod
    def __stop_listener(listener: QueueListener, log_queue: Queue[logging.LogRecord]) -> None:
        listener.stop()
        log_queue.close()
        log_queue.join_thread()

    @classmethod
    def __stop(cls: type[Self], pool: _WorkerPool, *, wait: bool) -> None:
        pool.executor.shutdown(wait=wait, cancel_futures=not wait)
        cls.__stop_listener(pool.listener, pool.log_queue)

    def __workers(self: Self) -> _WorkerPool:
        '''Return the worker processes, starting them if needed.'''
        with self.__pool_lock:
            if self.__pool is None:
                context = multiprocessing.get_context()
                queue: Queue[logging.LogRecord] = context.Queue()
                cancel_flag = context.Value('b', 0, lock=False)
                listener = QueueListener(queue, ForwardHandler())
                listener.start()

                try:
                    executor = ProcessPoolExecutor(
                        max_workers=self.workers,
                        mp_context=context,
                        initializer=_initialize_worker,
                        initargs=(self.__config, queue, logging.getLogger().getEffectiveLevel(), self.config_file, cancel_flag),
                    )
                except BaseException:
                    self.__stop_listener(listener, queue)
                    raise

                self.__pool = _WorkerPool(executor=executor, listener=listener, log_queue=queue, cancel_flag=cancel_flag)

            return self.__pool

    def __discard(self: Self, executor: Executor) -> None:
        '''Stop a broken pool of worker processes without waiting, so that the next call starts a new one.'''
        with self.__pool_lock:
            pool = self.__pool

            if pool is None or pool.executor is not executor:
                return

            self.__pool = None

        self.__stop(pool, wait=False)

    def start_job(self: Self, function: Callable[[Job, Executor | None, Callable[[], bool]], JobSummary], /) -> Job:
        '''Start a job that calls `function` in a thread of this process, and return it.

           `function` is given the job, an executor that runs tasks in the
           worker processes, or None if `concurrency.workers` is 0, and a
           function that returns whether the job was cancelled, which can
           be sent with a task. Tasks that have not started when the job is
           cancelled are cancelled, and the job only ends once the others
           have. This MUST be called while holding
           read_lock(), so that the configuration does not change before
           the job is known. Raises JobError as JobManager.start() does.'''
        def run(job: Job) -> JobSummary:
            cancelled = _JobCancelled(job)

            if self.workers == 0:
                return function(job, None, cancelled)

            pool = self.__workers()
            executor = _CancellableExecutor(pool.executor)
            # An earlier job may have been cancelled. None of its tasks still use the flag, as it waited for them.
            pool.cancel_flag.value = 0

            def cancel() -> None:
                pool.cancel_flag.value = 1
                executor.cancel()

            job.on_cancel(cancel)

            try:
                summary = function(job, executor, cancelled)
            except BrokenProcessPool:
                self.__discard(pool.executor)
                raise
            finally:
                executor.finish()

            if summary.stopped is StopReason.WORKER_LOST:
                self.__discard(pool.executor)

            return summary

        return self.jobs.start(run)

    def start_caching_dats(self: Self) -> None:
        '''Start storing the DAT files at the configured `dats` path in the DAT disk cache in the background.

           dat_match calls using the configured path wait for it to finish
           with wait_for_dats(), so that they load the DATs from the cache,
           while other calls do not. A directory is processed in parallel by
           the worker processes, which are started for it, unless
           `concurrency.workers` is 0, in which case it is processed by a
           single thread of this process, as is a single DAT file. Nothing is
           done without a `dats` path, or when the DAT disk
           cache may not hold any entries. Failures are logged, as calls
           using the DATs report them again. This MUST NOT be called while
           tool calls run, such as by holding write_lock(), and MUST NOT be
           called again before close() or update().'''
        config = self.__config
        dats = config.dats

        if dats is None or config.cache.dat.disk_entries == 0:
            return

        if not dats.exists():
            _LOGGER.warning(f'Configured DAT path {dats} does not exist, so it was not cached')
            return

        pool = self.__workers().executor if self.workers and dats.is_dir() else None
        executor: Executor = pool if pool is not None else ThreadPoolExecutor(max_workers=1, thread_name_prefix='frit-dat-cache')
        cancellable = _CancellableExecutor(executor)
        done = self.__dats_done
        done.clear()
        thread = Thread(target=self.__cache_dats, args=(config, cancellable, executor, pool, done), name='frit-dat-cache', daemon=True)
        self.__dats_job = (thread, cancellable)
        thread.start()

    def wait_for_dats(self: Self, cancelled: Callable[[], bool] | None = None) -> None:
        '''Wait until caching the configured DATs, if started by start_caching_dats(), finishes or is stopped.

           If `cancelled` is given, this also returns when it returns True.'''
        if cancelled is None:
            self.__dats_done.wait()
            return

        while not self.__dats_done.wait(_CANCEL_INTERVAL) and not cancelled():
            pass

    def __cache_dats(
        self: Self,
        config: Config,
        cancellable: _CancellableExecutor,
        executor: Executor,
        pool: ProcessPoolExecutor | None,
        done: Event,
    ) -> None:
        '''Cache the configured DATs with `cancellable`, then shut down `executor` unless it is `pool`, and set `done`.'''
        from frit.core.dat.collection import populate_cache
        from frit.core.dat.diskcache import DiskCache
        from frit.core.dat.registry import DATABASE_REGISTRY

        dats = cast('Path', config.dats)
        _LOGGER.info(f'Caching the DAT files at {dats}')

        try:
            result = populate_cache(
                dats,
                DiskCache(config.cache.dat_path, max_entries=config.cache.dat.disk_entries),
                skip_formats=DATABASE_REGISTRY.normalize_excluded(config.exclude_formats.dat),
                skip_container_formats=CONTAINER_REGISTRY.normalize_excluded(config.exclude_formats.container),
                mem_entries=config.cache.dat.mem_entries,
                executor=cancellable,
            )
        except CancelledError:
            _LOGGER.info(f'Stopped caching the DAT files at {dats}')
        except BrokenProcessPool as e:
            # Only raised when the files were processed by the pool.
            self.__discard(cast('ProcessPoolExecutor', pool))
            _LOGGER.warning(f'A worker process stopped unexpectedly while caching the DAT files at {dats}: {e}')
        except Exception as e:
            _LOGGER.warning(f'Failed to cache the DAT files at {dats}: {e}')
        else:
            _LOGGER.info(f'Cached the DAT files at {dats}: {result.added} added, {result.updated} updated, {len(result.errors)} failed')
        finally:
            if executor is not pool:
                executor.shutdown(wait=True)

            done.set()

    def run_tool(self: Self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
        '''Dispatch one complete tool call to the process pool.'''
        pool = self.__workers().executor

        try:
            return pool.submit(_call_tool, name, args, kwargs).result()
        except BrokenProcessPool as e:
            self.__discard(pool)
            raise ToolError('A worker process stopped unexpectedly while handling the call') from e


_WORKER_TOOLS: dict[str, Callable[..., dict[str, Any]]] | None = None
_WORKER_CANCEL_FLAG: c_byte | None = None
_WORKER_TOOLS_LOCK: Final = Lock()


def _initialize_worker(
    config: Config,
    log_queue: Queue[logging.LogRecord],
    log_level: int,
    config_file: Path | None = None,
    cancel_flag: c_byte | None = None,
) -> None:
    '''Set up logging, plugins, and tool state once in each worker process.'''
    global _WORKER_CANCEL_FLAG, _WORKER_TOOLS

    send_logs_to_queue(log_queue, log_level)
    load_plugin_modules(config)
    tools = create_tools(config, state=ToolState(config, config_file=config_file, in_worker=True))

    with _WORKER_TOOLS_LOCK:
        _WORKER_TOOLS = tools
        _WORKER_CANCEL_FLAG = cancel_flag


def _worker_cancelled_function() -> Callable[[], bool]:
    '''Return the function that takes the place of a _JobCancelled in this worker process.'''
    with _WORKER_TOOLS_LOCK:
        flag = _WORKER_CANCEL_FLAG

    if flag is None:
        raise RuntimeError('The worker process was not initialized')

    return lambda: flag.value != 0


def _call_tool(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    '''Run a named tool using the state created by the worker initializer.'''
    with _WORKER_TOOLS_LOCK:
        tools = _WORKER_TOOLS

    if tools is None:
        raise RuntimeError('The worker process was not initialized')

    return tools[name](*args, **kwargs)


def _waits_for_dats(arguments: Mapping[str, Any], /) -> bool:
    '''Return whether a dat_match call with `arguments` matches against the configured databases.

    Such calls wait for the configured DAT files to be cached, while calls given a DAT or databases do not.
    '''
    return all(arguments.get(key) is None for key in ('dat_data', 'dat_filename', 'dat_path')) and not arguments.get('db_ids')


def _redact_submission_paths(message: str, directory: Path) -> str:
    '''Use submitted filenames in client errors and hide private cache paths.'''
    for root in dict.fromkeys((str(directory.absolute()), str(directory))):
        for path, sep in ((root, os.sep), (root.replace('\\', '\\\\'), os.sep.replace('\\', '\\\\'))):
            separator = re.escape(sep)
            entry = rf'{separator}(?:[0-9a-f]{{64}}|{re.escape(TEMP_PREFIX)}[0-9a-f]{{32}}){separator}'
            matcher = rf'{re.escape(path)}(?P<entry>{entry})?'
            message = re.sub(matcher, lambda match: '' if match['entry'] else '<submission cache>', message)
    return message


def wrap_tool(state: ToolState, name: str, fn: Callable[..., dict[str, Any]], /) -> Callable[..., dict[str, Any]]:
    '''Wrap the tool `fn` named `name` so that calls are checked and run as configured for `state`.

    Calls hold the read lock of the state, so that a configuration reload waits for them. Tools requiring local files
    are refused when they are disabled. Without workers, the tool runs in the calling thread, and the errors that
    tools report are raised as ToolError. Otherwise the call runs in a worker process, where the tool is looked up
    by name in the tools created by the worker initializer.
    '''
    dat_match_signature = signature(fn) if name == 'dat_match' else None

    @functools.wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        with state.read_lock():
            if name in LOCAL_ONLY_TOOLS and not state.snapshot.local_files:
                raise ToolError(f'{name} requires mcp.local-files')
            inline = state.workers == 0
            try:
                if inline:
                    return fn(*args, **kwargs)

                if dat_match_signature is not None and _waits_for_dats(dat_match_signature.bind(*args, **kwargs).arguments):
                    # Wait before taking a worker so that DAT cache jobs can use the same pool.
                    state.wait_for_dats()

                return state.run_tool(name, args, kwargs)
            except (ToolError, FRITException, OSError, ValueError, KeyError, NotImplementedError) as error:
                detail = str(error)
                message = _redact_submission_paths(detail, state.submissions.directory)
                if message == detail and (isinstance(error, ToolError) or not inline):
                    raise
                raise ToolError(message) from error

    return wrapped


__all__ = ('LOCAL_ONLY_TOOLS', 'ToolState', 'wrap_tool')
