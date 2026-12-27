# FRIT Command-Line Interface Base Framework

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

> **Note:** [Logging, Warning, and Exception Handling Overhaul](errors.md) supersedes what this document says about logging
> defaults, log files, `log_message()`, `LOG_THRESHOLDS_KEY`, and how commands report errors.

`frit.frontend.cli` is the command-line frontend for FRIT (Ferroin's ROM Indexing Tool), packaged as the independently
publishable `frit-frontend-cli` distribution for Python 3.15 and newer. It exposes FRIT's ROM, container, patch, DAT
(ROM catalog and checksum database), managed database, cache, configuration, collection management, hashing, and
diagnostic capabilities through the `frit` console script and `python -m frit.frontend.cli`.

This baseline design document covers the core CLI framework and the built-in `help` and `version` commands. It records
the problem the CLI framework solves, its invariants, its architecture across four layers, the trade-offs behind the
current design, and the code inventory that implements it:

- **Entry point and lazy command tree (`__main__.py`, `_group.py`, `core.py`):** process initialization, `Group` lazy
  subcommand loading, conditional `mcp` command registration, pre-callback command-path classification, global option
  handling, configuration and plugin bootstrap, and logging setup.
- **Built-in `help` and `version` commands (`_help.py`, `version.py`):** `frit help [COMMAND...]` traversal, hiding
  `--help` from rendered help output while keeping it usable on the command line, terminal color handling, and
  `frit version`.
- **Output, terminal UX, and exit contract (`util.py`, `_status.py`, `_progress.py`):** multi-format stdout rendering
  (`human`, `yaml`, `json`, `json-terse`, `shell`), `ExitStatus` codes and Click exception boundaries, transient stderr
  status spinners, Rich progress displays, OSC 7501 terminal status reporting, and TTY / `NO_COLOR` rules.
- **Shared command infrastructure (`util.py`, `format_id.py`, `_paths.py`, `_report.py`, `_verify.py`, and
  `frit.frontend._common.workers`):** core CLI primitives (deferred format-ID resolution, archive-member path parsing,
  atomic file output publishing, lazy worker process pools with log forwarding) and shared domain-command helpers
  (option decorators, directory-scan displays, and verification runners).

The 14 feature-specific top-level command groups and commands (`cache`, `config`, `container`, `dat`, `db`, `features`,
`hash`, `lr`, `manage`, `patch`, `plugins`, `ra`, `rom`, and conditional `mcp`) are covered in their own design
documents.

## Glossary

- **Active configuration (`Config`):** the `frit.config.Config` instance loaded for the current CLI invocation, with
  applicable global CLI overrides (`--log-file`, `--log-level`, `--units`) merged in and stored in
  `click.Context.meta[CONFIG_KEY]`.
- **Archive-member path:** a CLI path referencing a file or directory inside a container archive using either a path
  separator (`archive.zip/dir/file.nes`) or the libretro `#` separator (`archive.zip#dir/file.nes`).
- **Autopatch / softpatching:** applying discovered sidecar patches (such as IPS, BPS, or UPS files) in memory to a ROM
  without modifying the file on disk.
- **Config-free command:** a command path (`help`, `version`, `hash *`, `config check`, `config set`, `config setup`, or
  `config get` with `--raw` or `--default`) for which `_RootGroup` suppresses loading the user's configuration file so
  the command still runs when the configuration file is missing or invalid.
- **DAT:** a catalog of known ROMs with their sizes and hashes (such as No-Intro, Redump, or TOSEC databases) used to
  identify and match ROM collections.
- **Lazy command:** a subcommand registered in `Group.lazy_commands` as an import-path string
  (`'module.path.object'`) that is imported and cached only when resolved via `Group.get_command()`.
- **OSC 7501:** a terminal escape sequence protocol for reporting application lifecycle states (`working`, `blocked`,
  `done`, `idle`, `error`, with an optional `progress` percentage field on `working` and `blocked` reports) to terminals
  that support it; unsupported terminals ignore the sequences.
- **Output format (`OutputFormat`):** the global `--output-format` setting controlling stdout serialization: `human`,
  `yaml`, `json`, `json-terse`, or `shell`.
- **Quiet invocation:** an invocation whose command path or flags (`help`, `--help`, `version`, `rom fs cat`,
  `container cat`, or `--quiet`) set `_QUIET_INVOCATION_KEY`, suppressing OSC 7501 status reports and the
  `'Loading plugins'` spinner in `cb()`. Subcommands do not read `_QUIET_INVOCATION_KEY`.
- **Raw fallback (`raw_fallback`):** treating an unrecognized file as the `unknown-raw` ROM format rather than failing
  format autodetection.
- **Worker process pool:** the lazily created `concurrent.futures.ProcessPoolExecutor` stored on the root
  `click.Context.meta[EXECUTOR_KEY]` and shut down on root context close.

## The Problem

A CLI wrapping a multi-subsystem library with dozens of format plugins, optional native extensions, and both interactive
and scripted callers faces five concrete problems:

1. **Startup latency and optional dependencies:** importing all 14–15 lazy top-level commands and their format plugins
   on every `frit` invocation slows simple commands like `frit version` or `frit help` and would fail if the optional
   `frit-frontend-mcp` frontend is not installed.
2. **Configuration bootstrap ordering and recovery:** global options (`--config-file`, `--log-file`, `--log-level`,
   `--units`) must merge with the configuration file before plugins load, and plugins must load before subcommand
   parameters (such as `--format`) validate format IDs. At the same time, diagnostic and recovery commands (`help`,
   `version`, `config check`, `config set`, `config setup`) must still work when the user's configuration file is broken.
3. **Dual human and scripted consumption:** interactive users expect readable trees with human-scaled byte units, syntax
   highlighting, spinners, progress bars, and terminal job-status indicators, while shell scripts and automation need
   strict, parseable stdout (`yaml`, `json`, `json-terse`, `shell`) uncontaminated by status output or ANSI escapes,
   along with structured exit codes.
4. **Cross-cutting command mechanics:** many subcommands need the same archive-member path validation, case-insensitive
   format ID parsing, format exclusion lists, atomic file publishing, multi-process worker pools with log forwarding,
   directory scan progress, and verification reporting. Reimplementing these per command would cause inconsistent
   behavior and cross-platform file-locking or path-handling bugs on Windows.
5. **Non-intrusive help and terminal etiquette:** Click's default `--help` listing clutters every command's option table,
   progress bars must not mix with stdout or corrupt redirected stderr, and terminal styling must respect `isatty()` and
   `NO_COLOR`.

## Goals

- **Fast startup via lazy command loading:** import top-level and nested subcommand modules only when invoked or
  inspected, and conditionally expose `mcp` only when `frit.frontend.mcp` is discoverable.
- **Deterministic bootstrap pipeline:** classify each invocation before running the root callback so config-free
  commands skip config loading, `frit mcp` delegates to the MCP CLI, logging initializes before plugin loading, and
  plugins load before subcommand parameters are converted.
- **Strict stdout/stderr separation and multi-format output:** emit command results exclusively to stdout in the
  selected `OutputFormat`, and emit logs, errors, prompts, transient spinners, progress bars, and OSC 7501 reports
  exclusively to stderr.
- **Terminal-aware UX and color policy:** enable transient spinners, progress bars (unless overridden via
  `--progress`/`--no-progress`), and OSC 7501 status reports only when stderr is attached to a TTY; enable colored
  styling (rich-click help/errors, Rich trees, syntax highlighting, spinners, progress bars, and console logs) only on a
  TTY when `NO_COLOR` is unset or empty.
- **Consistent shared CLI primitives:** provide reusable building blocks for exit statuses, deferred format ID
  resolution, archive-member paths, file output publishing, worker pools with log forwarding, directory scan displays,
  and verification output.
- **Consistent help discovery:** support both `frit help [COMMAND...]` and `--help` on any command, run `frit help` when
  `frit` is invoked with no arguments, and hide `--help` from rendered option lists without disabling it.

## Non-Goals

- **Implementing domain command logic:** ROM inspection, container manipulation, patching, DAT matching, managed
  databases, cache management, configuration editing, file hashing, and collection management are owned by their
  respective modules and design documents.
- **Stable human-format parsing:** `OutputFormat.HUMAN` output layout and wording may change across FRIT versions;
  scripts must use `yaml`, `json`, `json-terse`, or `shell`.
- **CLI command plugins:** third-party plugins add formats and databases through `frit.core.plugin`, not new CLI
  subcommands.
- **Managing the MCP server's own options or logging:** when `frit mcp` is invoked, `_RootGroup` bypasses `cb()` and
  delegates execution, configuration, and logging to `frit.frontend.mcp.cli.main`.

## Open Questions

None. This document captures the accepted baseline design of the existing `frit.frontend.cli` base framework.

## Critical User Journeys (CUJs)

### CUJ 1: Discovering commands and reading help

- **Given:** a user invokes `frit` with no arguments, `frit help`, or `frit help rom info`.
- **When:** `_RootGroup.parse_args()` substitutes `['help']` for empty arguments and `_RootGroup.resolve_command()`
  classifies the invocation as quiet and config-free.
- **Then:** no configuration file or plugin module is loaded, no OSC 7501 status or spinner is started, `--help` is
  hidden from rendered option tables, color is disabled if stdout is not a TTY or `NO_COLOR` is set, and `HelpCommand`
  walks from the root context to print the target command's rich-click help and exit with `ExitStatus.SUCCESS` (`0`).

### CUJ 2: Running a scripted command with structured output

- **Given:** a script runs `frit --output-format json rom info game.nes` with stdout piped.
- **When:** `_RootGroup.resolve_command()` resolves `('rom', 'info')` as a normal command requiring configuration with a
  non-human output format.
- **Then:** no OSC 7501 status or spinner is started; `cb()` loads the configuration, merges global CLI overrides,
  applies core settings, configures logging, and loads plugins; `--format` (if given) validates against the loaded
  registries via `FormatIDType`; and `emit_output()` writes plain indented JSON to stdout with no ANSI escape codes.

### CUJ 3: Running an interactive command with progress, status, and errors

- **Given:** a user runs `frit rom report /path/to/roms` in a color terminal with `NO_COLOR` unset.
- **When:** `_RootGroup.resolve_command()` starts an OSC 7501 `StatusReport` titled `frit rom report` on stderr and
  `cb()` loads config and plugins with a transient `'Loading plugins'` spinner.
- **Then:** `run_scan()` displays a full-width `ReportingProgress` bar on stderr (reporting overall progress to OSC
  7501), pauses the display and marks OSC 7501 `blocked(kind='question')` if tied formats require interactive selection
  on stdin, forwards worker-process logs through `QueueListener` + `ForwardHandler`, finishes OSC 7501 as `done`,
  `idle` (on `KeyboardInterrupt` / `click.Abort`), or `error`, and shuts down the worker pool on root context close.

### CUJ 4: Checking version or recovering from a broken configuration file

- **Given:** a user has a syntax error or invalid setting in their `config.yaml` and runs `frit version` or
  `frit config check`.
- **When:** `_RootGroup.resolve_command()` matches the command path in `_CONFIG_FREE_COMMANDS`.
- **Then:** `cb()` skips configuration loading and plugin loading (while still applying explicit CLI `--log-level` /
  `--log-file` if given), allowing `version` to emit `frit <VERSION>` in any `--output-format` and `config check` to
  diagnose the broken file directly.

## Technical Plan (Architecture)

### High-Level System Architecture

`frit-frontend-cli` sits at the top of FRIT's distribution dependency graph: it depends on exact-pinned versions of
`frit-core`, `frit-config`, and `frit-frontend-common`, plus Click/Rich/YAML/TOML/OSC-7501 UI libraries, and optionally
discovers `frit-frontend-mcp` at runtime. No package outside `frit.frontend` may import `frit.frontend.cli`, and shared
frontend logic that does not depend on Click or Rich lives in `frit.frontend._common`.

```text
frit CLI entry point (frit.frontend.cli.__main__:main)
  |  1. frit.core.util.raise_open_file_limit()
  |  2. invoke core.CLI (_RootGroup)
  v
+-----------------------------------------------------------------------------+
| Layer 1: Root Group, Lazy Dispatch & Bootstrap (core.py, _group.py)         |
|  - Group: lazy_commands importlib dispatch + --help hiding                  |
|  - _RootGroup: empty-args -> ['help'], pre-walk classification, OSC 7501    |
|  - cb(): config load/merge, core settings, logging, plugin load             |
+------+------------------------------------+---------------------------------+
       |                                    |
       | invokes                            | calls apply_core_settings()
       v                                    |
+-------------------------------------+     |     +---------------------------+
| Layer 2: Built-In & Lazy Commands   |     |     | Layer 4: Shared Command   |
|  - HelpCommand (_help.py)           |     |     | Infrastructure            |
|  - version (version.py)             |     |     |  - Core primitives:       |
|  - 13-14 other lazy commands        |     |     |    format_id, _paths,     |
|    (14 always + optional mcp total) |     |     |    new_output, executor   |
+------+------------------------------+     |     |  - Domain helpers:        |
       |                                    |     |    option decorators,     |
       | emits output / exits               |     |    _report, _verify       |
       |                                    |     |  - _common.workers        |
       v                                    v     +-------------+-------------+
+---------------------------------------------------------------+-------------+
| Layer 3: Output Rendering, Exit Contract & Terminal UX                      |
|  (util.py [shared with Layer 4], _status.py, _progress.py)                  |
|  - OutputFormat / emit_output() / log_message() / ExitStatus                |
|  - StatusReport (OSC 7501) / processing_status() / ReportingProgress        |
+-----------------------------------------------------------------------------+
```

Note on module boundaries: `util.py` currently straddles Layer 3 (output rendering, exit codes, spinners, progress
factory) and Layer 4 (atomic output wrappers, worker pool, shared option decorators). Layers 1, 2, and 4 all depend on
Layer 3; Layer 3 does not depend on Layer 4.

### Layer 1: Entry Point, Lazy Command Tree, and Bootstrap

#### Entry Point (`frit.frontend.cli.__main__`)

The `frit` console script in `packages/frit-frontend-cli/pyproject.toml` points to `frit.frontend.cli.__main__:main`.
`main()` calls `frit.core.util.raise_open_file_limit()` (so commands opening many archive members or companion files do
not hit low default OS file-descriptor soft limits) and invokes `core.CLI()`. `__main__.py` uses Python 3.15 lazy
imports to defer importing `frit.core.util` and `frit.frontend.cli.core` until `main()` runs.

#### Lazy Command Group (`Group` in `_group.py`)

All command groups in `frit.frontend.cli` inherit from `Group(click.RichGroup)`:

- **Lazy loading:** `Group` stores an immutable mapping of subcommand names to `'module.path.attr'` strings (exposed
  read-only via `lazy_commands`). `list_commands()` returns eager commands followed by sorted lazy command names without
  importing lazy modules. `get_command()` resolves lazy names through a cached loader (`_lazy_load()`) that imports the
  module, fetches the attribute, and rejects non-`click.Command` objects with `ValueError`.
- **Context wrapping and help hiding:** `Group.__init__` wraps the group callback with `@click.pass_context`, defaults
  `short_help` to the first line of `help`, keeps `add_help_option=True` and `no_args_is_help=False`, and hides
  `--help` from rendered help output in both `parse_args()` and `get_command()`.

#### Root Group (`_RootGroup` and `CLI` in `core.py`)

`CLI` is the singleton `_RootGroup` instance named `'frit'`. It registers `HelpCommand()` eagerly and registers 14–15
top-level commands lazily: 14 unconditional commands (`cache`, `config`, `container`, `dat`, `db`, `features`, `hash`,
`lr`, `manage`, `patch`, `plugins`, `ra`, `rom`, `version`) plus `mcp` (`frit.frontend.mcp.cli.main`) only when
`importlib.util.find_spec('frit.frontend.mcp') is not None`.

`_RootGroup` overrides four `RichGroup` hooks to classify invocations before `cb()` and bracket execution with terminal
status reporting:

1. **`parse_args(ctx, args)`:** defaults empty `args` to `['help']` and disables rich-click color on `ctx.help_config`
   when stdout is missing, not a TTY, or `NO_COLOR` is non-empty.
2. **`_generate_rich_help_config()`:** configures rich-click's post-context error formatting (used when errors are
   rendered after the command context closes) using stderr's `isatty()` and `NO_COLOR`.
