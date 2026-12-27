# Logging, Warning, and Exception Handling Overhaul

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

FRIT spans core libraries (`frit.core`, `frit.config`), optional native extensions (`frit.native.*`), shared frontend utilities
(`frit.frontend._common`), and end-user frontends (`frit.frontend.cli`, `frit.frontend.mcp`). Today, these layers use inconsistent conventions for
raising exceptions, distinguishing code-level warnings from runtime diagnostics, and routing frontend errors and warnings to the user.

This design establishes a uniform model across all distributions:

1. **Exception hierarchy:** Every custom exception produced by FRIT code outside `frit.native` subclasses `FRITException`, and no code raises bare
   `FRITException` (enforced by convention and tests, not runtime guards). `frit.native` packages remain exempt from subclassing `FRITException`,
   must make all of their custom exceptions picklable, and have their exceptions cleanly rewrapped by `frit.core` into `FRITException` subclasses
   before reaching external callers.
2. **Warning hierarchy and code-vs-environment split:** FRIT introduces a `FRITWarning` base class under the same conventions (no bare
   `FRITWarning` emitted; all custom FRIT warnings subclass `FRITWarning`). `frit.core` and `frit.config` emit `FRITWarning` subclasses via
   `warnings.warn()` for issues fixable in code (including broken third-party plugins and caller API misuse), and log environment or user-data
   issues (bad configuration files, bad ROM/DAT data, missing optional native extensions, I/O and cache failures) via Python's `logging` module.
   Frontends capture all Python warnings (preserving Python's default deduplication and filtering) and emit them as `WARNING`-level log records.
3. **Frontend logging routing:** All non-usage errors and warnings from frontend modules—including `frit config check` validation results—route
   through Python `logging`. Click usage errors (including startup `ConfigError`), interactive stderr prompts, Rich progress displays, and MCP
   protocol tool error responses stay as they are. The default `logging.level` changes from `NONE` to `WARNING`, pre-config warnings during
   `load_config()` are buffered until logging is configured, setting a log file suppresses all console log output, and setting `logging.level` to
   `NONE` silences non-usage errors without leaking through `logging.lastResort`.

## The Problem

Four concrete defects exist in FRIT's current error, warning, and logging behavior:

1. **Inconsistent exception hierarchy and leaked native errors:**
   - Two frontend sites raise bare `FRITException` (`packages/frit-frontend-cli/frit/frontend/cli/_report.py` and
     `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`), making it impossible for callers to catch specific failure categories without
     parsing message strings.
   - Custom FRIT exceptions such as `ConfigError` (`packages/frit-config/frit/config/loader.py`), `ConfigKeyError`, `UnsupportedContainerError`,
     `FormatChoiceRequired`, `DatabaseFailure`, and `ConflictError` inherit directly from `Exception` instead of `FRITException`, so callers
     catching `FRITException` miss FRIT-originated failures.
   - `frit.native` extensions define their own exception types (`ChdError`, `ArchiveError`, `ChecksumError`, `DatXMLError`, `DatFDATError`,
     `DecodeError`, `CryptoError`, `CompressionError`), which are not uniformly rewrapped by `frit.core` or guaranteed picklable across worker
     processes.
2. **Inverted and inconsistent warning channels in `frit.core` and `frit.config`:**
   - Environment and input-data quirks (such as unsupported ISO 9660 extensions in `packages/frit-core/frit/core/rom/fs/iso9660.py` and split WBFS
     files in `packages/frit-core/frit/core/formats/nintendo/wii.py`) currently call `warnings.warn()`, printing raw Python warning tracebacks to
     stderr and interrupting CLI output.
   - Conversely, code-fixable problems such as broken third-party plugin modules in `packages/frit-config/frit/config/plugins.py` and duplicate
     database plugin registrations in `packages/frit-core/frit/core/dat/plugin.py` call `_LOGGER.warning()` instead of emitting Python `Warning`
     instances that developers and test suites can filter or turn into errors with `-W`.
   - FRIT has no `FRITWarning` base class, so Python library callers cannot filter FRIT warnings separately from general `UserWarning` or
     `RuntimeWarning`.
3. **Frontend errors and warnings bypass `logging` and violate `--log-file` / `NONE` semantics:**
   - Frontends emit many runtime errors and warnings via `click.echo(..., err=True)` or `click.ClickException` (including `log_message()` fallback
     paths, `warn_match_hashes()`, `new_output()`/`publish_new_output()`, `frit config check`, `frit config set`, `frit config get`, and
     `frit rom mount`).
   - Configuring `--log-file` or `logging.file` in `packages/frit-frontend-cli/frit/frontend/cli/core.py` still attaches a `RichHandler` on stderr
     at level `ERROR` (and forces `root_level = 'ERROR'` even when `log_level == 'CRITICAL'`), so routing logs to a file still prints errors to the
     console.
   - Setting `log_level == 'NONE'` leaves the root logger with no handlers in both CLI and MCP, causing Python's `logging.lastResort` to print
     `WARNING` and higher records to stderr anyway.
   - Both CLI and MCP call `load_config()` before configuring logging, so warnings emitted while parsing configuration files (such as unrecognized
     keys) leak to stderr before `--log-file` or `--log-level NONE` takes effect.
4. **Uncaptured Python warnings in frontends and worker processes:**
   - Neither `frit.frontend.cli`, `frit.frontend.mcp`, nor worker processes initialized by `frit.frontend._common.workers.initialize_worker()`
     capture Python warnings, so any `warnings.warn()` call from FRIT or third-party dependencies writes unformatted warning text directly to
     stderr, bypassing log files, log levels, and Rich progress bars.

## Goals

- Ensure every custom exception defined in FRIT outside `frit.native` subclasses `FRITException` (including `ConfigError` and `ConfigKeyError`),
  and eliminate all raises of bare `FRITException`, enforced by convention, documentation, and automated tests.
- Require all `frit.native` exception types to be picklable (verified by tests), and cleanly rewrap all `frit.native` exceptions at `frit.core`
  boundaries into domain-specific `FRITException` subclasses that preserve `__cause__` and match pure-Python error semantics.
- Introduce `FRITWarning` (inheriting from `UserWarning`) and domain-specific subclasses under the same conventions as `FRITException` (no bare
  `FRITWarning` emitted; all custom FRIT warnings subclass `FRITWarning`).
- Route code-fixable warnings in `frit.core` and `frit.config` (including broken third-party plugins and caller API misuse) through
  `warnings.warn()` with `FRITWarning` subclasses, and route environment/data warnings (bad config files, bad ROM/DAT data, missing optional native
  extensions, I/O and cache errors) through `logging`.
- Capture all Python warnings (including third-party warnings and warnings raised inside worker processes) in `frit.frontend.cli` and
  `frit.frontend.mcp` via a thread-safe, scoped bridge in `frit.frontend._common`, surfacing them as `WARNING`-level log records while preserving
  Python's default warning deduplication and filtering.
- Route all frontend non-usage errors and warnings (including `frit config check` validation output, `warn_match_hashes`, `log_message`, and
  runtime stderr echoes / runtime `ClickException` sites) through Python `logging`, keeping CLI's existing `RichHandler` formatting on stderr when
  no log file is configured.
- Change the default `logging.level` in `LoggingConfig` and CLI `--log-level` from `NONE` to `WARNING`.
- Buffer pre-config log records emitted during `load_config()` and flush them after logging is configured so `--log-file` and `--log-level NONE`
  apply to config-load warnings too.
- Guarantee that configuring `--log-file` / `logging.file` suppresses all console log output in both CLI and MCP, and that setting `logging.level`
  to `NONE` silences non-usage errors and warnings completely without leaking to `logging.lastResort`.
- Update all affected documentation (`AGENTS.md`, `native/AGENTS.md`, `doc/user/CONFIG.md`, `doc/DEVELOPERS.md`, `doc/PLUGIN_DEVELOPMENT.md`, and
  CLI/MCP user documentation) in sync.

## Non-Goals

- Adding runtime checks (such as `__new__`/`__init__` guards or metaclasses) to forbid instantiating bare `FRITException` or `FRITWarning`.
- Allowing `frit.native` packages to import `frit.core` or subclass `FRITException`.
- Routing Click usage/parameter errors (including startup `ConfigError`), interactive stderr prompts (format disambiguation, terms confirmation),
  Rich progress bars/status spinners, or MCP protocol tool error responses (`ToolError`) through `logging`.
- Redesigning CLI's `RichHandler` console log format.
- Introducing new third-party dependencies.

## Open Questions

None. All architectural questions surfaced during brainstorming were resolved before drafting.

## Critical User Journeys (CUJs)

### CUJ 1: CLI User Redirects All Logs to a File

- **Given**: A user runs a CLI command (such as `frit rom info`, `frit manage`, or `frit config check`) with `--log-file /tmp/frit.log` (or
  `logging.file` set in config) against a directory containing damaged ROMs, unrecognized config keys, and a broken third-party plugin.
- **When**: The command executes across both the main process and worker processes.
- **Then**: Zero runtime errors, warnings, or captured Python warnings (including pre-config unknown-key warnings and worker warnings) are printed
  to stderr or stdout. All of them appear in `/tmp/frit.log` at their respective log levels (with captured warnings at `WARNING`), while primary
  command output (e.g., JSON or human report) remains clean on stdout.

### CUJ 2: CLI User Runs with Default Settings or `--log-level NONE`

- **Given**: A user has no `logging.level` override in config (so the default `WARNING` applies), and runs `frit config check` on a config file
  with unknown keys or invalid values, or `frit rom info` on an unreadable file.
- **When**: First with default settings, and second with `--log-level NONE`.
- **Then**: Under default settings (`WARNING`), validation warnings and errors appear on stderr via `RichHandler` and the command exits non-zero.
  Under `--log-level NONE`, non-usage errors and warnings are completely silenced (nothing on stderr, no `logging.lastResort` output), while CLI
  usage errors (such as an unknown option or unparsable startup config file) still print usage diagnostics on stderr.

### CUJ 3: Python Library Caller Catches FRIT Errors and Filters Code Warnings

- **Given**: A Python developer uses `frit.core` and `frit.config` directly (both with and without `frit.native.*` packages installed, and inside a
  `ProcessPoolExecutor`).
- **When**: A corrupt archive or CHD fails to decode, a config file fails to load, a caller passes a non-seekable stream with a non-zero offset to
  `copy_file_data()`, or a broken third-party plugin fails to load.
- **Then**: Every FRIT-originated error is a specific `FRITException` subclass (never bare `FRITException` and never a raw `frit.native`
  exception), pickles cleanly across worker processes with its `__cause__` intact, and matches pure-Python error types when native extensions are
  absent. Code-fixable issues emit specific `FRITWarning` subclasses via `warnings.warn()` that can be filtered or promoted to errors with Python's
  `warnings` module, while bad ROM data and bad config files log via `logging` instead of raising `Warning` instances.

### CUJ 4: MCP Server Logs Diagnostics and Captures Worker Warnings Without Corrupting Protocol Output

- **Given**: `frit.frontend.mcp` runs over stdio or HTTP with `logging.file` configured (or `logging.level = NONE`) and executes tool calls in
  worker processes that trigger Python warnings or `frit.core` errors.
- **When**: A tool call encounters a corrupt ROM, triggers a third-party or `FRITWarning`, or fails with a `FRITException`.
- **Then**: MCP protocol tool error responses continue to return structured errors to the client as before. All server-side diagnostics and
  captured Python warnings (including from worker processes) route through MCP's `LogManager` to the configured log file only (nothing on stderr
  when `logging.file` is set, and complete silence when `logging.level = NONE`).

