# FRIT MCP Server Base Framework

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

`frit.frontend.mcp` is the Model Context Protocol (MCP) server frontend for FRIT (Ferroin's ROM Indexing Tool), packaged
as the independently publishable `frit-frontend-mcp` distribution for Python 3.15 and newer. It exposes FRIT's ROM,
container, patch, DAT (ROM catalog and checksum database), managed database, cache, configuration, collection
management, hashing, and diagnostic operations as MCP tools over `stdio`, `sse`, or `streamable-http` transports, run
either via the standalone `frit-mcp` console script (`python -m frit.frontend.mcp`) or via `frit mcp`.

This baseline design document covers the core MCP server framework:

- **Entry point, transports, and server lifecycle (`__main__.py`, `cli.py`, `server.py`, `logging.py`):** startup CLI
  options and `frit mcp` integration, transport selection, transport-aware `mcp.local-files` defaults, live
  configuration/plugin reload via file watching and POSIX signals, active-session tool-list notifications, and live
  log-file management and reopening.
- **Tool registration, dispatch, worker pool, and background jobs (`_dispatch.py`, `_jobs.py`, `tools/__init__.py`,
  `tools/_context.py`):** tool assembly and dynamic enable/disable filtering, writer-preferring reader-writer locking,
  process-pool dispatch with log forwarding and broken-pool recovery, background DAT cache warming, error path
  redaction, and single-active background job lifecycle (`JobManager`).
- **Submission cache, I/O staging, and worker ROM cache (`submissions.py`, `_io.py`, `_worker.py`):** cross-process
  content-addressed Base64 submission disk cache (`SubmissionStore`), unified local-path and Base64 input/output staging
  (`ToolInputs`, `ToolOutputs`), path sanitization, and dependency-tracked process-local `ROMCache`.

Individual domain tool families (`features`/`plugins`, `config`, `autopatch`, `fs`, `rom`, `container`, `patch`, `dat`,
`db`, `cache`, and `manage`) are documented in their own design documents.

## Glossary

- **Base64 submission:** a file supplied by an MCP client as `data` (Base64-encoded bytes) + `filename`, or a multi-file
  set supplied as `files` (mapping plain filenames to Base64 strings) + primary `filename`, stored in `SubmissionStore`.
- **DAT:** a catalog of known ROMs with their sizes and hashes (such as No-Intro, Redump, or TOSEC databases) used to
  identify and match ROM collections.
- **Job (`Job`, `JobManager`):** a long-running background operation (such as `manage`) that runs in a daemon thread of
  the server process, outlives the starting tool call, reports monotonic progress across phases (`scan`, `write`), and
  can be polled (`job_status`) or cancelled (`job_cancel`).
- **Local files (`mcp.local-files`):** the configuration gate controlling whether MCP tools may read or write
  server-local filesystem paths and whether `LOCAL_ONLY_TOOLS` are registered. Defaults to `True` on `stdio` and `False`
  on network transports unless explicitly set in the configuration file.
- **Local-only tool (`LOCAL_ONLY_TOOLS`):** one of the 17 MCP tools that inherently operate on server-local files,
  directories, configuration, databases, or jobs and are only registered when `mcp.local-files` is enabled.
- **Submission cache (`SubmissionStore`):** the cross-process, lock-protected, content-addressed LRU disk cache holding
  decoded Base64 file submissions so repeated calls reuse on-disk paths and core caches.
- **Tool snapshot (`_ToolSnapshot`):** an immutable, frozen dataclass capturing the active configuration values needed by
  tools, replaced atomically under `ToolState.write_lock()` during reloads.
- **Worker pool (`_WorkerPool`):** the lazily created `ProcessPoolExecutor` (sized by `concurrency.workers`) with a
  parent-process log `QueueListener` + `ForwardHandler` and a shared-memory `c_byte` cancellation flag.

## The Problem

Exposing FRIT as a long-lived MCP server for AI agents introduces six concrete problems that do not exist in a
one-shot CLI:

1. **Remote vs. local security boundary:** MCP servers can run either locally over `stdio` (trusted local user) or over
   HTTP/SSE (potentially shared network). Network clients must not be able to read arbitrary server files, overwrite
   server configuration, or learn internal cache paths from error messages unless explicitly authorized via
   `mcp.local-files`.
2. **Stateless Base64 uploads vs. path-based core APIs:** remote clients cannot pass local file paths, yet FRIT's core
   format readers, archive containers, and multi-file ROMs (such as CUE/BIN sets) operate on filesystem paths and benefit
   from caching repeated lookups across sequential tool calls (e.g., `rom_format_detect` followed by `rom_info` and
   `dat_match`).
3. **Long-lived configuration and plugin reloads without restarts:** users edit `config.yaml` or rotate log files while
   the MCP server is running. Reloads must atomically swap configuration, plugins, logging, DAT caches, worker pools,
   and exposed tool lists without corrupting in-flight tool calls or leaving stale worker state.
4. **Parallelism, isolation, and crash containment:** CPU- and I/O-heavy ROM hashing, decompression, and DAT matching
   should run concurrently across worker processes without blocking the async event loop, and a crashing native
   extension or killed worker must fail only the affected call and recover automatically for subsequent calls.
5. **Long-running operations exceeding client timeouts:** operations like `manage` can run longer than MCP tool-call
   timeouts and must execute asynchronously as cancellable background jobs that still answer status/cancel queries
   during configuration reloads.
6. **Protocol purity on `stdio`:** on `stdio` transport, stdout carries JSON-RPC frames exclusively; all server logs
   must go to stderr or a log file, and startup/reload failures must never corrupt the protocol stream.

## Goals

- **Transport-agnostic MCP server with safe defaults:** support `stdio`, `sse`, and `streamable-http` (aliased as
  `http`), defaulting `mcp.local-files` to `True` for `stdio` and `False` for network transports when not explicitly
  configured, and warning when `mcp.local-files` is enabled on a network transport.
- **Dual input/output model with strict path redaction:** accept either Base64 submissions (single file or multi-file
  set) or server-local paths (when `mcp.local-files` is `True`), return binary outputs as Base64 bounded by
  `mcp.max-cat-size` or publish them to server-local `output_path` via staging directories, and redact internal
  submission-cache paths from tool results and error messages.
- **Safe, atomic live reloads and log reopening:** watch the configuration file (including missing directories and
  symlinks) and handle `SIGUSR1` (reload) and `SIGHUP` (log reopen) on POSIX systems; coordinate reloads with in-flight
  tool calls via a writer-preferring reader-writer lock, pause/cancel active jobs, restart worker pools, update
  registered tools, and notify active sessions via `send_tool_list_changed()`.
- **Crash-resilient worker pool and background DAT warming:** dispatch complete tool calls to a lazy
  `ProcessPoolExecutor` (or run inline when `concurrency.workers == 0`), forward worker logs to the server's logger,
  discard and recreate broken pools on `BrokenProcessPool`, and pre-warm configured DAT disk caches in the background.
- **Reusable, cross-process safe submission and ROM caches:** deduplicate and LRU-evict Base64 uploads in
  `SubmissionStore` without deleting in-use entries across threads or processes, and reuse loaded `ROM` objects within
  each worker process via dependency-tracked `ROMCache`.
- **Non-blocking background job control:** run one long-running job at a time via `JobManager`, propagate cancellation
  into worker processes via a lock-free shared-memory byte, and keep `job_status` / `job_cancel` responsive without
  acquiring `ToolState.read_lock()`.

## Non-Goals

- **Implementing domain tool logic:** the semantics of individual ROM, container, patch, DAT, database, cache,
  configuration, and collection management tools are owned by their respective tool modules and design documents.
- **Authentication, TLS termination, or multi-tenant isolation:** `frit-frontend-mcp` binds Starlette/Uvicorn directly
  to the configured host and port; network authentication, TLS, and reverse-proxy isolation are outside its scope.
- **Concurrent background jobs or persistent job queues:** `JobManager` runs at most one active job at a time in memory
  and retains only the most recent job's status until another starts or the server stops.
- **Live-reloading transport binding parameters:** changes to `mcp.transport`, `mcp.host`, or `mcp.port` log a warning
  and require a server restart.

## Open Questions

None. This document captures the accepted baseline design of the existing `frit.frontend.mcp` base framework.

## Critical User Journeys (CUJs)

### CUJ 1: Starting the server over `stdio` or HTTP

- **Given:** a user or MCP client starts `frit-mcp` (or `frit mcp --transport http --host 127.0.0.1 --port 8000`).
- **When:** `cli.main()` raises the open-file limit, resolves `--config-file` (inheriting the root CLI `--config-file`
  when invoked via `frit mcp`), loads `Config`, configures `LogManager`, and starts `MCPServerController.run_async()`.
- **Then:** plugins load, `local_files` resolves according to the active transport unless explicitly configured,
  configured DATs begin caching in the background, file and signal watchers start, and the MCP server listens on the
  requested transport with stdout kept free of log output.

### CUJ 2: Repeated remote tool calls on a Base64-submitted ROM

- **Given:** a remote client connected over `streamable-http` (`local_files=False`) submits a Base64 ROM to
  `rom_format_detect`, then `rom_info`, then `dat_match`.
- **When:** `wrap_tool()` acquires `read_lock()`, checks `LOCAL_ONLY_TOOLS`, waits for background DAT caching (on
  `dat_match` with default DATs), and dispatches each call to the worker pool.
- **Then:** `SubmissionStore` identifies the Base64 text by SHA-256 without re-decoding on hits, holds a shared entry
  lock during the call, worker-local `ROMCache` reuses the parsed `ROM` and computed hashes across calls while
  verifying path dependencies, and `sanitize_paths()` / `_redact_submission_paths()` ensure only the client's filename
  appears in results and errors.

### CUJ 3: Live configuration reload and log rotation

- **Given:** a running MCP server whose configuration file is edited (for example, adding a tool to `mcp.disabled-tools`
  or enabling a plugin) or which receives `SIGUSR1` / `SIGHUP`.
- **When:** `_watch_config()` (after a 300 ms debounce) or `_watch_signals()` triggers `controller.reload()` (or
  `log_manager.reopen()` on `SIGHUP`).
- **Then:** `reload()` acquires `__reload_lock`, validates the new config, pauses/cancels any running job, acquires
  `ToolState.write_lock()`, prepares any new log file via `LogManager.prepare()`, reloads plugins, updates
  `ToolState` (stopping old workers and restarting DAT warming), adds/removes tools on `MCPServer`, and notifies active
  sessions via `send_tool_list_changed()`. If config, logging, or plugin reload fails, the server logs the error and
  keeps the previous active state.

### CUJ 4: Running and cancelling a long-running background job

- **Given:** a client with `mcp.local-files` enabled starts `manage`, then polls `job_status` and later calls
  `job_cancel`.
- **When:** `ToolState.start_job()` launches the job thread under `JobManager` with a `_CancellableExecutor` and
  shared-memory `cancel_flag`.
- **Then:** `manage` returns immediately with the `job_id`; `job_status` and `job_cancel` answer without waiting on
  `ToolState.read_lock()` (remaining responsive even during a reload); cancellation sets `cancel_flag` to `1`, cancels
  unstarted worker futures, waits for in-flight tasks to finish, and transitions the job to `cancelled`.

## Technical Plan (Architecture)

### High-Level System Architecture

`frit-frontend-mcp` depends on exact-pinned versions of `frit-core`, `frit-config`, and `frit-frontend-common`, plus
`mcp`, `starlette`, `uvicorn`, `watchfiles`, `rich-click`, `pyyaml`, and `tomli-w`. No package outside `frit.frontend`
may import `frit.frontend.mcp`; `frit-frontend-cli` discovers `frit.frontend.mcp.cli.main` optionally at runtime via
`importlib.util.find_spec()`.

```text
frit-mcp (__main__:main) / frit mcp (cli.main)
  |  1. raise_open_file_limit(), load_config(), LogManager.configure()
  |  2. create_server_controller() -> MCPServerController.run_async()
  v
+-----------------------------------------------------------------------------+
| Layer 1: Lifecycle, Transports, Reload & Logging                            |
|  (cli.py, server.py, logging.py)                                            |
|  - MCPServer + _SessionTracker middleware + config_setup (elicitation)      |
|  - MCPServerController: reload(), _watch_config(), _watch_signals()         |
|  - LogManager / _ManagedFileHandler: two-phase prepare/apply, SIGHUP reopen |
+------------------------------------+----------------------------------------+
                                     | registers & dispatches
                                     v
+-----------------------------------------------------------------------------+
| Layer 2: Tool Assembly, Dispatch, Workers & Jobs                            |
|  (_dispatch.py, _jobs.py, tools/__init__.py, tools/_context.py)             |
|  - create_tools() -> wrap_tool() (RWLock, local_files gate, path redaction) |
|  - create_job_tools() -> JobManager / Job (server-process daemon thread)    |
|  - ToolState: _ToolSnapshot, _WorkerPool, _CancellableExecutor, DAT warming |
+------------------------------------+----------------------------------------+
                                     | executes in worker or inline
                                     v
+-----------------------------------------------------------------------------+
| Layer 3: Submissions, I/O Staging & Worker ROM Cache                        |
|  (submissions.py, _io.py, _worker.py)                                       |
|  - SubmissionStore: content-addressed LRU disk cache + FileLock hierarchy   |
|  - ToolInputs / ToolOutputs: local_path vs Base64, staged output publishing |
|  - ROMCache: process-local LRU cache with path-dependency invalidation      |
+-----------------------------------------------------------------------------+
```

### Layer 1: Entry Point, Transports, Live Reload, and Logging

#### CLI Entry Point (`__main__.py`, `cli.py`)

`frit-mcp` (`frit.frontend.mcp.__main__:main`) and `frit mcp` both invoke `cli.main`, decorated with
`_ServerCommand(click.RichCommand)` (which disables rich-click color on non-TTY streams or when `NO_COLOR` is set).
`cli.main` accepts six options:

| Option | Type | Default | Role |
| --- | --- | --- | --- |
| `--config-file`, `-c` | Existing file `Path` | `None` | Explicit config path (falls back to parent `frit -c` if omitted) |
| `--transport`, `-t` | `stdio`, `http`, `sse`, `streamable-http` | Config `mcp.transport` | MCP transport (`http` maps to `streamable-http`) |
| `--host`, `-h` | `str` | Config `mcp.host` (`127.0.0.1`) | HTTP/SSE bind address (note `-h` is host, not help) |
| `--port`, `-p` | `IntRange(1, 65535)` | Config `mcp.port` (`8000`) | HTTP/SSE bind port |
| `--log-file` | Writable file `Path` | Config `logging.file` | Log file path (overrides config across reloads) |
| `--log-level`, `-l` | `DEBUG`..`CRITICAL`, `NONE` | Config `logging.level` | Minimum log level (overrides config across reloads) |

`cli.main()` calls `raise_open_file_limit()`, loads `Config`, initializes `LogManager`, builds `MCPServerController`
(closing `LogManager` on `ConfigError`), runs `anyio.run(controller.run_async(...))`, and closes `LogManager` in a
`finally` block.

#### Server Controller and Transport-Aware Local Files (`server.py`)

- **`create_server_controller()` and `create_server()`:** loads plugin modules via `load_plugin_modules()`, creates an
  `MCPServer` with `_SessionTracker` middleware (which stores active `ServerSession` instances in a `WeakSet`), creates
  `ToolState` and starts background DAT caching (`tool_state.start_caching_dats()`), builds all tools from
  `create_tools()`, `create_job_tools()`, and the inline async `config_setup` tool (which uses `ctx.elicit()` with
  `ConfigChanges` and `frit.frontend.mcp._configuration.update_config()`), warns on unknown `mcp.disabled-tools`
  entries (`unknown_disabled_tools()`), and registers every tool not in `_disabled_tools(config.mcp)`.
- **Transport-aware `local_files` (`_effective_config()`):** once `run_async()` knows whether `transport == 'stdio'`,
  if `local_files` was not explicitly set in `config.mcp.model_fields_set`, `_effective_config()` sets `local_files` to
  `True` for `stdio` and `False` for network transports, updates `ToolState` and registered tools if needed, and logs a
  security warning if `local_files` is enabled on a network transport.
- **Task group and shutdown (`run_async()`):** runs `_watch_config()` and (on POSIX) `_watch_signals()` alongside
  `run_stdio_async()`, `run_sse_async()`, or `run_streamable_http_async()` in an `anyio` task group. In the outer
  `finally` block, a shielded `anyio.CancelScope(shield=True)` runs `self.__tool_state.close()` in a worker thread so
  jobs are cancelled, worker pools stop after in-flight calls complete, and ROM caches flush even when the server is
  cancelled.

#### Live Reload and Signal Watching (`server.py`)

- **File watcher (`_watch_config()`):** `_watch_targets()` computes watch directories, desired directories, and target
  config paths for either an explicit `config_file` or all `CONFIG_FILE_NAMES` under `config_dir()`, resolving symlinks
  and falling back to `_nearest_existing_dir()` when the config directory does not exist yet. `watchfiles.awatch()`
  watches non-recursively with a 300 ms debounce and 50 ms step; when a relevant file or ancestor directory changes, it
  calls `controller.reload()` and restarts the watcher if the set of watch directories changed (for example, after the
  config directory is created or a symlink target moves).
- **Signal watcher (`_watch_signals()`):** on platforms providing `SIGHUP` or `SIGUSR1`, `anyio.open_signal_receiver()`
  dispatches `SIGHUP` to `log_manager.reopen()` (in a thread) and `SIGUSR1` to `controller.reload()`.
- **Atomic reload sequence (`MCPServerController.reload()`):** serialized by `self.__reload_lock` (`anyio.Lock`):
  1. Loads and validates the new `Config`; on `ConfigError`, logs the error and returns `False` without touching live
     state.
  2. Runs `_apply_reload()` in a worker thread while holding `jobs.paused('reload')` (cancelling and waiting for any
     running job) and `tool_state.write_lock()` (waiting for in-flight tool calls and blocking new ones): prepares
     logging via `LogManager.prepare()` (returning `False` on `OSError`), calls `reload_plugin_modules(old, new)`,
     calls `tool_state.update(effective_config)` and `tool_state.start_caching_dats()`, and commits the prepared
     logging change.
  3. Warns if any non-reloadable field (`transport`, `host`, `port`) changed, warns on unknown disabled tools and
     network `local_files`, reconciles registered tools on `MCPServer` via `__update_tools()`, updates `self.__config`,
     and sends `session.send_tool_list_changed()` to all tracked active sessions when the exposed tool set changed.

#### Logging and Live Reopening (`logging.py`)

`LogManager` manages root-logger handlers under a `threading.Lock`, preserving CLI `--log-level` and `--log-file`
overrides across reloads:

- **Two-phase `prepare(config)` / `apply()`:** opens a replacement `_ManagedFileHandler` (creating missing parent
  directories) *before* modifying active handlers, and closes any unused replacement if reload fails before `apply()`.
  Unchanged log file paths remain open across reloads.
- **Console vs. file levels:** mirrors the CLI logging model—`StreamHandler(sys.stderr)` logs at `ERROR` when a log
  file is active and at the configured level otherwise; when both a log file and `CRITICAL` are configured, the root
  logger level is set to `ERROR` so `ERROR` records reach stderr while the file handler filters to `CRITICAL`.
- **`_ManagedFileHandler` and `reopen()`:** `close_permanently()` sets a `__retired` flag under the handler lock so
  records emitted after removal are dropped instead of reopening the old file, while `reopen()` (triggered by `SIGHUP`)
  flushes, closes, and reopens `handler.stream` in place for external log rotation.

### Layer 2: Tool Assembly, Dispatch, Worker Pool, and Background Jobs

#### Tool Assembly and Filtering (`tools/__init__.py`, `_dispatch.py`)

- `TOOL_NAMES` enumerates all registered tool names (currently 59 static tools plus dynamic `HASH_TOOL_NAMES` generated
  from `available_file_hashes()`, plus `config_setup` and job tools).
- `LOCAL_ONLY_TOOLS` lists the 17 tools gated on `mcp.local-files`: `cache_prune`, `container_cp`, `rom_fs_cp`,
  `config_get`, `config_set`, `config_setup`, `db_clean`, `db_update`, `patch_auto_apply`, `patch_auto_list`,
  `rom_report`, `dat_report`, `lr_report`, `ra_report`, `manage`, `job_status`, and `job_cancel`.
- `create_tools()` builds tools from 8 family modules (`_config`, `_hash`, `_rom`, `_patch`, `_container`, `_dat`,
  `_report`, `_lookup`) sharing a `ToolContext(state)`, orders them by `_TOOL_ORDER`, and wraps each with
  `wrap_tool(state, name, fn)`.
- `create_job_tools(state)` returns the async job tools (`manage`, `job_status`, `job_cancel`) from `tools/manage.py`,
  which run in the server process rather than in workers. Per `packages/frit-frontend-mcp/AGENTS.md`, `job_status` and
  `job_cancel` do not acquire `ToolState.read_lock()` so they stay responsive during reloads.

#### Concurrency, Worker Pool, and Dispatch (`_dispatch.py`)

- **Writer-preferring `_RWLock`:** coordinates concurrent tool calls (`read_lock()`) with live reloads (`write_lock()`).
  New readers block while a writer is waiting, preventing reloads from starving under continuous tool traffic.
- **`wrap_tool()`:** acquires `read_lock()`, rejects `LOCAL_ONLY_TOOLS` when `state.snapshot.local_files` is `False`,
  and either runs `fn` inline (when `state.workers == 0`) or dispatches to `state.run_tool(name, args, kwargs)`. For
  `dat_match` calls using default configured DATs (`_waits_for_dats()`), `wrap_tool()` calls `state.wait_for_dats()`
  *before* claiming a worker process so background DAT-caching tasks sharing the same pool cannot deadlock waiting for
  workers. Caught exceptions (`ToolError`, `FRITException`, `OSError`, `ValueError`, `KeyError`, `NotImplementedError`)
  have internal submission-cache paths redacted via `_redact_submission_paths()` and are surfaced as `ToolError`.
- **Lazy `_WorkerPool`:** created under `__pool_lock` on first use when `concurrency.worker_processes > 0`. Each worker
  runs `_initialize_worker()`, which redirects logs to the parent's `QueueListener` + `ForwardHandler`, loads configured
  plugin modules, and constructs a worker-local `ToolState(..., in_worker=True)` (which calls `apply_core_settings()`
  and sets `workers == 0` inside the worker) and tool table `_WORKER_TOOLS`.
- **Broken-pool recovery:** if `ProcessPoolExecutor` raises `BrokenProcessPool` (in `run_tool()`, `start_job()`, or
  `__cache_dats()`), `__discard()` detaches the pool and shuts it down with `wait=False, cancel_futures=True` so the
  next call lazily starts a fresh pool.
- **Background DAT cache warming (`start_caching_dats()`):** when `config.dats` exists and
  `config.cache.dat.disk_entries > 0`, launches a daemon thread `frit-dat-cache` running `populate_cache()` through a
  `_CancellableExecutor` backed by either the worker pool (for a directory with workers enabled) or a 1-thread
  `ThreadPoolExecutor`. On reload or shutdown, `__stop_workers()` cancels pending DAT tasks and joins the thread before
  shutting down workers.

#### Background Job Lifecycle (`_jobs.py`, `_dispatch.py`)

- **`JobManager`:** guards all state under a single reentrant `Condition`. Runs at most one active `Job` at a time in a
  daemon thread (`frit-job`), retaining the last job so clients can query its final state after completion. Rejects new
  starts with `JobError` while another job is running, while `paused()` is active (e.g., during reload), or after
  `close()`.
- **`Job` and `JobStatus`:** tracks `job_id` (UUID4 hex), `state` (`JobState`: `running`, `cancelling`, `cancelled`,
  `failed`, `done`), `reason`, `phase` (`JobPhase`: `scan`, `write`), `completed`, `total`, `scanned`, and `summary`.
  `JobStatus.overall` returns `(scanned + completed, scanned + total)` so reported progress never decreases across the
  `scan` -> `write` transition, as required by MCP progress notifications.
- **Cross-process cancellation:** `_WorkerPool` allocates a lock-free `c_byte` shared-memory value (`cancel_flag`).
  `_JobCancelled` wraps `job.cancelled` locally and implements `__reduce__` to unpickle in workers as
  `_worker_cancelled_function()`, which reads `cancel_flag.value != 0`. Using a `c_byte` instead of
  `multiprocessing.Event` prevents a killed worker from leaving an internal semaphore/lock permanently held.
  `start_job()` resets `cancel_flag` to `0`, wraps the worker pool in `_CancellableExecutor`, registers `cancel()` on
  `job.on_cancel()`, and awaits `executor.finish()` in `finally` before returning.

### Layer 3: Submissions, I/O Staging, and Worker ROM Cache

#### Content-Addressed Submission Cache (`submissions.py`)

`SubmissionStore` caches Base64-submitted files on disk under `mcp.submission-cache`:

- **Keying without upfront full decode:** `decoded_size()` checks `mcp.max-submission-size` before decoding. Single
  files are keyed by `SHA-256(SHA-256(base64_ascii) + b'/' + safe_filename)`; multi-file sets (`files` mapping) require
  strict `set_filename()` plain basenames and are keyed by `SHA-256(b'set\0' + sorted(name + b'\0' + text_digest))`.
- **Chunked decoding and atomic publication:** `decode_chunks()` validates and decodes 4 MiB Base64 chunks (enforcing
  strict `validate=True` and rejecting excess data after `=` padding) into a `tmp-<uuid>` directory, then publishes it
  to the `<sha256>` entry directory with `frit.core.util.replace_file()`.
- **Two-level cross-process locking:** an exclusive `FileLock` on `cache.lock` serializes all directory mutations,
  lookups, and eviction. Each entry and temp directory has a sibling `<name>.lock` file: active readers hold a shared
  lock for the duration of the tool call, writers hold an exclusive lock on `tmp-<uuid>.lock`, and `_delete_dir()`
  only deletes a directory if it can acquire its `.lock` non-blockingly exclusively—so in-use entries are never deleted
  and orphaned `tmp-*` directories are cleaned up once their writer exits.
- **LRU eviction (`__trim()`):** updates entry `mtime` on both entry open and release, and evicts oldest unused
  entries after stores and releases until both `max_entries` and `max_disk_usage` (defaulting from filesystem capacity)
  are satisfied. Validates `_ENTRY_RE` / `_TEMP_RE` names before deletion so unrelated files in a shared directory are
  never touched.

#### Input/Output Staging (`_io.py`) and Shared Tool Context (`tools/_context.py`)

- **`ToolInputs`:** resolves `file()` and `source()` (which also permits local directories) across the three input
  forms (`files` + `filename`, `data` + `filename`, or `file_path`), enforcing mutual exclusion and rejecting local
  paths when `mcp.local-files` is `False`. Provides `patch()` and `container()` context managers and `excluded()` format
  exclusion normalization.
- **`ToolOutputs`:** stages single-file (`file()`) and multi-file (`files()`) outputs inside a `.frit-`
  `TemporaryDirectory` (in `destination.parent` when `output_path` is given, so publication is same-filesystem),
  publishing via `publish_new_output()` or `publish_outputs()` (primary file last). When `output_path` is omitted,
  `file_result()`, `files_result()`, and `binary_result()` encode outputs as Base64 and enforce `mcp.max-cat-size`.
- **`ToolContext` (`tools/_context.py`):** bundles `state`, `inputs`, and `outputs` with shared helpers (`rom_options()`,
  `dat_disk_cache()`, `container_writer()`, `_database()`, `_database_collection()`, `_for_databases()`, and safe local
  tree extraction via `copy_name()`, `copy_destination()`, and `copy_tree()` rejecting symlinks, junctions, NUL bytes,
  and Windows reserved names).

#### Worker-Local ROM Cache and Path Sanitization (`_worker.py`)

- **`ROMCache`:** process-local LRU cache (sized from `submissions.max_entries`, minimum 1) mapping
  `(path, format, skip_rom, skip_container, follow_playlists, raw_fallback)` to `_CachedROM(rom, RLock, dependencies)`.
  Uses `KeyedLock` to deduplicate concurrent loads of the same key and holds each entry's `RLock` while yielded because
  `ROM` instances are not thread-safe. Tracks accessed paths with `frit.core.util.track_path_dependencies()` during both
  initial load and on-demand reads, invalidating entries when any dependency's `path_fingerprint()` changes (ignoring
  unrelated `mtime` changes on ancestor directories of missing paths).