3. **`resolve_command(ctx, args)`:** runs after Click parses global options and before `cb()`. It walks nested `Group`
   instances to find the invoked command path, leaf command, and trailing option tokens (stopping option scanning at
   `--`), then records three invocation flags in `ctx.meta`:
   - **MCP bypass (`_MCP_INVOCATION_KEY`):** set when invoking the lazy `mcp` command.
   - **Quiet invocation (`_QUIET_INVOCATION_KEY`):** set when `help` or `--help` is requested, when the command path is
     `('version',)`, `('rom', 'fs', 'cat')`, or `('container', 'cat')`, or when `--quiet` appears in pre-`--` args.
   - **Config load gate (`_CONFIG_INVOCATION_KEY`):** set only when a concrete leaf command will run and the command is
     not config-free. Config-free paths are `_CONFIG_FREE_COMMANDS` (`config check`, `config set`, `config setup`,
     `version`), any `hash` subcommand, and `config get` with `--raw` or `--default`.
   - When a concrete leaf command will run, is not quiet, is not `mcp`, and `--output-format` is `human`,
     `resolve_command()` starts an OSC 7501 `StatusReport` titled `frit <command path>`.
4. **`invoke(ctx)`:** wraps `super().invoke(ctx)` so `StatusReport.finish(exc)` always runs on normal return or any
   `BaseException`.