## Technical Plan (Architecture)

The overhaul is organized into four coupled layers: exception hierarchy and native boundary rewrapping, the `FRITWarning` hierarchy and
code-vs-environment classification, shared frontend logging and warning-capture primitives in `frit.frontend._common`, and frontend routing in
`frit.frontend.cli` and `frit.frontend.mcp`.

```mermaid
flowchart TD
    Native["frit.native.* (picklable native exceptions)"] -->|rewrapped with __cause__| Core["frit.core & frit.config"]
    Core -->|domain errors| Exc["FRITException subclasses (no bare raises)"]
    Core -->|code-fixable issues| Warn["warnings.warn(FRITWarning subclass)"]
    Core -->|env/data issues| Log["logging.getLogger(__name__)"]

    Warn -->|default filter & dedup| Bridge["frit.frontend._common.logging: capture_warnings()"]
    ThirdParty["Third-party warnings.warn()"] -->|default filter & dedup| Bridge
    Bridge -->|WARNING log record| Log

    Worker["ProcessPoolExecutor workers"] -->|QueueHandler + capture_warnings| Forward["ForwardHandler (parent process)"]
    Forward --> Log

    PreConfig["load_config() warnings"] -->|buffer_log_records()| Log

    Log --> Router{"Frontend Logging Config"}
    Router -->|"level == NONE"| Null["NullHandler + level CRITICAL+10 (silent)"]
    Router -->|"log_file set"| File["FileHandler only (no console output)"]
    Router -->|"no log_file (default WARNING)"| Console["CLI: RichHandler(stderr) / MCP: StreamHandler(stderr)"]

    Usage["Click UsageError / BadParameter / startup ConfigError"] -->|unchanged| Stderr["stderr"]
    Prompts["Interactive prompts & Rich progress"] -->|unchanged| Stderr
    MCPTool["MCP ToolError responses"] -->|unchanged| Protocol["MCP Protocol"]
```

