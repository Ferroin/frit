# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool implementations for the frit MCP server frontend.'''

import contextlib
import logging

from concurrent.futures import CancelledError, Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING, Any, TypedDict, cast
lazy import functools
lazy import multiprocessing
lazy import os
lazy import stat

lazy from concurrent.futures.process import BrokenProcessPool
lazy from inspect import signature
lazy from logging.handlers import QueueHandler, QueueListener
lazy from pathlib import Path
lazy from threading import Condition, Event, Thread

lazy from frit.config import MCPConfig, load_plugin_modules
lazy from frit.config.features import feature_report
lazy from frit.core.file import set_change_check_interval
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import apply_hash_selection, set_verify_recorded_hashes
lazy from frit.core.threads import set_max_threads
lazy from frit.core.types.exceptions import FRITException
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from . import _worker
lazy from ._worker import ROMCache
lazy from .submissions import SubmissionStore

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from multiprocessing.queues import Queue
    from typing import Final, Self

    from frit.config import Config
    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.plugin import DatabasePlugin
    from frit.core.file.patch import PatchLimits
    from frit.core.types.format import AutodetectionRegistry, LiteAutodetectionRegistry

    from ._worker import ROMOptions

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


class _ForwardHandler(logging.Handler):
    '''Handles log records received from worker processes with the logger of the same name in this process.'''
    __slots__ = ()

    def emit(self: Self, record: logging.LogRecord) -> None:
        logging.getLogger(record.name).handle(record)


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
        set_max_threads(config.concurrency.reader_threads)
        set_change_check_interval(config.cache.file_check_seconds)
        set_verify_recorded_hashes(config.verify_container_hashes)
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
                listener = QueueListener(queue, _ForwardHandler())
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

    root = logging.getLogger()
    for handler in tuple(root.handlers):
        root.removeHandler(handler)
    root.addHandler(QueueHandler(log_queue))
    root.setLevel(log_level)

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
    '''Return the parsed collection of a database, parsing its files first if they changed, or raise ToolError.'''
    plugin = _database(db_id)

    try:
        if not plugin.fetched and not plugin.populated:
            raise ToolError(f'The {db_id} database has not been fetched. Fetch it with the db_update tool.')

        if plugin.needs_update:
            plugin.populate()

        collection = plugin.collection
    except (FRITException, OSError, ValueError) as error:
        raise ToolError(f'Could not load the {db_id} database: {error}') from error

    if collection is None:
        raise ToolError(f'The {db_id} database could not be parsed. Update it with the db_update tool.')

    return collection


def _cache_paths(collection: DatabaseCollection) -> tuple[Path, ...]:
    '''Return the paths of the headers of the frit DAT caches in the parsed collection of a managed database.'''
    return tuple(cast('FileDatabase', database).path for database in collection)