#### Global Options and Root Callback (`cb()` in `core.py`)

`CLI` defines five global options parsed before the subcommand name:

| Option | Type | Default | Role |
| --- | --- | --- | --- |
| `--config-file`, `-c` | Existing file `Path` | `None` | Explicit config file path (overrides search) |
| `--log-file` | Writable file `Path` | `None` | File destination for log messages |
| `--log-level`, `-l` | Choice (`DEBUG`..`CRITICAL`, `NONE`, case-insensitive) | `NONE` | Minimum log level |
| `--units` | `SizeUnit` (`iec`, `iso`, `bytes`, `kiB`..`TiB`, `kB`..`TB`) | `iec` | Size display units in human output |
| `--output-format` | `OutputFormat` choice (case-insensitive) | `human` | Stdout serialization format |

`cb()` executes in four phases:

1. **MCP bypass:** returns immediately if `_MCP_INVOCATION_KEY` is set. `frit.frontend.mcp.cli.main` reads the root
   `--config-file` value directly from Click's parent context parameters; other root CLI options (`--log-level`,
   `--log-file`, `--output-format`, `--units`) are parsed by Click and ignored by `frit mcp`.
2. **Configuration load and override merge:** stores `OUTPUT_FORMAT_KEY` and `CONFIG_FILE_KEY` in `ctx.meta`. When
   `_CONFIG_INVOCATION_KEY` is `True`, loads the configuration (translating `ConfigError` into `click.BadParameter` on
   `--config-file`), merges explicit CLI overrides via `ctx.get_parameter_source()` over `config.logging.file`,
   `config.logging.level`, and `config.cli.units`, calls `apply_core_settings(config)` (applying SQLite journal
   settings, `concurrency.readers` via `ConcurrencyConfig.reader_threads`, `max_expanded_size`, `file_check_seconds`,
   `verify_container_hashes`, and temp-file settings), and stores the merged `Config` in `ctx.meta[CONFIG_KEY]` with
   `logging.file` converted to `.absolute()` so `frit config dump` remains directory-independent.
3. **Logging configuration:** runs for both normal and config-free commands whenever `--log-level` (or `logging.level`)
   is not `NONE`. Stores `ctx.meta[LOG_THRESHOLDS_KEY]` as `None` when disabled, or as the pair
   `(overall_threshold, console_threshold)` where `console_threshold` is `logging.ERROR` when a log file is configured
   and `overall_threshold` otherwise. Configures Python's root logger with a `RichHandler` on stderr (at
   `console_threshold`) and, when a log file is set, creates missing parent directories and attaches a `FileHandler` (at
   `overall_threshold`). When both a log file and `CRITICAL` level are set, the root logger level is lowered to `ERROR`
   so `ERROR` records still reach the console handler while the file handler filters to `CRITICAL`. Directory creation
   or file open failures raise `click.BadParameter` attributed to either `'logging.file' in the configuration file` or
   `'--log-file'`.
4. **Plugin loading:** returns early if no configuration was loaded or the invoked subcommand is `'plugins'` (which
   performs isolated plugin inspection itself). Otherwise runs `load_plugin_modules(config)` inside
   `processing_status('Loading plugins', quiet=...)`, translating `ConfigError` into `click.UsageError`.