### 1. Exception Hierarchy and `frit.native` Boundary Rewrapping

#### 1.1 Convention-Enforced `FRITException` Hierarchy

- `FRITException` in `packages/frit-core/frit/core/types/exceptions.py` remains the root exception for all FRIT packages outside `frit.native`.
- By convention—documented in `AGENTS.md` and `doc/DEVELOPERS.md`, and verified by automated AST/reflection tests rather than runtime guards—no
  code in FRIT raises bare `FRITException`, and every custom exception class defined in `frit.core`, `frit.config`, `frit.frontend._common`,
  `frit.frontend.cli`, and `frit.frontend.mcp` subclasses `FRITException` (using multiple inheritance where stdlib compatibility is required, such
  as `(FRITException, OSError)` or `(FRITException, CancelledError)`).
- Existing non-compliant custom exceptions are rebased onto `FRITException`:
  - `frit.config`: `ConfigError(FRITException)` in `packages/frit-config/frit/config/loader.py` (which also brings `ConfigKeyError` under
    `FRITException`). Because `ConfigError.__init__` takes a keyword-only `reason` argument and uses `__slots__`, it implements `__reduce__` so
    instances pickle cleanly.
  - `frit.core`: `ReflinkUnsupported(FRITException, OSError)` and `_ExclusiveRenameUnsupported(FRITException, OSError)` in `frit/core/util.py`,
    `_DamagedIndex(FRITException, OSError)` in `frit/core/dat/diskcache.py`, `_BadValue(FRITException)` in `frit/core/dat/formats/fdat.py`, and
    `_Busy`, `_Damaged`, `_InUse` in `frit/core/rom/cache.py`.
  - `frit.frontend._common`: `FormatChoiceRequired(FRITException)` and `RunCancelled(FRITException, CancelledError)` in `scan.py`,
    `UnsupportedContainerError(FRITException)` in `container.py`, `_GameFailed(FRITException)` in `write.py`, `_GameClash(FRITException)` in
    `plan.py`, and `_Missing(FRITException)` in `rom_info.py`.
  - `frit.frontend.cli`: `DatabaseFailure(FRITException)` in `_databases.py`, `ConflictError(FRITException)` in `config/setup/_document.py`, and
    `_Quit(FRITException)` in `config/setup/__init__.py`.
- The two bare `FRITException` raises are replaced with specific subclasses:
  - `packages/frit-frontend-cli/frit/frontend/cli/_report.py:148`: replace with `CLIError` (or `AmbiguousFormatError(CLIError)`).
  - `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py:99`: replace with a dedicated `ManageToolError(FRITException)` or propagate the
    existing `ManageDatError`/`ManageUsageError` cleanly.

#### 1.2 Picklable `frit.native` Exceptions and `frit.core` Rewrapping

- `frit.native` packages remain exempt from subclassing `FRITException` (`AGENTS.md` forbids `frit.native` from importing `frit.core`).
- `native/AGENTS.md` adds a requirement that every custom exception defined in a `frit.native` package MUST be picklable and unpicklable via
  `pickle.loads(pickle.dumps(exc))`.
  - In `packages/frit-native-dat/src/lib.rs` and `src/fdat.rs`, change `create_exception!(_dat, ...)` to
    `create_exception!(frit.native.dat._dat, ...)` so `__module__` resolves on unpickling.
  - In `packages/frit-native-chd/src/lib.rs`, change `create_exception!(_chd, ...)` to `create_exception!(frit.native.chd._chd, ...)`.
  - `frit-native-dolphin` already uses full module paths (`frit.native.dolphin._dolphin.*`), and Cython extensions (`frit-native-7z`,
    `frit-native-lhasa`, `frit-native-zip`) define Python classes inside their dotted modules; all 8 packages gain round-trip pickling tests in
    `tests/native/`.
- Every `frit.core` call boundary into `frit.native` catches native exceptions and rewraps them into the matching domain `FRITException` subclass
  with `from native_exc`, preserving `__cause__` and matching the exact error type raised by the pure-Python fallback:
  - `frit.native.chd.ChdError` -> `ROMException` / `CHDError(ROMException)` in `frit/core/rom/optical/chd/`.
  - `frit.native.dat.DatXMLError` / `DatFDATError` -> `DATParseError(FRITException)` (or existing DAT parse error subclass) in
    `frit/core/dat/formats/_logiqx.py` and `fdat.py`.
  - `frit.native.dolphin.DecodeError` / `CryptoError` -> `RVZError` / `DiscImageError` in `frit/core/rom/optical/rvz.py` and `gcwii.py`.
  - `frit.native.seven_zip.ArchiveError` / `ChecksumError` and `frit.native.lhasa.ArchiveError` -> `ROMFileException` (or container-specific
    `FRITException` subclass) in `frit/core/file/container/_seven_zip.py` and `lha.py`.
  - `frit.native.zip.CompressionError` -> `ROMFileException` (or container-specific `FRITException` subclass) in
    `frit/core/file/container/_torrentzip.py` and `zip.py`.
  - Programming-error `ValueError`/`TypeError` argument validations remain distinct from corrupt-data errors so `frit.core` does not mask caller
    bugs as corrupt media.

### 2. `FRITWarning` Hierarchy and Code-vs-Environment Classification

#### 2.1 `FRITWarning` Base Class and Subclasses

