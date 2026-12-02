# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool implementations for the frit MCP server frontend.'''

import contextlib
import logging

from concurrent.futures import CancelledError, Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast
lazy import base64
lazy import errno
lazy import functools
lazy import multiprocessing
lazy import ntpath
lazy import os
lazy import stat

lazy from concurrent.futures.process import BrokenProcessPool
lazy from inspect import signature
lazy from logging.handlers import QueueListener
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory
lazy from threading import Condition, Event, Thread

lazy from frit.config import MCPConfig, load_plugin_modules
lazy from frit.config.features import feature_report
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.node import Archive, WritableContainer
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import apply_hash_selection
lazy from frit.core.threads import map_parallel
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import copy_file_data, publish_new_output
lazy from frit.frontend._common.container import File as ContainerFile, UnsupportedContainerError, container_tree, resolve_entry
lazy from frit.frontend._common.workers import ForwardHandler, apply_core_settings, send_logs_to_queue
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from . import _worker
lazy from ._worker import ROMCache
lazy from .submissions import SubmissionStore

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from multiprocessing.queues import Queue
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.diskcache import DiskCache
    from frit.core.dat.plugin import DatabasePlugin
    from frit.core.file.patch import CreatablePatch, Patch, PatchLimits
    from frit.core.rom.base import ROM
    from frit.core.rom.fs.access import Node as ROMFSEntry
    from frit.core.types.file import ROBinaryFile, RWBinaryFile
    from frit.core.types.format import AutodetectionRegistry, LiteAutodetectionRegistry
    from frit.frontend._common.container import Directory as ContainerDirectory, Entry as ContainerEntry

    from ._worker import ROMOptions

LOCAL_ONLY_TOOLS: Final = frozenset({
    'cache_prune', 'container_cp', 'rom_fs_cp', 'config_setup', 'db_clean', 'db_update', 'patch_auto_apply', 'patch_auto_list',
    'rom_report', 'dat_report', 'lr_report', 'ra_report',
})

_LOGGER: Final = logging.getLogger(__name__)

#: A format registry whose excluded format IDs can be normalized.
type _ExclusionRegistry = AutodetectionRegistry[Any, Any] | LiteAutodetectionRegistry[Any]


def _excluded(registry: _ExclusionRegistry, ids: list[str] | None, default: tuple[str, ...]) -> tuple[str, ...]:
    '''Return the format IDs to exclude, given by a tool call or else taken from the configuration, normalized by the registry.

    Normalizing loads the plugins providing formats for the registry, and logs a warning for and drops unknown IDs.
    '''
    return registry.normalize_excluded(default if ids is None else ids)


class SubmittedPatch(TypedDict, total=False):
    '''One patch submitted to rom_verify.'''

    data: str
    filename: str
    file_path: str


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
        mcp = MCPConfig() if config.mcp is None else config.mcp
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
       executor down does not shut down the other one. All methods are
       safe for concurrent use from multiple threads.'''
    __slots__ = ('__cancelled', '__executor', '__futures', '__lock')

    def __init__(self: Self, executor: Executor) -> None:
        self.__executor = executor
        self.__futures: list[Future[Any]] = []
        self.__cancelled = False
        self.__lock = Lock()

    def submit[**P, R](self: Self, fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> Future[R]:
        with self.__lock:
            if self.__cancelled:
                future: Future[R] = Future()
                future.cancel()
                return future

            future = self.__executor.submit(fn, *args, **kwargs)
            self.__futures.append(future)
            return future

    def cancel(self: Self) -> None:
        '''Cancel the submitted tasks that have not started, and every task submitted later.'''
        with self.__lock:
            self.__cancelled = True
            futures = tuple(self.__futures)

        for future in futures:
            future.cancel()


class ToolState:
    '''Mutable state shared by MCP tool functions, supporting atomic live configuration updates.

       Complete tool calls run in a pool of `concurrency.workers` worker
       processes, or on the calling thread when it is 0. The pool is
       started when first needed and replaced on configuration updates.
       Each worker loads the configured plugins and applies the core settings.
       Log records of worker processes are handled in this process.'''

    __slots__ = (
        '__config',
        '__dats_done',
        '__dats_job',
        '__listener',
        '__in_worker',
        '__pool',
        '__pool_lock',
        '__rwlock',
        'roms',
        'snapshot',
        'submissions',
    )

    def __init__(self: Self, config: Config, *, in_worker: bool = False) -> None:
        self.__in_worker = in_worker
        self.__rwlock = _RWLock()
        self.__pool_lock = Lock()
        self.__pool: ProcessPoolExecutor | None = None
        self.__listener: tuple[QueueListener, Queue[logging.LogRecord]] | None = None
        self.__dats_job: tuple[Thread, _CancellableExecutor] | None = None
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
           holding write_lock().'''
        self.close()
        self.__apply(config)

    def close(self: Self) -> None:
        '''Stop caching the configured DATs, and stop the worker processes once the calls running in them finish.

           DAT files whose caching has not started yet are skipped, and this
           waits for those whose caching has started. Worker processes are
           started again when next needed.'''
        job, self.__dats_job = self.__dats_job, None

        if job is not None:
            job[1].cancel()
            job[0].join()

        with self.__pool_lock:
            pool, self.__pool = self.__pool, None
            listener, self.__listener = self.__listener, None

        self.__stop(pool, listener, wait=True)

    @staticmethod
    def __stop(
        pool: ProcessPoolExecutor | None,
        listener: tuple[QueueListener, Queue[logging.LogRecord]] | None,
        *,
        wait: bool,
    ) -> None:
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=not wait)

        if listener is not None:
            listener[0].stop()
            listener[1].close()
            listener[1].join_thread()

    def __executor(self: Self) -> ProcessPoolExecutor:
        '''Return the pool of worker processes, creating it if needed.'''
        with self.__pool_lock:
            if self.__pool is None:
                context = multiprocessing.get_context()
                queue: Queue[logging.LogRecord] = context.Queue()
                listener = QueueListener(queue, ForwardHandler())
                listener.start()

                try:
                    self.__pool = ProcessPoolExecutor(
                        max_workers=self.workers,
                        mp_context=context,
                        initializer=_initialize_worker,
                        initargs=(self.__config, queue, logging.getLogger().getEffectiveLevel()),
                    )
                except BaseException:
                    self.__stop(None, (listener, queue), wait=False)
                    raise

                self.__listener = (listener, queue)

            return self.__pool

    def __discard(self: Self, pool: ProcessPoolExecutor) -> None:
        '''Stop a broken pool of worker processes without waiting, so that the next call starts a new one.'''
        with self.__pool_lock:
            if self.__pool is not pool:
                return

            self.__pool = None
            listener, self.__listener = self.__listener, None

        self.__stop(pool, listener, wait=False)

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

        pool = self.__executor() if self.workers and dats.is_dir() else None
        executor: Executor = pool if pool is not None else ThreadPoolExecutor(max_workers=1, thread_name_prefix='frit-dat-cache')
        cancellable = _CancellableExecutor(executor)
        done = self.__dats_done
        done.clear()
        thread = Thread(target=self.__cache_dats, args=(config, cancellable, executor, pool, done), name='frit-dat-cache', daemon=True)
        self.__dats_job = (thread, cancellable)
        thread.start()

    def wait_for_dats(self: Self) -> None:
        '''Wait until caching the configured DATs, if started by start_caching_dats(), finishes or is stopped.'''
        self.__dats_done.wait()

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
        pool = self.__executor()

        try:
            return pool.submit(_call_tool, name, args, kwargs).result()
        except BrokenProcessPool as e:
            self.__discard(pool)
            raise ToolError('A worker process stopped unexpectedly while handling the call') from e


_WORKER_TOOLS: dict[str, Callable[..., dict[str, Any]]] | None = None
_WORKER_TOOLS_LOCK: Final = Lock()


def _initialize_worker(config: Config, log_queue: Queue[logging.LogRecord], log_level: int) -> None:
    '''Set up logging, plugins, and tool state once in each worker process.'''
    global _WORKER_TOOLS

    send_logs_to_queue(log_queue, log_level)
    load_plugin_modules(config)
    tools = create_tools(config, state=ToolState(config, in_worker=True))

    with _WORKER_TOOLS_LOCK:
        _WORKER_TOOLS = tools