- **Path sanitization:** `sanitize_paths()` replaces cached submission paths with `safe_filename(client_filename)` in
  returned metadata and error strings; `relative_paths()` strips server root prefixes from configured DAT paths when
  `local_files` is `False`.
- **Shared loaders:** `_load_rom()` (always disabling `autopatch=False` for submitted files, and rejecting ambiguous
  multi-format detection with `ToolError` instead of prompting), `_local_rom()` (integrating persistent on-disk ROM
  cache only for server-local files, never Base64 uploads), `_load_patch()`, `_load_container()`, and `load_dat()`.

## Alternatives Considered

### Alternative A: Decoding Base64 Submissions Only In-Memory (`BytesIO`)

Passing decoded Base64 payloads as in-memory streams directly to `frit.core` instead of caching them in
`SubmissionStore`.

- **Pros:** avoids disk I/O, temporary directories, lock files, and LRU eviction logic.
- **Cons:** breaks path-based multi-file ROMs (such as CUE/BIN sets), prevents reusing path-keyed core caches across
  sequential tool calls, and holds full ROM images (potentially hundreds of MiB) in RAM in both parent and worker
  processes.
- **Reason for Rejection:** `SubmissionStore` supports multi-file sets, keeps memory usage bounded via 4 MiB chunked
  streaming, and lets repeated calls reuse cached files and parsed ROMs.