- Create `packages/frit-core/frit/core/types/warnings.py` (re-exported from `frit.core.types` alongside `FRITException`) defining:
  - `FRITWarning(UserWarning)`: root warning class for all FRIT warnings. By convention (same as `FRITException`), bare `FRITWarning` is never
    emitted directly and all custom FRIT warnings subclass `FRITWarning`.
  - `PluginWarning(FRITWarning)`: broken third-party plugins, invalid plugin entry points, missing plugin IDs, duplicate plugin registrations, or
    plugin load/reload/unload failures caused by plugin code.
  - `APIWarning(FRITWarning)`: caller API misuse that can be fixed in calling code (such as passing a non-zero offset for a non-seekable stream
    to `copy_file_data()`).
- `warnings.warn()` calls in `frit.core` and `frit.config` use `skip_file_prefixes` (or accurate `stacklevel`) so warnings report the external
  caller location.

#### 2.2 Code-vs-Environment Warning Split

Every warning site in `frit.core` and `frit.config` follows one rule: if the issue can be fixed by changing Python code (calling code or a
third-party plugin), emit a `FRITWarning` subclass via `warnings.warn()`; if it stems from the runtime environment, configuration files, user
data, or optional native packages, log it via `logging`.

| Location | Condition | Channel | Target Type |
|---|---|---|---|
| `frit/core/util.py` (`copy_file_data`) | Non-zero offset on non-seekable stream | `warnings.warn()` | `APIWarning` |
| `frit/core/plugin.py` | Missing plugin ID in module, invalid entry point target, failed load of required plugin module | `warnings.warn()` | `PluginWarning` |
| `frit/core/dat/plugin.py` | Duplicate plugin managing an already-provided `db_id` | `warnings.warn()` | `PluginWarning` |
| `frit/config/plugins.py` | Advertised third-party plugin module failed to load, reload, or unload | `warnings.warn()` | `PluginWarning` |
| `frit/core/rom/fs/iso9660.py` | Unsupported ISO 9660 extensions; SUSP continuation area limits | `logging.warning()` | Moved from `warnings.warn()` |
| `frit/core/formats/nintendo/wii.py` | Split WBFS image opened from non-first file or missing/extra split parts | `logging.warning()` | Moved from `warnings.warn()` |
| `frit/config/model.py` | Unrecognized config keys; removed config sections | `logging.warning()` | Remains on `logging` |
| `frit/config/plugins.py` | Disabling a plugin in user config blocks dependent plugins | `logging.warning()` | Remains on `logging` |
| `frit/core/dat/*`, `frit/core/file/*` | Unreadable/invalid manifests, cache/IO/parse failures, skipped softpatches | `logging.warning()` | Remains on `logging` |

### 3. Shared Frontend Logging and Warning Capture (`frit.frontend._common.logging`)

To eliminate duplicated logging semantics between CLI and MCP without pulling UI-specific dependencies (`rich`, `click`, `mcp`) into
`frit.frontend._common` (`AGENTS.md`), introduce `packages/frit-frontend-common/frit/frontend/_common/logging.py`:

- **Constants:**
  - `NONE_LOG_LEVEL: Final = logging.CRITICAL + 10`
  - `FILE_LOG_FORMAT: Final = '%(asctime)s %(levelname)-7s %(name)-20s %(message)s'`
  - `FILE_LOG_DATEFMT: Final = '%Y-%m-%d %H:%M:%S'`
- **`configure_silent_root(root: logging.Logger) -> None`:**
  - Removes existing handlers (closing managed handlers as appropriate), attaches a single `logging.NullHandler()`, and sets
    `root.setLevel(NONE_LOG_LEVEL)`.
  - Prevents `logging.lastResort` from printing `WARNING`+ records to stderr while avoiding global `logging.disable()`.
- **`buffer_log_records()` context manager:**
  - Temporarily attaches a thread-safe in-memory buffering handler to the root logger (at `logging.NOTSET`) while `load_config()` runs so
    pre-config warnings (such as unknown config keys) do not hit `logging.lastResort`.
  - Exposes `flush()` to replay buffered records through the active loggers once frontend logging is configured, and removes the temporary
    handler cleanly on exit (discarding buffered records if `load_config()` aborts with a startup `ConfigError`).
- **`capture_warnings()` context manager:**
  - Uses a module-level `threading.Lock` and reference counter so nested or concurrent invocations (including free-threaded Python 3.15 builds
    and in-process test suites) safely install a custom `warnings.showwarning` hook on the first entry and restore the original hook when the
    outermost context exits.
  - Because `warnings.showwarning` is only called *after* Python's warning filter and `__warningregistry__` run, Python's default warning
    deduplication and filter rules (including `DeprecationWarning` filtering) are preserved automatically.
  - Formats each captured warning into a clean single-line message (`f'{category.__name__}: {message}'`, plus filename/lineno context where
    appropriate without `warnings.formatwarning()` trailing newlines or source snippets) and logs it at `logging.WARNING` to the `py.warnings`
    logger.
- **Worker Process Integration (`frit/frontend/_common/workers.py`):**
  - Update `send_logs_to_queue()` so that when `log_level >= NONE_LOG_LEVEL`, workers configure `configure_silent_root()` rather than forwarding
    records unnecessarily, and otherwise install `QueueHandler`.
  - Update `initialize_worker()` to activate warning capture (using the same bridge installed for the worker process lifetime) *before*
    `load_plugin_modules(config)` runs, so warnings raised during worker plugin loading or task execution travel over `QueueHandler` to the
    parent's `ForwardHandler`.

### 4. Frontend Logging Configuration and Error Routing

#### 4.1 Default Level Change

- `packages/frit-config/frit/config/model.py`: change `LoggingConfig.level` default from `'NONE'` to `'WARNING'`.
- `packages/frit-frontend-cli/frit/frontend/cli/core.py`: change CLI `--log-level` default from `'NONE'` to `'WARNING'`.

#### 4.2 File-Only Logging and Silent `NONE`

- **CLI (`frit/frontend/cli/core.py`):**
  - When `log_level == 'NONE'`, call `configure_silent_root(logging.getLogger())` instead of skipping configuration.
  - When `log_file is not None` and `log_level != 'NONE'`, configure **only** the `logging.FileHandler` (using `FILE_LOG_FORMAT` and
    `FILE_LOG_DATEFMT`) on the root logger—do not attach the `RichHandler` console handler, and do not force `root_level = 'ERROR'` when
    `log_level == 'CRITICAL'`.
  - When `log_file is None` and `log_level != 'NONE'`, attach the existing `RichHandler(console=Console(stderr=True))` as-is.
  - Remove `LOG_THRESHOLDS_KEY` and the `click.echo(msg, err=True)` fallback in `log_message()` (`frit/frontend/cli/util.py`), reducing
    `log_message()` to a direct `log.log(level, msg)` (or replacing callers with `_LOGGER.log(...)` directly).
  - Wrap `_load_config()` in `buffer_log_records()` and flush buffered records immediately after logging configuration completes.
  - Wrap command execution in `_RootGroup.invoke()` with `capture_warnings()`.