def _call_tool(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
    '''Run a named tool using the state created by the worker initializer.'''
    with _WORKER_TOOLS_LOCK:
        tools = _WORKER_TOOLS

    if tools is None:
        raise RuntimeError('The worker process was not initialized')

    return tools[name](*args, **kwargs)


def _database(db_id: str) -> DatabasePlugin[Any]:
    '''Return the loaded plugin of a database, raising ToolError if there is none.'''
    from frit.core.dat.plugin import database_plugin

    try:
        return database_plugin(db_id)
    except FRITException as error:
        raise ToolError(str(error)) from error


def _database_collection(db_id: str) -> DatabaseCollection:
    '''Return the parsed collection of a database, parsing its files first if they changed, or raise ToolError.

    If none of the changed files can be parsed, the previously parsed data is used, and a warning is logged, as it is when
    some files could not be parsed and the parsed data is incomplete.
    '''
    from frit.core.dat.plugin import DatabaseParseError

    plugin = _database(db_id)

    try:
        if not plugin.fetched and not plugin.populated:
            if not plugin.DB_INFO.fetchable:
                raise ToolError(f'No local copy of the {db_id} database was found on the server; it cannot be fetched.')

            raise ToolError(f'The {db_id} database has not been fetched. Fetch it with the db_update tool.')

        failure: DatabaseParseError | None = None

        if plugin.needs_update:
            try:
                plugin.populate()
            except DatabaseParseError as error:
                failure = error

        collection = plugin.collection
        incomplete = plugin.incomplete
        failed = len(plugin.parse_errors)
    except (FRITException, OSError, ValueError) as error:
        raise ToolError(f'Could not load the {db_id} database: {error}') from error

    if collection is None:
        detail = '' if failure is None else f' ({failure})'
        raise ToolError(f'The {db_id} database could not be parsed{detail}. Update it with the db_update tool.')

    if failure is not None:
        _LOGGER.warning(f'None of the changed files of the {db_id} database could be parsed, so the previously parsed data is used: {failure}')

    if incomplete:
        _LOGGER.warning(
            f'The parsed data of the {db_id} database is incomplete, as {failed} of its files could not be parsed; '
            'update it with the db_update tool to parse them again.',
        )

    return collection


def _for_databases(db_id: str | list[str], function: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    '''Return the result of `function` for one database ID, or the results for a list of IDs, run in parallel.

    The results for a list are keyed by database ID, and each database that fails has an error message instead.
    '''
    if isinstance(db_id, str):
        return function(db_id)

    ids = tuple(dict.fromkeys(db_id))

    if not ids:
        raise ToolError('db_id must hold at least one database ID')

    def call(each: str) -> object:
        try:
            return function(each)['result']
        except (ToolError, FRITException, OSError, ValueError) as error:
            return {'error': str(error)}

    return {'result': dict(zip(ids, map_parallel(call, ids, name='frit-db'), strict=True))}


def _database_collections(db_ids: list[str]) -> tuple[DatabaseCollection, ...]:
    '''Return the parsed collections of the databases with the given IDs, loaded in parallel, or raise ToolError.'''
    return map_parallel(_database_collection, dict.fromkeys(db_ids), name='frit-db')


def create_tools(config: Config, *, state: ToolState | None = None) -> dict[str, Callable[..., dict[str, Any]]]:
    '''Create all MCP tool functions configured with the provided Config.'''
    state = ToolState(config) if state is None else state

    @contextlib.contextmanager
    def submitted_file(
        data: str | None, filename: str | None, file_path: str | None, files: dict[str, str] | None = None,
    ) -> Generator[tuple[Path, str], None, None]:
        '''Open a server-local path or keep a Base64 submission cached for the duration of the call.

        files maps the filenames of a set of files submitted together to their Base64 data, with filename naming the
        primary file of the set, which is the one provided.
        '''
        if files is not None:
            if data is not None or file_path is not None:
                raise ToolError('files cannot be given together with data or file_path')
            if filename is None:
                raise ToolError('Specify filename to name the primary file of files')

            with state.submissions.files(filename, files) as stored:
                yield stored, filename

            return

        if file_path is None:
            if data is None or filename is None:
                raise ToolError('Specify both data and filename, or specify file_path')

            with state.submissions.file(data, filename) as stored:
                yield stored, filename

            return

        if not state.snapshot.local_files:
            raise ToolError('Local file submissions are disabled by mcp.local_files')
        if data is not None or filename is not None:
            raise ToolError('file_path cannot be given together with data or filename')
        if not file_path.strip():
            raise ToolError('file_path must be nonempty')

        try:
            local = local_path(file_path)
            mode = local.stat().st_mode
        except (OSError, ValueError) as e:
            raise ToolError(f'Cannot access local file {file_path}: {e}') from e

        if not stat.S_ISREG(mode):
            raise ToolError(f'Local path {file_path} must identify a regular file')

        yield local, local.name

    def local_path(value: str) -> Path:
        if not state.snapshot.local_files:
            raise ToolError('Local file access is disabled by mcp.local_files')
        if not value.strip():
            raise ToolError('A local path must be nonempty')
        return Path(value).absolute()

    @contextlib.contextmanager
    def output_file(output_path: str | None, filename: str = 'output') -> Generator[Path, None, None]:
        destination = None if output_path is None else local_path(output_path)
        if destination is not None and os.path.lexists(destination):
            raise FileExistsError(f'Output already exists: {destination}')
        parent = None if destination is None else destination.parent
        with TemporaryDirectory(prefix='.frit-', dir=parent) as directory:
            output = Path(directory) / (filename if destination is None else destination.name)
            yield output
            if destination is not None:
                try:
                    os.link(output, destination)
                except OSError as error:
                    if error.errno not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM):
                        raise
                    with destination.open('xb'):
                        pass
                    try:
                        os.replace(output, destination)
                    except OSError:
                        destination.unlink()
                        raise

    @contextlib.contextmanager
    def output_files(output_path: str | None, filename: str = 'output') -> Generator[Path, None, None]:
        '''Like output_file(), but for outputs made of several files written next to the yielded path.

        The files are named after the yielded path, which is the primary file, as converters name them. Every file is
        published, the primary file last, so that its appearance means the set is complete. If any of them exists
        already, or publishing fails, nothing is left at the destination.
        '''
        destination = None if output_path is None else local_path(output_path)
        if destination is not None and os.path.lexists(destination):
            raise FileExistsError(f'Output already exists: {destination}')
        parent = None if destination is None else destination.parent
        with TemporaryDirectory(prefix='.frit-', dir=parent) as directory:
            output = Path(directory) / (filename if destination is None else destination.name)
            yield output
            if destination is not None:
                files = output_set(output)
                targets = [destination.parent / each.name for each in files]
                for target in targets:
                    if os.path.lexists(target):
                        raise FileExistsError(f'Output already exists: {target}')
                published: list[Path] = []
                try:
                    for each, target in zip(files, targets, strict=True):
                        publish_new_output(each, target)
                        published.append(target)
                except BaseException:
                    for target in published:
                        target.unlink(missing_ok=True)
                    raise

    def output_set(output: Path) -> list[Path]:
        '''Return the regular files written to the directory of output by output_files(), with output itself last.'''
        companions = sorted(
            each for each in output.parent.iterdir() if each != output and stat.S_ISREG(each.lstat().st_mode)
        )
        return [*companions, output]

    def files_result(output: Path, output_path: str | None) -> dict[str, Any]:
        '''Report an output written by output_files() as file_result() does, listing every file when there are several.

        With no output_path, several files are returned as a mapping of filenames to Base64 data, together with the
        name of the primary file, and mcp.max-cat-size limits their total size.
        '''
        files = output_set(output)
        if len(files) == 1:
            return file_result(output, output_path)
        if output_path is not None:
            parent = Path(output_path).parent
            result = file_result(output, output_path)
            result['result']['files'] = [{'path': str(parent / each.name), 'size': each.stat().st_size} for each in files]
            return result
        if (limit := state.snapshot.max_cat_size) is not None and sum(each.stat().st_size for each in files) > limit:
            raise ToolError('Binary output exceeds mcp.max-cat-size')
        return {'result': {
            'primary': output.name,
            'files': {each.name: base64.b64encode(each.read_bytes()).decode('ascii') for each in files},
        }}

    def file_result(output: Path, output_path: str | None) -> dict[str, Any]:
        if output_path is not None:
            return {'result': {'path': output_path, 'size': output.stat().st_size}}
        with output.open('rb') as stream:
            limit = state.snapshot.max_cat_size
            data = stream.read() if limit is None else stream.read(limit + 1)
        return binary_result(data)

    def binary_result(data: bytes) -> dict[str, Any]:
        if (limit := state.snapshot.max_cat_size) is not None and len(data) > limit:
            raise ToolError('Binary output exceeds mcp.max-cat-size')
        return {'result': base64.b64encode(data).decode('ascii')}

    def dat_disk_cache() -> DiskCache:
        from frit.core.dat.diskcache import DiskCache

        cache = state.snapshot.config.cache
        return DiskCache(cache.dat_path, max_entries=cache.dat.disk_entries)

    def cache_stat() -> dict[str, Any]:
        '''Report each cache's path, number of entries, and apparent size in bytes.'''
        cache = dat_disk_cache()
        stats = cache.stat()
        return {'result': {'dat': {'path': str(cache.directory), 'entries': stats.entries, 'size': stats.size}}}

    def cache_prune() -> dict[str, Any]:
        '''Remove stale and excess cache entries. Return the number removed and bytes freed.'''
        result = dat_disk_cache().prune()
        return {'result': {'removed': result.removed, 'freed': result.freed}}

    def db_clean(db_id: str | list[str], parsed: bool = False) -> dict[str, Any]:
        '''Remove downloaded DATs for a managed database. Set parsed to also remove its parsed data.

        db_id may be a list of database IDs, which are cleaned in parallel; the results are then keyed by database ID,
        with an error message for each database that failed.
        '''
        def clean_one(each: str) -> dict[str, Any]:
            _database(each).clean(parsed=parsed)
            return {'result': {'database': each, 'parsed': parsed}}

        return _for_databases(db_id, clean_one)

    def db_status(db_id: str | list[str]) -> dict[str, Any]:
        '''Report a managed database's status, paths, and on-disk sizes in bytes.

        db_id may be a list of database IDs, which are reported on in parallel; the results are then keyed by database
        ID, with an error message for each database that failed.
        '''
        def status_one(each: str) -> dict[str, Any]:
            report = _database(each).status(paths=True)
            for key, size_key in (('fetch_path', 'dat_size'), ('parsed_path', 'parsed_size')):
                if isinstance(path := report.get(key), str):
                    total = 0
                    for entry in Path(path).rglob('*'):
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if stat.S_ISREG(info.st_mode):
                            total += info.st_size
                    report[size_key] = total
            return {'result': report}

        return _for_databases(db_id, status_one)

    def patch_exclusions(exclusions: list[str] | None) -> tuple[str, ...]:
        return _excluded(PATCH_REGISTRY, exclusions, state.snapshot.default_exclude_patch)

    def container_exclusions(exclusions: list[str] | None) -> tuple[str, ...]:
        return _excluded(CONTAINER_REGISTRY, exclusions, state.snapshot.default_exclude_container)

    @contextlib.contextmanager
    def open_patch(
        data: str | None, filename: str | None, file_path: str | None, format: str | None, exclusions: list[str] | None,
    ) -> Generator[Patch, None, None]:
        with submitted_file(data, filename, file_path) as (path, name):
            patch = _worker._load_patch(path, name, format, patch_exclusions(exclusions), state.snapshot.patch_limits)
            with contextlib.closing(patch):
                yield patch

    def patch_check(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Verify the input against the patch. Supply each file as a local path or Base64 data and filename.'''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            source.open('rb') as stream,
        ):
            return {'result': patch.verify(cast('ROBinaryFile', stream))}

    def patch_apply(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Apply a patch. Supply each file as a local path or Base64 data and filename.

        Return Base64 output up to mcp.max-cat-size, or write to a new server-local output_path.
        '''
        with (
            output_file(output_path) as output,
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            source.open('rb') as stream,
        ):
            with output.open('w+b') as target:
                patch.apply(cast('ROBinaryFile', stream), cast('RWBinaryFile', target))
            return file_result(output, output_path)

    def patch_writer(output_format: str) -> type[CreatablePatch]:
        from frit.core.file.patch import CreatablePatch

        cls = PATCH_REGISTRY[output_format]
        if not issubclass(cls, CreatablePatch):
            raise ToolError(f'{output_format} does not support patch creation')
        return cls

    def patch_create(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        target_data: str | None = None, target_filename: str | None = None, target_path: str | None = None,
        flags: dict[str, bool | int] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Create a patch from an original and modified file, each submitted by path or by Base64 data and filename.

        Return Base64 output or write to a new server-local output_path. flags maps generation option names to values.
        '''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            submitted_file(target_data, target_filename, target_path) as (target, _),
            source.open('rb') as original,
            target.open('rb') as modified,
            output_file(output_path) as output,
        ):
            cls = patch_writer(output_format)
            output.write_bytes(cls.generate(cast('ROBinaryFile', original), cast('ROBinaryFile', modified), cls.check_flags(flags or {})))
            return file_result(output, output_path)

    def patch_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None,
        flags: dict[str, bool | int] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Convert a patch using its original input file. Supply each by path or by Base64 data and filename.

        Return Base64 output or write to a new server-local output_path.
        '''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            source.open('rb') as stream,
            output_file(output_path) as output,
            patch.with_source(cast('ROBinaryFile', stream)) as attached,
        ):
            cls = patch_writer(output_format)
            output.write_bytes(cls.convert(attached, cls.check_flags(flags or {})))
            return file_result(output, output_path)

    def patch_auto_list(
        file_path: str, exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''List automatically discovered patches for a local file in application order.'''
        from frit.core.file.patch import get_autopatches

        with submitted_file(None, None, file_path) as (path, _):
            patches = get_autopatches(path, patch_exclusions(exclude_patch_formats),
                                      skip_container_formats=container_exclusions(exclude_container_formats))
            return {'result': list(map(str, patches))}

    def patch_auto_apply(
        file_path: str, output_path: str, exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Apply automatically discovered patches to a local file and write to a new local output_path.'''
        from frit.core.file.patch import apply_autopatches

        with output_file(output_path) as output, submitted_file(None, None, file_path) as (path, _), path.open('rb') as stream:
            patches, result = apply_autopatches(
                path, cast('ROBinaryFile', stream), SpooledCompressedTempFile, patch_exclusions(exclude_patch_formats),
                skip_container_formats=container_exclusions(exclude_container_formats), limits=state.snapshot.patch_limits,
            )
            if not patches:
                raise ToolError('No automatic patches could be applied')
            with contextlib.ExitStack() as stack:
                stack.callback(result.close)
                for patch in patches:
                    stack.callback(patch.close)
                with output.open('wb') as target:
                    copy_file_data(result, target)
            return file_result(output, output_path)

    @contextlib.contextmanager
    def submitted_source(
        data: str | None, filename: str | None, file_path: str | None, files: dict[str, str] | None = None,
    ) -> Generator[tuple[Path, str], None, None]:
        if file_path is not None and data is None and filename is None and files is None:
            path = local_path(file_path)
            if path.is_dir():
                yield path, path.name
                return
        with submitted_file(data, filename, file_path, files) as source:
            yield source

    def container_writer(format: str, flags: dict[str, str | int | bool] | None) -> type[WritableContainer]:
        cls = CONTAINER_REGISTRY[format]
        if not issubclass(cls, WritableContainer):
            raise ToolError(f'{format} is not writable')
        cls.check_flags(flags or {})
        return cls

    def container_create(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        flags: dict[str, str | int | bool] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Create a container from a Base64 file submission or a local file or directory.

        Provide filename with data. Return Base64 or write to a new local output_path.
        flags maps creation option names to values.
        '''
        cls = container_writer(output_format, flags)
        with submitted_source(data, filename, file_path) as (source, _), output_file(output_path) as output:
            cls.create(source, output, flags or {})
            return file_result(output, output_path)

    def container_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        format: str | None = None, exclude_container_formats: list[str] | None = None,
        flags: dict[str, str | int | bool] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Convert a container submitted by local path or Base64 data and filename. Return Base64 or write output_path.'''
        cls = container_writer(output_format, flags)
        with submitted_file(data, filename, file_path) as (source, name), output_file(output_path) as output:
            container = _worker._load_container(source, name, format, container_exclusions(exclude_container_formats))
            container.convert(cls, output, flags or {})
            return file_result(output, output_path)

    @contextlib.contextmanager
    def open_container(
        data: str | None, filename: str | None, file_path: str | None, format: str | None,
        exclude_container_formats: list[str] | None,
    ) -> Generator[ContainerDirectory, None, None]:
        with submitted_file(data, filename, file_path) as (source, name):
            container = _worker._load_container(source, name, format, container_exclusions(exclude_container_formats))
            try:
                root = container_tree(container)
            except UnsupportedContainerError as error:
                raise ToolError(str(error)) from error
            yield root

    def container_ls(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str = '/', format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''List entries at a POSIX path inside a container, submitted by local path or Base64 data and filename.'''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            entries = sorted(entry.items()) if isinstance(entry, dict) else [(name, entry)]
            return {'result': [{'name': key, 'type': 'directory' if isinstance(value, dict) else 'file'} for key, value in entries]}

    def container_stat(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str = '/', format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Report the type and uncompressed size of an entry in a locally submitted or Base64-encoded container.'''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            return {'result': {'name': name, 'type': 'directory' if isinstance(entry, dict) else 'file',
                               'size': None if isinstance(entry, dict) else entry.size()}}

    def container_cat(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str, format: str | None = None, exclude_container_formats: list[str] | None = None,
        offset: int = 0, length: int | None = None,
    ) -> dict[str, Any]:
        '''Read a file inside a container as Base64. Submit a local path or Base64 data and filename.

        offset and length select a byte range. Binary output is capped by mcp.max-cat-size.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            _, entry = resolve_entry(root, path)
            if isinstance(entry, dict):
                raise IsADirectoryError(path)
            limit = state.snapshot.max_cat_size
            count = length if limit is None else min(length if length is not None else limit + 1, limit + 1)
            with entry.opener() as stream:
                remaining = offset
                while remaining and (chunk := stream.read(min(remaining, 1024 * 1024))):
                    remaining -= len(chunk)
                return binary_result(stream.read() if count is None else stream.read(count))

    def copy_name(name: str) -> str:
        if name in ('', '.', '..') or Path(name).name != name or '\0' in name or (os.name == 'nt' and ntpath.isreserved(name)):
            raise ToolError(f'Unsafe entry name: {name!r}')
        return name

    def copy_destination(destination: str, name: str) -> Path:
        target = local_path(destination)
        if target.is_symlink() or target.is_junction():
            raise ToolError(f'Output is a link: {target}')
        return target / copy_name(name) if target.is_dir() and name != '/' else target

    def copy_tree(target: Path, tree: ContainerEntry) -> None:
        plan: dict[Path, ContainerEntry] = {}

        def visit(target: Path, tree: ContainerEntry) -> None:
            if target.is_symlink() or target.is_junction() or target in plan:
                raise ToolError(f'Unsafe output path: {target}')
            if target.exists() and (not isinstance(tree, dict) or not target.is_dir()):
                raise FileExistsError(f'Output already exists: {target}')
            plan[target] = tree
            if isinstance(tree, dict):
                for name, child in tree.items():
                    visit(target / copy_name(name), child)

        visit(target, tree)
        target.parent.mkdir(parents=True, exist_ok=True)
        for path, entry in plan.items():
            if isinstance(entry, dict):
                path.mkdir(exist_ok=True)
            else:
                with output_file(str(path)) as temporary, entry.opener() as source, temporary.open('wb') as output:
                    copy_file_data(source, output)

    def container_cp(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        path: str, destination: str, format: str | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy a container file or directory tree to a server-local destination. Requires local file access.

        Submit the container by local path or Base64 data and filename. Existing files are never overwritten.
        '''
        with open_container(data, filename, file_path, format, exclude_container_formats) as root:
            name, entry = resolve_entry(root, path)
            target = copy_destination(destination, name)
            copy_tree(target, entry)
            return {'result': {'path': str(target)}}

    def rom_fs_cp(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        files: dict[str, str] | None = None,
        path: str, destination: str, format: str | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy a ROM filesystem file or directory tree to a server-local destination. Requires local file access.

        Submit the ROM by local path or Base64 data and filename. Symlinks are copied as text containing their targets.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        from io import BytesIO

        from frit.core.rom.base import ROMFSDir, ROMFSFile
        from frit.core.rom.fs.access import resolve_path, symlink_target

        def tree(entry: ROMFSEntry) -> ContainerEntry:
            if (link := symlink_target(entry)) is not None:
                return ContainerFile(opener=lambda: BytesIO(link.encode('utf-8', 'surrogateescape')))
            if isinstance(entry, ROMFSFile):
                return ContainerFile(opener=lambda: _worker.rom_file_reader(entry))
            children = entry.children if isinstance(entry, ROMFSDir) else entry
            return {name: tree(child) for name, child in children.items()}

        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        with submitted_file(data, filename, file_path, files) as (source, name), _worker._rom(state.roms, source, name, options) as rom:
            entry_name, entry = resolve_path(rom, path, follow=False)
            target = copy_destination(destination, entry_name)
            copy_tree(target, tree(entry))
            return {'result': {'path': str(target)}}

    def rom_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        files: dict[str, str] | None = None,
        format: str | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None, output_path: str | None = None,
        patches: list[SubmittedPatch] | None = None, patch_format: str | None = None, exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Convert a ROM to output_format. Submit by local path or Base64 data and filename.

        Each optional patch is an object with file_path or Base64 data and filename. Patches are applied in order.
        Return Base64 or write to a new server-local output_path. Automatic patch discovery is disabled.
        Formats made of several files, such as CUE sheets with their track files, return a mapping of filenames to
        Base64 data in files, with the name of the primary file in primary, in place of Base64 data. With output_path,
        the other files are written next to it under names derived from it, and all files are listed in files; existing
        files are never overwritten, and no file is written unless all are.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        from frit.core.types.format import CompoundFormat

        cls = FORMAT_REGISTRY[output_format]
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        with contextlib.ExitStack() as stack:
            source, name = stack.enter_context(submitted_source(data, filename, file_path, files))
            if patches:
                loaded = tuple(
                    stack.enter_context(open_patch(
                        patch.get('data'), patch.get('filename'), patch.get('file_path'), patch_format, exclude_patch_formats,
                    ))
                    for patch in patches
                )
                rom = _worker._load_rom(source, name, options, loaded, state.snapshot.patch_limits)
            else:
                rom = stack.enter_context(_worker._rom(state.roms, source, name, options))
            if isinstance(cls, CompoundFormat) or cls.META.converter is None or rom.META.id not in cls.META.converter.formats:
                raise ToolError(f'Conversion from {rom.META.id} to {output_format} is not supported')
            output_name = 'output' + min(cls.META.file_extensions, default='')
            with output_files(output_path, output_name) as output:
                if cls.convert(rom, output) is NotImplemented:
                    raise ToolError(f'Conversion from {rom.META.id} to {output_format} is not supported')
                result = files_result(output, output_path)
            return result

    def dat_cache(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        formats: list[str] | None = None, exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None, recursive: bool = True, strict: bool = False, force: bool = False,
    ) -> dict[str, Any]:
        '''Populate the DAT disk cache from a local file or directory, or Base64 data and filename.

        With no source, use the configured DAT path. Returns counts and parse errors.
        '''
        from frit.core.dat.collection import populate_cache
        from frit.core.dat.registry import DATABASE_REGISTRY

        cfg = state.snapshot.config
        with contextlib.ExitStack() as stack:
            if all(value is None for value in (data, filename, file_path)):
                if cfg.dats is None:
                    raise ToolError('No default DAT path configured')
                path = cfg.dats
                name = str(path)
            else:
                path, name = stack.enter_context(submitted_source(data, filename, file_path))
            result = populate_cache(
                path, dat_disk_cache(), formats=tuple(formats or ()),
                skip_formats=_excluded(DATABASE_REGISTRY, exclude_dat_formats, cfg.exclude_formats.dat),
                skip_container_formats=container_exclusions(exclude_container_formats), recursive=recursive,
                strict=strict, force=force, mem_entries=cfg.cache.dat.mem_entries,
            )
            return {'result': {
                'added': result.added, 'updated': result.updated, 'evicted': result.evicted, 'broken': result.broken, 'missing': result.missing,
                'errors': [{'file': str(error.path) if data is None else name, 'error': str(error.error)} for error in result.errors],
            }}

    def db_export(
        db_id: str | list[str], destination: str | None = None, archive_format: str | None = None,
        flags: dict[str, str | int | bool] | None = None,
    ) -> dict[str, Any]:
        '''Export a managed database's source DATs to a local directory or archive.

        Set archive_format to create an archive. Omit destination to return a Base64 archive.
        db_id may be a list of database IDs, which are exported in parallel into the local directory destination, created
        if it does not exist, each named after its database; the results are then keyed by database ID, with an error
        message for each database that failed.
        '''
        if isinstance(db_id, str):
            return export_one(db_id, destination, archive_format, flags)

        if destination is None:
            raise ToolError('Specify destination to export a list of databases')

        path = local_path(destination)

        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ToolError(f'Cannot create the directory {destination}: {error}') from error

        return _for_databases(db_id, lambda each: export_one(each, str(path), archive_format, flags))

    def export_one(
        db_id: str, destination: str | None, archive_format: str | None, flags: dict[str, str | int | bool] | None,
    ) -> dict[str, Any]:
        from frit.core.dat.plugin import copy_sources

        plugin = _database(db_id)
        if not plugin.DB_INFO.exportable:
            raise ToolError(f'{db_id} does not support exporting source files')
        path = None if destination is None else local_path(destination)
        if archive_format is None:
            if path is None or flags:
                raise ToolError('Specify destination for directory export or archive_format for archive export')
            if path.is_dir():
                path /= db_id
            return {'result': {'database': db_id, 'path': str(path), 'files': plugin.export(path)}}
        cls = container_writer(archive_format, flags)
        if not issubclass(cls, Archive):
            raise ToolError(f'{archive_format} is not an archive format')
        if path is not None and path.is_dir():
            suffix = min(cls.META.file_extensions, key=lambda ext: (len(ext), ext), default='')
            destination = str(path / (db_id + suffix))
        with plugin.export_sources() as sources, TemporaryDirectory(prefix='.frit-') as directory, output_file(destination) as output:
            source = Path(directory) / db_id
            count = copy_sources(sources, source, link=True)
            cls.create(source, output, flags or {})
            if destination is None:
                return file_result(output, None)
            return {'result': {'database': db_id, 'path': destination, 'files': count}}

    def plugins() -> dict[str, Any]:
        '''List plugin modules and versions, including disabled ones, and the status of required settings.'''
        from frit.frontend._common.plugins import plugin_report

        return {'result': plugin_report(state.snapshot.config)}

    def config_check(file_path: str | None = None, data: str | None = None, filename: str | None = None) -> dict[str, Any]:
        '''Validate the active configuration and plugin options, or check a submitted configuration file.

        Supply a server-local file_path or Base64 data and its filename. Omit all three to check the active settings.
        Submitted files that cannot be loaded report their filename and the parse or validation problem.
        '''
        from frit.config import ConfigError, load_config_file

        from ._configuration import plugin_problems

        if all(value is None for value in (file_path, data, filename)):
            cfg = state.snapshot.config
        else:
            with submitted_file(data, filename, file_path) as (path, name):
                try:
                    cfg = load_config_file(path)
                except ConfigError as error:
                    return {'result': {'valid': False, 'errors': [f'{name}: {error.reason}'], 'warnings': []}}
        errors, warnings = plugin_problems(cfg)
        return {'result': {'valid': not errors, 'errors': errors, 'warnings': warnings}}

    def config_dump(format: Literal['json', 'toml', 'yaml'] = 'json') -> dict[str, Any]:
        '''Return effective configuration text as JSON, TOML or YAML. Configured plugin option values are omitted.'''
        from ._configuration import serialize_config

        cfg = state.snapshot.config.model_dump(mode='json', exclude_none=True, by_alias=True)
        for module, settings in cfg['plugins'].items():
            if isinstance(settings, dict):
                cfg['plugins'][module] = {name: True if isinstance(value, dict) else value for name, value in settings.items()}
        return {'result': serialize_config(cfg, format)}

    def scan_report(
        directory: str, describe: Callable[[ROM], dict[str, Any]], report_format: Literal['json', 'yaml', 'csv'], output_path: str | None,
        *, min_match: str = 'POSSIBLE_MATCH', additional_rows: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        import csv
        import json

        from io import StringIO

        from frit.core.file.node import Directory, DirectoryBase, get_node
        from frit.core.types.format import FormatMatch

        from ._configuration import serialize_config

        root = local_path(directory)
        if not root.is_dir():
            raise ToolError(f'Not a directory: {root}')
        minimum = FormatMatch[min_match.upper()]
        rows = []
        errors = []
        ignored = 0
        _, skip_rom, skip_container = rom_options(None, None, None)
        archive_skip = tuple(key for key, value in FORMAT_REGISTRY.formats.items() if not value.META.multi_file)
        pending = [root]
        seen = set()

        while pending:
            path = pending.pop()
            relative = path.relative_to(root).as_posix()
            try:
                node = get_node(path, skip_container_formats=skip_container)
                threshold = max(minimum, FormatMatch.POSSIBLE_MATCH) if isinstance(node, DirectoryBase) else minimum
                excluded = (*skip_rom, *archive_skip) if isinstance(node, Archive) else skip_rom
                detected = FORMAT_REGISTRY.detect_format(
                    path, return_all=True, skip_formats=excluded, skip_container_formats=skip_container, autopatch=False,
                )
                candidates = [(cls, score) for cls, score in detected if score >= threshold and score is not FormatMatch.UNDETECTABLE]
                nonfallback = [(cls, score) for cls, score in candidates if not cls.META.fallback]
                if candidates:
                    cls, score = min(
                        nonfallback or candidates, key=lambda x: (-x[1], FORMAT_REGISTRY.priority(x[0]), x[0].META.id),
                    )
                    options = (cls.META.id, skip_rom, skip_container)
                    with _worker._rom(state.roms, path, path.name, options) as rom:
                        row = describe(rom)
                    if row:
                        rows.append({**row, 'path': relative, 'format': cls.META.id, 'format_match': score.name})
                    else:
                        ignored += 1
                elif isinstance(node, Directory):
                    info = path.stat()
                    key = (info.st_dev, info.st_ino)
                    if key not in seen:
                        seen.add(key)
                        pending.extend(sorted((item for item in path.iterdir() if item.is_file() or item.is_dir()), reverse=True))
                elif isinstance(node, DirectoryBase):
                    pending.extend(sorted((child.path for child in node.children), reverse=True))
                else:
                    ignored += 1
            except (ToolError, FRITException, OSError, ValueError) as error:
                errors.append({'path': relative, 'error': str(error)})

        if additional_rows is not None:
            rows.extend(additional_rows())
        if report_format == 'csv':
            buffer = StringIO(newline='')
            fields = ['path', *sorted({key for row in rows for key in row if key != 'path'})]
            writer = csv.DictWriter(buffer, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in row.items()})
            report = buffer.getvalue()
        else:
            report = serialize_config({'rows': rows}, report_format)
        result: dict[str, Any] = {'reported': len(rows), 'ignored': ignored, 'errors': errors}
        if output_path is None:
            result['report'] = report
        else:
            with output_file(output_path) as output:
                output.write_text(report, encoding='utf-8', newline='')
            result['path'] = output_path
        return {'result': result}

    def rom_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', hashes: list[str] | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and report their format, metadata, and hashes.

        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        '''
        configured = state.snapshot.default_hashes
        selected = configured if hashes is None else apply_hash_selection(hashes, configured)

        def describe(rom: ROM) -> dict[str, Any]:
            return {'rom': rom.serializable_info_with_hashes(selected)}

        return scan_report(directory, describe, report_format, output_path, min_match=min_match)

    def dat_report(
        directory: str, dat_data: str | None = None, dat_filename: str | None = None, dat_path: str | None = None,
        db_ids: list[str] | None = None, min_match: str = 'IDENTIFIER',
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *,
        dat_formats: list[str] | None = None, exclude_dat_formats: list[str] | None = None,
        recursive: bool = True, strict: bool = False,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and match them against DATs or managed databases.

        Supply DATs by path or Base64 data and filename, or use managed db_ids. With no source, use configured DATs.
        min_match accepts NAME, IDENTIFIER, PARTIAL, DERIVED, EXACT, or MISSING (include unmatched DAT entries).
        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        '''
        from frit.core.dat.collection import DatabaseCollection

        cfg = state.snapshot.config
        custom = any(value is not None for value in (dat_data, dat_filename, dat_path))
        if db_ids and custom:
            raise ToolError('Specify a DAT submission or db_ids')
        include_missing = min_match.upper() == 'MISSING'
        minimum = MatchKind.NAME if include_missing else MatchKind[min_match.upper()]
        found: set[tuple[int, int]] = set()

        def describe(rom: ROM) -> dict[str, Any]:
            matches = collection.match(rom, minimum=minimum)
            strongest = [match for match in matches if match.kind == matches[0].kind]
            if include_missing:
                found.update((id(match.database), match.index) for match in strongest)
            return {'matches': [match.serializable_info for match in strongest]} if strongest else {}

        def missing() -> list[dict[str, Any]]:
            return [
                {'path': '', 'kind': 'MISSING', 'database': database.name, 'entry': entry.name}
                for database in collection for index, entry in enumerate(database) if (id(database), index) not in found
            ]

        path = None
        with contextlib.ExitStack() as stack:
            if db_ids:
                sources = _database_collections(db_ids)
                collection = DatabaseCollection(database for source in sources for database in source)
            else:
                path = stack.enter_context(submitted_source(dat_data, dat_filename, dat_path))[0] if custom else cfg.dats
                if path is None:
                    raise ToolError('No default DAT path configured')
                collection = DatabaseCollection.scan(
                    path, recursive=recursive, formats=tuple(dat_formats or ()), strict=strict,
                    skip_formats=_excluded(DATABASE_REGISTRY, exclude_dat_formats, cfg.exclude_formats.dat),
                    skip_container_formats=container_exclusions(None), mem_entries=cfg.cache.dat.mem_entries,
                    disk_cache=None if dat_data is not None else dat_disk_cache(),
                )
            report = scan_report(directory, describe, report_format, output_path, additional_rows=missing if include_missing else None)
            dat_errors = [error.serializable_info for error in collection.errors]
            report['result']['dat_errors'] = (
                _worker.sanitize_paths(dat_errors, path, dat_filename)
                if dat_data is not None and dat_filename is not None and path is not None else dat_errors
            )
            return report

    def lr_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', report_format: Literal['json', 'yaml', 'csv'] = 'json',
        output_path: str | None = None, database_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report libretro database matches as JSON, YAML, or CSV.

        Optionally use a local database_path of RDB files in place of the managed libretro database.
        '''
        from frit.core.dat.libretro import load_database
        from frit.core.dat.match import MatchSubject

        if database_path is None:
            collection = _database_collection('libretro')
        else:
            collection = load_database(
                local_db=local_path(database_path), skip_container_formats=container_exclusions(None),
                mem_entries=state.snapshot.config.cache.dat.mem_entries, disk_cache=dat_disk_cache(),
            )

        def describe(rom: ROM) -> dict[str, Any]:
            subject = MatchSubject(rom)
            return {'libretro_id': subject.identifier('libretro_crc'),
                    'matches': [match.serializable_info for match in collection.match_subject(subject)]}

        return scan_report(directory, describe, report_format, output_path, min_match=min_match)

    def ra_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', source: Literal['local', 'remote'] | None = None,
        api_key: str | None = None, console: int | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report RetroAchievements matches as JSON, YAML, or CSV.

        Select local snapshots or remote lookup with source. api_key and console are the same as in ra_lookup.
        '''
        from frit.core.dat.retroachievements.lookup import lookup

        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        key = plugin.config.api_key if api_key is None else api_key

        def describe(rom: ROM) -> dict[str, Any]:
            matches = lookup(rom, local_db=local_db, source=source, api_key=key, console=console, base_url=plugin.source_url)
            return {'matches': [match.serializable_info for match in matches]}

        with plugin.snapshot_sources() as local_db:
            return scan_report(directory, describe, report_format, output_path, min_match=min_match)

    def features() -> dict[str, Any]:
        '''Report native extension availability, DAT feature status, supported hashes, and plugin configuration requirements.

        hashes lists the names accepted by the hashes argument of rom_info, which leaves out blake3, xxh3_64, and
        xxh3_128 when the optional packages that provide them are not installed.

        Native extensions that select implementations for the features of the processor have an acceleration
        mapping from each operation to the implementation in use: generic for the portable one, which uses no
        hardware acceleration, or else the name of the processor feature it uses, such as aesni or armv8-sha1.

        The DAT mapping includes the default DAT source status and whether remote database access is installed.
        Plugin options are marked as explicitly supplied or omitted.
        local_files indicates whether tools accept server-local file paths.
        '''
        snap = state.snapshot
        return {'result': {**feature_report(snap.config), 'local_files': snap.local_files}}

    def rom_options(format: str | None, exclude_rom_formats: list[str] | None, exclude_container_formats: list[str] | None) -> ROMOptions:
        '''Return the options to load a ROM with, normalizing the excluded format IDs.'''
        snap = state.snapshot
        skip_rom = _excluded(FORMAT_REGISTRY, exclude_rom_formats, snap.default_exclude_rom)
        skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
        return (format, skip_rom, skip_container)

    def rom_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported ROM formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(FORMAT_REGISTRY.keys())
        if aliases:
            formats |= set(FORMAT_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def rom_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified ROM format ID.'''
        if format_id not in FORMAT_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized ROM format ID')
        meta = FORMAT_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def rom_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Run ROM format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        with submitted_file(data, filename, file_path, files) as (path, name):
            _, skip_rom, skip_container = rom_options(None, exclude_rom_formats, exclude_container_formats)
            kwargs = {
                'skip_formats': skip_rom,
                'skip_container_formats': skip_container,
                'return_all': include_all,
                'ignore_extensions': ignore_extensions,
            }
            return _worker.detect(state.roms, 'rom', path, name, tuple(formats or ()), kwargs)

    def rom_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        skip_hashes: bool = False,
        hashes: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Dump all information about a ROM from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Set skip_hashes to True to skip computing hashes and return empty hash mappings; it takes precedence over hashes.
        hashes is a list of strings selecting the hashes to compute for the ROM and its components, from crc32, md5,
        sha1, sha224, sha256, sha384, sha512, sha3_224, sha3_256, sha3_384, sha3_512, blake2b, blake2s, blake3,
        shake_128, shake_256, xxh3_64, xxh3_128, ra_hash (retroachievements_hash), and lr_crc (libretro_crc). blake3,
        xxh3_64, and xxh3_128 need optional packages, and selecting one that is not installed is an error; the
        features tool lists the hashes that can be selected. shake_128 and shake_256 digests are 256 and 512 bits
        long. Items are applied in order, starting from the hashes configuration key, or from none if the first item
        has no prefix: a + prefix adds a hash, a - prefix removes one, "default" selects crc32, md5, sha1, sha256,
        ra_hash, and lr_crc, and "all" selects every available hash. For example, ["crc32", "sha1"] selects only
        those two, and ["-sha256"] selects the configured hashes except SHA256.
        Unselected standard digests are left out, while unselected retroachievements_hash and libretro_crc values are
        "Skipped". Container checksums are always reported. Omit hashes or pass null to use the hashes configuration
        key; pass [] to select no hashes.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        configured = state.snapshot.default_hashes

        try:
            selected = configured if hashes is None else apply_hash_selection(hashes, configured)
        except ValueError as e:
            raise ToolError(str(e)) from e

        with submitted_file(data, filename, file_path, files) as (path, name):
            return _worker.rom_info(state.roms, path, name, options, skip_hashes, selected)

    def lr_crc(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Return the libretro CRC identifier of submitted ROM bytes.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path, files) as (path, name):
            return _worker.lr_crc(state.roms, path, name, options)

    def ra_hash(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Return the RetroAchievements hash of submitted ROM bytes.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        For M3U, submit the media named by the first entry.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path, files) as (path, name):
            return _worker.ra_hash(state.roms, path, name, options)

    def rom_fs_list(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''List ROM filesystem entries as name/type mappings (the CLI rom fs ls command).

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses POSIX separators beneath a virtual root containing all named filesystem parts.
        A leading / is accepted; / or . selects the root. Directories list immediate children;
        file paths list only the file itself. Paths cannot escape the virtual root.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_list(state.roms, stored, name, options, path)

    def rom_fs_stat(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''Return ROM entry metadata, including name, type, size, and recorded timestamps.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        Unknown directory sizes are null. Additional metadata depends on the filesystem;
        valid recorded timestamps use ISO 8601 strings, retaining timezone and date-only precision.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_stat(state.roms, stored, name, options, path)

    def rom_fs_cat(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        offset: int = 0,
        length: int | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''Return a ROM file's exact bytes as a Base64 string in result; directories are errors.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        offset and length select a byte range, by default the whole file; a range past the end is shortened.
        Reads larger than the configured mcp.max-cat-size are errors, so large files must be read in ranges.
        The result is always Base64 binary data, without text decoding or an added newline.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')

        max_cat_size = state.snapshot.max_cat_size
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_cat(state.roms, stored, name, options, path, offset, length, max_cat_size)

    def patch_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported patch formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(PATCH_REGISTRY.keys())
        if aliases:
            formats |= set(PATCH_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def patch_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified patch format ID.'''
        if format_id not in PATCH_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized patch format ID')
        meta = PATCH_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def patch_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run patch format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, state.snapshot.default_exclude_patch)
            kwargs = {'skip_formats': skip_patch, 'return_all': include_all, 'ignore_extensions': ignore_extensions}
            return _worker.detect(state.roms, 'patch', path, name, tuple(formats or ()), kwargs)

    def patch_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a patch from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
            return _worker.patch_info(state.roms, path, name, format, skip_patch, snap.patch_limits)

    def container_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported container formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(CONTAINER_REGISTRY.keys())
        if aliases:
            formats |= set(CONTAINER_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def container_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified container format ID.'''
        if format_id not in CONTAINER_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized container format ID')
        meta = CONTAINER_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def container_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run container format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            kwargs = {'skip_formats': skip_container, 'return_all': include_all, 'ignore_extensions': ignore_extensions}
            return _worker.detect(state.roms, 'container', path, name, tuple(formats or ()), kwargs)

    def container_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a container from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            return _worker.container_info(state.roms, path, name, format, skip_container)

    def container_verify(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Verify container structure, payload integrity, and stored checksums.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Each check reports passed as true, false, or null when it cannot be performed.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, state.snapshot.default_exclude_container)
            return _worker.container_verify(state.roms, path, name, format, skip_container)

    def rom_verify(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        patches: list[SubmittedPatch] | None = None,
        patch_format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Verify ROM storage and the internal checks defined by its format.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Each patch is an object with file_path or with Base64 data and filename. Patches are applied in
        order before checking ROM structures. Automatic patch discovery is disabled. Each check reports passed as true,
        false, or null when it cannot be performed.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        snap = state.snapshot
        skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
        with contextlib.ExitStack() as stack:
            path, name = stack.enter_context(submitted_file(data, filename, file_path, files))
            patch_files = tuple(
                stack.enter_context(submitted_file(patch.get('data'), patch.get('filename'), patch.get('file_path')))
                for patch in patches or ()
            )
            return _worker.rom_verify(state.roms, path, name, options, patch_files, patch_format, skip_patch, snap.patch_limits)

    tools: dict[str, Callable[..., dict[str, Any]]] = {
        'features': features,
        'rom_format_list': rom_format_list,
        'rom_format_info': rom_format_info,
        'rom_format_detect': rom_format_detect,
        'rom_info': rom_info,
        'rom_verify': rom_verify,
        'lr_crc': lr_crc,
        'ra_hash': ra_hash,
        'rom_fs_list': rom_fs_list,
        'rom_fs_stat': rom_fs_stat,
        'rom_fs_cat': rom_fs_cat,
        'patch_format_list': patch_format_list,
        'patch_format_info': patch_format_info,
        'patch_format_detect': patch_format_detect,
        'patch_info': patch_info,
        'container_format_list': container_format_list,
        'container_format_info': container_format_info,
        'container_format_detect': container_format_detect,
        'container_info': container_info,
        'container_verify': container_verify,
    }

    from frit.core.dat.match import MatchKind
    from frit.core.dat.registry import DATABASE_REGISTRY

    def lr_lookup(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in the libretro database.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        The libretro database must have been fetched with db_update, or be kept by RetroArch on the server; it is
        parsed first if it changed. Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        collection = _database_collection('libretro')

        with submitted_file(data, filename, file_path, files) as (path, name):
            return _worker.database_match(state.roms, path, name, options, collection, 'libretro database')

    def ra_lookup(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        source: str | None = None,
        api_key: str | None = None,
        console: int | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in RetroAchievements.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        source accepts local or remote, defaulting to local when the
        database fetched with db_update contains console snapshots, otherwise remote.
        console restricts lookup to one RetroAchievements console ID.
        api_key overrides the api_key option of the retroachievements database plugin for remote access.
        The tool returns an error if neither a local snapshot nor a web API key is available.
        For M3U, submit the media named by the first entry.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        key = plugin.config.api_key if api_key is None else api_key

        with submitted_file(data, filename, file_path, files) as (path, name), plugin.snapshot_sources() as local_db:
            return _worker.ra_lookup(state.roms, path, name, options, local_db, source, key, console, plugin.source_url)

    def dat_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported DAT formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(DATABASE_REGISTRY.keys())
        if aliases:
            formats |= set(DATABASE_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def dat_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified DAT format ID.'''
        if format_id not in DATABASE_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized DAT format ID')
        meta = DATABASE_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def dat_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run DAT format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            kwargs = {
                'skip_formats': _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat),
                'skip_container_formats': _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container),
                'return_all': include_all,
                'ignore_extensions': ignore_extensions,
            }
            return _worker.detect(state.roms, 'dat', path, name, tuple(formats or ()), kwargs)

    def dat_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a DAT file from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            skip_dat = _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat)
            skip_container = _excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
            return _worker.dat_info(state.roms, path, name, format, skip_dat, skip_container)

    def dat_match(
        data: str | None = None,
        filename: str | None = None,
        dat_data: str | None = None,
        dat_filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        dat_formats: list[str] | None = None,
        exclude_dat_formats: list[str] | None = None,
        min_match: str = 'IDENTIFIER',
        recursive: bool = True,
        strict: bool = False,
        db_ids: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        dat_path: str | None = None,
    ) -> dict[str, Any]:
        '''Match a ROM from submitted file data against a submitted DAT file, managed databases, or the configured dats path.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        To match against a custom DAT file, provide dat_path on the server or both dat_data (Base64) and dat_filename.
        To match against databases that FRIT manages, list their IDs from db_list in db_ids instead; they are parsed
        first if their files changed, and dat_formats, exclude_dat_formats, recursive, and strict do not apply.
        If all are omitted, the configured `dats` path is used instead, and the DAT files under it are cached on disk.
        When several DAT entries match the ROM, the order of the entries in matches is not guaranteed.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        if (dat_data is None) != (dat_filename is None):
            raise ToolError('Both dat_data and dat_filename must be specified when providing a custom DAT file')

        if dat_path is not None and (dat_data is not None or dat_filename is not None):
            raise ToolError('dat_path cannot be given together with dat_data or dat_filename')

        if db_ids and (dat_data is not None or dat_path is not None):
            raise ToolError('db_ids cannot be given together with dat_data and dat_filename or with dat_path')

        normalized_min = min_match.upper()
        if normalized_min not in MatchKind.__members__:
            raise ToolError(f'{min_match} is not a recognized match kind')

        if db_ids:
            from frit.core.dat.collection import DatabaseCollection

            sources = _database_collections(db_ids)
            collection = DatabaseCollection(database for source in sources for database in source)
            db_options = rom_options(format, exclude_rom_formats, exclude_container_formats)

            with submitted_file(data, filename, file_path, files) as (path, name):
                return _worker.database_match(
                    state.roms, path, name, db_options, collection, 'managed databases', normalized_min,
                )

        snap = state.snapshot
        cfg = snap.config
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        scan = {
            'recursive': recursive,
            'formats': tuple(dat_formats) if dat_formats is not None else (),
            'skip_formats': _excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat),
            'skip_container_formats': options[2],
            'strict': strict,
            'mem_entries': cfg.cache.dat.mem_entries,
        }

        with contextlib.ExitStack() as stack:
            disk_cache: tuple[Path, int] | None = None

            if dat_data is not None or dat_path is not None:
                dat_file, dat_label = stack.enter_context(submitted_source(dat_data, dat_filename, dat_path))
                dat_filename = dat_label if dat_data is not None else None
            else:
                if cfg.dats is None:
                    raise ToolError('No DAT file specified and no default `dats` path configured')
                if not cfg.dats.exists():
                    raise ToolError(f'Configured DAT path {cfg.dats} does not exist')
                if not os.access(cfg.dats, os.R_OK):
                    raise ToolError(f'Configured DAT path {cfg.dats} is not readable')
                dat_file = cfg.dats
                dat_label = str(cfg.dats)
                disk_cache = (cfg.cache.dat_path, cfg.cache.dat.disk_entries)
                # The configured DATs are loaded from the cache once they are cached in the background.
                state.wait_for_dats()

            path, name = stack.enter_context(submitted_file(data, filename, file_path, files))
            return _worker.dat_match(state.roms, path, name, options, dat_file, dat_label, dat_filename, scan, disk_cache, normalized_min)

    def db_list() -> dict[str, Any]:
        '''List the databases that FRIT manages, keyed by database ID.

        Each database has its description, the DAT format of its files, its homepage, whether it can be queried
        remotely, whether its files can be exported (exportable), whether it can be downloaded (fetchable; databases
        that cannot are only read from a local copy found on the server), and whether a local copy is fetched
        (downloaded, or found on the server), populated (parsed for matching), and needs_update (fetched files changed
        since they were parsed). Pass one or more database IDs to db_update to fetch and parse them.
        '''
        from frit.core.dat.plugin import database_plugins

        return {'result': {db_id: plugin.status() for db_id, plugin in sorted(database_plugins().items())}}

    def db_update(db_id: str | list[str], force: bool = False, match: list[str] | None = None) -> dict[str, Any]:
        '''Fetch a database listed by db_list and parse it for matching, in one step.

        db_id may be a list of database IDs, which are updated in parallel, with match applied to each of them; the
        results are then keyed by database ID, with an error message for each database that failed.

        Files that are up to date are not downloaded again where the database supports it, and the files are only
        parsed again if they changed, unless force is True. Databases that are not fetchable are only parsed from the
        local copy found on the server.

        match replaces the configured selection of the database for this update, as the --match option of
        `frit db update` does, and what its values match depends on the database. For fbneo, lost_level_archive,
        nointro, and tosec, give one shell glob matched against DAT filenames, such as ["Nintendo - Game Boy*.dat"].
        For libretro, give one case-sensitive shell glob matched against archive member basenames, such as ["Nintendo*.rdb"].
        For redump, give Redump system codes, such as ["PSX", "PS2"], to download only those systems, and at most one
        shell glob matched against DAT filenames; values containing *, ?, or [ are globs. For mame, give one MAME glob
        matched against short machine names, such as ["pacman*"]. For retroachievements, give the IDs of the consoles whose
        games are fetched, each value a comma-separated list of IDs or inclusive X-Y ranges, such as ["4,10-12"]. Other
        databases reject match. Fetching can take a long time, especially for
        retroachievements, which requires the api_key option of its plugin. Returns whether the parsed data was
        updated, how many databases it holds, and the files that could not be parsed.
        '''
        return _for_databases(db_id, lambda each: update_one(each, force, match))

    def update_one(db_id: str, force: bool, match: list[str] | None) -> dict[str, Any]:
        from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin, RetroAchievementsFetchOptions
        from frit.core.dat.plugin import FetchOptions

        plugin = _database(db_id)

        try:
            options = FetchOptions(force=force, connection_retries=3)
            if match:
                selection = type(plugin).match_options(match)
                if isinstance(plugin, RetroAchievementsDatabasePlugin):
                    consoles = cast('tuple[int, ...]', selection['consoles'])
                    options = RetroAchievementsFetchOptions(
                        force=force, connection_retries=3, console_ranges=tuple(range(console, console + 1) for console in consoles),
                    )
                else:
                    plugin = type(plugin)(replace(plugin.config, **selection))

            if plugin.DB_INFO.fetchable:
                plugin.fetch(options=options)
            result = plugin.populate(force=force)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Updating the {db_id} database failed: {error}') from error

        return {'result': {
            'database': db_id,
            'updated': result.updated,
            'databases': result.databases,
            'incomplete': result.incomplete,
            'errors': [{'file': error.path.name, 'error': str(error.error)} for error in result.errors],
        }}

    tools.update({
        'db_list': db_list,
        'db_update': db_update,
        'db_clean': db_clean,
        'db_status': db_status,
        'db_export': db_export,
        'dat_cache': dat_cache,
        'container_create': container_create,
        'container_convert': container_convert,
        'container_ls': container_ls,
        'container_stat': container_stat,
        'container_cat': container_cat,
        'container_cp': container_cp,
        'rom_convert': rom_convert,
        'rom_report': rom_report,
        'dat_report': dat_report,
        'lr_report': lr_report,
        'ra_report': ra_report,
        'rom_fs_cp': rom_fs_cp,
        'cache_stat': cache_stat,
        'plugins': plugins,
        'config_check': config_check,
        'config_dump': config_dump,
        'cache_prune': cache_prune,
        'patch_check': patch_check,
        'patch_apply': patch_apply,
        'patch_create': patch_create,
        'patch_convert': patch_convert,
        'patch_auto_list': patch_auto_list,
        'patch_auto_apply': patch_auto_apply,
        'dat_format_list': dat_format_list,
        'dat_format_info': dat_format_info,
        'dat_format_detect': dat_format_detect,
        'dat_info': dat_info,
        'dat_match': dat_match,
        'lr_lookup': lr_lookup,
        'ra_lookup': ra_lookup,
    })

    def _wrap_tool(name: str, fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        dat_match_signature = signature(fn) if name == 'dat_match' else None

        @functools.wraps(fn)
        def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with state.read_lock():
                if name in LOCAL_ONLY_TOOLS and not state.snapshot.local_files:
                    raise ToolError(f'{name} requires mcp.local_files')
                if state.workers == 0:
                    try:
                        return fn(*args, **kwargs)
                    except (FRITException, OSError, ValueError, KeyError, NotImplementedError) as error:
                        raise ToolError(str(error)) from error

                if dat_match_signature is not None:
                    arguments = dat_match_signature.bind(*args, **kwargs).arguments
                    if all(arguments.get(key) is None for key in ('dat_data', 'dat_filename', 'dat_path')) and not arguments.get('db_ids'):
                        # Wait before taking a worker so that DAT cache jobs can use the same pool.
                        state.wait_for_dats()

                return state.run_tool(name, args, kwargs)

        return wrapped

    return {name: _wrap_tool(name, fn) for name, fn in tools.items()}