### Alternative B: Running All Tool Calls Directly in the Async Event Loop or Threads

Executing tool calls inside the server process with `anyio.to_thread.run_sync()` instead of a `ProcessPoolExecutor`.

- **Pros:** simpler dispatch with no multiprocessing pickling constraints, log queue forwarding, or worker startup cost.
- **Cons:** CPU-heavy hashing and decompression contend on the GIL (on GIL-enabled builds), native extension crashes
  take down the entire MCP server, and reloading plugins cannot isolate worker state cleanly.
- **Reason for Rejection:** `ProcessPoolExecutor` provides parallel execution and crash containment (`BrokenProcessPool`
  recovery), while `concurrency.workers = 0` remains available for in-process execution.

### Alternative C: Using `multiprocessing.Event` for Cross-Process Job Cancellation

Sharing a `multiprocessing.Event` between the server process and workers instead of a lock-free `c_byte`.

- **Pros:** standard Python synchronization primitive with explicit `set()`/`is_set()` API.
- **Cons:** `multiprocessing.Event` relies on an underlying OS semaphore/lock; if a worker process is killed (`SIGKILL`
  or crash) while holding that lock, the server process can deadlock permanently when checking or setting the event.
- **Reason for Rejection:** a lock-free shared-memory `c_byte` (`context.Value('b', 0, lock=False)`) eliminates the
  killed-worker deadlock hazard.