- **MCP (`frit/frontend/mcp/logging.py` & `cli.py`):**
  - In `LogManager.prepare()`:
    - When `normalized_level == 'NONE'`, close existing file and console handlers and call `configure_silent_root(root)`.
    - When `target is not None` (log file configured), close/omit `self.__console_handler` so nothing is written to stderr, attach only
      `_ManagedFileHandler`, and set `root.setLevel(normalized_level)` (removing the `CRITICAL -> ERROR` override).
    - When `target is None`, close `self.__file_handler` and attach `StreamHandler(sys.stderr)` at `normalized_level`.
  - In `frit/frontend/mcp/cli.py`: wrap `load_config()` in `buffer_log_records()`, configure `LogManager`, flush buffered records, and run the
    server lifecycle inside `capture_warnings()`. Keep startup `ConfigError` as a `click.ClickException` usage error.

#### 4.3 CLI Error and Warning Routing Boundaries

- Define `CLIError(FRITException)` in `packages/frit-frontend-cli/frit/frontend/cli/util.py` carrying a message, `exit_status: ExitStatus`, and
  optional logger name.
- `_RootGroup.invoke()` catches `CLIError`, logs the message at `logging.ERROR` through the specified logger (defaulting to
  `frit.frontend.cli`), finishes the status reporter, and calls `ctx.exit(exc.exit_status)`.
- Migrate all non-usage runtime `click.ClickException` raises (`new_output`, `publish_new_output`, `rom/fs.py`, `container/create.py`,
  `container/fs.py`, `hash.py`, `lr/report.py`, `db/export.py`, `config/setup/__init__.py`) to raise `CLIError` (preserving exit codes).
- Migrate all non-usage `click.echo(..., err=True)` diagnostic sites to `logging`:
  - `config/check.py`, `config/set.py`, `config/get.py`: log validation warnings at `logging.WARNING` and errors at `logging.ERROR`.
  - `util.py` (`warn_match_hashes`): log missing-hash DAT warnings at `logging.WARNING`.
  - `manage.py` (`_CLIReporter.warn`): log run warnings at `logging.WARNING`.
  - `rom/mount/__init__.py`: log mount warnings at `logging.WARNING`.
- Keep the following explicitly outside `logging`:
  - Click usage and parameter errors (`click.UsageError`, `click.BadParameter`, including startup `ConfigError` in CLI `_load_config` and MCP
    `cli.py`).
  - Interactive stderr prompts (`_report.py`, `rom/util.py`, `container/util.py`, `patch/util.py`, `dat/util.py`, `db/update.py`).
  - Rich progress displays and status spinners (continuing to coordinate `RichHandler` console output with active `make_progress()` displays).
  - MCP protocol tool error responses (`ToolError`).

## Alternatives Considered

### Alternative A: Runtime Enforcement for Bare `FRITException` and `FRITWarning`

- **Pros**: Makes it impossible to accidentally instantiate bare `FRITException` or `FRITWarning` at runtime via a `__new__` check or metaclass,
  catching violations even in unreviewed code or third-party extensions.
- **Cons**: Adds metaclass or `__new__` complexity to base exception/warning classes (which must stay compatible with Python's exception pickling
  and multiple inheritance with stdlib types like `OSError` and `ValueError`), and penalizes third-party callers or test fixtures that construct
  base instances.
- **Reason for Rejection**: Rejected by author: convention backed by `AGENTS.md` documentation and automated AST/reflection tests achieves the
  goal without runtime overhead or base-class complexity.

### Alternative B: Keeping Default `logging.level` as `'NONE'`

- **Pros**: Preserves backward compatibility for existing CLI users and tests that expect zero `WARNING` output on stderr by default.
- **Cons**: Directly contradicts routing all non-usage frontend errors through `logging` and making `'NONE'` silence non-usage errors; default
  invocations of `frit rom info`, `frit manage`, and config-free commands like `frit config check` would exit non-zero with zero diagnostic output.
- **Reason for Rejection**: Rejected by author: changing the default `logging.level` to `'WARNING'` allows logging-routed errors and warnings
  (including `frit config check`) to work out of the box while keeping `'NONE'` as an explicit opt-in silencer.

### Alternative C: Using `logging.captureWarnings(True)` Directly

- **Pros**: Built into Python's standard library with one function call; requires no custom `warnings.showwarning` bridge.
- **Cons**: Mutates process-global `warnings.showwarning` without synchronization or scoped teardown (unsafe under free-threaded Python 3.15
  and leaky across in-process tests using `pytest.warns`/`caplog`), does not automatically cover `ProcessPoolExecutor` workers, and formats
  messages through `warnings.formatwarning()`, which embeds source lines and trailing newlines that render poorly in `RichHandler` and
  `FileHandler`.
- **Reason for Rejection**: Rejected by author: a scoped, thread-safe, reference-counted bridge in `frit.frontend._common.logging` (also wired
  into `initialize_worker()`) provides clean single-line `WARNING` log records and safe teardown.

### Alternative D: Rewrapping `frit.native` Exceptions Without `__cause__`

- **Pros**: Avoids touching `frit.native` Rust/Cython exception definitions when exceptions cross `ProcessPoolExecutor` boundaries.
- **Cons**: Discards native diagnostic context and tracebacks (`__cause__`) when debugging native codec or archive failures, and leaves native
  exceptions unpicklable for any direct caller using `frit.native` in multiprocessing.
- **Reason for Rejection**: Rejected by author: making all `frit.native` exceptions picklable (and requiring picklability in `native/AGENTS.md`
  and tests) is minimal (fixing two PyO3 `create_exception!` module paths) and lets `frit.core` cleanly preserve exception chains with
  `from native_exc`.

### Alternative E: Replacing CLI `RichHandler` With Plain-Text Stderr Formatting

- **Pros**: Makes logged CLI errors look closer to traditional plain `Error: ...` output rather than showing Rich log columns.
- **Cons**: Introduces a second console formatting path to maintain and loses Rich's structured level/color rendering that CLI users already
  expect when logging to stderr.
