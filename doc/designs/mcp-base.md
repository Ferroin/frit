# FRIT MCP Server Base Framework

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

> **Note:** [Logging, Warning, and Exception Handling Overhaul](errors.md) supersedes what this document says about logging
> defaults, log files, and the options inherited from `frit`.

`frit.frontend.mcp` is the Model Context Protocol (MCP) server frontend for FRIT (Ferroin's ROM Indexing Tool), packaged
as the independently publishable `frit-frontend-mcp` distribution for Python 3.15 and newer. It exposes FRIT's ROM,
container, patch, DAT (ROM catalog and checksum database), managed database, cache, configuration, collection
management, hashing, and diagnostic operations as MCP tools over `stdio`, `sse`, or `streamable-http` transports, run
via the standalone `frit-mcp` console script, `python -m frit.frontend.mcp`, or `frit mcp`.

This baseline design document covers the core MCP server framework:

- **Entry point, transports, and server lifecycle (`__main__.py`, `cli.py`, `server.py`, `logging.py`):** startup CLI
  options and `frit mcp` integration, transport selection, transport-aware `mcp.local-files` defaults, live
  configuration/plugin reload via file watching and POSIX signals, active-session tool-list notifications, and live
  log-file management and reopening.
- **Tool registration, dispatch, worker pool, shared context, and background jobs (`_dispatch.py`, `_jobs.py`,
  `tools/__init__.py`, `tools/_context.py`):** tool assembly and dynamic enable/disable filtering, writer-preferring
  reader-writer locking, process-pool dispatch with log forwarding and broken-pool recovery, background DAT cache
  warming, error path redaction, shared tool context, and single-active background job lifecycle (`JobManager`).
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
- **Job (`Job`, `JobManager`):** a long-running background operation (`manage`, `dat_generate`, or `dat_fixdat`) that
  runs in a daemon thread of the server process, outlives the starting tool call, reports monotonic progress across
  phases (`scan`, `write`), and can be polled (`job_status`) or cancelled (`job_cancel`).
- **Local files (`mcp.local-files`):** the configuration gate controlling whether MCP tools may read or write
  server-local filesystem paths and whether `LOCAL_ONLY_TOOLS` are registered. Defaults to `True` on `stdio` and `False`
  on network transports unless explicitly set in the configuration file.
- **Local-only tool (`LOCAL_ONLY_TOOLS`):** one of the 19 MCP tools that operate on server-local files, directories,
  configuration, databases, or jobs and are only registered when `mcp.local-files` is enabled.
- **Submission cache (`SubmissionStore`):** the cross-process, lock-protected, content-addressed LRU disk cache holding
  decoded Base64 file submissions so repeated calls reuse on-disk paths and core caches.
- **Tool snapshot (`_ToolSnapshot`):** a frozen dataclass capturing the active configuration values needed by tools,
  replaced under `ToolState.write_lock()` during reloads.
- **Worker pool (`_WorkerPool`):** the lazily created `ProcessPoolExecutor` (sized by the `concurrency.workers` config
  key, resolved to `ConcurrencyConfig.worker_processes`) with a parent-process log `QueueListener` + `ForwardHandler`
  and a shared-memory `c_byte` cancellation flag.

## The Problem

Exposing FRIT as a long-lived MCP server for AI agents introduces six problems that do not exist in a one-shot CLI:

1. **Remote vs. local security boundary:** MCP servers can run either locally over `stdio` (trusted local user) or over
   HTTP/SSE (potentially shared network). Network clients must not be able to read arbitrary server files, overwrite
   server configuration, or learn internal cache paths from error messages unless explicitly authorized via
   `mcp.local-files`.
2. **Stateless Base64 uploads vs. path-based core APIs:** remote clients cannot pass local file paths, yet FRIT's core
   format readers, archive containers, and multi-file ROMs (such as CUE/BIN sets) operate on filesystem paths and benefit
   from caching repeated lookups across sequential tool calls (e.g., `rom_format_detect` followed by `rom_info` and
   `dat_match`).
3. **Long-lived configuration and plugin reloads without restarts:** users edit `config.yaml` or rotate log files while
   the MCP server is running. Reloads must swap configuration, plugins, logging, DAT caches, worker pools, and exposed
   tool lists in a serialized, rollback-safe sequence without corrupting in-flight tool calls or leaving stale worker
   state.
4. **Parallelism, isolation, and crash containment:** CPU- and I/O-heavy ROM hashing, decompression, and DAT matching
   should run concurrently across worker processes without blocking the async event loop, and a crashing native
   extension or killed worker must fail only the affected call and recover for subsequent calls.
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
- **Serialized live reloads and log reopening:** watch the configuration file (including missing directories and
  symlinks) and handle `SIGUSR1` (reload) and `SIGHUP` (log reopen) on POSIX systems; coordinate reloads with in-flight
  tool calls via a writer-preferring reader-writer lock, pause/cancel active jobs, restart worker pools, update
  registered tools, and notify active sessions via `send_tool_list_changed()`.
- **Crash-resilient worker pool and background DAT warming:** dispatch tool calls to a lazy `ProcessPoolExecutor` (or
  run inline when `concurrency.workers` is `0`), forward worker logs to the server's logger, discard and recreate broken
  pools on `BrokenProcessPool` or `StopReason.WORKER_LOST`, and pre-warm configured DAT disk caches in the background.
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

None. This document captures the baseline design of the existing `frit.frontend.mcp` base framework.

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
- **When:** `_watch_config()` (after debounce) or `_watch_signals()` triggers `controller.reload()` (or
  `log_manager.reopen()` on `SIGHUP`).
- **Then:** `reload()` serializes the reload, validates the new config, pauses/cancels any running job, acquires
  `ToolState.write_lock()`, prepares any new log file via `LogManager.prepare()`, reloads plugins, updates `ToolState`
  (stopping old workers and restarting DAT warming), adds/removes tools on `MCPServer`, and notifies active sessions via
  `send_tool_list_changed()`. If config loading or pre-plugin log preparation fails, the server logs the error and keeps
  the previous active config, handlers, plugins, and tool registrations (though any running job cancelled during pause
  stays cancelled).

### CUJ 4: Running and cancelling a long-running background job

- **Given:** a client with `mcp.local-files` enabled starts `manage`, then polls `job_status` and later calls
  `job_cancel`.
- **When:** `ToolState.start_job()` launches the job thread under `JobManager` with a `_CancellableExecutor` and
  shared-memory `cancel_flag` (or inline without a pool when `concurrency.workers` is `0`).
- **Then:** `manage` returns immediately with the `job_id`; `job_status` and `job_cancel` answer without waiting on
  `ToolState.read_lock()` (remaining responsive even during a reload); cancellation sets `cancel_flag` to `1`, cancels
  unstarted worker futures, waits for in-flight tasks to finish, and transitions the job to `cancelled`.

## Technical Plan (Architecture)

### High-Level System Architecture

`frit-frontend-mcp` depends on exact-pinned versions of `frit-core`, `frit-config`, and `frit-frontend-common`, plus
`mcp`, `starlette`, `uvicorn`, `watchfiles`, `rich-click`, `pyyaml`, and `tomli-w`. No package outside `frit.frontend`
may import `frit.frontend.mcp`; `frit-frontend-cli` discovers `frit.frontend.mcp.cli.main` optionally at runtime via
`importlib.util.find_spec()`. Shared non-UI frontend helpers live in `frit.frontend._common` (`workers`, `rom_cache`,
`rom_info`, `dat_load`, `container`, `match_hashes`, `scan`, `write`).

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
| Layer 2: Tool Assembly, Dispatch, Workers, Shared Context & Jobs            |
|  (_dispatch.py, _jobs.py, tools/__init__.py, tools/_context.py)             |
|  - create_tools() -> wrap_tool() (RWLock, local_files gate, path redaction) |
|  - create_job_tools() -> JobManager / Job (server-process daemon thread)    |
|  - ToolState: _ToolSnapshot, _WorkerPool, _CancellableExecutor, DAT warming |
|  - ToolContext: binds ToolState, ToolInputs, ToolOutputs & domain helpers   |
+------------------+-----------------------------------+----------------------+
                   | executes in worker or inline      | shared helpers
                   v                                   v
+-----------------------------------------+ +---------------------------------+
| Layer 3: Submissions, Staging & Cache   | | frit.frontend._common           |
|  (submissions.py, _io.py, _worker.py)   | |  - workers (ForwardHandler,     |
|  - SubmissionStore (LRU disk cache)     | |    apply_core_settings, logs)   |
|  - ToolInputs / ToolOutputs             | |  - rom_cache / rom_info / write |
|  - ROMCache (process-local LRU cache)   | |  - dat_load / container / scan  |
+-----------------------------------------+ +---------------------------------+
```

**Execution contexts:** the server spans three distinct execution contexts:

1. **Async event loop:** MCP transport handlers, `_watch_config()`, `_watch_signals()`, `reload()` coordination,
   `config_setup` (elicitation), `job_status`, `job_cancel`, and `manage` startup.
2. **Server-process threads:** the `frit-job` daemon thread (one active background job), the `frit-dat-cache` daemon
   thread (background DAT warming), the reload worker thread (`_apply_reload()`), and inline tool calls when
   `concurrency.workers` is `0`.
3. **Worker child processes (`_WorkerPool`):** complete wrapped tool calls, parallel `manage` subtasks, and parallel
   directory DAT-caching tasks when `concurrency.workers > 0`.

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

- **`create_server_controller()` vs. `create_server()`:** `create_server_controller()` is the full lifecycle factory
  returning an `MCPServerController` (with reload, file/signal watching, and shutdown); `create_server()` is the
  lightweight public convenience wrapper returning just its `MCPServer` instance for callers/tests that manage execution
  directly.
- **Startup initialization:** `create_server_controller()` loads plugin modules via `load_plugin_modules()`, creates an
  `MCPServer` with `_SessionTracker` middleware (tracking active `ServerSession` instances weakly), creates `ToolState`
  (which calls `apply_core_settings()` to apply SQLite, thread, expansion, cache, and temp-file settings to `frit.core`)
  and starts background DAT caching, assembles tools from `create_tools()`, `create_job_tools()`, and the inline async
  `config_setup` tool, warns on unknown `mcp.disabled-tools` entries (`unknown_disabled_tools()`), and registers every
  tool not in `_disabled_tools(config.mcp)`.
- **Inline `config_setup` tool:** uses MCP form elicitation (`ctx.elicit()` with `frit.config.model.ConfigChanges`) and
  `frit.frontend.mcp._configuration.update_config()`. Because it bypasses `wrap_tool()`, it checks
  `tool_state.snapshot.local_files` under `tool_state.read_lock()` both before elicitation and again inside the save
  thread (preventing a TOCTOU bypass if `local_files` was disabled during elicitation). Writing the config file triggers
  `_watch_config()` to reload the server automatically.
- **Transport-aware `local_files` (`_effective_config()`):** once `run_async()` knows whether `transport == 'stdio'`,
  if `local_files` was not explicitly set in the config file, `_effective_config()` sets `local_files` to `True` for
  `stdio` and `False` for network transports, updates `ToolState` (restarting DAT warming if the effective config
  changed) and registered tools, and logs a warning if `local_files` is enabled on a network transport.
- **Task group and shutdown (`run_async()`):** runs `_watch_config()` and (on POSIX) `_watch_signals()` alongside the
  selected MCP transport in an `anyio` task group. In the outer `finally` block, a shielded `anyio.CancelScope` runs
  `ToolState.close()` in a worker thread so active jobs are cancelled, worker pools stop after in-flight calls complete,
  and persistent on-disk ROM caches close and flush (`close_rom_caches()`).

#### Live Reload and Signal Watching (`server.py`)

- **File watcher (`_watch_config()`):** resolves watch directories for either an explicit `config_file` or all
  `CONFIG_FILE_NAMES` under `config_dir()`, following symlinks and watching the nearest existing ancestor when the
  config directory does not exist yet. Uses `watchfiles.awatch()` non-recursively with debouncing (300 ms); when a
  relevant path changes, it calls `controller.reload()` and restarts the watcher if the set of watch directories
  changed.
- **Signal watcher (`_watch_signals()`):** on POSIX platforms, `anyio.open_signal_receiver()` dispatches `SIGHUP` to
  `log_manager.reopen()` (in a thread) and `SIGUSR1` to `controller.reload()`.
- **Serialized reload sequence (`MCPServerController.reload()`):** serialized by an `anyio.Lock`:
  1. Loads and validates the new `Config`; on `ConfigError`, logs the error and returns `False` without touching live
     state or running jobs.
  2. Runs the reload mutation in a worker thread while holding `jobs.paused('reload')` (cancelling and waiting for any
     running job) and `ToolState.write_lock()` (waiting for in-flight tool calls and blocking new ones): prepares
     logging via `LogManager.prepare()` (returning `False` on `OSError`), calls `reload_plugin_modules(old, new)`,
     calls `ToolState.update(effective_config)` and `ToolState.start_caching_dats()`, and commits the prepared logging
     change.
  3. After releasing `write_lock()`, warns if any non-reloadable field (`transport`, `host`, `port`) changed, warns on
     unknown disabled tools and network `local_files`, reconciles registered tools on `MCPServer`, updates the
     controller's active config, and sends `session.send_tool_list_changed()` to all tracked sessions (catching and
     debug-logging per-session errors) when the exposed tool set changed.

#### Logging and Live Reopening (`logging.py`)

`LogManager` manages root-logger handlers under a `threading.Lock`, preserving CLI `--log-level` and `--log-file`
overrides across reloads:

- **Two-phase `prepare(config)` / `apply()`:** opens a replacement `_ManagedFileHandler` (creating missing parent
  directories) *before* modifying active handlers, and closes any unused replacement if reload fails before `apply()`.
  Unchanged log file paths remain open across reloads. When the effective level is `NONE`, both the file handler and
  console handler are closed and removed.
- **Console vs. file levels:** mirrors the CLI logging model—`StreamHandler(sys.stderr)` logs at `ERROR` when a log
  file is active and at the configured level otherwise; when both a log file and `CRITICAL` are configured, the root
  logger level is lowered to `ERROR` so `ERROR` records reach stderr while the file handler filters to `CRITICAL`.
- **Permanent retirement and `reopen()`:** `_ManagedFileHandler.close_permanently()` marks retired handlers so late
  records are dropped instead of reopening the old file, while `reopen()` (`SIGHUP`) flushes, closes, and reopens the
  active file stream in place for POSIX log rotation.

### Layer 2: Tool Assembly, Dispatch, Worker Pool, Shared Context, and Background Jobs

#### Tool Assembly and Filtering (`tools/__init__.py`, `_dispatch.py`)

- `TOOL_NAMES` enumerates all registered tool names: 64 static tools (58 domain tools in `_TOOL_ORDER`, plus
  `config_setup`, `manage`, `dat_generate`, `dat_fixdat`, `job_status`, and `job_cancel`) plus dynamic `HASH_TOOL_NAMES`
  generated from `available_file_hashes()`.
- `LOCAL_ONLY_TOOLS` lists the 19 tools gated on `mcp.local-files`: `cache_prune`, `container_cp`, `rom_fs_cp`,
  `config_get`, `config_set`, `config_setup`, `db_clean`, `db_update`, `patch_auto_apply`, `patch_auto_list`,
  `rom_report`, `dat_report`, `lr_report`, `ra_report`, `manage`, `dat_generate`, `dat_fixdat`,
  `job_status`, and `job_cancel`.
- `create_tools()` builds tools from 8 family modules (`_config`, `_hash`, `_rom`, `_patch`, `_container`, `_dat`,
  `_report`, `_lookup`) sharing a `ToolContext(state)`, orders them by `_TOOL_ORDER`, and wraps each with
  `wrap_tool(state, name, fn)`.
- `create_job_tools(state)` returns the async job tools (`manage`, `dat_generate`, `dat_fixdat`, `job_status`,
  `job_cancel`) from `tools/manage.py`, `tools/generate.py`, `tools/fixdat.py`, and `tools/_job.py`, which run in the
  server process rather than in workers. `manage` acquires `ToolState.read_lock()` and checks `local_files` before
  calling `ToolState.start_job()`; per `packages/frit-frontend-mcp/AGENTS.md`, `job_status` and `job_cancel` do not
  acquire `ToolState.read_lock()` so they stay responsive during reloads (they still enforce `local_files` from
  `ToolState.snapshot`).

#### Concurrency, Worker Pool, and Dispatch (`_dispatch.py`)

- **Writer-preferring `_RWLock`:** coordinates concurrent tool calls (`read_lock()`) with live reloads (`write_lock()`).
  New readers block while a writer is waiting, preventing reloads from starving under continuous tool traffic.
- **`wrap_tool()`:** acquires `read_lock()`, rejects `LOCAL_ONLY_TOOLS` when `state.snapshot.local_files` is `False`,
  and either runs `fn` inline (when `state.workers == 0`) or dispatches to `state.run_tool(name, args, kwargs)`. For
  `dat_match` calls using default configured DATs (`_waits_for_dats()`), `wrap_tool()` calls `state.wait_for_dats()`
  *before* claiming a worker process so background DAT-caching tasks sharing the same pool cannot deadlock waiting for
  workers. For caught exceptions (`ToolError`, `FRITException`, `OSError`, `ValueError`, `KeyError`,
  `NotImplementedError`), `wrap_tool()` runs `_redact_submission_paths()` to strip parent-side submission-cache
  directory prefixes; it wraps the error into `ToolError` when running inline or when redaction changed the message, and
  re-raises unchanged otherwise.
- **Lazy `_WorkerPool`:** created on first use when `ConcurrencyConfig.worker_processes > 0` (from
  `concurrency.workers`). MCP uses a custom `_initialize_worker()` rather than `frit.frontend._common.workers`'s
  `initialize_worker()` because MCP workers also need `config_file`, the shared-memory `cancel_flag`, and a pre-built
  `_WORKER_TOOLS` dispatch table backed by a worker-local `ToolState(..., in_worker=True)` (which calls
  `apply_core_settings()` and sets `workers` to `0` inside the worker). Worker logs still reuse `_common.workers`'s
  `send_logs_to_queue()` and parent-side `ForwardHandler`.
- **Broken-pool recovery:** if `ProcessPoolExecutor` raises `BrokenProcessPool` (in `run_tool()`, `start_job()`, or
  `__cache_dats()`), or if a job returns a summary with `stopped is StopReason.WORKER_LOST` (when `run_manage()`
  catches `BrokenProcessPool` internally to preserve partial progress), `ToolState` discards the broken pool without
  waiting (`wait=False, cancel_futures=True`) so the next call lazily starts a fresh pool.
- **Background DAT cache warming (`start_caching_dats()`):** when `config.dats` exists and
  `config.cache.dat.disk_entries > 0`, launches a daemon thread `frit-dat-cache` running `populate_cache()` through a
  `_CancellableExecutor` backed by either the worker pool (for a directory with workers enabled) or a 1-thread
  `ThreadPoolExecutor`. On reload or shutdown, pending DAT tasks are cancelled and the thread is joined before shutting
  down workers.

#### Shared Tool Context (`tools/_context.py`)

`ToolContext` binds `ToolState`, `ToolInputs`, and `ToolOutputs` together for the 8 tool families and provides shared
helpers (`rom_options()`, `dat_disk_cache()`, `container_writer()`, and safe local extraction via `copy_name()`,
`copy_destination()`, and `copy_tree()`, which reject symlinks, junctions, NUL bytes, and Windows reserved names).
Module-level helpers in `_context.py` (`_database()`, `_database_collection()`, `_database_collections()`,
`_for_databases()`) wrap `frit.frontend._common.dat_load` for database-backed tools.

#### Background Job Lifecycle (`_jobs.py`, `_dispatch.py`)

- **`JobManager`:** guards all state under a single reentrant `Condition`. Runs at most one active `Job` at a time in a
  daemon thread (`frit-job`), retaining the last job so clients can query its final state after completion. Rejects new
  starts with `JobError` while another job is running, while `paused()` is active (e.g., during reload), or after
  `close()`.
- **`Job` and `JobStatus`:** tracks `job_id` (UUID4 hex), `state` (`JobState`: `running`, `cancelling`, `cancelled`,
  `failed`, `done`), `reason`, `phase` (`JobPhase`: `scan`, `hash`, `write`), `completed`, `total`, `earlier` (the
  sum of the final counts of all earlier phases), and `summary` (`JobSummary | None`, a protocol with `data` and
  `stopped`). `Job.begin(phase, total)` starts a phase after the scan. `JobStatus.overall` returns
  `(earlier + completed, None if total is None else earlier + total)` so reported progress never decreases when a phase
  begins, as required by MCP progress notifications.
- **Cross-process and inline cancellation:** when `concurrency.workers` is `0`, `ToolState.start_job()` invokes the job
  function directly with `executor=None` and an in-process `_JobCancelled(job)` callable. When workers are enabled,
  `_WorkerPool` allocates a lock-free `c_byte` shared-memory value (`cancel_flag`); `_JobCancelled.__reduce__()`
  unpickles in workers as `_worker_cancelled_function()` reading `cancel_flag.value != 0`. Using a `c_byte` instead of
  `multiprocessing.Event` prevents a killed worker from leaving an internal semaphore/lock permanently held.
  `start_job()` resets `cancel_flag` to `0`, wraps the pool in `_CancellableExecutor`, registers cancellation on
  `job.on_cancel()`, and awaits `executor.finish()` in `finally` before returning.

### Layer 3: Submissions, I/O Staging, and Worker ROM Cache

#### Content-Addressed Submission Cache (`submissions.py`)

`SubmissionStore` caches Base64-submitted files on disk under `mcp.submission-cache`:

- **Keying without upfront full decode:** `decoded_size()` checks `mcp.max-submission-size` before decoding. Single
  files are keyed by SHA-256 of the Base64 ASCII text digest plus `safe_filename()`; multi-file sets (`files` mapping)
  require strict `set_filename()` plain basenames and are keyed by SHA-256 over the sorted `(name, text_digest)` pairs.
- **Chunked decoding and atomic publication:** `decode_chunks()` validates and decodes 4 MiB Base64 chunks (enforcing
  `validate=True` and rejecting excess data after `=` padding) into a `tmp-<uuid>` directory, then publishes it to the
  `<sha256>` entry directory with `frit.core.util.replace_file()`. Damaged entries (missing files or wrong file type)
  are deleted and replaced if not in use.
- **Two-level cross-process locking:** an exclusive `FileLock` on `cache.lock` serializes all directory mutations,
  lookups, and eviction. Each entry and temp directory has a sibling `<name>.lock` file. Readers acquire a shared lock
  on `<entry>.lock` *while still holding `cache.lock`*, and eviction only deletes an entry directory and its `.lock`
  file while holding `cache.lock` and a non-blocking exclusive lock on `<entry>.lock`—preventing POSIX unlink-during-
  `flock` races and ensuring in-use entries are never deleted and orphaned `tmp-*` directories are cleaned up once
  their writer exits.
- **LRU eviction:** updates entry `mtime` on both open and release, and evicts oldest unused entries after stores and
  releases until both `max_entries` and `max_disk_usage` (defaulting from filesystem capacity) are satisfied. Only
  cache-formatted entry and temp directory names are eligible for deletion.

#### Input/Output Staging (`_io.py`)

- **`ToolInputs`:** resolves `file()` and `source()` (which also permits local directories) across the three input
  forms (`files` + `filename`, `data` + `filename`, or `file_path`), enforcing mutual exclusion and rejecting local
  paths when `mcp.local-files` is `False`. Provides `local_path()`, `patch_exclusions()`, `container_exclusions()`,
  `patch()`, and `container()` helpers; module-level `excluded()` normalizes format exclusion lists against registries.
- **`ToolOutputs`:** stages single-file (`file()`) and multi-file (`files()`) outputs inside a `.frit-`
  `TemporaryDirectory` (in `destination.parent` when `output_path` is given, so publication is same-filesystem),
  publishing via `frit.core.util.publish_new_output()` or `publish_outputs()` (atomic hard-link or exclusive-rename
  where supported, publishing the primary file last). When `output_path` is omitted, `file_result()`, `files_result()`,
  and `binary_result()` encode outputs as Base64 and enforce `mcp.max-cat-size`.

#### Worker-Local ROM Cache and Path Sanitization (`_worker.py`)

- **`ROMCache`:** process-local LRU cache (sized from `SubmissionStore.max_entries`, minimum 1) mapping
  `(path, format, skip_rom, skip_container, follow_playlists, raw_fallback)` to a locked ROM entry and its recorded
  path dependencies. Uses `KeyedLock` to deduplicate concurrent loads of the same key and holds a per-entry `RLock`
  while yielded because `ROM` instances are not thread-safe. Tracks accessed paths with
  `frit.core.util.track_path_dependencies()` during both initial load and on-demand reads, invalidating entries when any
  dependency's `path_fingerprint()` (size/mtime/inode tuple) changes (ignoring unrelated `mtime` changes on ancestor
  directories of missing paths). In `concurrency.workers = 0` (inline) mode, `ToolState.update()` constructs a fresh
  `ROMCache` on every reload so ROMs parsed under old plugin configurations are never served stale.
- **Path sanitization vs. parent error redaction:** worker-side `sanitize_paths()` replaces cached submission paths with
  `safe_filename(client_filename)` in returned metadata and structured `error` fields, and `relative_paths()` strips
  server root prefixes from configured DAT paths when `local_files` is `False`. Parent-side `_redact_submission_paths()`
  in `wrap_tool()` acts as a defense-in-depth safety net that strips submission-cache directory prefixes from raised
  exception messages before they reach clients.
- **Shared loaders:** `_load_rom()` (always setting `autopatch=False` so submitted bytes are inspected without sidecar
  softpatching, and rejecting ambiguous multi-format detection with `ToolError` instead of prompting), `_local_rom()`
  (integrating FRIT's persistent on-disk ROM hash cache in `frit.frontend._common.rom_cache` only for server-local
  files, never Base64 uploads), `_load_patch()`, `_load_container()`, and `load_dat()`.

## Alternatives Considered

### Alternative A: Decoding Base64 Submissions Only In-Memory (`BytesIO`)

Passing decoded Base64 payloads as in-memory streams directly to `frit.core` instead of caching them in
`SubmissionStore`.

- **Pros:** avoids disk I/O, temporary directories, lock files, and LRU eviction logic.
- **Cons:** breaks path-based multi-file ROMs (such as CUE/BIN sets), prevents reusing path-keyed core caches across
  sequential tool calls, and holds decoded ROM bytes in RAM alongside the Base64 input string.
- **Reason for Rejection:** `SubmissionStore` supports multi-file sets, avoids holding decoded bytes in RAM while
  writing (4 MiB chunked streaming), and lets repeated calls reuse cached on-disk files and parsed ROMs.

### Alternative B: Running All Tool Calls Directly in the Async Event Loop or Threads

Executing tool calls inside the server process with `anyio.to_thread.run_sync()` instead of a `ProcessPoolExecutor`.

- **Pros:** simpler dispatch with no multiprocessing pickling constraints, log queue forwarding, or worker startup cost.
- **Cons:** CPU-heavy hashing and decompression contend on the GIL (on GIL-enabled builds), native extension crashes
  take down the entire MCP server, and reloading plugins leaves previously loaded plugin modules in the server process.
- **Reason for Rejection:** `ProcessPoolExecutor` provides parallel execution and crash containment (`BrokenProcessPool`
  recovery), while `concurrency.workers` set to `0` remains available for in-process execution.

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
  enforces safe-by-default remote operation while requiring no extra configuration for local `stdio` use.

### Alternative E: Blocking `job_status` / `job_cancel` on `ToolState.read_lock()`

Wrapping `job_status` and `job_cancel` with `wrap_tool()` like ordinary tools.

- **Pros:** uniform wrapper path for all tools.
- **Cons:** during a live reload, `reload()` holds `jobs.paused('reload')` (waiting for the running job to stop) and
  `ToolState.write_lock()`; clients polling `job_status` or issuing `job_cancel` would block until the reload finishes.
- **Reason for Rejection:** running job tools directly against `JobManager` without `ToolState.read_lock()` keeps job
  inspection and cancellation responsive during reloads.

### Alternative F: Decoupling Domain-Specific Hooks (`config_setup`, `manage` Phases, `dat_match` Wait) from Base Modules

Moving `config_setup` out of `server.py`, making `JobManager` phase-agnostic, and replacing centralized
`TOOL_NAMES`/`LOCAL_ONLY_TOOLS`/`_waits_for_dats()` with declarative tool metadata.

- **Pros:** eliminates upward coupling from Layers 1–2 into individual domain tools.
- **Cons:** adds extra registration abstractions for a fixed tool catalog where only `manage` currently uses background
  jobs and only `dat_match` waits on background DAT warming.
- **Reason for Rejection:** the existing design keeps these hooks centralized in `server.py`, `_dispatch.py`, and
  `_jobs.py` for simplicity; generalizing `JobManager` is tracked under Future Improvements if a second job type is
  added.

## Non-Functional Requirements

- **Runtime compatibility:** `frit-frontend-mcp` must run on Python 3.15 or newer and declare exact version pins
  (`==<VERSION>`) on `frit-core`, `frit-config`, and `frit-frontend-common`.
- **Protocol stream purity:** on `stdio` transport, framework code must never write logs or diagnostics to stdout;
  console logs must target `sys.stderr`.
- **Security isolation:** when `mcp.local-files` is `False`, local path arguments and all `LOCAL_ONLY_TOOLS` must be
  rejected before accessing the filesystem, and internal submission-cache paths must be redacted from tool results and
  caught error messages.
- **Reload rollback safety:** failed `Config` loading or pre-plugin `LogManager.prepare()` must leave the previous
  active `Config`, log handlers, plugins, and tool registrations intact.
- **Thread and cross-process safety:** `ToolState`, `JobManager`, `LogManager`, `ROMCache`, and `SubmissionStore` must
  be safe under concurrent threads (including free-threaded CPython), and `SubmissionStore` must be safe under concurrent
  processes on POSIX and Windows.
- **Pickling discipline:** exceptions raised out of worker-pool tasks must be pickleable and unpickleable so they do not
  corrupt `ProcessPoolExecutor`.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Partial reload and post-`write_lock` reconciliation window:** `reload()` enters `jobs.paused('reload')` (cancelling
  any running job) *before* validating logging or plugins; if `reload_plugin_modules()` fails partway through, the
  parent `PluginManager` can remain partially mutated while `ToolState` still holds old workers. Additionally,
  `MCPServer` tool registration updates run after `write_lock()` is released, creating a brief window where tool calls
  see the new snapshot before the tool list updates.
  - *Mitigation:* `load_config()` runs before `jobs.paused()` so invalid configs never cancel jobs, `LogManager.prepare()`
    validates new log files before modifying active handlers, and `wrap_tool()` / `config_setup` / job tools enforce
    `snapshot.local_files` at invocation time regardless of tool-list lag.
- **Shared worker-pool blast radius and crash recovery:** interactive tool calls, background DAT warming, and `manage`
  jobs share one `_WorkerPool`. A `BrokenProcessPool` (from a native crash or unpickleable exception) in any one task
  triggers `__discard()`, failing in-flight work across the shared pool. Only `dat_match` waits for background DAT
  warming; `dat_report`, `dat_cache`, and `manage` may run concurrently with warming.
  - *Mitigation:* `run_tool()`, `start_job()` (both `BrokenProcessPool` and `StopReason.WORKER_LOST`), and
    `__cache_dats()` discard the broken pool non-blockingly and surface `ToolError` / `JobState.failed` (preserving
    partial `ManageSummary`), allowing subsequent calls to start a fresh pool. `packages/frit-frontend-mcp/AGENTS.md`
    mandates pickleable task exceptions.
- **Platform multiprocessing start method:** `ToolState` uses the platform default `multiprocessing.get_context()`.
  On Python 3.15+, Linux defaults to `forkserver` and macOS/Windows to `spawn`, but non-Linux POSIX platforms that
  default to `fork` risk deadlocks if forking occurs while `anyio`, `watchfiles`, `QueueListener`, or `frit-dat-cache`
  threads hold locks. (Both parent startup and `_initialize_worker()` consistently run `load_plugin_modules()` before
  `ToolState` / `apply_core_settings()`.)
  - *Mitigation:* currently unmitigated at runtime on `fork`-default platforms; explicitly selecting `spawn` or
    `forkserver` is tracked under Future Improvements. Lock ordering elsewhere is enforced strictly (`jobs.paused()`
    before `_RWLock.write_lock()`, and `SubmissionStore` `cache.lock` before per-entry `.lock`).
- **Watcher errors, stalled session notifications, and Windows log rotation:** `_watch_config()` runs in the server's
  `anyio` task group without catching `watchfiles.awatch()` `OSError` (e.g., Linux `inotify` exhaustion), which can
  terminate the task group. `send_tool_list_changed()` isolates per-session exceptions but runs sequentially under the
  reload lock without a per-session timeout, so a hung HTTP/SSE client could delay future reloads. On Windows, `SIGHUP`
  is unavailable and open log handles block external rotation.
  - *Mitigation:* `reload()` is serialized under `anyio.Lock` and per-session notification errors are caught and logged;
    adding per-session timeouts and `awatch` fallback handling is tracked under Future Improvements.
- **Shutdown blocking on in-flight worker tasks:** `ToolState.close()` shuts down the worker pool with `wait=True`
  inside a shielded `CancelScope`; a hung worker task can delay server exit.
  - *Mitigation:* active jobs receive `cancel_flag = 1` and pending DAT-cache tasks are cancelled before waiting on
    workers.
- **Non-atomic output fallback and Windows directory publication:** on filesystems lacking hard links and exclusive
  rename, `publish_new_output()` / `publish_outputs()` can replace a destination file created concurrently. In
  `SubmissionStore`, concurrent `replace_file()` of the same `<sha256>` directory on Windows can fail if the target
  already exists, and coarse OS `mtime` ticks can reorder eviction of nearly simultaneous entries.
  - *Mitigation:* `ToolOutputs` rejects pre-existing targets up front via `os.path.lexists(destination)` and documents
    the concurrent-creation limitation in `doc/user/mcp/README.md`; `SubmissionStore` re-checks `_stored_file()` under
    `cache.lock` before publishing and protects all in-use entries with shared `.lock` files.

### Security Implications

- **Network exposure with `mcp.local-files: true` and localhost DNS rebinding:** `frit-frontend-mcp` does not implement
  HTTP authentication or authorization; anyone reaching the HTTP/SSE socket gains the server account's filesystem
  read/write access when `local_files` is enabled. Binding HTTP/SSE to `127.0.0.1` without `Host`/`Origin` validation
  also exposes local browsers to DNS-rebinding attacks.
  - *Mitigation:* `local_files` defaults to `False` on network transports, `_warn_local_files()` logs a warning when
    enabled over network, and `LOCAL_ONLY_TOOLS` are unregistered when `local_files` is `False`. Operators exposing
    HTTP/SSE should place the server behind an authenticating reverse proxy or enable transport-level `Host`/`Origin`
    checks.
- **Base64 memory amplification and disk-exhaustion DoS:** because `SubmissionStore` runs inside the worker process,
  each worker-dispatched Base64 payload is held in parent HTTP/JSON memory, pickled across multiprocessing IPC, and
  reconstructed in the worker (2x–3x payload RAM) before `decoded_size()` or `decode_chunks()` executes. Additionally,
  `mcp.max-submission-size` defaults to `16GiB` with no Starlette/Uvicorn request-body cap, applies per file (not in
  aggregate or count) for `files` submissions, and in-use pinned entries bypass `max_disk_usage`.
  - *Mitigation:* `decode_chunks()` streams in 4 MiB chunks to avoid doubling decoded bytes on write, and
    `decoded_size()` rejects oversized payloads before writing to disk. Network deployments should enforce reverse-proxy
    body limits and lower `mcp.max-submission-size`.
- **Path traversal, symlink attacks, and error-path redaction scope:** malicious filenames in Base64 uploads or archive
  extractions could attempt traversal or symlink writes; `_redact_submission_paths()` only intercepts the 6 caught
  exception types and configured submission-cache path spellings (not uncaught exception types or non-submission paths
  such as `state-dir` or `temp-files`).
  - *Mitigation:* `safe_filename()` / `set_filename()` strip or reject path separators, `.`, `..`, and NUL bytes;
    `ToolContext.copy_name()` / `copy_destination()` / `copy_tree()` reject symlinks, junctions, and Windows reserved
    names; `sanitize_paths()`, `relative_paths()`, and `_redact_submission_paths()` hide internal paths in normal tool
    results and handled errors.

### Scalability Limits

- **Single active background job and shared worker-pool contention:** `JobManager` allows only one concurrent
  long-running job (returning `JobError` if a second is started), and a running `manage` job can saturate the shared
  `_WorkerPool`, delaying interactive tool calls.
  - *Mitigation:* `concurrency.workers` scales pool capacity, and `job_status` / `job_cancel` bypass both the pool and
    `read_lock()`.
- **Worker-pool and `ROMCache` memory/FD amplification:** each worker process independently loads all configured
  plugins and maintains a `ROMCache` bounded by entry count (`max(SubmissionStore.max_entries, 1)`) without a byte-size
  or open-FD cap, multiplying memory and FD usage by `concurrency.workers`.
  - *Mitigation:* `cli.main()` raises the open-file soft limit at startup, and operators can bound `concurrency.workers`
    and `mcp.submission-cache.max-entries` in `config.yaml`.
- **Submission cache lock contention:** `SubmissionStore` serializes lookups and trims on a single `cache.lock` file.
  - *Mitigation:* Base64 decoding and file writes execute outside `cache.lock` in per-writer `tmp-<uuid>` directories.

## Future Improvements

- **Explicit multiprocessing start method:** selecting `spawn` or `forkserver` explicitly in `ToolState` would eliminate
  non-Linux POSIX `fork`-after-threads hazards.
- **Per-session notification timeouts and watcher resilience:** bounding `send_tool_list_changed()` with per-session
  timeouts and handling `watchfiles.awatch()` `OSError` gracefully would prevent stalled clients or `inotify` limits
  from disrupting reloads or crashing the server.
- **Multiple retained job records and job generalization:** keeping a bounded ring buffer of recent completed
  `JobStatus` entries in `JobManager` would prevent a new job from erasing the previous job's final status, and
  decoupling `JobPhase`/`ManageSummary` would allow other long-running tools to use `JobManager`.
- **Graceful reload timeout for long-running jobs:** adding a configurable timeout when `reload()` waits on
  `jobs.paused('reload')` would bound reload latency if a job is blocked on slow storage I/O.
- **Consolidate worker initialization with `frit.frontend._common.workers`:** sharing more of the worker-pool
  setup/teardown lifecycle between CLI and MCP would reduce duplication.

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

#### 2. Tool Assembly, Dispatch, Worker Pool, Shared Context, and Jobs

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
  `sanitize_paths()`, `relative_paths()`, `format_id()`, `format_ids()`, `check_cat_size()`, `rom_file_reader()`,
  `detect()`, `_load_rom()`, `_rom()`, `_local_rom()`, `_load_patch()`, `_load_container()`, `load_dat()`, and
  worker-side tool execution functions.

#### 4. Test Suite Coverage

- **`tests/frontend/mcp/helpers.py`**: shared test utilities (`IN_PROCESS`, `TIMEOUT`, `CopyGate`, `gate_workers()`,
  `_initialize_gated_worker()`).
- **`tests/frontend/mcp/test__main.py`**: verifies importing `frit.frontend.mcp.__main__` does not start the server.
- **`tests/frontend/mcp/test_cli.py`**: CLI help, `NO_COLOR`/TTY help color, transports (`stdio`, `http`, `sse`),
  `raise_open_file_limit()`, `--config-file` and parent `frit -c` inheritance, invalid config/plugin failures, port
  range validation, and logging options.
- **`tests/frontend/mcp/test_server.py`**: `create_server()` defaults, disabled/unknown tools, `TOOL_NAMES`,
  transport-aware `local_files`, `_SessionTracker` middleware, signal/watcher helpers, `run_async()`, `config_setup`
  local-files gating, and tool invocation.
- **`tests/frontend/mcp/test_reload.py`**: `LogManager` live switching and `reopen()`, `_RWLock` waiting for in-flight
  calls during reload, live config/plugin reload, tool list updates, session notifications, and failed-reload rollback.
- **`tests/frontend/mcp/test_dispatch.py`**: `wrap_tool()` (in-process execution, submission path redaction,
  `LOCAL_ONLY_TOOLS` refusal, worker-call forwarding) and `_waits_for_dats()`.
- **`tests/frontend/mcp/test_tools.py`**: includes `ToolState` worker-pool dispatch, parallel worker calls,
  `_CancellableExecutor`, background DAT caching, broken-pool recovery for DAT caching, and `_TOOL_ORDER` registration
  (alongside domain tool tests).
- **`tests/frontend/mcp/test_jobs.py`**: `JobManager` / `Job` lifecycle, phase progress monotonicity, cancellation,
  `paused()`, `close()`, `ToolState.start_job()` worker-pool execution, `_JobCancelled` pickling, broken-pool recovery
  for jobs, and `wait_for_dats(cancelled)`.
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
  tests/frontend/mcp/test__worker.py \
  tests/frontend/mcp/test_tools.py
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