### Layer 2: Built-In `help` and `version` Commands

#### `help` Command (`_help.py`)

`HelpCommand(click.RichCommand)` implements `frit help [COMMAND...]`:

- Starts at `ctx.find_root()` so rendered usage lines begin with `frit` rather than `frit help`.
- Walks the positional `command` names through nested `click.Group` objects, raising `click.UsageError` if a leaf
  command receives extra subcommand names or a name does not exist.
- Calls `hide_help_option()` on the resolved target, prints `target_ctx.get_help()` to stdout, and exits with
  `ExitStatus.SUCCESS`.

`hide_help_option(command, ctx)` marks the command's `--help` option as `hidden = True` so it stays out of rendered
option lists while remaining accepted on the command line.

#### `version` Command (`version.py`)

`version` lazily imports `frit.core.version.VERSION` and `emit_output`, emitting `f'frit {VERSION}'`. Because
`('version',)` is in `_CONFIG_FREE_COMMANDS` and sets `_QUIET_INVOCATION_KEY` to `True`, it runs without loading
configuration or plugins, emits no status reports, and honors `--output-format` (plain text in `human` and `shell`,
quoted YAML string in `yaml`, JSON string in `json` and `json-terse`).

### Layer 3: Output Rendering, Exit Contract, and Terminal UX

#### Output Formats (`OutputFormat` and `emit_output()` in `util.py`)

`emit_output(data)` dispatches on `get_output_format()` (defaulting to `OutputFormat.HUMAN` outside the root group):

- **`human`:** prints scalar values directly; renders mappings and sequences as a Rich `Tree` (escaping empty or
  non-printable strings with `repr()`). Integer values under byte-size keys (`size`, `length`, `freed`, `*_size`,
  `*_bytes`) are formatted to one decimal digit using integer arithmetic in the configured `cli.units`, except inside
  `header` and `headers` subtrees where raw recorded values are preserved. Color is enabled only when stdout is a TTY
  and `NO_COLOR` is unset/empty; when stdout is not a TTY, the console width expands to the tree's measured maximum so
  long paths are not wrapped.
- **`yaml`:** emits strict block-style YAML with explicit `---`/`...` document markers, preserved key order, infinite
  line width, and single-quoted top-level strings.
- **`json` / `json-terse`:** emits 2-space indented JSON or compact JSON with a trailing newline.
- **Syntax highlighting:** `yaml`, `json`, and `json-terse` apply Rich syntax highlighting only when stdout is a TTY
  and Rich's `Console` detects a color system with `no_color` disabled; otherwise plain text is written.
- **`shell`:** emits a single string or sequence of strings one per line without quotes (escaping embedded `\r` and `\n`
  as `\r` and `\n`). Other structured data is flattened in traversal order into `<js-path>: <json-value>` lines (dot
  notation for identifier keys, `["..."]` bracket notation otherwise; empty containers produce no lines).

#### Logging Diagnostics (`log_message()` in `util.py`)

`log_message(log, level, msg)` guarantees command-level errors (`level >= logging.ERROR`) appear on stderr even when
logging is disabled (`NONE`) or configured at `CRITICAL`: when no Click context or threshold pair is present it logs
normally; for `ERROR+` messages suppressed by the console threshold or logger level it falls back to
`click.echo(msg, err=True)`; for lower levels it returns early when disabled or below `overall_threshold`.

#### Exit Status Contract (`ExitStatus` in `util.py` and Click Exceptions)

`ExitStatus` is a `@unique IntEnum` defining 16 process exit codes used by commands via `ctx.exit(...)`:

| Code | Name | Meaning |
| --- | --- | --- |
| `0` | `SUCCESS` | Command succeeded |
| `1` | `BAD_ARGUMENTS` | Invalid command arguments |
| `2` | `FAILED_TO_OPEN_FILE` | Input or target file could not be opened |
| `3` | `AUTODETECTION_FAILED` | Format autodetection failed |
| `4` | `BAD_ROM` | ROM file invalid or unreadable |
| `5` | `INVALID_FORMAT` | Unsupported or mismatched format |
| `6` | `BAD_PATCH` | Patch file invalid or unreadable |
| `7` | `INVALID_SOURCE` | Patch source mismatch or invalid source |
| `8` | `PATCH_FAILED` | Applying or creating a patch failed |
| `9` | `NO_PATCHES` | No applicable automatic patches found |
| `10` | `NOT_SUPPORTED` | Operation not supported for the format |
| `11` | `BAD_CONTAINER` | Container invalid or verification failed |
| `12` | `BAD_DAT` | DAT file invalid or unreadable |
| `13` | `NO_MATCH` | No DAT or database match found |
| `14` | `BAD_CONFIGURATION` | Configuration file or option invalid |
| `15` | `PARTIAL_FAILURE` | Command completed only part of its work |

**Click exception boundary:** Click's own exception hierarchy uses fixed exit codes that overlap with `ExitStatus`:
`click.UsageError` and `click.BadParameter` (including config load failures in `cb()`, log-file errors, and plugin
`ConfigError` during bootstrap) exit with **`2`** (overlapping `ExitStatus.FAILED_TO_OPEN_FILE`), `click.ClickException`
(including `new_output()` / `publish_new_output()` failures) exits with **`1`** (overlapping
`ExitStatus.BAD_ARGUMENTS`), and `click.Abort` exits with **`1`**. Only explicit `config` subcommands (such as
`config check`, `config get`, `config set`) exit with `ExitStatus.BAD_CONFIGURATION` (`14`). See Risks & Mitigations.

#### OSC 7501 Terminal Status Reporting (`_status.py`)

`StatusReport` wraps an `osc7501.working(app='frit', title=title)` job and synchronizes all updates with a
`threading.Lock`:

- `start_status(ctx, title)` activates reporting only when `sys.stderr` is a TTY (regardless of `NO_COLOR`, since
  OSC 7501 sequences are non-color status reports).
- `progress(percent)` forwards `0..100` or `None` while no `waiting()` context is active; while blocked on user input,
  the latest percentage is saved and emitted once `waiting()` exits.
- `waiting(kind)` (exposed via `awaiting_input(secret=...)`) tracks nested waits and emits `blocked(kind='auth' |
  'question')` with the current progress.
- `finish(exc)` maps `None`, Click exit code `0`, or `SystemExit(0 | None)` to `done`; `KeyboardInterrupt` or
  `click.Abort` to `idle`; and all other exceptions to `error` (including `exc.format_message()` for
  `click.ClickException`).

#### Transient Spinners and Progress Displays (`util.py`, `_progress.py`)

- **`processing_status(message, *, quiet=False)`:** runs only when `not quiet`, output format is `human`, and
  `sys.stderr` is a TTY. Respects `NO_COLOR` by disabling color while keeping the spinner active, and registers a
  `frit.core.file.patch.observe_patching()` hook to update the spinner text during automatic patch detection and
  application.