- **Reason for Rejection**: Rejected by author: keep the existing `RichHandler` console handler as-is when no log file is configured.

### Alternative F: Routing Startup `ConfigError` Through `logging`

- **Pros**: Treats every error in the CLI and MCP entry points identically through the logging subsystem.
- **Cons**: Startup `ConfigError` occurs before configuration-derived logging settings (`logging.file`, `logging.level`) are known; routing it
  through `logging` would either drop the error when `--log-level NONE` is active or require ad-hoc fallback paths.
- **Reason for Rejection**: Rejected by author: startup `ConfigError` is a usage error (invalid `--config-file` or broken config preventing
  startup) and remains reported directly by Click, while pre-config warnings during `load_config()` are buffered and flushed once logging is
  configured.

### Alternative G: Overriding Python's Default Warning Filter and Deduplication in Frontends

- **Pros**: Ensures every repeated warning occurrence is written to the log file, including `DeprecationWarning` from third-party libraries.
- **Cons**: Can flood log files and console output during tight loops (for example, repeated calls over thousands of ROMs or archive entries)
  and surfaces noisy third-party `DeprecationWarning` messages that Python intentionally hides by default.
- **Reason for Rejection**: Rejected by author: frontends preserve Python's default warning deduplication and filtering rules.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Concurrency & Free-Threaded Python 3.15 Safety:** `capture_warnings()` and `buffer_log_records()` in `frit.frontend._common.logging` MUST
  synchronize all shared state (`warnings.showwarning` reference count and buffer lists) with `threading.Lock` so concurrent threads and
  free-threaded Python 3.15 builds cannot race when entering/exiting capture contexts or flushing buffered records.
- **Worker Process Serialization:** Every `FRITException` subclass (including `ConfigError` with its keyword-only `reason` parameter) and every
  `frit.native` custom exception MUST round-trip cleanly through `pickle.loads(pickle.dumps(exc))` so exceptions and their `__cause__` chains
  survive `ProcessPoolExecutor` boundaries without `PicklingError`.
- **Backward Compatibility & Rollout:** Changing default `logging.level` from `NONE` to `WARNING` and dropping the console `ERROR` handler when
  `logging.file` is set are deliberate user-facing behavior changes; `doc/user/CONFIG.md`, CLI/MCP docs, and existing tests that assert the old
  defaults MUST be updated in the same change set.
- **No New Dependencies:** All new logging, buffering, warning-capture, and pickling functionality uses only the Python standard library and
  existing workspace packages.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Target Files to Create/Modify

#### 1. `packages/frit-native-dat/src/lib.rs` and `packages/frit-native-dat/src/fdat.rs` (Modify)

- **Type / Scope**: Rust PyO3 native extension (`frit.native.dat`).
- **Proposed Changes**: Change `create_exception!(_dat, DatXMLError, PyValueError)` and `create_exception!(_dat, DatFDATError, PyValueError)` to
  use the full dotted module name `frit.native.dat._dat` so `pickle.loads(pickle.dumps(exc))` resolves the exception classes across processes.

#### 2. `packages/frit-native-chd/src/lib.rs` (Modify)

- **Type / Scope**: Rust PyO3 native extension (`frit.native.chd`).
- **Proposed Changes**: Change `create_exception!(_chd, ChdError, PyOSError, ...)` to use `frit.native.chd._chd` so `ChdError` pickles and
  unpickles cleanly across `ProcessPoolExecutor` workers.

#### 3. `packages/frit-core/frit/core/types/warnings.py` (Create) and `packages/frit-core/frit/core/types/__init__.py` (Modify)

- **Type / Scope**: Core warning hierarchy (`frit.core.types`).
- **Proposed Changes**: Define `FRITWarning(UserWarning)` as the base warning class for FRIT (never emitted bare by convention) along with
  domain-specific subclasses `PluginWarning(FRITWarning)` and `APIWarning(FRITWarning)`. Re-export `FRITWarning`, `PluginWarning`, and
  `APIWarning` from `frit.core.types.__init__`.

#### 4. `packages/frit-core/frit/core/types/exceptions.py` (Modify)

- **Type / Scope**: Core exception hierarchy (`frit.core.types`).
- **Proposed Changes**: Document the `FRITException` convention (no bare raises; all custom non-native FRIT exceptions subclass it; subclasses
  must be picklable). Add any shared core subclasses needed for native rewrapping if not already present in domain exception modules.

#### 5. `packages/frit-core/frit/core/util.py` (Modify)

- **Type / Scope**: Core utilities (`frit.core`).
- **Proposed Changes**: Rebase `ReflinkUnsupported` and `_ExclusiveRenameUnsupported` onto `(FRITException, OSError)`. Update the two
  `warnings.warn(..., RuntimeWarning, stacklevel=2)` calls in `copy_file_data()` to emit `APIWarning` (using `skip_file_prefixes` or accurate
  `stacklevel`).

#### 6. `packages/frit-core/frit/core/plugin.py` and `packages/frit-core/frit/core/dat/plugin.py` (Modify)

- **Type / Scope**: Core plugin and database plugin loaders (`frit.core`).
- **Proposed Changes**: Convert code-fixable plugin warnings—missing plugin ID in module, invalid entry point target referring to an object
  instead of a module, failed load of a required plugin module, and duplicate database plugin registrations (`db_id` collision)—from
  `_LOGGER.warning()` to `warnings.warn(..., PluginWarning, ...)`. Keep unreadable/invalid manifest and file-deletion warnings in
  `frit/core/dat/plugin.py` on `_LOGGER.warning()`.

#### 7. `packages/frit-core/frit/core/rom/fs/iso9660.py` and `packages/frit-core/frit/core/formats/nintendo/wii.py` (Modify)

- **Type / Scope**: Core ROM filesystem and format parsers (`frit.core`).
- **Proposed Changes**: Convert all environment/data `warnings.warn()` calls (unsupported ISO 9660 extensions, SUSP continuation area limits,
  and split WBFS image warnings) to `_LOGGER.warning()` via module-level `logging.getLogger(__name__)`.

#### 8. `frit/core/dat/diskcache.py`, `frit/core/dat/formats/fdat.py`, and `frit/core/rom/cache.py` under `packages/frit-core/` (Modify)

- **Type / Scope**: Core cache and DAT format internals (`frit.core`).
- **Proposed Changes**: Rebase custom internal exception classes (`_DamagedIndex(FRITException, OSError)`, `_BadValue(FRITException)`, and
  `_Busy`/`_Damaged`/`_InUse(FRITException)`) onto `FRITException` so every custom exception in `frit.core` obeys the convention.