### Alternative D: Allowing `mcp.local-files` by Default on All Transports

Defaulting `mcp.local-files` to `True` uniformly regardless of transport.

- **Pros:** uniform behavior across `stdio`, `sse`, and `streamable-http` with no `_effective_config()` override.
- **Cons:** exposes server filesystem read/write access and configuration mutation to any network client able to reach
  an HTTP/SSE socket by default.
- **Reason for Rejection:** defaulting `local_files` to `True` only for `stdio` and `False` for network transports
  enforces safe-by-default remote operation while preserving frictionless local `stdio` use.

### Alternative E: Blocking `job_status` / `job_cancel` on `ToolState.read_lock()`

Wrapping `job_status` and `job_cancel` with `wrap_tool()` like ordinary tools.

- **Pros:** uniform wrapper path for all tools.
- **Cons:** during a live reload, `reload()` holds `jobs.paused('reload')` (waiting for the running job to stop) and
  `ToolState.write_lock()`; clients polling `job_status` or issuing `job_cancel` would block until the reload finishes.
- **Reason for Rejection:** running job tools directly against `JobManager` without `ToolState.read_lock()` keeps job
  inspection and cancellation responsive during reloads.

## Non-Functional Requirements

- **Runtime compatibility:** `frit-frontend-mcp` must run on Python 3.15 or newer and declare exact version pins
  (`==<VERSION>`) on `frit-core`, `frit-config`, and `frit-frontend-common`.