def create_tools(config: Config, *, state: ToolState | None = None) -> dict[str, Callable[..., dict[str, Any]]]:
    '''Create all MCP tool functions configured with the provided Config.'''
    state = ToolState(config) if state is None else state

    @contextlib.contextmanager
    def submitted_file(data: str | None, filename: str | None, file_path: str | None) -> Generator[tuple[Path, str], None, None]:
        '''Open a server-local path or keep a Base64 submission cached for the duration of the call.'''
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
            local = Path(file_path).absolute()
            mode = local.stat().st_mode
        except (OSError, ValueError) as e:
            raise ToolError(f'Cannot access local file {file_path}: {e}') from e

        if not stat.S_ISREG(mode):
            raise ToolError(f'Local path {file_path} must identify a regular file')

        yield local, local.name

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
    ) -> dict[str, Any]:
        '''Run ROM format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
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
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        configured = state.snapshot.default_hashes

        try:
            selected = configured if hashes is None else apply_hash_selection(hashes, configured)
        except ValueError as e:
            raise ToolError(str(e)) from e

        with submitted_file(data, filename, file_path) as (path, name):
            return _worker.rom_info(state.roms, path, name, options, skip_hashes, selected)

    def lr_crc(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Return the libretro CRC identifier of submitted ROM bytes.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Automatic patch discovery is disabled, as for rom_info.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path) as (path, name):
            return _worker.lr_crc(state.roms, path, name, options)

    def ra_hash(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Return the RetroAchievements hash of submitted ROM bytes.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        For M3U, submit the media named by the first entry.
        Automatic patch discovery is disabled, as for rom_info.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path) as (path, name):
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
    ) -> dict[str, object]:
        '''List ROM filesystem entries as name/type mappings (the CLI rom fs ls command).

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses POSIX separators beneath a virtual root containing all named filesystem parts.
        A leading / is accepted; / or . selects the root. Directories list immediate children;
        file paths list only the file itself. Paths cannot escape the virtual root.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path) as (stored, name):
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
    ) -> dict[str, object]:
        '''Return ROM entry metadata, including name, type, size, and recorded timestamps.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        Unknown directory sizes are null. Additional metadata depends on the filesystem;
        valid recorded timestamps use ISO 8601 strings, retaining timezone and date-only precision.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path) as (stored, name):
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
    ) -> dict[str, object]:
        '''Return a ROM file's exact bytes as a Base64 string in result; directories are errors.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        offset and length select a byte range, by default the whole file; a range past the end is shortened.
        Reads larger than the configured mcp.max-cat-size are errors, so large files must be read in ranges.
        The result is always Base64 binary data, without text decoding or an added newline.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')

        max_cat_size = state.snapshot.max_cat_size
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_file(data, filename, file_path) as (stored, name):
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
    ) -> dict[str, Any]:
        '''Verify ROM storage and the internal checks defined by its format.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Each patch is an object with file_path or with Base64 data and filename. Patches are applied in
        order before checking ROM structures. Automatic patch discovery is disabled. Each check reports passed as true,
        false, or null when it cannot be performed.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        snap = state.snapshot
        skip_patch = _excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
        with contextlib.ExitStack() as stack:
            path, name = stack.enter_context(submitted_file(data, filename, file_path))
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
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in the libretro database.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        The libretro database must have been fetched with db_update, or be kept by RetroArch on the server; it is
        parsed first if it changed. Automatic patch discovery is disabled, as for rom_info.
        '''
        cfg = state.snapshot.config
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        caches = _cache_paths(_database_collection('libretro'))

        with submitted_file(data, filename, file_path) as (path, name):
            return _worker.database_match(state.roms, path, name, options, caches, cfg.cache.dat.mem_entries, 'libretro database')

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
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        key = plugin.config.api_key if api_key is None else api_key

        with submitted_file(data, filename, file_path) as (path, name), plugin.snapshot_sources() as local_db:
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
        dat_path: str | None = None,
    ) -> dict[str, Any]:
        '''Match a ROM from submitted file data against a submitted DAT file, managed databases, or the configured dats path.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        To match against a custom DAT file, provide dat_path on the server or both dat_data (Base64) and dat_filename.
        To match against databases that FRIT manages, list their IDs from db_list in db_ids instead; they are parsed
        first if their files changed, and dat_formats, exclude_dat_formats, recursive, and strict do not apply.
        If all are omitted, the configured `dats` path is used instead, and the DAT files under it are cached on disk.
        When several DAT entries match the ROM, the order of the entries in matches is not guaranteed.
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
            caches = tuple(path for db_id in dict.fromkeys(db_ids) for path in _cache_paths(_database_collection(db_id)))
            db_options = rom_options(format, exclude_rom_formats, exclude_container_formats)

            with submitted_file(data, filename, file_path) as (path, name):
                return _worker.database_match(
                    state.roms, path, name, db_options, caches, state.snapshot.config.cache.dat.mem_entries, 'managed databases', normalized_min,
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
                dat_file, dat_label = stack.enter_context(submitted_file(dat_data, dat_filename, dat_path))
                dat_filename = dat_label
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

            path, name = stack.enter_context(submitted_file(data, filename, file_path))
            return _worker.dat_match(state.roms, path, name, options, dat_file, dat_label, dat_filename, scan, disk_cache, normalized_min)

    def db_list() -> dict[str, Any]:
        '''List the databases that FRIT manages, keyed by database ID.

        Each database has its description, the DAT format of its files, its homepage, whether it can be queried
        remotely, whether its files can be exported (exportable), and whether a local copy is fetched (downloaded, or
        found on the server), populated (parsed for matching), and needs_update (fetched files changed since they were
        parsed). Pass a database ID to db_update to fetch and parse it.
        '''
        from frit.core.dat.plugin import database_plugins

        return {'result': {db_id: plugin.status() for db_id, plugin in sorted(database_plugins().items())}}

    def db_update(db_id: str, force: bool = False) -> dict[str, Any]:
        '''Fetch a database listed by db_list and parse it for matching, in one step.

        Files that are up to date are not downloaded again where the database supports it, and the files are only
        parsed again if they changed, unless force is True. Fetching can take a long time, especially for
        retroachievements, which requires the api_key option of its plugin. Returns whether the parsed data was
        updated, how many databases it holds, and the files that could not be parsed.
        '''
        from frit.core.dat.plugin import FetchOptions

        plugin = _database(db_id)

        try:
            plugin.fetch(options=FetchOptions(force=force, connection_retries=3))
            result = plugin.populate(force=force)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Updating the {db_id} database failed: {error}') from error

        return {'result': {
            'database': db_id,
            'updated': result.updated,
            'databases': result.databases,
            'errors': [{'file': error.path.name, 'error': str(error.error)} for error in result.errors],
        }}

    tools.update({
        'db_list': db_list,
        'db_update': db_update,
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
                if state.workers == 0:
                    return fn(*args, **kwargs)

                if dat_match_signature is not None:
                    arguments = dat_match_signature.bind(*args, **kwargs).arguments
                    if all(arguments.get(key) is None for key in ('dat_data', 'dat_filename', 'dat_path')) and not arguments.get('db_ids'):
                        # Wait before taking a worker so that DAT cache jobs can use the same pool.
                        state.wait_for_dats()

                return state.run_tool(name, args, kwargs)

        return wrapped

    return {name: _wrap_tool(name, fn) for name, fn in tools.items()}
