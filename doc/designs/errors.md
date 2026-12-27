# Logging, Warning, and Exception Handling Overhaul

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

FRIT spans core libraries (`frit.core`, `frit.config`), optional native extensions (`frit.native.*`), shared frontend utilities
(`frit.frontend._common`), and end-user frontends (`frit.frontend.cli`, `frit.frontend.mcp`). Today, these layers use inconsistent conventions for
raising exceptions, distinguishing code-level warnings from runtime diagnostics, and routing frontend errors and warnings to the user.

This design establishes a uniform model across all distributions:

1. **Exception hierarchy:** Every custom domain exception produced by FRIT code outside `frit.native` subclasses `FRITException`, and no code raises
   bare `FRITException` (enforced by convention and automated tests, not runtime guards). `BaseException` cancellation types (`RunCancelled`) and
   private non-error UI control-flow sentinels (`_Quit`) are excluded so generic `except Exception:` / `except FRITException:` handlers do not swallow
   them. `frit.native` packages remain exempt from subclassing `FRITException`, make all of their custom exceptions picklable, and have their custom
   exceptions rewrapped by `frit.core` into domain `FRITException` subclasses with `__cause__` preserved before reaching external callers.
2. **Warning hierarchy and code-vs-environment split:** FRIT introduces a `FRITWarning` base class under the same conventions (no bare `FRITWarning`
   emitted; all custom FRIT warnings subclass `FRITWarning`). `frit.core` and `frit.config` emit `FRITWarning` subclasses via `warnings.warn()` for
   issues fixable in code (including broken third-party plugins and caller API misuse), and log environment or user-data issues (bad configuration
   files, bad ROM/DAT data, missing optional native extensions, I/O and cache failures) via Python's `logging` module. Frontends capture all Python
   warnings (preserving Python's default deduplication and filtering) and emit them as `WARNING`-level log records.
3. **Frontend logging routing:** All non-usage errors and warnings from frontend modules—including `frit config check` validation results—route
   through Python `logging`. Click usage errors (including startup `ConfigError`), interactive stderr prompts, Rich progress displays, and MCP
   protocol tool error responses stay as they are. `logging.level` defaults to `null` (unset) in configuration, which resolves to `WARNING` for the
   CLI and `INFO` for the MCP server (including when invoked via `frit mcp`). Pre-config warnings during `load_config()` are buffered until logging is
   configured, setting a log file suppresses all console log output, and setting `logging.level` to `NONE` silences non-usage errors without leaking
   through `logging.lastResort`.

--------------------------------------------------------------------------------

## The Problem

Four defects exist in FRIT's current error, warning, and logging behavior:

1. **Inconsistent exception hierarchy, unpicklable exceptions, and leaked native errors:**
   - Two frontend sites raise bare `FRITException` (`packages/frit-frontend-cli/frit/frontend/cli/_report.py` and
     `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py`), preventing callers from catching specific failure categories without parsing
     message strings.
   - Custom FRIT exceptions such as `ConfigError` (`packages/frit-config/frit/config/loader.py`), `ConfigKeyError`, `UnsupportedContainerError`,
     `FormatChoiceRequired`, `DatabaseFailure`, and `ConflictError` inherit directly from `Exception` instead of `FRITException`, so callers catching
     `FRITException` miss FRIT-originated failures.
   - Several existing cross-process exceptions (`ConfigError`, `DatabaseParseError`, `PluginReloadError`, `FormatChoiceRequired`, `DatabaseFailure`)
     and PyO3 native exceptions (`DatXMLError`, `DatFDATError`, `ChdError`) fail `pickle.loads(pickle.dumps(exc))` across `ProcessPoolExecutor`
     worker boundaries, and `frit.native` errors are not uniformly rewrapped by `frit.core`.
2. **Inverted and inconsistent warning channels in `frit.core` and `frit.config`:**
   - Environment and input-data quirks (unsupported ISO 9660 extensions in `packages/frit-core/frit/core/rom/fs/iso9660.py` and split WBFS files in
     `packages/frit-core/frit/core/formats/nintendo/wii.py`) currently call `warnings.warn()`, printing Python's default warning output to stderr and
     interrupting CLI output.
   - Conversely, code-fixable problems such as broken third-party plugin modules in `packages/frit-config/frit/config/plugins.py` and duplicate
     database plugin registrations in `packages/frit-core/frit/core/dat/plugin.py` call `_LOGGER.warning()` instead of emitting Python `Warning`
     instances that developers and test suites can filter or turn into errors with `-W`.
   - FRIT has no `FRITWarning` base class, so Python library callers cannot filter FRIT warnings separately from general `UserWarning` or
     `RuntimeWarning`.
3. **Frontend errors and warnings bypass `logging` and violate `--log-file` / `NONE` semantics:**
   - Frontends emit many runtime errors and warnings via `click.echo(..., err=True)` or `click.ClickException` (including `log_message()` fallback
     paths, `warn_match_hashes()`, `new_output()`/`publish_new_output()`, `frit config check`, `frit config set`, `frit config get`, and
     `frit rom mount`).
   - Configuring `--log-file` or `logging.file` in `packages/frit-frontend-cli/frit/frontend/cli/core.py` and
     `packages/frit-frontend-mcp/frit/frontend/mcp/logging.py` still attaches a console handler on stderr at level `ERROR` (and forces
     `root_level = 'ERROR'` even when `log_level == 'CRITICAL'`), so routing logs to a file still prints errors to the console.
   - Setting `log_level == 'NONE'` leaves the root logger with no handlers in both CLI and MCP, causing Python's `logging.lastResort` to print
     `WARNING` and higher records to stderr anyway.
   - Both CLI and MCP call `load_config()` before configuring logging, so warnings emitted while parsing configuration files (such as unrecognized
     keys) leak to stderr before `--log-file` or `--log-level NONE` takes effect.
4. **Uncaptured Python warnings in frontends and worker processes:**
   - Neither `frit.frontend.cli`, `frit.frontend.mcp`, CLI workers (`frit.frontend._common.workers.initialize_worker()`), nor MCP workers
     (`frit.frontend.mcp._dispatch._initialize_worker()`) capture Python warnings, so any `warnings.warn()` call from FRIT or third-party dependencies
     writes Python's default warning output directly to stderr, bypassing log files, log levels, and Rich progress bars.

--------------------------------------------------------------------------------

## Goals

- Ensure every custom domain exception defined in FRIT outside `frit.native` (excluding `BaseException` cancellation types and private non-error UI
  sentinels) subclasses `FRITException`, and eliminate all raises of bare `FRITException`, enforced by convention, documentation, and automated tests.
- Require all custom `frit.native` exception types and all cross-process `FRITException` subclasses (`frit.core`, `frit.config`,
  `frit.frontend._common`) to round-trip through `pickle.loads(pickle.dumps(exc))` without raising `PicklingError`, and rewrap all `frit.native`
  custom exceptions at `frit.core` boundaries into domain-specific `FRITException` subclasses preserving `__cause__` and matching pure-Python error
  semantics.
- Introduce `FRITWarning` (inheriting from `UserWarning`) and domain-specific subclasses (`PluginWarning`, `APIWarning`) under the same conventions as
  `FRITException` (no bare `FRITWarning` emitted; all custom FRIT warnings subclass `FRITWarning`).
- Route code-fixable warnings in `frit.core` and `frit.config` (including broken third-party plugins and caller API misuse) through `warnings.warn()`
  with `FRITWarning` subclasses, and route environment/data warnings (bad config files, bad ROM/DAT data, missing optional native extensions, I/O and
  cache errors) through `logging`.
- Capture all Python warnings (including third-party warnings and warnings raised inside both CLI and MCP worker processes) via a thread-safe bridge
  in `frit.frontend._common.logging`, surfacing them as single-line `WARNING`-level log records while preserving Python's default warning
  deduplication and filtering.
- Route all frontend non-usage errors and warnings (including `frit config check` validation output, `warn_match_hashes`, and runtime stderr echoes /
  runtime `ClickException` sites) through Python `logging`, keeping CLI's existing `RichHandler` formatting on stderr when no log file is configured
  and preserving OSC 7501 `StatusReport` error messages.
- Change `LoggingConfig.level` default to `null` (unset), resolving to `WARNING` for `frit.frontend.cli` and `INFO` for `frit.frontend.mcp` (including
  when invoked via `frit mcp`).
- Buffer pre-config log records emitted during startup `load_config()` and flush them after logging is configured so `--log-file` and
  `--log-level NONE` apply to config-load warnings too.
- Guarantee that configuring `--log-file` / `logging.file` suppresses all console log output in both CLI and MCP, and that setting `logging.level` to
  `NONE` silences non-usage errors and warnings without leaking to `logging.lastResort` or clobbering external root handlers during MCP live reloads.
- Update all affected documentation (`AGENTS.md`, `native/AGENTS.md`, `packages/frit-core/AGENTS.md`,
  `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`, `packages/frit-frontend-mcp/AGENTS.md`, `doc/user/CONFIG.md`, `doc/DEVELOPERS.md`,
  `doc/PLUGIN_DEVELOPMENT.md`, CLI/MCP user docs, and superseded notes in `doc/designs/cli-base.md`, `doc/designs/mcp-base.md`, and
  `doc/designs/config.md`) in the same change set.

--------------------------------------------------------------------------------

## Non-Goals

- Adding runtime checks (such as `__new__`/`__init__` guards or metaclasses) to forbid instantiating bare `FRITException` or `FRITWarning`.
- Allowing `frit.native` packages to import `frit.core` or subclass `FRITException`.
- Routing Click usage/parameter errors (including startup `ConfigError`), interactive stderr prompts (format disambiguation, terms confirmation),
  messages of interactive commands (`frit config setup`), Rich progress bars/status spinners, or MCP protocol tool error responses (`ToolError`)
  through `logging`.
- Redesigning CLI's `RichHandler` console log format.
- Introducing new third-party dependencies.

--------------------------------------------------------------------------------

## Open Questions

None. All architectural, naming, and lifecycle decisions were resolved during brainstorming and design review.

--------------------------------------------------------------------------------

## Critical User Journeys (CUJs)

### CUJ 1: CLI User Redirects All Logs to a File

- **Given**: A user runs a normal CLI command (such as `frit rom info` or `frit manage`) with `--log-file /tmp/frit.log` or `logging.file` set in
  config, or runs a config-free command (`frit config check`) with explicit `--log-file /tmp/frit.log`, against inputs containing damaged ROMs,
  unrecognized config keys, and a broken third-party plugin.
- **When**: The command executes across both the main process and worker processes.
- **Then**: Zero runtime errors, warnings, or captured Python warnings (including pre-config unknown-key warnings and worker warnings) are printed to
  stderr or stdout. All of them appear in `/tmp/frit.log` at their respective log levels (with captured warnings at `WARNING`), while stdout contains
  only primary command output.

### CUJ 2: CLI User Runs with Default Settings or `--log-level NONE`

- **Given**: A user has no `logging.level` override in config (so the CLI default `WARNING` applies), and runs `frit config check` on a config file
  with unknown keys or invalid values, or `frit rom info --format` on a file that is not a valid ROM in that format.
- **When**: First with default settings, and second with `--log-level NONE`.
- **Then**: Under default settings (`WARNING`), validation warnings and errors appear on stderr via `RichHandler` and the command exits non-zero.
  Under `--log-level NONE`, non-usage errors and warnings are silenced (nothing on stderr, no `logging.lastResort` output), while CLI usage errors
  (such as an unknown option, an input file that does not exist or is not readable, or an unparsable startup config file) still print usage
  diagnostics on stderr. Click checks input files before the command runs, so those errors never reach `logging`.

### CUJ 3: Python Library Caller Catches FRIT Errors and Filters Code Warnings

- **Given**: A Python developer uses `frit.core` and `frit.config` directly (both with and without `frit.native.*` packages installed, and inside a
  `ProcessPoolExecutor`).
- **When**: A corrupt archive or CHD fails to decode, a config file fails to load, a caller passes a non-seekable stream with a non-zero offset to
  `copy_file_data()`, or a broken third-party plugin fails to load.
- **Then**: Every FRIT-originated error is a specific `FRITException` subclass (never bare `FRITException` and never a raw `frit.native` exception),
  round-trips through `pickle` across worker processes with its original cause available (see section 1.1), and matches pure-Python error types
  when native extensions are absent. Code-fixable issues emit specific `FRITWarning` subclasses via `warnings.warn()` that can be filtered or promoted
  to errors with Python's `warnings` module, while bad ROM data and bad config files log via `logging` instead of raising `Warning` instances.

### CUJ 4: MCP Server Logs Diagnostics and Captures Worker Warnings Without Corrupting Protocol Output

- **Given**: `frit.frontend.mcp` runs standalone (`frit-mcp`) or via `frit mcp` over stdio or HTTP with default settings (`INFO`), `logging.file`
  configured, or `logging.level = NONE`, and executes tool calls in worker processes (`_dispatch._initialize_worker`) that trigger Python warnings or
  `frit.core` errors.
- **When**: A tool call encounters a corrupt ROM, triggers a third-party or `FRITWarning`, or fails with a `FRITException`, or the server performs a
  live config reload (`NONE <-> WARNING <-> INFO`, `console <-> file`).
- **Then**: MCP protocol tool error responses continue to return structured errors to the client as before. Under default settings, `INFO` and higher
  server logs appear on stderr. When `logging.file` is set, all server-side diagnostics and captured Python warnings (from both main and worker
  processes) write to the configured log file only (nothing on stderr). When `logging.level = NONE`, logging is silenced without clobbering external
  root handlers or leaking to `logging.lastResort`.

--------------------------------------------------------------------------------

## Technical Plan (Architecture)

The overhaul is organized into four layers: exception hierarchy and native boundary rewrapping, the `FRITWarning` hierarchy and code-vs-environment
classification, shared frontend logging and warning-capture primitives in `frit.frontend._common`, and frontend routing in `frit.frontend.cli` and
`frit.frontend.mcp`.

```mermaid
flowchart TD
    Native["frit.native.* (picklable native exceptions)"] -->|rewrapped with __cause__| Core["frit.core & frit.config"]
    Core -->|domain errors| Exc["FRITException subclasses (no bare raises)"]
    Core -->|code-fixable issues| Warn["warnings.warn(FRITWarning subclass)"]
    Core -->|env/data issues| Log["logging.getLogger(__name__)"]

    FE["Frontend non-usage errors & warnings (CLIError, config check, warn_match_hashes)"] --> Log

    Warn -->|default filter & dedup| Bridge["frit.frontend._common.logging: capture_warnings()"]
    ThirdParty["Third-party warnings.warn()"] -->|default filter & dedup| Bridge
    Bridge -->|WARNING log record| Log

    Worker["CLI & MCP worker processes"] -->|send_logs_to_queue + enable_warning_capture| Forward["ForwardHandler (dedupes py.warnings)"]
    Forward --> Log

    PreConfig["Startup load_config() warnings"] -->|"buffer_log_records()"| Log

    Log --> Router{"Frontend Logging Config"}
    Router -->|"level == NONE"| Null["NullHandler + NONE_LOG_LEVEL (silent)"]
    Router -->|"log_file set"| File["FileHandler only (no console output)"]
    Router -->|"no log_file (CLI: WARNING, MCP: INFO)"| Console["CLI: RichHandler(stderr) / MCP: StreamHandler(stderr)"]

    Usage["Click UsageError / BadParameter / startup ConfigError"] -->|unchanged| Stderr["stderr"]
    Prompts["Interactive prompts & Rich progress"] -->|unchanged| Stderr
    MCPTool["MCP ToolError responses"] -->|unchanged| Protocol["MCP Protocol"]
```

### 1. Exception Hierarchy and `frit.native` Boundary Rewrapping

#### 1.1 Convention-Enforced `FRITException` Hierarchy

- `FRITException` in `packages/frit-core/frit/core/types/exceptions.py` remains the root exception for all FRIT packages outside `frit.native`.
- By convention—documented in `AGENTS.md` and `doc/DEVELOPERS.md`, and verified by automated AST/reflection tests rather than runtime guards—no code
  in FRIT raises bare `FRITException`, and every custom domain `Exception` subclass defined in `frit.core`, `frit.config`, `frit.frontend._common`,
  `frit.frontend.cli`, and `frit.frontend.mcp` subclasses `FRITException` (using multiple inheritance where stdlib compatibility is required, such as
  `(FRITException, OSError)`).
- **Explicit exclusions:** `BaseException` cancellation types (`RunCancelled` in `frit.frontend._common.scan`) and private non-error UI
  control-flow sentinels (`_Quit` in `frit.frontend.cli.config.setup`) derive directly from `BaseException` instead of `FRITException`, so generic
  `except Exception:` / `except FRITException:` blocks cannot swallow cancellation or interactive menu exits.
- Existing non-compliant custom exceptions rebased onto `FRITException`:
  - `frit.config`: `ConfigError(FRITException)` in `packages/frit-config/frit/config/loader.py` (which also brings `ConfigKeyError` in `keys.py` under
    `FRITException`).
  - `frit.core`: `ReflinkUnsupported(FRITException, OSError)` and `_ExclusiveRenameUnsupported(FRITException, OSError)` in `frit/core/util.py`;
    `_DamagedIndex(FRITException, OSError)` in `frit/core/dat/diskcache.py`; `_BadValue(FRITException)` in `frit/core/dat/formats/fdat.py`; and
    `_Busy`, `_Damaged`, `_InUse` in `frit/core/rom/cache.py`.
  - `frit.frontend._common`: `FormatChoiceRequired(FRITException)` in `scan.py`; `UnsupportedContainerError(FRITException)` in `container.py`;
    `_GameFailed(FRITException)` in `write.py`; `_GameClash(FRITException)` in `plan.py`; and `_Missing(FRITException)` in `rom_info.py`.
  - `frit.frontend.cli`: `DatabaseFailure(FRITException)` in `_databases.py`; `ConflictError(FRITException)` in `config/setup/_document.py`.
- Bare `FRITException` raises replaced with existing domain subclasses:
  - `packages/frit-frontend-cli/frit/frontend/cli/_report.py:148` (`_FormatChooser.choose()`): raise `FormatChoiceRequired` (from
    `frit.frontend._common.scan`), which `scan.py` already catches per-file as a `ScanFailure`.
  - `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py:99`: raise `ManageDatError` (from `frit.frontend._common.manage`) with
    `from error`.
- **Pickling causes:** Python does not pickle the `__cause__` of an exception, so `FRITException` adds the chain of causes to its pickled state.
  Causes that cannot be pickled and unpickled are left out, so that they never prevent the exception itself from being sent, and tracebacks are
  not pickled. `ProcessPoolExecutor` replaces the `__cause__` of an exception raised in a worker process with a remote traceback, which holds the
  text of the whole chain, so the original cause is also restored as the `__context__`.
- **Cross-process exception pickling:** Every `FRITException` subclass in `frit.core`, `frit.config`, and `frit.frontend._common` MUST round-trip
  through `pickle.loads(pickle.dumps(exc))`. Subclasses whose `__init__` takes keyword-only or transformed arguments implement `__reduce__` using a
  module-level reconstruction helper preserving `type(self)`:
  - `ConfigError` (`frit/config/loader.py`): `_restore_config_error(cls: type[ConfigError], message: str, reason: str) -> ConfigError` (inherited by
    `ConfigKeyError`).
  - `DatabaseParseError` (`frit/core/dat/plugin.py`): returns `(type(self), (str(self), self.errors))`.
  - `PluginReloadError` (`frit/core/plugin.py`): returns `(type(self), (self.failures,))`.
  - `FormatChoiceRequired` (`frit/frontend/_common/scan.py`): returns `(type(self), (self.formats,))`.
  - `DatabaseFailure` (`frit/frontend/cli/_databases.py`): returns `(type(self), (str(self), self.status))`.

#### 1.2 Picklable `frit.native` Exceptions and `frit.core` Rewrapping

- `frit.native` packages remain exempt from subclassing `FRITException` (`AGENTS.md` forbids `frit.native` from importing `frit.core`).
- `native/AGENTS.md` adds a requirement that every custom exception defined in a `frit.native` package MUST round-trip through
  `pickle.loads(pickle.dumps(exc))`.
- Complete inventory of all 8 `frit.native` packages:
  1. `frit-native-dat` (Rust/PyO3): defines `DatXMLError`, `DatFDATError`. Fix `create_exception!(_dat, ...)` to
     `create_exception!(frit.native.dat._dat, ...)` in `src/lib.rs` and `src/fdat.rs`.
  2. `frit-native-chd` (Rust/PyO3): defines `ChdError`. Fix `create_exception!(_chd, ...)` to `create_exception!(frit.native.chd._chd, ...)` in
     `src/lib.rs`.
  3. `frit-native-dolphin` (Rust/PyO3): defines `DecodeError`, `CryptoError` (already uses full dotted module paths).
  4. `frit-native-7z` (Cython): defines `ArchiveError`, `ChecksumError`.
  5. `frit-native-lhasa` (Cython): defines `ArchiveError`.
  6. `frit-native-zip` (Cython): defines `CompressionError`.
  7. `frit-native-ecm` (Rust/PyO3): defines no custom exceptions (raises stdlib `ValueError`/`TypeError` only).
  8. `frit-native-struct` (Rust/PyO3): defines no custom exceptions (raises stdlib `ValueError`/`TypeError`/`BufferError` only).
- Concrete `frit.core` boundary rewrapping contract (each wraps native exceptions via `raise DomainError(...) from exc`, matching pure-Python error
  types and never catching unrelated argument-validation `TypeError`/`ValueError` programming bugs):
  - `frit.native.chd.ChdError` -> `CHDError(ROMException, OSError)` (new class in `packages/frit-core/frit/core/rom/optical/chd/file.py`, re-exported
    from `frit.core.rom.optical.chd`; pure-Python CHD error paths raise `CHDError` as well).
  - `frit.native.dolphin.DecodeError` / `CryptoError` -> `RVZError(FRITException, ValueError)` in `frit/core/rom/optical/rvz.py` and
    `DiscImageError(FRITException, ValueError)` in `frit/core/rom/optical/gcwii.py` (both already exist).
  - `frit.native.seven_zip.ArchiveError` / `ChecksumError`, `frit.native.lhasa.ArchiveError`, and `frit.native.zip.CompressionError` ->
    `ContainerError(ROMFileException, OSError)` (new class in `packages/frit-core/frit/core/file/exceptions.py`), wrapped across
    `frit/core/file/container/_seven_zip.py`, `seven_zip.py` (`_NATIVE.write()` and `_NATIVE.members()`), `lha.py`, `_torrentzip.py`, and `zip.py`.
  - `frit.native.dat.DatXMLError` / `DatFDATError` -> already caught in `frit/core/dat/formats/_logiqx.py:173-176` and `fdat.py:628-633`, falling back
    to pure-Python readers that raise `InvalidFormat` (audit-only; verify parity tests).

### 2. `FRITWarning` Hierarchy and Code-vs-Environment Classification

#### 2.1 `FRITWarning` Base Class and Subclasses

- Create `packages/frit-core/frit/core/types/warnings.py` (re-exported from `frit.core.types`) defining:
  - `FRITWarning(UserWarning)`: root warning class for all FRIT warnings. By convention (same as `FRITException`), bare `FRITWarning` is never emitted
    directly and all custom FRIT warnings subclass `FRITWarning`.
  - `PluginWarning(FRITWarning)`: broken third-party plugins, invalid plugin entry points, missing plugin IDs, duplicate database plugin
    registrations, or plugin load/reload/unload failures caused by plugin code.
  - `APIWarning(FRITWarning)`: caller API misuse fixable in calling code (such as passing a non-zero offset for a non-seekable stream to
    `copy_file_data()`).
- Warnings caused by an exception have it attached as their `__cause__`, so that its traceback is kept, using
  `frit.core.util.warn_with_cause()`. Python does not show the cause by default, so the message describes it as well.
- `PluginManager` only emits its warnings once the current operation is complete and its lock is released. If warnings are turned into errors,
  the operation is therefore not interrupted, and the first warning is raised after all of them were handled.
  If the operation itself fails, its exception is raised instead, with those warnings added to it as notes.
- All `warnings.warn()` calls in `frit.core` and `frit.config` standardize on Python 3.12+ `skip_file_prefixes=(_PACKAGE_PREFIX,)` (using each
  package's directory prefix) so warnings always point to the external caller without brittle numeric `stacklevel` arithmetic.

#### 2.2 Code-vs-Environment Warning Split

Every warning site in `frit.core` and `frit.config` follows one rule: if the issue can be fixed by changing Python code (calling code or a third-party
plugin), emit a `FRITWarning` subclass via `warnings.warn()`; if it stems from the runtime environment, configuration files, user data, or optional
native packages, log it via `logging`.

| Location | Condition | Channel | Target Class | Migration |
|---|---|---|---|---|
| `frit/core/util.py` (`copy_file_data`) | Non-zero offset on non-seekable stream | `warnings.warn()` | `APIWarning` | Migrated from `RuntimeWarning` |
| `frit/core/plugin.py` | Missing plugin ID, invalid entry point target, failed load of required plugin module | `warnings.warn()` | `PluginWarning` | Moved from `_LOGGER.warning()` |
| `frit/core/plugin.py` | Exceptions from plugin code while a module or plugin is loaded, initialized, reloaded, or unloaded, or its formats are unregistered | `warnings.warn()` | `PluginWarning` | Moved from `_LOGGER.exception()` / `_LOGGER.error()` |
| `frit/core/plugin.py` | Plugin dependency cycles; required plugins that do not exist | `warnings.warn()` | `PluginWarning` | Moved from `_LOGGER.error()` |
| `frit/core/plugin.py` | Exceptions from plugin code during `PluginManager.shutdown()`, as frontends no longer capture warnings when the interpreter exits | `logging.error()` | N/A | Remains on `logging` |
| `frit/core/plugin.py` | Invalid plugin configuration; plugins that are unavailable in the environment | `logging.error()` / `logging.info()` | N/A | Remains on `logging` |
| `frit/core/dat/plugin.py` | Duplicate plugin managing an already-provided `db_id` | `warnings.warn()` | `PluginWarning` | Moved from `_LOGGER.warning()` |
| `frit/config/plugins.py` | Advertised third-party plugin module failed to load, reload, or unload | `warnings.warn()` | `PluginWarning` | Moved from `_LOGGER.warning()` |
| `frit/core/rom/fs/iso9660.py` | Unsupported ISO 9660 extensions; SUSP continuation area limits | `logging.warning()` | N/A | Moved from `warnings.warn()` |
| `frit/core/formats/nintendo/wii.py` | Split WBFS image opened from non-first file or missing split parts | `logging.warning()` | N/A | Moved from `warnings.warn()` |
| `frit/core/formats/nintendo/wii.py` | Extra split WBFS parts, found after a missing part or beyond the end of the image, which are ignored | `logging.warning()` | N/A | New |
| `frit/config/model.py` | Unrecognized config keys; removed config sections | `logging.warning()` | N/A | Remains on `logging` |
| `frit/config/plugins.py` | Disabling a plugin in user config blocks dependent plugins | `logging.warning()` | N/A | Remains on `logging` |
| `frit/core/dat/*`, `frit/core/file/*` | Unreadable/invalid manifests, cache/IO/parse failures, skipped softpatches | `logging.warning()` | N/A | Remains on `logging` |

### 3. Shared Frontend Logging and Warning Capture (`frit.frontend._common.logging`)

To share logging semantics between CLI and MCP without pulling UI-specific dependencies (`rich`, `click`, `mcp`) into `frit.frontend._common`
(`AGENTS.md`), introduce `packages/frit-frontend-common/frit/frontend/_common/logging.py`.

#### 3.1 Shared Constants

- `NONE_LOG_LEVEL: Final = logging.CRITICAL + 10` (used by CLI, MCP `LogManager`, and worker setup so silent mode avoids `logging.lastResort` without
  using global `logging.disable()`).
- `FILE_LOG_FORMAT: Final = '%(asctime)s %(levelname)-7s %(name)-20s %(message)s'`
- `FILE_LOG_DATEFMT: Final = '%Y-%m-%d %H:%M:%S'`

#### 3.2 Startup Log Buffering (`buffer_log_records()`)

- `@contextmanager def buffer_log_records() -> Iterator[LogRecordBuffer]` where `LogRecordBuffer` exposes `flush() -> None`.
- Intended strictly for single-threaded startup around `load_config()`:
  - On entry, saves `root.level`, lowers `root.setLevel(logging.NOTSET)`, and attaches a temporary in-memory `logging.Handler` to `root` so
    pre-config records (such as unknown config keys) are captured even if a prior in-process run left `root.level` at `NONE_LOG_LEVEL`.
  - On exit of the `with` block (immediately after `load_config()` returns or raises), detaches the temporary handler and restores the saved
    `root.level`, while keeping the collected records inside the returned `LogRecordBuffer`.
  - If `load_config()` raises `ConfigError`, the caller never calls `buf.flush()` and buffered records are discarded.
  - Once frontend logging is configured, the caller invokes `buf.flush()`, which replays each buffered record via
    `target = logging.getLogger(record.name); if target.isEnabledFor(record.levelno): target.handle(record)` and clears the buffer.
- MCP live reload (`server.py:213`) already has active logging configured and does not use `buffer_log_records()`.

#### 3.3 Thread-Safe Warning Capture (`enable_warning_capture()`, `disable_warning_capture()`, `capture_warnings()`)

- Module-level `threading.Lock` and reference counter govern installation of a custom `warnings.showwarning` hook on the first enable and restoration
  of the original hook when the reference count drops to zero.
- `capture_warnings()` is a thin `@contextmanager` calling `enable_warning_capture()` on entry and `disable_warning_capture()` in `finally:`.
- Because `warnings.showwarning` is invoked only after Python's warning filter and `__warningregistry__` run, Python's default warning deduplication
  and filter rules (including `DeprecationWarning` filtering) are preserved automatically.
- Hook behavior:
  - If `file is not None`, delegates directly to the saved original `showwarning`.
  - Uses a `threading.local()` re-entrancy flag so a warning emitted while a log handler is running falls back to the original `showwarning` instead
    of recursing or deadlocking on handler locks.
  - Formats the single-line message as `f'{filename}:{lineno}: {category.__name__}: {message}'` when `filename` is non-empty, else
    `f'{category.__name__}: {message}'`, and logs it via `logging.getLogger('py.warnings').warning(msg)` (no `warnings.formatwarning()` source lines
    or trailing newlines). If the warning has a `__cause__`, it is passed as `exc_info`, so that its traceback follows the message.

#### 3.4 Worker Process Integration (`frit/frontend/_common/workers.py`)

- Update `send_logs_to_queue(log_queue, log_level)` (which is called by both CLI's `initialize_worker()` and MCP's `_dispatch._initialize_worker()`):
  - When `log_level >= NONE_LOG_LEVEL`, clear existing root handlers, attach `logging.NullHandler()`, and set `root.setLevel(NONE_LOG_LEVEL)`.
  - Otherwise, attach `QueueHandler(log_queue)` and set `root.setLevel(log_level)`.
  - In both cases, call `enable_warning_capture()`. Warnings raised during worker plugin loading and task execution then flow over `QueueHandler` to
    the parent process's `ForwardHandler` (in `frit.frontend._common.workers`), or are discarded with `NONE_LOG_LEVEL` instead of being printed to
    stderr by the worker process.
- Add `'py.warnings'` to `_SHARED_LOGGERS` in `ForwardHandler` (`workers.py:45`) so identical warnings emitted by multiple worker processes (such as
  a broken third-party plugin loaded in every worker) are logged once per worker pool instead of `N` times.

### 4. Frontend Logging Configuration and Error Routing

#### 4.1 Frontend-Specific Default Log Levels

- `packages/frit-config/frit/config/model.py`: change `LoggingConfig.level` type to `LogLevel | None` with `default=None` (meaning use the active
  frontend's default: `WARNING` for CLI, `INFO` for MCP). Update both `LoggingConfig.level` and `LoggingConfig.file` field descriptions (removing
  `"in addition to the console"` from `LoggingConfig.file`).
- `packages/frit-frontend-cli/frit/frontend/cli/core.py`: change `--log-level` default to `None`; resolve effective level as
  `cli_level -> config.logging.level -> 'WARNING'`.
- `packages/frit-frontend-mcp/frit/frontend/mcp/cli.py` and `logging.py`: resolve effective level as
  `mcp_cli_level -> parent_cli_level (if explicitly given via frit --log-level ... mcp) -> config.logging.level -> 'INFO'`.

#### 4.2 File-Only Logging and Silent `NONE`

- **CLI (`frit/frontend/cli/core.py`):**
  - Wrap `_RootGroup.invoke()` around `super().invoke(ctx)` with `capture_warnings()`, covering both `cb()` (including `_load_config()` and
    `load_plugin_modules()`) and the invoked subcommand without duplicating warning capture inside `cb()`.
  - Wrap `_load_config(ctx, config_file)` inside `with buffer_log_records() as buffered:` and call `buffered.flush()` immediately after logging
    configuration completes.
  - When effective `log_level == 'NONE'`, configure the root logger via `dictConfig` with a single `logging.NullHandler` and level `NONE_LOG_LEVEL`.
  - When `log_file is not None` and `log_level != 'NONE'`, configure only `logging.FileHandler` (using `FILE_LOG_FORMAT` and `FILE_LOG_DATEFMT`) on
    the root logger—omitting `RichHandler` and removing the `CRITICAL -> ERROR` root-level override.
  - When `log_file is None` and `log_level != 'NONE'`, attach the existing `RichHandler(console=Console(stderr=True))` as-is.
  - Delete `LOG_THRESHOLDS_KEY` (previously used by `log_message()` to decide when to fall back to stderr) and delete `log_message()` from
    `frit/frontend/cli/util.py`, replacing its call sites with direct `_LOGGER.log(...)` / `_LOGGER.error(...)` calls.
- **MCP (`frit/frontend/mcp/logging.py` & `cli.py`):**
  - In `LogManager` (`logging.py`), add a tracked `self.__null_handler: logging.NullHandler | None = None` alongside `__file_handler` and
    `__console_handler` (and reuse `NONE_LOG_LEVEL`, `FILE_LOG_FORMAT`, `FILE_LOG_DATEFMT` from `frit.frontend._common.logging`).
  - In `LogManager.prepare()` (the transactional helper called by `LogManager.configure(config)` and live reload):
    - When `normalized_level == 'NONE'`, close `__file_handler` and `__console_handler`, attach `__null_handler` if not already attached, and set
      `root.setLevel(NONE_LOG_LEVEL)` without removing unmanaged external root handlers (such as `pytest`'s `caplog`).
    - When `normalized_level != 'NONE'`, remove `__null_handler` if attached. When `target is not None`, close/omit `__console_handler`, attach only
      `_ManagedFileHandler`, and set `root.setLevel(normalized_level)` (removing the `CRITICAL -> ERROR` override). When `target is None`, close
      `__file_handler`, attach `StreamHandler(sys.stderr)`, and set `root.setLevel(normalized_level)`.
  - In `LogManager.close()`, also remove `__null_handler` if attached.
  - In `frit/frontend/mcp/cli.py:main()`: enter `capture_warnings()` around the entire startup and server lifecycle (outside `buffer_log_records()`),
    wrap `load_config()` in `buffer_log_records()`, call `log_manager.configure(config)`, and call `buffered.flush()`. Keep startup `ConfigError` as
    a `click.ClickException` (matching existing standalone `frit-mcp` behavior).

#### 4.3 CLI Error and Warning Routing Boundaries

- Define `CLIError(FRITException)` in `packages/frit-frontend-cli/frit/frontend/cli/util.py`:
  - `__slots__ = ('exit_status', 'logger_name')`
  - `def __init__(self: Self, message: str, exit_status: ExitStatus = ExitStatus.BAD_ARGUMENTS, *, logger_name: str = 'frit.frontend.cli') -> None`
- In `_RootGroup.invoke()` (`frit/frontend/cli/core.py`), add `except CLIError as e:` as a sibling handler *before* `except BaseException as e:`: log
  `str(e)` at `logging.ERROR` via `logging.getLogger(e.logger_name)`, call `status.finish(e)` if a status reporter is active, and call
  `ctx.exit(e.exit_status)` (which does not re-enter `except BaseException`).
- Update `StatusReport.finish()` in `packages/frit-frontend-cli/frit/frontend/cli/_status.py:90` to extract `str(exc)` for `CLIError` alongside
  `click.ClickException`, preserving OSC 7501 terminal status error messages.
- Migrate all non-usage runtime `click.ClickException` raises (`util.py`, `_report.py:208,211`, `rom/fs.py`, `container/create.py`, `container/fs.py`,
  `dat/convert.py`, `hash.py`, `lr/report.py`, `ra/report.py`, `db/export.py`, `config/setup/__init__.py`) to `CLIError` with explicit `ExitStatus`.
- Migrate all non-usage `click.echo(..., err=True)` diagnostic sites to `logging`:
  - `config/check.py`, `config/set.py`, `config/get.py`: log warnings via `_LOGGER.warning(f'{path}: {warning}')` (dropping the redundant
    `'Warning: '` prefix) and errors via `_LOGGER.error(...)`, exiting with `ExitStatus.BAD_CONFIGURATION` on `ConfigError`.
  - `util.py` (`warn_match_hashes`): log missing-hash DAT warnings via `_LOGGER.warning(message)`.
  - `manage.py`: delete `_Frontend.warn()` so `_Frontend` inherits `ManageFrontend.warn()`, which already logs via `_LOGGER.warning(message)`.
  - `rom/mount/__init__.py`: log mount warnings via `_LOGGER.warning(message)`.
- Keep explicitly outside `logging`:
  - Click usage and parameter errors (`click.UsageError`, `click.BadParameter`, including startup `ConfigError` as `click.BadParameter` in CLI
    `_load_config` and `click.ClickException` in MCP `cli.py`).
  - Interactive stderr prompts (`_report.py`, `rom/util.py`, `container/util.py`, `patch/util.py`, `dat/util.py`, `db/update.py`).
  - Messages of interactive commands, such as `frit config setup`, which reports invalid values and failures to save in its menus. They are part of
    the dialog with the user, so they are always printed to stderr, whatever the log level and log file are. Errors before the dialog starts, such
    as a file that cannot be loaded, are raised as `CLIError`.
  - Rich progress displays and status spinners.
  - MCP protocol tool error responses (`ToolError`).

--------------------------------------------------------------------------------

## Alternatives Considered

### Alternative A: Runtime Enforcement for Bare `FRITException` and `FRITWarning`

- **Pros**: Makes it impossible to accidentally instantiate bare `FRITException` or `FRITWarning` at runtime via a `__new__` check or metaclass,
  catching violations even in unreviewed code or third-party extensions.
- **Cons**: Adds metaclass or `__new__` complexity to base exception/warning classes that must stay compatible with Python's exception pickling and
  multiple inheritance with stdlib types (`OSError`, `ValueError`), and penalizes third-party callers or test fixtures that construct base instances.
- **Reason for Rejection**: Convention backed by `AGENTS.md` documentation and automated AST/reflection tests achieves the same enforcement across
  the repository without runtime overhead, pickling hazards, or base-class metaclass complexity.

### Alternative B: Keeping Default `logging.level` as `'NONE'`

- **Pros**: Preserves backward compatibility for existing CLI scripts and tests that expect zero `WARNING` output on stderr by default.
- **Cons**: Contradicts routing all non-usage frontend errors through `logging` and making `'NONE'` silence non-usage errors; default invocations of
  `frit rom info`, `frit manage`, and config-free commands like `frit config check` would exit non-zero with zero diagnostic output.
- **Reason for Rejection**: Setting `logging.level` to `null` (resolving to `WARNING` for CLI and `INFO` for MCP) makes logging-routed diagnostics
  visible under default settings while keeping `NONE` as an explicit opt-in silence mode.

### Alternative C: Using `logging.captureWarnings(True)` Directly

- **Pros**: Built into Python's standard library with one function call; requires no custom `warnings.showwarning` bridge.
- **Cons**: Mutates process-global `warnings.showwarning` without synchronization or scoped teardown (unsafe under free-threaded Python 3.15 and
  leaky across in-process tests using `pytest.warns`/`caplog`), does not automatically cover `ProcessPoolExecutor` workers, and formats messages
  through `warnings.formatwarning()`, which produces multi-line entries and blank lines in `RichHandler` and `FileHandler` output.
- **Reason for Rejection**: A locked, reference-counted `enable_warning_capture()`/`disable_warning_capture()` bridge in
  `frit.frontend._common.logging` (with `capture_warnings()` for scoped lifecycles and automatic worker activation in `send_logs_to_queue()`) gives
  single-line `WARNING` log records and safe teardown.

### Alternative D: Rewrapping `frit.native` Exceptions Without `__cause__`

- **Pros**: Avoids touching `frit.native` Rust/Cython exception definitions when exceptions cross `ProcessPoolExecutor` boundaries.
- **Cons**: Discards native diagnostic context and tracebacks (`__cause__`) when debugging native codec or archive failures, and leaves native
  exceptions unpicklable for direct callers using `frit.native` in multiprocessing.
- **Reason for Rejection**: Updating 3 Rust source files across 2 packages (`frit-native-dat`, `frit-native-chd`), adding per-package pickling tests
  across the 6 native packages with custom exceptions, and documenting the requirement in `native/AGENTS.md` preserves full exception chains across
  worker pools.

### Alternative E: Replacing CLI `RichHandler` With Plain-Text Stderr Formatting

- **Pros**: Keeps routine CLI runtime errors (such as `frit config check` and `new_output` failures) looking like plain `Error: ...` lines without
  Rich log columns.
- **Cons**: Introduces a second console formatting path to maintain alongside `RichHandler` and loses Rich's structured level/color rendering that
  CLI users already expect when console logging is active.
- **Reason for Rejection**: Maintaining one console handler (`RichHandler`) keeps CLI logging uniform and avoids diverging stderr formatting code
  paths, accepting Rich log columns on stderr runtime errors as the trade-off.

### Alternative F: Routing Startup `ConfigError` Through `logging`

- **Pros**: Treats every error in CLI and MCP entry points identically through the logging subsystem.
- **Cons**: Startup `ConfigError` occurs before configuration-derived logging settings (`logging.file`, `logging.level`) are known; routing it through
  `logging` would either drop startup errors under `--log-level NONE` or reintroduce ad-hoc stderr fallback paths.
- **Reason for Rejection**: Startup `ConfigError` is a usage error preventing command initialization and stays reported directly by Click, while
  non-fatal pre-config warnings during `load_config()` are buffered and flushed once logging is configured.

### Alternative G: Overriding Python's Default Warning Filter and Deduplication in Frontends

- **Pros**: Logs every repeated warning occurrence, including `DeprecationWarning` from third-party libraries.
- **Cons**: Tight loops over thousands of ROMs or archive entries can flood log files and console output with duplicate lines, and third-party
  `DeprecationWarning` messages that Python intentionally hides by default would add noise users cannot fix.
- **Reason for Rejection**: Preserving Python's default warning filter and deduplication (extended across workers via `ForwardHandler._SHARED_LOGGERS`)
  prevents log flooding and keeps warning output actionable.

--------------------------------------------------------------------------------

## Risks & Mitigations

- **Re-entrant warnings during log emission:** A log handler (or `RichHandler` rendering) emitting a Python warning while handling a captured warning
  could recurse or deadlock on handler locks.
  - *Mitigation:* `capture_warnings()` guards emission with a `threading.local()` flag that falls back to the saved original `showwarning` on
    re-entry.
- **Worker process warning duplication (`1 + N` spam):** Each `ProcessPoolExecutor` worker has an independent `warnings.__warningregistry__`, so
  loading a broken third-party plugin in `N` workers would emit `N` duplicate `PluginWarning` records.
  - *Mitigation:* Add `'py.warnings'` to `ForwardHandler._SHARED_LOGGERS` in `frit/frontend/_common/workers.py` so duplicate worker warnings are
    collapsed to one record per worker pool.
- **MCP `LogManager` live reload and test-harness handler clobbering:** Removing all handlers from the global root logger on `NONE` breaks `pytest`
  `caplog` and external ASGI handlers, and untracked `NullHandler`s leak across live reloads.
  - *Mitigation:* `LogManager` owns and tracks its own `__null_handler` alongside `__file_handler` and `__console_handler`, never stripping unmanaged
    handlers from `root`.
- **Security and path redaction in MCP logs/exceptions:** Rebased or rewrapped exceptions carrying host filesystem paths must still be redacted before
  returning to MCP clients.
  - *Mitigation:* MCP tool error responses (`ToolError`) and `_redact_submission_paths()` remain unchanged; verify in MCP tests that newly rebased
    `FRITException` subclasses and rewrapped native errors still pass through existing redaction boundaries.
- **Unbounded memory in `buffer_log_records()`:** Buffering records in memory could grow if used during long-running operations.
  - *Mitigation:* Restrict `buffer_log_records()` strictly to single-threaded startup around `load_config()` (a bounded config parse) and clear the
    buffer on `flush()` or exit.
- **Rich progress bar and `RichHandler` stderr contention:** Routing runtime warnings/errors through `RichHandler` while `make_progress()` redirects
  `sys.stderr` could interleave output if consoles diverge.
  - *Mitigation:* Retain existing `RichHandler` console coordination in `frit/frontend/cli/_databases.py` and `util.py` and verify progress + warning
    output in CLI tests.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Concurrency & Free-Threaded Python 3.15 Safety:** `enable_warning_capture()`/`disable_warning_capture()` and `buffer_log_records()` in
  `frit.frontend._common.logging` MUST synchronize shared state with `threading.Lock` so concurrent threads and free-threaded Python 3.15 builds
  cannot race when entering/exiting capture contexts or flushing buffered records.
- **Cross-Process Exception Serialization:** Every custom exception in `frit.native` and every `FRITException` subclass in `frit.core`, `frit.config`,
  and `frit.frontend._common` MUST round-trip through `pickle.loads(pickle.dumps(exc))` without raising `PicklingError` so exceptions and their
  chains of causes survive `ProcessPoolExecutor` boundaries, as described in section 1.1.
- **Backward Compatibility & Rollout:** Changing `logging.level` default from `NONE` to `null` (CLI `WARNING`, MCP `INFO`) and dropping the console
  `ERROR` handler when `logging.file` is set are deliberate user-facing behavior changes; `doc/user/CONFIG.md`, CLI/MCP docs, and existing tests that
  assert the old defaults MUST be updated in the same change set.
- **No New Dependencies:** All new logging, buffering, warning-capture, and pickling functionality uses only the Python standard library and existing
  workspace packages.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is partitioned into five incremental phases. Each phase leaves the workspace buildable and testable with an explicit checkpoint before
advancing.

### Phase 1: Picklable `frit.native` Exceptions and Isolated Native Tests

#### 1. `packages/frit-native-dat/src/lib.rs` and `packages/frit-native-dat/src/fdat.rs` (Modify)

- **Type / Scope**: Rust PyO3 native extension (`frit.native.dat`).
- **Proposed Changes**: Change `create_exception!(_dat, DatXMLError, PyValueError)` and `create_exception!(_dat, DatFDATError, PyValueError)` to use
  `frit.native.dat._dat` so `pickle.loads(pickle.dumps(exc))` resolves the exception classes across processes.

#### 2. `packages/frit-native-chd/src/lib.rs` (Modify)

- **Type / Scope**: Rust PyO3 native extension (`frit.native.chd`).
- **Proposed Changes**: Change `create_exception!(_chd, ChdError, PyOSError, ...)` to use `frit.native.chd._chd` so `ChdError` round-trips through
  `pickle` across worker processes.

#### 3. Per-Package Native Pickling Tests (Modify)

- **Files**:
  - `tests/native/chd/` (test `ChdError`)
  - `tests/native/dat/` (test `DatXMLError`, `DatFDATError`)
  - `tests/native/dolphin/` (test `DecodeError`, `CryptoError`)
  - `tests/native/seven_zip/` (test `ArchiveError`, `ChecksumError`)
  - `tests/native/lhasa/` (test `ArchiveError`)
  - `tests/native/zip/` (test `CompressionError`)
- **Type / Scope**: Isolated per-package native tests conforming to `tests/native/AGENTS.md` (`frit.native.ecm` and `frit.native.struct` define no
  custom exceptions).
- **Proposed Changes**: Add round-trip `pickle.loads(pickle.dumps(exc))` tests inside each package's isolated test directory so `cibuildwheel` runs
  them against each individual wheel.
- **Phase 1 Checkpoint**: Rebuild `frit-native-dat` and `frit-native-chd`; run `cargo fmt --check`, `cargo clippy --locked -- -D warnings` (newest
  and `rust-msrv`), `uv build --package frit-native-dat` / `frit-native-chd`, `.github/scripts/native-tsan.py`, and isolated wheel tests under
  `tests/native/<package>/`.

### Phase 2: `FRITWarning`, `frit.core` / `frit.config` Exceptions, Warnings, and Native Boundaries

#### 4. `packages/frit-core/frit/core/types/warnings.py` (Create) and `packages/frit-core/frit/core/types/__init__.py` (Modify)

- **Type / Scope**: Core warning hierarchy (`frit.core.types`).
- **Proposed Changes**: Define `FRITWarning(UserWarning)` (never emitted bare by convention) with subclasses `PluginWarning(FRITWarning)` and
  `APIWarning(FRITWarning)`. Re-export all three from `packages/frit-core/frit/core/types/__init__.py`.

#### 5. `packages/frit-core/frit/core/types/exceptions.py` and `packages/frit-core/frit/core/file/exceptions.py` (Modify)

- **Type / Scope**: Core exception definitions (`frit.core`).
- **Proposed Changes**:
  - In `packages/frit-core/frit/core/types/exceptions.py`: document the `FRITException` convention (no bare raises; all custom non-native domain
    exceptions subclass `FRITException`; cross-process subclasses must be picklable).
  - In `packages/frit-core/frit/core/file/exceptions.py`: add `ContainerError(ROMFileException, OSError)` for native and pure-Python container codec
    and archive errors.

#### 6. `packages/frit-core/frit/core/util.py` (Modify)

- **Type / Scope**: Core utilities (`frit.core`).
- **Proposed Changes**: Rebase `ReflinkUnsupported` and `_ExclusiveRenameUnsupported` onto `(FRITException, OSError)`. Update the two
  `warnings.warn(..., RuntimeWarning, stacklevel=2)` calls in `copy_file_data()` to emit `APIWarning` with `skip_file_prefixes=(_CORE_PREFIX,)`.

#### 7. `packages/frit-core/frit/core/plugin.py` and `packages/frit-core/frit/core/dat/plugin.py` (Modify)

- **Type / Scope**: Core plugin and database plugin loaders (`frit.core`).
- **Proposed Changes**:
  - Convert code-fixable plugin warnings (missing plugin ID in module, invalid entry point target referring to an object, failed load of a required
    plugin module, duplicate `db_id` database plugin registration, exceptions from plugin code, dependency cycles, and required plugins that do
    not exist) from `logging` to `PluginWarning`, with the original exception as `__cause__`, as described in section 2.2.
  - Keep unreadable/invalid manifest and file-deletion warnings in `packages/frit-core/frit/core/dat/plugin.py` on `_LOGGER.warning()`.
  - Implement `__reduce__` on `PluginReloadError` (`plugin.py:866-874`) and `DatabaseParseError` (`dat/plugin.py:109-118`) so both round-trip through
    `pickle`.

#### 8. `packages/frit-core/frit/core/rom/fs/iso9660.py` and `packages/frit-core/frit/core/formats/nintendo/wii.py` (Modify)

- **Type / Scope**: Core ROM filesystem and format parsers (`frit.core`).
- **Proposed Changes**: Convert all environment/data `warnings.warn()` calls (unsupported ISO 9660 extensions, SUSP continuation area limits, and
  split WBFS image warnings) to `_LOGGER.warning()` via module-level `logging.getLogger(__name__)`.

#### 9. Core Internal Exceptions (Modify)

- **Files**:
  - `packages/frit-core/frit/core/dat/diskcache.py`
  - `packages/frit-core/frit/core/dat/formats/fdat.py`
  - `packages/frit-core/frit/core/rom/cache.py`
- **Type / Scope**: Core cache and DAT format internals (`frit.core`).
- **Proposed Changes**: Rebase `_DamagedIndex(FRITException, OSError)`, `_BadValue(FRITException)`, and `_Busy`/`_Damaged`/`_InUse(FRITException)`
  onto `FRITException`.

#### 10. Core-to-Native Boundary Modules (Modify)

- **Files**:
  - `packages/frit-core/frit/core/rom/optical/chd/file.py`, `packages/frit-core/frit/core/rom/optical/chd/_native.py`, and
    `packages/frit-core/frit/core/rom/optical/chd/__init__.py`
  - `packages/frit-core/frit/core/rom/optical/rvz.py` and `packages/frit-core/frit/core/rom/optical/gcwii.py`
  - `packages/frit-core/frit/core/file/container/_seven_zip.py`, `packages/frit-core/frit/core/file/container/seven_zip.py`,
    `packages/frit-core/frit/core/file/container/lha.py`, `packages/frit-core/frit/core/file/container/_torrentzip.py`, and
    `packages/frit-core/frit/core/file/container/zip.py`
  - `packages/frit-core/frit/core/dat/formats/_logiqx.py` and `packages/frit-core/frit/core/dat/formats/fdat.py` (audit-only; already catch
    `DatXMLError`/`DatFDATError` and fall back to pure-Python readers raising `InvalidFormat`)
- **Type / Scope**: Core-to-native call boundaries (`frit.core`).
- **Proposed Changes**:
  - Define `CHDError(ROMException, OSError)` in `chd/file.py` (re-exported in `chd/__init__.py`) and wrap `frit.native.chd.ChdError` into `CHDError`
    with `from exc` (updating pure-Python CHD error raises to `CHDError` for parity).
  - Wrap `frit.native.dolphin.DecodeError` / `CryptoError` into `RVZError` (`rvz.py`) and `DiscImageError` (`gcwii.py`) with `from exc`.
  - Wrap `frit.native.seven_zip.ArchiveError` / `ChecksumError` (`_seven_zip.py` and direct `_NATIVE.write()` / `_NATIVE.members()` calls in
    `seven_zip.py`), `frit.native.lhasa.ArchiveError` (`lha.py`), and `frit.native.zip.CompressionError` (`_torrentzip.py`, `zip.py`) into
    `ContainerError` with `from exc`.
  - Preserve argument-validation `TypeError`/`ValueError` checks without masking programming errors.

#### 11. `packages/frit-config/frit/config/loader.py`, `keys.py`, `model.py`, and `plugins.py` (Modify)

- **Type / Scope**: Configuration exceptions, model, and plugin loading (`frit.config`).
- **Proposed Changes**:
  - `loader.py` & `keys.py`: rebase `ConfigError` onto `FRITException` (bringing `ConfigKeyError` under `FRITException`), and add
    `_restore_config_error(cls: type[ConfigError], message: str, reason: str) -> ConfigError` + `ConfigError.__reduce__` so `ConfigError` and
    `ConfigKeyError` round-trip through `pickle` with `reason` preserved.
  - `model.py`: change `LoggingConfig.level` type to `LogLevel | None` with `default=None` (frontend default: `WARNING` for CLI, `INFO` for MCP), and
    update both `LoggingConfig.level` and `LoggingConfig.file` field descriptions (removing `"in addition to the console"` from `file`). Keep
    unrecognized key and removed-section diagnostics on `_LOGGER.warning()`.
  - `plugins.py`: convert third-party advertised plugin module load, reload, and unload failures from `_LOGGER.warning()` to
    `warn_with_cause(..., PluginWarning, error, skip_file_prefixes=(_CONFIG_PREFIX,))`; keep user-configured plugin-disable dependency notices on
    `_LOGGER.warning()`.
- **Phase 2 Checkpoint**: Update and run `tests/core/` and `tests/config/` (including `tests/core/test_util.py`, `tests/core/test_plugin.py`,
  `tests/core/dat/test_plugin.py`, `tests/core/dat/test_collection.py`, `tests/core/file/test_exceptions.py`, `tests/core/rom/fs/test_iso9660.py`,
  `tests/core/formats/nintendo/test_wii.py`, `tests/config/test_loader.py`, `tests/config/test_model.py`, `tests/config/test_plugins.py`), verifying
  native/no-native exception parity and warning channels.

### Phase 3: Shared Frontend Logging & Warning Capture (`frit.frontend._common`)

#### 12. `packages/frit-frontend-common/frit/frontend/_common/logging.py` (Create)

- **Type / Scope**: Shared frontend logging and warning-capture primitives (`frit.frontend._common`, stdlib only).
- **Proposed Changes**: Implement `NONE_LOG_LEVEL`, `FILE_LOG_FORMAT`, `FILE_LOG_DATEFMT`, `LogRecordBuffer` + `buffer_log_records()` (lowering and
  restoring `root.level` to `NOTSET`, detaching on exit, guarding `flush()` with `target.isEnabledFor(record.levelno)`), and locked, ref-counted
  `enable_warning_capture()` / `disable_warning_capture()` / `capture_warnings()` (with `threading.local()` re-entrancy guard, `file is not None`
  delegation, and single-line `WARNING` formatting to `py.warnings`).

#### 13. `packages/frit-frontend-common/frit/frontend/_common/workers.py` (Modify)

- **Type / Scope**: Shared worker process setup (`frit.frontend._common`).
- **Proposed Changes**:
  - Add `'py.warnings'` to `_SHARED_LOGGERS` in `ForwardHandler` to deduplicate identical warnings across workers.
  - Update `send_logs_to_queue(log_queue, log_level)` (called by both CLI `initialize_worker()` and MCP `_dispatch._initialize_worker()`): attach
    `logging.NullHandler()` at `NONE_LOG_LEVEL` when `log_level >= NONE_LOG_LEVEL`; otherwise attach `QueueHandler(log_queue)` and set
    `log_level`. Call `enable_warning_capture()` in both cases.

#### 14. Shared Frontend Exceptions (Modify)

- **Files**:
  - `packages/frit-frontend-common/frit/frontend/_common/scan.py`
  - `packages/frit-frontend-common/frit/frontend/_common/container.py`
  - `packages/frit-frontend-common/frit/frontend/_common/write.py`
  - `packages/frit-frontend-common/frit/frontend/_common/plan.py`
  - `packages/frit-frontend-common/frit/frontend/_common/rom_info.py`
- **Type / Scope**: Shared frontend exception hierarchy (`frit.frontend._common`).
- **Proposed Changes**: Rebase `FormatChoiceRequired` (adding `__reduce__` returning `(type(self), (self.formats,))`), `UnsupportedContainerError`,
  `_GameFailed`, `_GameClash`, and `_Missing` onto `FRITException`. Rebase `RunCancelled` from
  `concurrent.futures.CancelledError`, which is an `Exception`, onto `BaseException`.
- **Phase 3 Checkpoint**: Add `tests/frontend/_common/test_logging.py` and update `tests/frontend/_common/test_workers.py`, `test_config.py`,
  `test_dat_load.py`, `test_manage.py`, `test_scan.py`, `test_selection.py`; run `pytest tests/frontend/_common/`.

### Phase 4: CLI and MCP Frontend Logging & Error Routing

#### 15. `packages/frit-frontend-cli/frit/frontend/cli/core.py`, `util.py`, and `_status.py` (Modify)

- **Type / Scope**: CLI bootstrap, logging setup, status reporting, and `CLIError` (`frit.frontend.cli`).
- **Proposed Changes**:
  - `core.py`: change `--log-level` default to `None` (resolving `cli_level -> config.logging.level -> 'WARNING'`); wrap `_load_config()` in
    `with buffer_log_records() as buffered:` and call `buffered.flush()` after logging setup; configure `NullHandler` + `NONE_LOG_LEVEL` for `NONE`;
    configure only `logging.FileHandler` (dropping `RichHandler` and the `CRITICAL -> ERROR` override) when `log_file is not None`; keep
    `RichHandler(console=Console(stderr=True))` when `log_file is None`; wrap `_RootGroup.invoke()` in `capture_warnings()` (covering
    `load_plugin_modules()` and the subcommand) and catch `except CLIError as e:` as a sibling before `except BaseException as e:` to log at `ERROR`,
    call `status.finish(e)`, and `ctx.exit(e.exit_status)`.
  - `util.py`: define `CLIError(FRITException)` with `__slots__ = ('exit_status', 'logger_name')` and
    `__init__(self, message: str, exit_status: ExitStatus = ExitStatus.BAD_ARGUMENTS, *, logger_name: str = 'frit.frontend.cli')`; delete
    `LOG_THRESHOLDS_KEY` and `log_message()`; migrate `new_output()` and `publish_new_output()` from `click.ClickException` to `CLIError`; change
    `warn_match_hashes()` from `click.echo(message, err=True)` to `_LOGGER.warning(message)`.
  - `_status.py`: update `StatusReport.finish()` (line 90) to extract `str(exc)` for `CLIError` alongside `click.ClickException`.

#### 16. CLI Command and Helper Modules (Modify)

- **Type / Scope**: CLI commands and helpers (`frit.frontend.cli`).
- **Proposed Changes by Category**:
  - **Bare raise & exception rebasing**:
    - `packages/frit-frontend-cli/frit/frontend/cli/_report.py`: replace bare `raise FRITException(...)` (line 148) with `FormatChoiceRequired`, and
      migrate `report_output()` `click.ClickException` raises (lines 208, 211) to `CLIError(str(e), ExitStatus.BAD_ARGUMENTS)`.
    - `packages/frit-frontend-cli/frit/frontend/cli/_databases.py`: rebase `DatabaseFailure` onto `FRITException` (adding `__reduce__` returning
      `(type(self), (str(self), self.status))`).
    - `packages/frit-frontend-cli/frit/frontend/cli/config/setup/_document.py`: rebase `ConflictError` onto `FRITException`. (Keep `_Quit` in
      `packages/frit-frontend-cli/frit/frontend/cli/config/setup/__init__.py` as a private control-flow sentinel, rebased onto `BaseException`.)
  - **Runtime `click.ClickException` -> `CLIError`** (preserving exit status `ExitStatus.BAD_ARGUMENTS` unless a more specific `ExitStatus` applies):
    - `packages/frit-frontend-cli/frit/frontend/cli/config/setup/__init__.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/container/create.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/container/fs.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/dat/convert.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/db/export.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/hash.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/lr/report.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/ra/report.py`
    - `packages/frit-frontend-cli/frit/frontend/cli/rom/fs.py`
  - **Stderr diagnostic echoes -> `logging`**:
    - `packages/frit-frontend-cli/frit/frontend/cli/config/check.py`, `packages/frit-frontend-cli/frit/frontend/cli/config/set.py`, and
      `packages/frit-frontend-cli/frit/frontend/cli/config/get.py`: replace `click.echo(..., err=True)` with `_LOGGER.warning(f'{path}: {warning}')`
      (dropping the redundant `'Warning: '` prefix) and `_LOGGER.error(...)`, exiting with `ExitStatus.BAD_CONFIGURATION` on `ConfigError`.
    - `packages/frit-frontend-cli/frit/frontend/cli/manage.py`: delete `_Frontend.warn()` so `_Frontend` inherits `ManageFrontend.warn()`.
    - `packages/frit-frontend-cli/frit/frontend/cli/rom/mount/__init__.py`: replace `click.echo(f'Warning: {message}', err=True)` with
      `_LOGGER.warning(message)`.
  - **Replace deleted `log_message()` with direct `_LOGGER.log(...)` / `_LOGGER.error(...)` calls**:
    - `packages/frit-frontend-cli/frit/frontend/cli/cache/commands.py`, `container/format.py`, `container/util.py`, `dat/cache.py`, `dat/format.py`,
      `dat/match.py`, `dat/report.py`, `dat/util.py`, `lr/lookup.py`, `patch/apply.py`, `patch/auto.py`, `patch/check.py`, `patch/create.py`,
      `patch/format.py`, `patch/util.py`, `ra/lookup.py`, `rom/convert.py`, `rom/format.py`, `rom/info.py`, `rom/util.py`.
    - Interactive stderr prompts in `_report.py`, `rom/util.py`, `container/util.py`, `patch/util.py`, `dat/util.py`, and `db/update.py` stay on
      stderr unchanged.

#### 17. `packages/frit-frontend-mcp/frit/frontend/mcp/logging.py`, `cli.py`, and `tools/manage.py` (Modify)

- **Type / Scope**: MCP frontend logging, startup, and tool exceptions (`frit.frontend.mcp`).
- **Proposed Changes**:
  - `logging.py`: resolve effective level as `cli_level -> config.logging.level -> 'INFO'`; track `self.__null_handler: logging.NullHandler | None`
    alongside `__file_handler` and `__console_handler`; attach `__null_handler` and set `root.setLevel(NONE_LOG_LEVEL)` on `NONE` without stripping
    unmanaged root handlers; remove `__null_handler` on transition out of `NONE` and in `close()`; close/omit `__console_handler` whenever `target` is
    set (file-only logging, no `CRITICAL -> ERROR` override); reuse `NONE_LOG_LEVEL`, `FILE_LOG_FORMAT`, `FILE_LOG_DATEFMT` from
    `frit.frontend._common.logging`.
  - `cli.py`: inherit parent CLI `--log-level` / `--log-file` if explicitly passed via `frit ... mcp`, defaulting to `'INFO'` when neither CLI nor
    config specifies a level; wrap the entire `main()` startup and server lifecycle in `capture_warnings()` (outside `buffer_log_records()`); wrap
    `load_config()` in `with buffer_log_records() as buffered:`, configure `LogManager`, and call `buffered.flush()`. Keep startup `ConfigError` as a
    `click.ClickException`.
  - `tools/manage.py`: replace bare `raise FRITException(str(error)) from error` (line 99) with `raise ManageDatError(str(error)) from error`.
- **Phase 4 Checkpoint**: Update and run all CLI and MCP tests (`tests/frontend/cli/test_core.py`, `tests/frontend/cli/test_util.py`,
  `tests/frontend/cli/config/test_check.py`, `tests/frontend/cli/config/test_edit.py`, `tests/frontend/cli/config/test_get.py`,
  `tests/frontend/cli/config/test_set.py`, `tests/frontend/cli/dat/test_report.py`, `tests/frontend/cli/dat/test_util.py`,
  `tests/frontend/cli/lr/test_commands.py`, `tests/frontend/cli/rom/test_report.py`, `tests/frontend/mcp/helpers.py`,
  `tests/frontend/mcp/test__configuration.py`, `tests/frontend/mcp/test_cli.py`, `tests/frontend/mcp/test_jobs.py`,
  `tests/frontend/mcp/test_reload.py`, `tests/frontend/mcp/test_server.py`, `tests/frontend/mcp/test_tools.py`, `tests/frontend/mcp/test_workflows.py`,
  `tests/frontend/mcp/tools/test_manage.py`, `tests/frontend/mcp/tools/test_report.py`), explicitly covering:
  - CLI default `WARNING`, MCP default `INFO` (both `frit-mcp` and `frit mcp`), `--log-file` + `--log-level CRITICAL` (no console or file `ERROR`),
    silent `--log-level NONE` (no `lastResort`), `buffer_log_records()` flush and abort-on-`ConfigError` paths, `CLIError` + `StatusReport.finish()`,
    and MCP `LogManager` live reload transitions (`console <-> file`, `WARNING <-> NONE`, `INFO <-> NONE`) without stripping `caplog`.

### Phase 5: Documentation and Workspace-Wide Convention Audit Tests

#### 18. Documentation and Rules (Modify)

- **Files**:
  - `AGENTS.md`, `native/AGENTS.md`, `packages/frit-core/AGENTS.md`, `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`,
    `packages/frit-frontend-mcp/AGENTS.md`
  - `doc/DEVELOPERS.md`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/CONFIG.md`, `doc/user/cli/README.md`, `doc/user/cli/manage.md`,
    `doc/user/mcp/README.md`
  - `doc/designs/cli-base.md`, `doc/designs/mcp-base.md`, `doc/designs/config.md` (add cross-references noting logging/error defaults superseded by
    `doc/designs/errors.md`)
- **Type / Scope**: Developer, plugin, user, and design documentation.
- **Proposed Changes**: Document the `FRITException` and `FRITWarning` conventions (including `BaseException`/sentinel exclusions), `frit.native`
  picklability requirement, code-vs-environment warning split, `logging.level` default `null` (CLI `WARNING`, MCP `INFO`), file-only `logging.file`,
  silent `NONE` semantics, and warning capture in frontends and workers.

#### 19. `tests/core/test_exceptions_and_warnings.py` (Create)

- **Type / Scope**: Workspace-wide AST and reflection convention audit (`tests/core/`).
- **Proposed Changes**: Verify across `packages/` (excluding `frit.native` and vendor dirs) that:
  1. No code raises bare `FRITException` or emits bare `FRITWarning`.
  2. Every custom `Exception` subclass subclasses `FRITException`, and `RunCancelled` and `_Quit` do not derive from
     `Exception`.
  3. Every custom `Warning` subclass subclasses `FRITWarning`.
  4. Every `FRITException` subclass in `frit.core`, `frit.config`, and `frit.frontend._common` round-trips through `pickle.loads(pickle.dumps(exc))`.
- **Phase 5 Checkpoint**: Run full workspace verification below.

### Verification Plan

- **Native Rust Checks & Wheel Builds** (required by `native/AGENTS.md` for `frit-native-dat` and `frit-native-chd`):
  - `cargo fmt --check` and `cargo clippy --locked -- -D warnings` (on both newest Rust toolchain and `rust-msrv` from `.github/ci.yml`) in
    `packages/frit-native-dat` and `packages/frit-native-chd`.
  - `uv build --package frit-native-dat` and `uv build --package frit-native-chd`, plus `.github/scripts/native-tsan.py` on Linux.
  - Isolated wheel tests (`tests/native/<package>/`) on regular and free-threaded Python, plus Windows verification on the remote Windows test host
    (`ssh win-test`).
- **Unit & Integration Tests** (`--no-group pex-bootstrap` omits standalone PEX packaging tools):
  - Standard run (with native extensions): `uv run --no-group pex-bootstrap pytest`
  - No-native parity run (blocking all `frit.native` packages): run with the no-native import blocker used by
    `.agents/skills/test-suite-stress/scripts/run.py` (or `--no-all-extras` isolated environment) to verify pure-Python exception parity.
  - Free-threaded concurrency run: `uv run --no-group pex-bootstrap --isolated --python 3.15t --all-extras pytest tests/frontend/_common/test_logging.py`
    (and full suite compatibility pass).
- **Static Analysis & Linting**: `uv run --no-group pex-bootstrap ruff check .`, `uv run --no-group pex-bootstrap mypy`,
  `uv run --no-group pex-bootstrap reuse lint`, `uv run --no-group pex-bootstrap rumdl check doc/designs/errors.md`, and `uv lock --check`.
- **Test Coverage Target**: 100% statement and branch coverage target for all new modules (`frit.core.types.warnings`,
  `frit.frontend._common.logging`) and >= 90% coverage across modified modules, measured via
  `uv run --no-group pex-bootstrap pytest --cov --cov-branch`.

--------------------------------------------------------------------------------

Drafted with EGM.