- **Protocol stream purity:** on `stdio` transport, framework code must never write logs or diagnostics to stdout;
  console logs must target `sys.stderr`.
- **Security isolation:** when `mcp.local-files` is `False`, local path arguments and all `LOCAL_ONLY_TOOLS` must be
  rejected before accessing the filesystem, and internal submission-cache paths must be redacted from results and
  errors.
- **Reload atomicity and resilience:** failed configuration, logging, or plugin reloads must leave the previous active
  `Config`, handlers, plugins, and tool registrations intact.
- **Thread and cross-process safety:** `ToolState`, `JobManager`, `LogManager`, `ROMCache`, and `SubmissionStore` must
  be safe under concurrent threads (including free-threaded CPython), and `SubmissionStore` must be safe under concurrent
  processes on POSIX and Windows.
- **Pickling discipline:** exceptions raised out of worker-pool tasks must be pickleable and unpickleable so they do not
  corrupt `ProcessPoolExecutor`.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Worker-pool crash or unpickleable exception (`BrokenProcessPool`):** a native crash or unpickleable exception in a
  worker kills the pool.
  - *Mitigation:* `run_tool()`, `start_job()`, and `__cache_dats()` catch `BrokenProcessPool`, call `__discard()` to
    tear down the broken pool without blocking, and surface a `ToolError` / `FAILED` job status so subsequent calls
    start a fresh pool. `packages/frit-frontend-mcp/AGENTS.md` mandates pickleable task exceptions.