#### 9. `packages/frit-core/frit/core/` Native Boundary Modules (Modify)

- **Files**:
  - `packages/frit-core/frit/core/rom/optical/chd/_native.py` and `packages/frit-core/frit/core/rom/optical/chd/file.py`
  - `packages/frit-core/frit/core/rom/optical/rvz.py` and `packages/frit-core/frit/core/rom/optical/gcwii.py`
  - `packages/frit-core/frit/core/rom/optical/ecm.py`
  - `packages/frit-core/frit/core/dat/formats/_logiqx.py` and `packages/frit-core/frit/core/dat/formats/fdat.py`
  - `packages/frit-core/frit/core/file/container/_seven_zip.py`, `lha.py`, `_torrentzip.py`, and `zip.py`
  - `packages/frit-core/frit/core/struct.py`
- **Type / Scope**: Core-to-native call boundaries (`frit.core`).
- **Proposed Changes**: Audit and wrap every `frit.native.*` exception (`ChdError`, `DecodeError`, `CryptoError`, `DatXMLError`, `DatFDATError`,
  `ArchiveError`, `ChecksumError`, `CompressionError`) at the `frit.core` boundary into the matching domain `FRITException` subclass using
  `raise DomainError(...) from exc`, matching pure-Python error semantics and preserving `__cause__` without catching unrelated argument-validation
  `TypeError`/`ValueError` bugs.

#### 10. `packages/frit-config/frit/config/loader.py` and `packages/frit-config/frit/config/keys.py` (Modify)

- **Type / Scope**: Configuration exceptions (`frit.config`).
- **Proposed Changes**: Rebase `ConfigError` onto `FRITException` (which automatically rebases `ConfigKeyError`), and implement `__reduce__` on
  `ConfigError` so instances with the keyword-only `reason` attribute pickle and unpickle cleanly.

#### 11. `packages/frit-config/frit/config/model.py` and `packages/frit-config/frit/config/plugins.py` (Modify)

- **Type / Scope**: Configuration model and plugin loading (`frit.config`).
- **Proposed Changes**:
  - In `model.py`: change `LoggingConfig.level` default from `'NONE'` to `'WARNING'` and update its field description; keep unrecognized key and
    removed-section diagnostics on `_LOGGER.warning()`.
  - In `plugins.py`: convert third-party advertised plugin module load, reload, and unload failures from `_LOGGER.warning()` to
    `warnings.warn(..., PluginWarning, ...)`; keep user-configured plugin-disable dependency notices on `_LOGGER.warning()`.

#### 12. `packages/frit-frontend-common/frit/frontend/_common/logging.py` (Create)

- **Type / Scope**: Shared frontend logging and warning-capture primitives (`frit.frontend._common`, stdlib only).
- **Proposed Changes**: Implement:
  - `NONE_LOG_LEVEL: Final = logging.CRITICAL + 10`, `FILE_LOG_FORMAT`, `FILE_LOG_DATEFMT`.
  - `configure_silent_root(root: logging.Logger) -> None` (installs `logging.NullHandler()` and sets `NONE_LOG_LEVEL`).
  - `buffer_log_records()` context manager (thread-safe in-memory handler attached during `load_config()` with explicit `flush()` once logging is
    configured, discarding buffered records on abort).
  - `capture_warnings()` thread-safe, reference-counted context manager replacing `warnings.showwarning` cleanly (preserving Python's default
    warning filter and deduplication, logging clean single-line `WARNING` records to `py.warnings`, and restoring the original hook on exit).

#### 13. `packages/frit-frontend-common/frit/frontend/_common/workers.py` (Modify)

- **Type / Scope**: Shared worker process setup (`frit.frontend._common`).
- **Proposed Changes**: Update `send_logs_to_queue()` to call `configure_silent_root()` when `log_level >= NONE_LOG_LEVEL`, and update
  `initialize_worker()` to activate warning capture before `load_plugin_modules(config)` so warnings raised in workers flow over `QueueHandler`.

#### 14. `packages/frit-frontend-common/frit/frontend/_common/` Exception Modules (Modify)

- **Files**: `scan.py`, `container.py`, `write.py`, `plan.py`, `rom_info.py`.
- **Type / Scope**: Shared frontend exception hierarchy (`frit.frontend._common`).
- **Proposed Changes**: Rebase `FormatChoiceRequired`, `RunCancelled(FRITException, CancelledError)`, `UnsupportedContainerError`,
  `_GameFailed`, `_GameClash`, and `_Missing` onto `FRITException`.

#### 15. `packages/frit-frontend-cli/frit/frontend/cli/core.py` and `packages/frit-frontend-cli/frit/frontend/cli/util.py` (Modify)

- **Type / Scope**: CLI bootstrap, logging setup, and shared CLI error handling (`frit.frontend.cli`).
- **Proposed Changes**:
  - In `core.py`: change `--log-level` default from `'NONE'` to `'WARNING'`; wrap `_load_config()` in `buffer_log_records()` and flush after
    logging setup; call `configure_silent_root()` when `log_level == 'NONE'`; attach ONLY `logging.FileHandler` (dropping `RichHandler` and the
    `CRITICAL -> ERROR` override) when `log_file is not None`; keep `RichHandler(console=Console(stderr=True))` when `log_file is None`; wrap
    `_RootGroup.invoke()` in `capture_warnings()` and catch `CLIError` to log at `ERROR` and exit with `exc.exit_status`.
  - In `util.py`: define `CLIError(FRITException)` (carrying `exit_status: ExitStatus` and optional logger name); remove `LOG_THRESHOLDS_KEY`
    and the `click.echo(msg, err=True)` fallback from `log_message()`; change `new_output()` and `publish_new_output()` from
    `click.ClickException` to `CLIError`; change `warn_match_hashes()` from `click.echo(message, err=True)` to `_LOGGER.warning(message)`.

#### 16. `packages/frit-frontend-cli/frit/frontend/cli/` Command Modules (Modify)