- **`progress_option()` and `show_progress(stream)`:** adds `--progress/--no-progress` (stored in
  `ctx.meta[PROGRESS_KEY]`). Progress bars are never shown for non-`human` formats or `stream is None`; otherwise they
  default to `stream.isatty()` and honor the explicit override.
- **`make_progress(stream, counter, *columns, groups=None, redirect_stderr=False)`:** creates a `ReportingProgress` or
  `GroupedProgress` with a full-width bar, `counter`, optional columns, elapsed time, and remaining time. Renders as a
  terminal display even when `--progress` targets a non-TTY stream, while disabling color on non-TTY streams and when
  `NO_COLOR` is set (via Rich's `Console`). Redirects stderr above the display when `redirect_stderr` is set or `stream`
  is a TTY `sys.stderr`.
  - **Thread-reservation exemption:** Rich starts a 4 Hz background redraw thread so elapsed and remaining times advance
    between updates. Because this thread performs only terminal redrawing and no processing, it is exempt from
    `frit.core.threads.reserve_threads()` and does not count toward `concurrency.readers`.
  - **Caller contract:** `ReportingProgress` reports aggregate visible-task percentage to `StatusReport` only from
    `refresh()` and `advance()` (never from Rich's redraw thread) and clears progress in `stop()`. Callers updating a
    task via `display.update(...)` must pass `refresh=True` for OSC 7501 progress to update.
  - **`UnitCountColumn` and `GroupedProgress`:** `UnitCountColumn` switches between byte counts (`unit='bytes'`) and
    item counts; `GroupedProgress` orders task rows by group order and task ID so multi-stage commands stay visually
    stable.
- **`copy_progress(description, total)`:** evaluates `total()` lazily only when progress is enabled, avoiding
  size-measurement work when progress bars are suppressed.

### Layer 4: Shared Command Infrastructure

Layer 4 is split into **core CLI framework primitives** (used across all command families) and **shared domain-command
helpers** (used by multiple feature groups, living in `frit.frontend.cli` rather than `frit.frontend._common` because
they depend directly on Click and Rich).

#### Core CLI Framework Primitives

- **Deferred format ID parameters (`format_id.py`):** because plugins load in `cb()` after CLI modules are imported,
  `FormatIDType(registry, kind)` resolves a `FormatRegistry` protocol callable on demand during parameter conversion and
  shell completion (`shell_complete()`), matching canonical IDs and aliases case-insensitively and returning the
  registered spelling. `format_ids()` and `resolve_format_id()` expose the same lookup outside Click conversion.
- **Archive-member path resolution (`_paths.py`):** `ArchivePath(click.Path)` validates both on-disk paths and paths
  inside container archives. `split_container_path()` prefers an existing on-disk path, then walks parent paths for an
  existing container file (`archive.zip/member`), then scans backwards for `#` (`archive.zip#member`), preserving
  trailing separators for directory-only checks. `ArchivePath.convert()` checks `os.R_OK`, rejects `..` member
  components, resolves the target with `frit.core.file.node.get_node()`, and enforces `file_okay` / `dir_okay`.
  Companion helpers: `patch_input(path, ctx)` opens archive-stored patches as context-managed
  `frit.core.file.FileObjectInfo` streams; `output_stem(name, source)` sanitizes archive member names with
  `frit.core.dat.write.portable_component()`; `open_raw_input(path)` reads on-disk files via
  `frit.core.util.open_shared()` or archive members via `ArchiveMemberFile.open()`.
- **File output publishing (`util.py`):** `new_output(path)` and `publish_new_output(temporary, path)` wrap
  `frit.core.util.new_output()` and `frit.core.util.publish_new_output()`. Callers writing directly to a stream use
  `new_output(path)`, which checks `os.path.lexists(path)` up front, writes to a sibling temporary file, and translates
  publication `FileExistsError` / `OSError` into `click.ClickException` while letting caller-block `OSError` propagate.
  Callers that manage their own temporary file on the same filesystem (such as streaming archive writers) call
  `publish_new_output(temporary, path)` directly. Both share the core fallback caveat: on filesystems lacking both hard
  links and exclusive rename, a concurrently created destination file can be replaced.
- **Worker process pool (`util.py` and `frit.frontend._common.workers`):** `get_executor()` lazily creates a
  `ProcessPoolExecutor` stored on `ctx.find_root().meta[EXECUTOR_KEY]` (synchronized by `_EXECUTOR_LOCK`), returning
  `None` outside a Click context or when `config.concurrency.worker_processes == 0`. It creates a multiprocessing log
  queue and `QueueListener` backed by `ForwardHandler` (which forwards worker log records to parent loggers and
  deduplicates repeated `WARNING+` messages from shared ROM-cache loggers), initializes each worker with
  `initialize_worker(config, log_queue, effective_level)` (installing `QueueHandler`, loading plugin modules, and
  applying core settings), and registers `_shutdown()` on `root.call_on_close()`. `_shutdown()` calls
  `pool.shutdown(wait=True, cancel_futures=True)` (cancelling unstarted queued futures and waiting for in-flight tasks
  to finish), stops the listener, and closes/joins the log queue.

#### Shared Domain-Command Helpers

- **Format creation flags (`parse_flags` in `util.py`):** takes `(declared, values, kind, /, *, option='--flags')` and
  parses `NAME[=VALUE]` items against `frit.core.file.node.CreateFlag` declarations, handling bare booleans and
  base-prefixed integers and rejecting unknown or duplicate flags with `click.BadParameter`.
- **Format exclusion and policy options (`util.py`):**
  - `exclude_formats_option(registry, kind, config_default=None)`: adds `--exclude-<kind>-formats`, defaulting to the
    configured list, accepting `'none'` (exclusively) to clear exclusions, and normalizing via
    `registry().normalize_excluded()`.
  - `match_hashes_option()` and `warn_match_hashes()`: adds `--match-hashes` delegating to
    `frit.frontend._common.match_hashes.select_match_hashes()` and emits stderr warnings for DATs recording none of the
    selected hashes.
  - `raw_fallback_option(default_help=None)`: adds `--raw-fallback/--no-raw-fallback`, defaulting to
    `config.raw_fallback` when `default_help` is `None` or returning `None` when `default_help` delegates the default to
    the command.
  - `autopatch_option()`: adds `--autopatch/--no-autopatch`, defaulting to `config.cli.autopatch`.
- **Directory scan and report helpers (`_report.py`):** `run_scan()` and `scan_display()` provide a growing-total scan
  progress bar (`_ScanDisplay`), an interactive tie-breaking format prompt (`_FormatChooser`, caching answers per tied
  format tuple and refusing to prompt when output is non-human or `sys.stdin` is not a TTY), and
  `frit.frontend._common.rom_cache.close_rom_caches()` cleanup. `report_output()`, `write_report()`, and
  `REPORT_FORMAT_OPTION` handle CSV, YAML, and JSON report creation via `new_output()`.
- **Verification runner (`_verify.py`):** `run_verification()` wraps verification callbacks with a step-based progress
  bar, emits `frit.core.verify.failed_verification()` on structural Click `Exit` codes (`BAD_CONTAINER`, `BAD_ROM`,
  `AUTODETECTION_FAILED`), prints the verification report via `emit_output()`, and exits with `failure_status` when
  verification fails.

## Alternatives Considered

### Alternative A: Eagerly Importing All Subcommands at Startup

Importing every command group module in `core.py` at module load time would eliminate `Group._lazy_load()` and string
import paths.

- **Pros:** simpler dispatch code, immediate import-time detection of broken subcommand references, and no string
  indirection in `CLI`.
- **Cons:** every `frit` invocation—including `frit version` and `frit help`—would import all 14–15 top-level command
  trees, shared frontend modules, and optional dependencies, increasing startup latency and breaking optional detection
  of `frit.frontend.mcp`.
- **Reason for Rejection:** lazy loading in `Group` keeps startup fast for lightweight commands while preserving
  optional `frit-frontend-mcp` discovery.

### Alternative B: Loading Configuration Unconditionally in `cb()`

Loading the configuration file in `cb()` for every invocation would eliminate `_RootGroup._resolve_path()` and
`_CONFIG_FREE_COMMANDS`.

- **Pros:** uniform bootstrap path with no pre-callback argument walking or centralized config-free command list.
- **Cons:** a syntax error or invalid option in `config.yaml` would prevent users from running `frit help`,
  `frit version`, `frit config check`, `frit config set`, or `frit config setup` to diagnose or repair the file.
- **Reason for Rejection:** diagnostic and recovery commands must remain runnable even when the user's configuration
  file is invalid.

### Alternative C: Declarative Command Attributes Instead of Centralized Path Tables in `core.py`

Attaching boolean metadata (such as `config_free`, `quiet`, `skip_plugins`) to each `click.Command` / `Group` instead of
maintaining `_CONFIG_FREE_COMMANDS` and path checks in `_RootGroup` / `cb()`.

- **Pros:** removes upward coupling from Layer 1 (`core.py`) to feature command paths and avoids forgetting to update
  `core.py` when adding new config-free or quiet subcommands.
- **Cons:** `_resolve_path()` would still need to import lazy subcommand modules to read attributes on leaf commands,
  and flag-dependent rules (such as `config get --raw`/`--default`) still depend on pre-parse option inspection.
- **Reason for Rejection:** the existing implementation keeps classification centralized in `core.py` to avoid extra
  command-class boilerplate across subcommands; this trade-off is tracked in Risks & Mitigations and Future
  Improvements.

### Alternative D: Using Static `click.Choice` Lists Built at Import Time for Format IDs

Validating `--format` and `--exclude-*-formats` with static `click.Choice` lists computed when CLI modules are imported.

- **Pros:** removes `FormatIDType` and uses standard Click parameter types directly.
- **Cons:** configured and third-party plugins load in `cb()` after CLI modules are imported; static choices would
  either omit plugin-provided format IDs or force eager plugin loading before global options and configuration are
  parsed.
- **Reason for Rejection:** `FormatIDType` defers registry lookup until conversion or shell completion, after plugins
  are loaded.

### Alternative E: Writing Status Messages or Progress Bars to Stdout

Rendering spinners, progress bars, or prompts on stdout instead of stderr.

- **Pros:** avoids `redirect_stderr` handling and keeps all terminal output on one stream.
- **Cons:** mixes diagnostic output into stdout pipelines (`frit --output-format json ... | jq`,
  `frit rom fs cat ... > out.bin`), breaking scripted consumers.
- **Reason for Rejection:** routing diagnostics, prompts, progress, and OSC 7501 sequences to stderr keeps framework
  output out of stdout.

### Alternative F: Reserving Rich's Refresh Thread Against `concurrency.readers`

Counting Rich's 4 Hz progress-bar redraw thread against `frit.core.threads.reserve_threads()`.

- **Pros:** enforces a single thread-accounting rule with no special-case exemptions.
- **Cons:** when `concurrency.readers` is `1`, reserving the redraw thread would starve processing work or prevent
  progress bars from running.
- **Reason for Rejection:** because the redraw thread performs no data processing and never updates `StatusReport`,
  exempting it does not exceed configured reader I/O concurrency and is documented in
  `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`.

## Non-Functional Requirements

- **Runtime compatibility:** `frit-frontend-cli` must run on Python 3.15 or newer (relying on `lazy import` and builtin
  `frozendict`) and declare exact version pins (`==<VERSION>`) on `frit-core`, `frit-config`, and
  `frit-frontend-common`.
- **Startup performance:** invoking `frit version` or `frit help` must not import domain subcommand modules or load
  plugin modules.
- **Stdout purity:** in all non-`human` output formats and raw-byte commands (`rom fs cat`, `container cat`), framework
  code must not write spinners, progress bars, prompts, or OSC 7501 sequences to stdout.
- **Terminal accessibility (`NO_COLOR`):** whenever `NO_COLOR` is set to a non-empty value, rich-click help/error
  output, Rich trees, syntax-highlighted YAML/JSON, status spinners, progress bars, and `RichHandler` console logs must
  disable colored styling.
- **Thread safety:** `StatusReport` must be safe under concurrent updates from multiple threads, and `get_executor()`
  must serialize pool creation with `_EXECUTOR_LOCK`. Single-threaded helpers (`_ScanDisplay`, `_FormatChooser`) must
  document their thread-affinity constraints.
- **Cross-platform file safety:** output files must be published through `new_output()` / `publish_new_output()`, and
  raw input reads must use `open_shared()` so Windows handles do not block concurrent renames or deletes.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Exit-code collisions between `ExitStatus` and Click exceptions:** `cb()` reports config load, log-file, and plugin
  `ConfigError` failures via `click.BadParameter` / `click.UsageError` (exit code `2`, colliding with
  `ExitStatus.FAILED_TO_OPEN_FILE`), and `new_output()` / `publish_new_output()` report failures via
  `click.ClickException` (exit code `1`, colliding with `ExitStatus.BAD_ARGUMENTS`).
  - *Mitigation:* callers distinguishing config errors should use `frit config check` (which exits `14`), and scripts
    should inspect stderr messages alongside exit codes. Unifying bootstrap config errors to `ExitStatus.BAD_CONFIGURATION`
    is tracked under Future Improvements.
- **Worker-pool teardown, init-order mismatch, and multiprocessing constraints:**
  - `ProcessPoolExecutor.shutdown(wait=True, cancel_futures=True)` cancels only unstarted queued futures and waits for
    in-flight tasks; on `KeyboardInterrupt` during a long native operation, exit can block until tasks finish or a
    second `SIGINT` aborts `_shutdown()` before `listener.stop()` and `log_queue.close()` run.
  - `cb()` calls `apply_core_settings(config)` before `load_plugin_modules(config)`, whereas `initialize_worker()` calls
    `load_plugin_modules(config)` before `apply_core_settings(config)`; plugins inspecting core settings during load
    would observe different values in workers vs. the parent process.
  - `get_executor()` uses the platform default `multiprocessing.get_context()` without explicitly selecting `spawn` or
    `forkserver` (on `fork` platforms, forking after `_EXECUTOR_LOCK`, `StatusReport.__lock`, logging locks, or Rich's
    redraw thread are active risks lock deadlocks), and `BrokenProcessPool` errors propagate to the calling command.
  - *Mitigation:* `get_executor()` registers `_shutdown()` on `root.call_on_close()` and is only invoked by batch scan
    commands before long-running worker loops start; plugins should read core settings lazily at operation time rather
    than at import time.
- **Pre-callback path resolution and upward coupling (`_RootGroup._resolve_path`):**
  - Any option placed on an intermediate `Group` (even a boolean flag) causes `_resolve_path()` to stop with
    `leaf = None`, silently setting `_CONFIG_INVOCATION_KEY = False`.
  - Pre-parse token checks (`'--quiet'`, `'--help'`, `'--raw'`, `'--default'`) can false-positive on option values or
    positional arguments before `--`, and miss short-flag aliases.
  - Hardcoding feature paths in `core.py` couples Layer 1 to specific subcommands.
  - *Mitigation:* FRIT places group-level options on the root group (already parsed before `resolve_command()`) and leaf
    options after the full subcommand path; `_resolve_path()` strips `--` before scanning.
- **`StatusReport` / Rich `stderr` concurrency and unguarded `OSError`:** `StatusReport` uses its own lock while Rich
  uses its console lock, so Rich's 4 Hz redraw thread can write to `sys.stderr` concurrently with main-thread OSC 7501
  writes (and `redirect_stderr=True` temporarily replaces `sys.stderr`). Additionally, `StatusReport.finish()` does not
  catch `OSError`/`BrokenPipeError` on a closed stderr, which could mask a command exception, and `start_status()` does
  not check `TERM=dumb` or multiplexers.
  - *Mitigation:* `ReportingProgress` never invokes `StatusReport` from Rich's redraw thread, and OSC 7501 sequences are
    short single writes; guarding `finish()` against `OSError` is tracked under Future Improvements.
- **Non-atomic output fallback and pre-yield `OSError`:** on filesystems without hard links and exclusive rename,
  `new_output()` / `publish_new_output()` fall back to checking existence then renaming (a TOCTOU window where a
  concurrently created file can be replaced). Pre-yield `OSError` (such as an unwritable destination directory)
  propagates as raw `OSError` rather than `click.ClickException`, and `SIGKILL` can leave orphaned sibling temp files.
  - *Mitigation:* the fallback caveat is documented in `doc/user/cli/README.md`, and `new_output()` cleans up temporary
    files on all normal Python exceptions.
- **Lazy import string typos:** a typo in `lazy_commands` fails only when that command is resolved.
  - *Mitigation:* `tests/frontend/cli/test_core.py` and `tests/frontend/cli/test__group.py` verify registration and
    resolution.

### Security Implications

- **Archive-member path traversal (`_paths.py`):** `ArchivePath.convert()` rejects `..` components via
  `Path(f'./{member}').parts`, which does not normalize backslashes on POSIX (`foo\..\bar`) and relies on downstream
  `get_node()` to refuse absolute member paths. `os.access(container, os.R_OK)` is TOCTOU-prone on Windows ACLs and
  network filesystems.
  - *Mitigation:* `frit.core.file.node.get_node()` independently enforces archive containment and rejects absolute paths
    and escaping traversal; `os.access` serves only as an early user-facing error check before opening the archive.
- **YAML/JSON/shell serialization edge cases (`util.py`):** `emit_output()` and `dump_yaml()` use `yaml.dump()` rather
  than `yaml.safe_dump()`, which could emit Python-specific tags if a command passes a non-primitive object;
  `json.dumps()` uses default `allow_nan=True`; `shell` mode escapes `\r` and `\n` without escaping `\`, making literal
  `\n` indistinguishable from an embedded newline; and human-mode `_fill_tree()` formats any integer keyed `length`
  outside `header`/`headers` as byte units.
  - *Mitigation:* CLI commands pass plain primitive JSON-compatible dicts/lists/scalars to `emit_output()`.

### Scalability Limits

- **In-memory tree rendering:** `_emit_human_output()` builds the entire Rich `Tree` in memory and measures its maximum
  width (`Measurement.get(..., sys.maxsize)`) when stdout is redirected, scaling linearly with output size.
- **Worker-pool memory multiplication:** `get_executor()` spawns `concurrency.worker_processes` processes, each loading
  configured plugin modules into memory independently.
- **Unbounded warning deduplication cache:** `ForwardHandler.__seen` stores every unique `WARNING+` message string from
  shared ROM-cache loggers for the lifetime of the invocation; messages containing variable per-path text grow
  unboundedly over large scans.
- **Archive I/O during argument parsing:** `ArchivePath.convert()` opens containers via `get_node()` during Click
  parameter parsing (before progress spinners start), which can stall briefly on large solid archives.

## Future Improvements

- **Typed context state object:** replace string-keyed `ctx.meta[...]` entries (`CONFIG_KEY`, `OUTPUT_FORMAT_KEY`,
  `STATUS_KEY`, `PROGRESS_KEY`, `EXECUTOR_KEY`, `LOG_THRESHOLDS_KEY`) with a single slotted dataclass on `ctx.obj`.
- **Consistent bootstrap exit codes:** map bootstrap `ConfigError` failures in `cb()` to `ExitStatus.BAD_CONFIGURATION`
  (`14`) instead of Click's `UsageError` (`2`).
- **Hardened teardown and stderr error handling:** wrap `pool.shutdown()` in `try`/`finally` so `listener.stop()` and
  `log_queue.close()` always run, align `initialize_worker()` call order with `cb()`, and guard `StatusReport.finish()`
  against `OSError` on closed stderr.
- **Split `util.py` by layer:** separate Layer 3 output/UX utilities from Layer 4 command option decorators and worker
  management.
- **Shell completion installation docs:** `FormatIDType` already implements `shell_complete()`; documenting shell
  completion setup would simplify enabling tab-completion.

## Additional Resources

- [doc/user/cli/README.md](../user/cli/README.md): user-facing CLI guide covering global options, output formats,
  status/progress behavior, and command reference.
- [doc/user/CONFIG.md](../user/CONFIG.md): configuration file discovery, precedence, and schema (including `cli` and
  `concurrency` sections).
- [doc/designs/plugin-api.md](plugin-api.md): baseline design for the plugin system loaded during CLI bootstrap.
- [packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md](../../packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md):
  normative rules for terminal output, progress bars, `NO_COLOR`, and the redraw-thread reservation exemption.
- [OSC 7501 Proposal](https://control-codes.page/proposals/osc-7501/): specification of the terminal program status
  report escape sequences used by `_status.py`.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This section documents the baseline implementation of an existing subsystem. No source code changes are proposed by this
document; `doc/designs/cli-base.md` is covered by the existing `doc/**.md` `CC-BY-SA-4.0` annotation in `REUSE.toml`.

### Existing Implementation Inventory

#### 1. Package Definition and Entry Point

- **`packages/frit-frontend-cli/pyproject.toml`**: defines the `frit-frontend-cli` distribution, `frit` console script
  entry point (`frit.frontend.cli.__main__:main`), Python `>=3.15` constraint, exact-pinned `frit-*` dependencies, UI
  dependencies (`osc7501`, `pyyaml`, `rich`, `rich-click`, `tomli-w`), and optional extras (`all`, `mcp`, `native`,
  `remote`, `mount`).
- **`packages/frit-frontend-cli/frit/frontend/cli/__init__.py`**: package docstring and empty `__all__`.
- **`packages/frit-frontend-cli/frit/frontend/cli/__main__.py`**: `main()` entry point calling `raise_open_file_limit()`
  and `core.CLI()`.

#### 2. Root Group, Lazy Dispatch, and Built-In Commands

- **`packages/frit-frontend-cli/frit/frontend/cli/_group.py`**: `Group(click.RichGroup)` implementing `lazy_commands`,
  `list_commands()`, `parse_args()`, `get_command()`, and cached `_lazy_load()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/core.py`**: `_RootGroup`, `_CONFIG_FREE_COMMANDS`,
  `_uses_loaded_config()`, `_load_config()`, `_log_file_error()`, `cb()`, and the `CLI` root group with global options
  and lazy subcommand registry.
- **`packages/frit-frontend-cli/frit/frontend/cli/_help.py`**: `hide_help_option()` and `HelpCommand(click.RichCommand)`.
- **`packages/frit-frontend-cli/frit/frontend/cli/version.py`**: `version` command emitting `frit {VERSION}` via
  `emit_output()`.

#### 3. Output Rendering, Terminal Status, and Progress

- **`packages/frit-frontend-cli/frit/frontend/cli/util.py`**: context-key constants (`OUTPUT_FORMAT_KEY`,
  `LOG_THRESHOLDS_KEY`, `NO_FORMATS`, `CONFIG_KEY`, `CONFIG_FILE_KEY`, `PROGRESS_KEY`, `EXECUTOR_KEY`), `ExitStatus`,
  `OutputFormat`, `get_output_format()`, `emit_output()`, `_emit_human_output()`, `_format_size()`,
  `_emit_structured_output()`, `_emit_shell_output()`, `dump_yaml()`, `log_message()`, `processing_status()`,
  `progress_option()`, `show_progress()`, `make_progress()`, `copy_progress()`, `get_config()`, `get_executor()`,
  `new_output()`, `publish_new_output()`, `parse_flags()`, `exclude_formats_option()`, `match_hashes_option()`,
  `warn_match_hashes()`, `raw_fallback_option()`, and `autopatch_option()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/_status.py`**: `STATUS_KEY`, `StatusReport`, `get_status()`,
  `start_status()`, and `awaiting_input()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/_progress.py`**: `ReportingProgress`, `UnitCountColumn`, and
  `GroupedProgress`.

#### 4. Shared Command Helpers and Frontend-Common Worker Support

- **`packages/frit-frontend-cli/frit/frontend/cli/format_id.py`**: `FormatRegistry` protocol, `format_ids()`,
  `resolve_format_id()`, and `FormatIDType`.
- **`packages/frit-frontend-cli/frit/frontend/cli/_paths.py`**: `split_container_path()`, `ArchivePath`,
  `patch_input()`, `output_stem()`, and `open_raw_input()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/_report.py`**: `REPORT_FORMATS`, `REPORT_FORMAT_OPTION`, `Row`,
  `_ScanDisplay`, `_scan_progress()`, `_FormatChooser`, `scan_display()`, `run_scan()`, `report_output()`, and
  `write_report()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/_verify.py`**: `run_verification()` and step progress helper
  `_progress()`.
- **`packages/frit-frontend-common/frit/frontend/_common/workers.py`**: `apply_core_settings()`, `ForwardHandler`,
  `send_logs_to_queue()`, and `initialize_worker()`.

#### 5. Test Suite Coverage

- **`tests/frontend/cli/test___main__.py`**: entry point and `raise_open_file_limit()` invocation.
- **`tests/frontend/cli/test__group.py`**: lazy command listing, caching, and non-command error handling.
- **`tests/frontend/cli/test_core.py`**: global options, output formats (including `frit version` and `NO_COLOR`
  terminal highlighting), config-free bypass (including broken config with `version`), MCP bypass, logging setup, and
  plugin loading.
- **`tests/frontend/cli/test__help.py`**: `frit help` traversal, `--help` hiding, and usage errors.
- **`tests/frontend/cli/test_version.py`**: default `version` command invocation.
- **`tests/frontend/cli/test_util.py`**: output formats, size formatting, logging diagnostics, progress options, worker
  executor lifecycle, atomic outputs, and shared option decorators.
- **`tests/frontend/cli/test__status.py`**: OSC 7501 `StatusReport` lifecycle, `waiting()` nesting, and exception
  mapping.
- **`tests/frontend/cli/test__progress.py`**: `ReportingProgress`, `UnitCountColumn`, and `GroupedProgress`.
- **`tests/frontend/cli/test_format_id.py`**: `FormatIDType` conversion, case-insensitivity, and shell completion.
- **`tests/frontend/cli/test__paths.py`**: `ArchivePath.convert()` validation and CLI integration tests for
  archive-member paths (`rom`, `container`, `patch` commands).
- **`tests/frontend/cli/test__report.py`**: tied-format interactive selection (`test_run_scan_tied`) and scan status
  pause/restart (`test_scan_progress_pauses_and_restarts_status`); `report_output()` and `write_report()` are exercised
  through command tests (`test_report.py` under `rom/`, `dat/`, `ra/`, `lr/`).
- **`tests/frontend/_common/test_workers.py`**: `apply_core_settings()`, `ForwardHandler` deduplication,
  `send_logs_to_queue()`, and `initialize_worker()`.
- Note: `_verify.py` has no dedicated unit test module and is exercised indirectly by `rom verify` and
  `container verify` tests.

#### 6. Documentation

- **`doc/designs/cli-base.md`**: this baseline design document.
- **`doc/user/cli/README.md`**: user-facing CLI guide covering global options, output formats, status/progress behavior,
  and command overview.
- **`packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`**: terminal output, progress bar, `NO_COLOR`, and
  redraw-thread exemption rules.

### Verification Plan

Run the targeted CLI base and worker test suite from the repository root:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/frontend/cli/test___main__.py \
  tests/frontend/cli/test__group.py \
  tests/frontend/cli/test_core.py \
  tests/frontend/cli/test__help.py \
  tests/frontend/cli/test_version.py \
  tests/frontend/cli/test_util.py \
  tests/frontend/cli/test__status.py \
  tests/frontend/cli/test__progress.py \
  tests/frontend/cli/test_format_id.py \
  tests/frontend/cli/test__paths.py \
  tests/frontend/cli/test__report.py \
  tests/frontend/_common/test_workers.py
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