- **Multiprocessing start-method and lock-ordering hazards:** `ToolState.__workers()` uses the platform default
  `multiprocessing.get_context()` (which may be `fork` on some POSIX setups if threads or locks are active) and
  `_initialize_worker()` calls `load_plugin_modules()` before `ToolState.__apply()` calls `apply_core_settings()`
  (the reverse of parent startup when `create_server_controller()` runs `load_plugin_modules()` before `ToolState()`).
  - *Mitigation:* `_RWLock` write lock is always acquired after `jobs.paused()` in `reload()`, and `SubmissionStore`
    always acquires `cache.lock` before any per-entry `.lock` (preventing AB-BA deadlocks).
- **Shutdown blocking on in-flight worker tasks:** `ToolState.close()` calls `pool.executor.shutdown(wait=True)` inside
  a shielded `CancelScope`; a hung worker task can delay server exit.
  - *Mitigation:* active jobs receive `cancel_flag = 1` and pending DAT-cache tasks are cancelled before waiting on
    workers.
- **Non-atomic output fallback:** `ToolOutputs.file()` / `files()` rely on `publish_new_output()` / `publish_outputs()`;
  on filesystems lacking hard links and exclusive rename, a concurrently created destination file can be replaced.
  - *Mitigation:* documented in `doc/user/mcp/README.md`, and `ToolOutputs` checks `os.path.lexists(destination)` up
    front and stages in `destination.parent`.