- **Files**:
  - `_report.py`, `_databases.py`, `manage.py`, `hash.py`, `cache/commands.py`
  - `config/check.py`, `config/set.py`, `config/get.py`, `config/setup/__init__.py`, `config/setup/_document.py`
  - `rom/fs.py`, `rom/mount/__init__.py`, `rom/util.py`, `rom/convert.py`, `rom/info.py`, `rom/format.py`
  - `container/create.py`, `container/fs.py`, `container/format.py`, `container/util.py`
  - `dat/cache.py`, `dat/convert.py`, `dat/format.py`, `dat/match.py`, `dat/report.py`, `dat/util.py`
  - `db/export.py`, `lr/report.py`, `lr/lookup.py`, `ra/report.py`, `ra/lookup.py`
  - `patch/apply.py`, `patch/auto.py`, `patch/check.py`, `patch/create.py`, `patch/format.py`, `patch/util.py`
- **Type / Scope**: CLI commands and helpers (`frit.frontend.cli`).
- **Proposed Changes**:
  - Replace bare `raise FRITException(...)` in `_report.py:148` with a specific `CLIError` subclass.
  - Rebase `DatabaseFailure` (`_databases.py`), `ConflictError` (`config/setup/_document.py`), and `_Quit` (`config/setup/__init__.py`) onto
    `FRITException`.
  - Replace all non-usage `click.ClickException` raises with `CLIError` (keeping Click `UsageError` / `BadParameter` and interactive stderr
    prompts untouched).
  - Route `config/check.py`, `config/set.py`, `config/get.py`, `manage.py` (`_CLIReporter.warn`), and `rom/mount/__init__.py` stderr warnings and
    errors through `logging`.

#### 17. `packages/frit-frontend-mcp/frit/frontend/mcp/logging.py`, `cli.py`, and `tools/manage.py` (Modify)

- **Type / Scope**: MCP frontend logging and tool exceptions (`frit.frontend.mcp`).
- **Proposed Changes**:
  - In `logging.py`: update `LogManager.prepare()` to use `configure_silent_root()` for `NONE`, drop/close `_console_handler` whenever `target`
    is set (file-only logging, no `CRITICAL -> ERROR` override), and reuse `FILE_LOG_FORMAT`/`FILE_LOG_DATEFMT` from `frit.frontend._common.logging`.
  - In `cli.py`: wrap `load_config()` in `buffer_log_records()`, flush after `log_manager.configure(config)`, and wrap server startup/execution
    in `capture_warnings()`. Keep startup `ConfigError` as a `click.ClickException` usage error.
  - In `tools/manage.py`: replace bare `raise FRITException(str(error)) from error` (line 99) with a specific `FRITException` subclass (such as
    `ManageToolError(FRITException)`).

#### 18. Documentation and Rules (Modify)

- **Files**: `AGENTS.md`, `native/AGENTS.md`, `packages/frit-core/AGENTS.md`, `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`,
  `packages/frit-frontend-mcp/AGENTS.md`, `doc/DEVELOPERS.md`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/CONFIG.md`, `doc/user/cli/README.md`,
  `doc/user/cli/manage.md`, `doc/user/mcp/README.md`, `REUSE.toml` (if any non-commented new files require REUSE annotations).
- **Type / Scope**: Developer, plugin, and user documentation.
- **Proposed Changes**: Document the `FRITException` and `FRITWarning` conventions, `frit.native` picklability requirement, code-vs-environment
  warning split, new default `logging.level = WARNING`, file-only `logging.file` behavior, silent `NONE` semantics, and warning capture in
  frontends.

#### 19. Test Suite (Create / Modify)

- **New / Expanded Tests**:
  - `tests/core/test_exceptions_and_warnings.py` (Create): AST/reflection audit verifying (a) no bare `FRITException` or `FRITWarning` is raised
    or emitted anywhere in `packages/`, (b) every custom exception outside `frit.native` subclasses `FRITException`, (c) every custom warning
    subclasses `FRITWarning`, and (d) picklability of `FRITException` subclasses (including `ConfigError`).
  - `tests/native/test_exception_pickling.py` (Create): round-trip `pickle.loads(pickle.dumps(exc))` tests for every custom exception across all
    8 `frit.native` packages.
  - `tests/frontend/_common/test_logging.py` (Create): unit and concurrency tests for `configure_silent_root()`, `buffer_log_records()`,
    `capture_warnings()` (including default deduplication, thread-safe nesting, and `initialize_worker()` warning forwarding).
- **Updated Tests**:
  - `tests/core/file/test_exceptions.py`, `tests/core/dat/test_plugin.py`, `tests/core/dat/test_collection.py`, `tests/config/test_loader.py`,
    `tests/config/test_model.py`, `tests/config/test_plugins.py`: update for `ConfigError(FRITException)`, default `logging.level = 'WARNING'`,
    `PluginWarning`/`APIWarning` via `pytest.warns()`, and `iso9660`/`wii` logging via `caplog`.
  - `tests/frontend/cli/test_core.py`, `tests/frontend/cli/test_util.py`, `tests/frontend/cli/config/test_get.py`, `test_set.py`, `test_edit.py`,
    `tests/frontend/cli/rom/test_report.py`, `tests/frontend/cli/dat/test_report.py`, `test_util.py`, `tests/frontend/cli/lr/test_commands.py`:
    update for default `WARNING`, file-only `--log-file`, silent `--log-level NONE` (no `lastResort`), pre-config warning buffering, `CLIError`,
    `config check` logging, and captured warnings.
  - `tests/frontend/mcp/helpers.py`, `test__configuration.py`, `test_server.py`, `test_reload.py`, `test_jobs.py`, `tools/test_manage.py`: update
    for file-only `LogManager`, silent `NONE`, buffered startup warnings, worker warning capture, and non-bare `ManageToolError`.

### Verification Plan

- **Native Builds**: Rebuild modified Rust extensions (`frit-native-dat`, `frit-native-chd`) via `uv sync --no-group pex-bootstrap --all-extras`
  on Linux and Windows (`ssh win-test`) to verify wheel builds and pickling on both platforms.
- **Unit & Integration Tests**: Run full `pytest` suite (`uv run --no-group pex-bootstrap pytest`) including with and without `frit.native`
  extensions installed, plus free-threaded Python concurrency tests for `capture_warnings()` and `buffer_log_records()`.
- **Static Analysis & Linting**: Run `ruff check`, `mypy`, `reuse lint`, and `uv lock --check` across the workspace.
- **Test Coverage Requirement**: 100% statement/branch coverage goal for all new modules (`frit.core.types.warnings`,
  `frit.frontend._common.logging`) and >= 90% coverage across modified modules, measured with `pytest --cov`.

--------------------------------------------------------------------------------

Drafted with EGM.