- **Coarse filesystem `mtime` granularity in `SubmissionStore`:** OS `mtime` ticks can lag by tens of milliseconds, so
  entries used nearly simultaneously may evict in either order.
  - *Mitigation:* active readers hold shared `.lock` files, so in-use entries are never evicted regardless of `mtime`.

### Security Implications

- **Network exposure with `mcp.local-files = true`:** `frit-frontend-mcp` does not implement HTTP authentication or
  authorization; anyone able to reach the HTTP/SSE socket gains the server account's filesystem read/write access when
  `local_files` is enabled.
  - *Mitigation:* `local_files` defaults to `False` on network transports, `_warn_local_files()` logs an explicit
    warning if enabled over network, and `LOCAL_ONLY_TOOLS` are unregistered when `local_files` is `False`.
- **Path traversal and symlink attacks:** malicious filenames in Base64 uploads or archive extractions could attempt
  directory traversal, NUL injection, or symlink/junction writes.
  - *Mitigation:* `safe_filename()` / `set_filename()` strip or reject path separators, `.`, `..`, and NUL bytes;
    `ToolContext.copy_name()` / `copy_destination()` / `copy_tree()` reject symlinks, junctions, and Windows reserved
    names; `_redact_submission_paths()`, `sanitize_paths()`, and `relative_paths()` hide internal server paths.
- **Unbounded Base64 payloads before transport parsing:** `SubmissionStore` enforces `mcp.max-submission-size` and
  `ToolOutputs` enforces `mcp.max-cat-size`, but the Base64 string is already received in memory by the MCP transport
  layer before `SubmissionStore` runs.
  - *Mitigation:* `decode_chunks()` avoids doubling memory during decoding (4 MiB chunks), and `decoded_size()` rejects
    oversized inputs before writing to disk.

### Scalability Limits

- **Single active background job:** `JobManager` allows only one concurrent long-running job (such as `manage`),
  returning `JobError` if a second is started.
- **Worker-pool memory multiplication:** each worker process in `_WorkerPool` independently loads all configured plugin
  modules and maintains its own `ROMCache` (`maxsize = max(submissions.max_entries, 1)`).
- **Submission cache contention under high concurrency:** `SubmissionStore` serializes cache lookups and trims on a
  single `cache.lock` file, though Base64 decoding and file writes run outside `cache.lock`.

## Future Improvements

- **Explicit multiprocessing start method:** selecting `spawn` or `forkserver` explicitly in `ToolState.__workers()`
  would eliminate POSIX `fork`-after-threads hazards completely.
- **Multiple retained job records:** keeping a bounded ring buffer of recent completed `JobStatus` entries in
  `JobManager` would prevent a new job from immediately erasing the previous job's final status before a client polls it.
- **Graceful reload timeout for long-running jobs:** adding a configurable timeout when `reload()` waits on
  `jobs.paused('reload')` would bound reload latency if a job is blocked on slow storage I/O.

## Additional Resources

- [doc/user/mcp/README.md](../user/mcp/README.md): user-facing MCP server guide covering startup options, transports,
  file submission modes, caching, and tool reference.
- [doc/user/CONFIG.md](../user/CONFIG.md): configuration schema including the `mcp`, `concurrency`, `cache`, and
  `logging` sections and reload semantics.
- [doc/designs/plugin-api.md](plugin-api.md): baseline design for plugin loading and live reload used by
  `MCPServerController`.
- [doc/designs/cli-base.md](cli-base.md): baseline CLI design covering how `frit mcp` delegates to
  `frit.frontend.mcp.cli.main`.
- [packages/frit-frontend-mcp/AGENTS.md](../../packages/frit-frontend-mcp/AGENTS.md): normative rules for MCP file
  access, `LOCAL_ONLY_TOOLS`, Base64 I/O, jobs, and worker exception pickling.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This section documents the baseline implementation of an existing subsystem. No source code changes are proposed by this
document; `doc/designs/mcp-base.md` is covered by the existing `doc/**.md` `CC-BY-SA-4.0` annotation in `REUSE.toml`.

### Existing Implementation Inventory

#### 1. Package Definition, Entry Point, and Lifecycle

- **`packages/frit-frontend-mcp/pyproject.toml`**: defines `frit-frontend-mcp`, the `frit-mcp` console script
  (`frit.frontend.mcp.__main__:main`), Python `>=3.15` constraint, exact-pinned `frit-*` dependencies, server
  dependencies (`mcp`, `pyyaml`, `tomli-w`, `rich-click`, `starlette`, `uvicorn`, `watchfiles`), and extras (`all`,
  `native`, `remote`).
- **`packages/frit-frontend-mcp/frit/frontend/mcp/__init__.py`**: public exports (`create_server`, `main`,
  `unknown_disabled_tools`).
- **`packages/frit-frontend-mcp/frit/frontend/mcp/__main__.py`**: module entry point invoking `cli.main()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/cli.py`**: `_ServerCommand` and `main` Click command handling startup
  options, parent `--config-file` inheritance, `LogManager`, and `anyio.run(controller.run_async(...))`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/server.py`**: `_disabled_tools()`, `_effective_config()`,
  `unknown_disabled_tools()`, `_SessionTracker`, `_watch_targets()`, `_is_relevant_change()`, `_available_signals()`,
  `MCPServerController`, `_watch_config()`, `_watch_signals()`, `create_server_controller()`, `config_setup`
  elicitation tool, and `create_server()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/logging.py`**: `_ManagedFileHandler` and `LogManager` (`configure()`,
  `prepare()`, `reopen()`, `close()`).

#### 2. Tool Assembly, Dispatch, Worker Pool, and Jobs

- **`packages/frit-frontend-mcp/frit/frontend/mcp/_dispatch.py`**: `LOCAL_ONLY_TOOLS`, `HASH_TOOL_NAMES`, `TOOL_NAMES`,
  `_ToolSnapshot`, `_RWLock`, `_CancellableExecutor`, `_WorkerPool`, `_JobCancelled`, `ToolState`, `_initialize_worker()`,
  `_worker_cancelled_function()`, `_call_tool()`, `_waits_for_dats()`, `_redact_submission_paths()`, and `wrap_tool()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py`**: `JobState`, `JobPhase`, `JobError`, `JobStatus`, `Job`,
  `_run()`, and `JobManager`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/__init__.py`**: `_TOOL_ORDER`, `SubmittedPatch`,
  `create_tools()`, and `create_job_tools()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/_context.py`**: `ToolFunction`, `_database()`,
  `_database_collection()`, `_for_databases()`, `_database_collections()`, and `ToolContext`.

#### 3. Submissions, I/O Staging, and Worker Helpers

- **`packages/frit-frontend-mcp/frit/frontend/mcp/submissions.py`**: `DECODE_CHUNK_SIZE`, `LOCK_FILE`,
  `DIR_LOCK_SUFFIX`, `TEMP_PREFIX`, `decode_chunks()`, `decoded_size()`, `text_digest()`, `safe_filename()`,
  `set_filename()`, and `SubmissionStore`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_io.py`**: `ExclusionRegistry`, `excluded()`, `output_set()`,
  `ToolInputs`, and `ToolOutputs`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py`**: `ROMOptions`, `FormatKind`, `_CachedROM`, `ROMCache`,
  `sanitize_paths()`, `relative_paths()`, `format_id()`, `format_ids()`, `detect()`, `_load_rom()`, `_rom()`,
  `_local_rom()`, `_load_patch()`, `_load_container()`, `load_dat()`, and worker-side tool execution functions.

#### 4. Test Suite Coverage

- **`tests/frontend/mcp/test__main.py`**: verifies importing `frit.frontend.mcp.__main__` does not start the server.
- **`tests/frontend/mcp/test_cli.py`**: CLI help, `NO_COLOR`/TTY help color, transports (`stdio`, `http`, `sse`),
  `raise_open_file_limit()`, `--config-file` and parent `frit -c` inheritance, invalid config/plugin failures, port
  range validation, and logging options.
- **`tests/frontend/mcp/test_server.py`**: `create_server()` defaults, disabled/unknown tools, `TOOL_NAMES`,
  transport-aware `local_files`, `_SessionTracker` middleware, signal/watcher helpers, `run_async()`, `config_setup`
  local-files gating, and tool invocation.
- **`tests/frontend/mcp/test_reload.py`**: `LogManager` live switching and `reopen()`, live config/plugin reload, tool
  list updates, session notifications, and failed-reload rollback.
- **`tests/frontend/mcp/test_dispatch.py`**: `ToolState` worker pool, `_RWLock`, `_CancellableExecutor`, broken-pool
  recovery, DAT background caching, `wrap_tool()` local-files enforcement, and submission path redaction.
- **`tests/frontend/mcp/test_jobs.py`**: `JobManager` / `Job` lifecycle, phase progress monotonicity, cancellation,
  `paused()`, and `close()`.
- **`tests/frontend/mcp/test_submissions.py`**: `SubmissionStore` single/multi-file submissions, Base64 chunked
  decoding, filename sanitization, LRU eviction by count and disk usage, cross-process/Windows locking, crash leftover
  cleanup, damaged-entry recovery, `stat()`, and `prune()`.
- **`tests/frontend/mcp/test_io.py`**: `ToolInputs` / `ToolOutputs` Base64 vs. local-path handling, reload reactivity,
  and staged output publishing.
- **`tests/frontend/mcp/test__worker.py`**: `ROMCache` path-dependency invalidation, concurrent access, and shared
  loader error handling.

#### 5. Documentation

- **`doc/designs/mcp-base.md`**: this baseline design document.
- **`doc/user/mcp/README.md`**: user-facing MCP server guide.
- **`packages/frit-frontend-mcp/AGENTS.md`**: normative rules for MCP file access, Base64 I/O, and background jobs.

### Verification Plan

Run the targeted MCP base test suite from the repository root:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/frontend/mcp/test__main.py \
  tests/frontend/mcp/test_cli.py \
  tests/frontend/mcp/test_server.py \
  tests/frontend/mcp/test_reload.py \
  tests/frontend/mcp/test_dispatch.py \
  tests/frontend/mcp/test_jobs.py \
  tests/frontend/mcp/test_submissions.py \
  tests/frontend/mcp/test_io.py \
  tests/frontend/mcp/test__worker.py
```

When modifying Python code in this subsystem, also run the full test suite (including the free-threaded CPython build)
and static checks:

```bash
uv run --no-group pex-bootstrap --locked pytest
uv run --no-group pex-bootstrap --locked --isolated --python 3.15t --all-extras pytest
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r .
```

For documentation-only changes to this design document, run the required checks specified in `AGENTS.md` (running
`reuse lint` last after all other checks complete):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

--------------------------------------------------------------------------------

*Bootstrapped as a baseline design document using the Elephant-and-Goldfish Model (EGM).*
