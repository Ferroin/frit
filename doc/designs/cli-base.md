# FRIT Command-Line Interface Base Framework

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

`frit.frontend.cli` is the command-line frontend for FRIT (Ferroin's ROM Indexing Tool), packaged as the independently
publishable `frit-frontend-cli` distribution. It exposes FRIT's ROM, container, patch, DAT, database, cache,
configuration, management, and diagnostic capabilities through the `frit` console script and `python -m
frit.frontend.cli`.

This document is a baseline design document for the core CLI framework and the built-in `help` and `version` commands.
It records the problem the CLI framework solves, its invariants, its architecture across four layers, the trade-offs
behind the current design, and the code inventory that implements it:

- **Entry point and lazy command tree (`__main__.py`, `_group.py`, `core.py`):** process initialization, `Group` lazy
  subcommand loading, conditional `mcp` command registration, pre-callback command-path classification, global option
  handling, configuration and plugin bootstrap, and logging setup.
- **Built-in `help` and `version` commands (`_help.py`, `version.py`):** `frit help [COMMAND...]` traversal, hiding
  `--help` from rendered help output while preserving it as an option, terminal color handling, and `frit version`.
- **Output, terminal UX, and exit contract (`util.py`, `_status.py`, `_progress.py`):** multi-format stdout rendering
  (`human`, `yaml`, `json`, `json-terse`, `shell`), `ExitStatus` codes, transient stderr status spinners, Rich progress
  displays, OSC 7501 terminal status reporting, and `NO_COLOR` / TTY rules.
- **Shared command infrastructure (`util.py`, `format_id.py`, `_paths.py`, `_report.py`, `_verify.py`, and
  `frit.frontend._common.workers`):** deferred format-ID parameter resolution, archive-member path parsing, reusable
  option decorators, atomic file output publishing, lazy worker process pools with log forwarding, and shared scan and
  verification helpers.

Feature-specific command groups (`config`, `features`, `plugins`, `rom`, `container`, `patch`, `dat`, `db`, `lr`, `ra`,
`cache`, `manage`, and `mcp`) are covered in their own design documents.

## Glossary

- **Active configuration (`Config`):** the `frit.config.Config` instance loaded for the current CLI invocation, with
  applicable global CLI overrides (`--log-file`, `--log-level`, `--units`) merged in and stored in
  `click.Context.meta[CONFIG_KEY]`.
- **Archive-member path:** a CLI path referencing a file or directory inside a container archive using either a path
  separator (`archive.zip/dir/file.nes`) or the libretro `#` separator (`archive.zip#dir/file.nes`).
- **Config-free command:** a command path (such as `help`, `version`, `hash *`, `config check`, `config set`,
  `config setup`, or `config get --raw`/`--default`) for which `_RootGroup` suppresses loading the user's configuration
  file so the command still runs when the configuration file is missing or invalid.
- **Lazy command:** a subcommand registered in `Group.lazy_commands` as an import-path string
  (`'module.path.object'`) that is imported and cached only when resolved via `Group.get_command()`.
- **OSC 7501:** a terminal escape sequence protocol for reporting application lifecycle state (`working`, `progress`,
  `blocked`, `done`, `idle`, `error`) to terminals that support it; unsupported terminals ignore the sequences.
- **Output format (`OutputFormat`):** the global `--output-format` setting controlling stdout serialization: `human`,
  `yaml`, `json`, `json-terse`, or `shell`.
- **Quiet invocation:** an invocation whose command path or flags (`help`, `--help`, `version`, `rom fs cat`,
  `container cat`, or `--quiet`) suppress transient stderr status spinners and OSC 7501 status reports.
- **Worker process pool:** the lazily created `concurrent.futures.ProcessPoolExecutor` stored on the root
  `click.Context.meta[EXECUTOR_KEY]` and shut down on root context close.

## The Problem

A CLI wrapping a multi-subsystem library with dozens of format plugins, optional native extensions, and both interactive
and scripted callers faces five concrete problems:

1. **Startup latency and optional dependencies:** importing all 15+ top-level command groups and their format plugins on
   every `frit` invocation slows simple commands like `frit version` or `frit help` and can fail if an optional frontend
   (`frit-frontend-mcp`) is not installed.
2. **Configuration bootstrap ordering and recovery:** global options (`--config-file`, `--log-file`, `--log-level`,
   `--units`) must merge with the configuration file before plugins load, and plugins must load before subcommand
   parameters (such as `--format`) validate format IDs. At the same time, diagnostic and recovery commands (`help`,
   `version`, `config check`, `config set`, `config setup`) must still work when the user's configuration file is broken.
3. **Dual human and scripted consumption:** interactive users want readable trees with human-scaled byte units, syntax
   highlighting, spinners, progress bars, and terminal job-status indicators, while shell scripts and automation need
   strict, parseable stdout (`yaml`, `json`, `json-terse`, `shell`) uncontaminated by status output or ANSI escapes,
   along with distinct exit codes.
4. **Cross-cutting command mechanics:** many subcommands need the same archive-member path validation, case-insensitive
   format ID parsing, format exclusion lists, atomic file publishing, multi-process worker pools with log forwarding,
   directory scan progress, and verification reporting. Reimplementing these per command would cause inconsistent
   behavior and subtle bugs (especially on Windows).
5. **Non-intrusive help and terminal etiquette:** Click's default `--help` listing clutters every command's option table,
   progress bars must not mix with stdout or corrupt redirected stderr, and terminal styling must respect `isatty()` and
   `NO_COLOR`.

## Goals

- **Fast startup via lazy command loading:** import top-level and nested subcommand modules only when invoked or
  inspected, and conditionally expose `mcp` only when `frit.frontend.mcp` is discoverable.
- **Deterministic bootstrap pipeline:** classify each invocation before running the root callback so config-free
  commands skip config loading, `frit mcp` delegates completely to the MCP CLI, logging initializes before plugin
  loading, and plugins load before subcommand parameters are converted.
- **Clean stdout/stderr separation and multi-format output:** emit command results exclusively to stdout in the selected
  `OutputFormat`, and emit logs, errors, prompts, transient spinners, progress bars, and OSC 7501 reports exclusively to
  stderr.
- **Terminal-aware styling and progress:** enable Rich color, syntax highlighting, spinners, progress bars, and OSC 7501
  only when the target stream is a TTY and `NO_COLOR` is unset/empty, while allowing explicit `--progress/--no-progress`
  overrides.
- **Consistent shared CLI primitives:** provide reusable, well-tested building blocks for exit statuses, deferred format
  ID resolution, archive-member paths, atomic output publishing, worker pools with log forwarding, directory scan
  displays, and verification output.
- **Consistent help discovery:** support both `frit help [COMMAND...]` and `--help` on any command, run `frit help` when
  `frit` is invoked with no arguments, and hide `--help` from rendered option lists without disabling it.

## Non-Goals

- **Implementing domain command logic:** ROM inspection, container manipulation, patching, DAT matching, managed
  databases, cache management, configuration editing, and collection management are owned by their respective modules
  and design documents.
- **Stable human-format parsing:** `OutputFormat.HUMAN` output layout and wording may change across FRIT versions;
  scripts must use `yaml`, `json`, `json-terse`, or `shell`.
- **CLI command plugins:** third-party plugins add formats and databases through `frit.core.plugin`, not new CLI
  subcommands.
- **Managing the MCP server's own options or logging:** when `frit mcp` is invoked, `_RootGroup` bypasses the CLI
  callback and delegates argument parsing, configuration, and logging to `frit.frontend.mcp.cli.main`.

## Open Questions

None. This document captures the accepted baseline design of the existing `frit.frontend.cli` base framework.

## Critical User Journeys (CUJs)

### CUJ 1: Discovering commands and reading help

1. A user runs `frit` with no arguments (or `frit help`).
2. `_RootGroup.parse_args()` substitutes `['help']`, disables color if stdout is not a TTY or `NO_COLOR` is set, and
   hides `--help` from rendered output.
3. `_RootGroup.resolve_command()` classifies the invocation as quiet and config-free, so no configuration file is loaded
   and no OSC 7501 status or spinner is started.
4. `HelpCommand` walks from the root context (resolving any nested group names such as `frit help rom info`), prints the
   rich-click formatted help to stdout, and exits with `ExitStatus.SUCCESS` (`0`).

### CUJ 2: Running a scripted command with structured output

1. A script runs `frit --output-format json rom info game.nes` with stdout piped.
2. `_RootGroup.resolve_command()` resolves `('rom', 'info')` as a normal command requiring configuration. Because
   `--output-format` is not `human`, no OSC 7501 status is started.
3. `cb()` loads the configuration file, merges global CLI overrides, applies core settings (`apply_core_settings()`),
   configures logging (default `NONE`), and loads plugin modules without showing a spinner.
4. The subcommand validates `--format` (if given) through `FormatIDType` against the now-loaded registries and passes
   its result dictionary to `emit_output()`, which writes plain indented JSON to stdout without ANSI escapes.

### CUJ 3: Running an interactive command with progress, status, and errors

1. A user runs `frit rom report /path/to/roms` in a color terminal with `NO_COLOR` unset.
2. `_RootGroup.resolve_command()` starts an OSC 7501 `StatusReport` titled `frit rom report` on stderr.
3. `cb()` loads config and plugins while showing a `Loading plugins` Rich spinner on stderr.
4. `run_scan()` displays a full-width `ReportingProgress` bar on stderr (with elapsed and remaining time) and forwards
   overall percentage updates to OSC 7501. If tied formats require user input, `_FormatChooser` pauses the progress bar,
   marks OSC 7501 `blocked(kind='question')`, prompts on stderr, and resumes.
5. Worker processes created by `get_executor()` forward log records through a `QueueListener` + `ForwardHandler`,
   deduplicating shared ROM-cache warnings. When `invoke()` completes or catches an exception, `StatusReport.finish()`
   emits `done`, `idle` (on `KeyboardInterrupt` / `click.Abort`), or `error`, and `root.call_on_close()` shuts down the
   worker pool cleanly.

### CUJ 4: Checking version or recovering from a broken configuration file

1. A user with a syntax error in their `config.yaml` runs `frit version` or `frit config check`.
2. `_RootGroup.resolve_command()` matches the command path in `_CONFIG_FREE_COMMANDS` and sets
   `_CONFIG_INVOCATION_KEY = False`.
3. `cb()` skips `_load_config()` and plugin loading, allowing `version` to emit `frit <VERSION>` (in any
   `--output-format`) and `config check` to diagnose the broken file directly.

## Technical Plan (Architecture)

### High-Level System Architecture

```text
frit CLI entry point (frit.frontend.cli.__main__:main)
  │  1. raise_open_file_limit()
  │  2. invoke core.CLI (_RootGroup)
  ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Layer 1: Root Group, Lazy Dispatch & Bootstrap (core.py, _group.py)     │
│  - _RootGroup.parse_args(): default ['help'], NO_COLOR / TTY help cfg   │
│  - _RootGroup.resolve_command(): pre-walk command path, set ctx.meta    │
│    (_MCP_INVOCATION_KEY, _QUIET_INVOCATION_KEY, _CONFIG_INVOCATION_KEY) │
│    and start OSC 7501 StatusReport                                      │
│  - cb(): load Config, merge CLI overrides, apply_core_settings(),       │
│    configure RichHandler + FileHandler logging, load_plugin_modules()   │
│  - Group._lazy_load(): cached importlib dispatch for subcommands        │
└───────────────┬─────────────────────────────┬───────────────────────────┘
                │                             │
                ▼                             ▼
┌───────────────────────────────┐ ┌───────────────────────────────────────┐
│ Layer 2: Built-In Commands    │ │ Layer 3: Output, UX & Status          │
│  - HelpCommand (_help.py)     │ │  - OutputFormat / emit_output()       │
│  - version (version.py)       │ │  - ExitStatus (0..15)                 │
│  - lazy subcommands (15)      │ │  - StatusReport / OSC 7501 (_status)  │
└───────────────────────────────┘ │  - ReportingProgress / GroupedProgress│
                                  │    / make_progress() (_progress, util)│
                                  │  - processing_status() + autopatch    │
                                  └───────────────────┬───────────────────┘
                                                      │
                                                      ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Layer 4: Shared Command Infrastructure                                  │
│  - FormatIDType / resolve_format_id() (format_id.py)                    │
│  - ArchivePath / split_container_path() / open_raw_input() (_paths.py)  │
│  - new_output() / publish_new_output() (util.py -> frit.core.util)      │
│  - get_executor() (util.py -> frit.frontend._common.workers)            │
│  - Option decorators: progress, exclude_formats, match_hashes,          │
│    raw_fallback, autopatch, parse_flags (util.py)                       │
│  - Scan/report & verify helpers (_report.py, _verify.py)                │
└─────────────────────────────────────────────────────────────────────────┘
```

### Layer 1: Entry Point, Lazy Command Tree, and Bootstrap

#### Entry Point (`frit.frontend.cli.__main__`)

The `frit` console script in `packages/frit-frontend-cli/pyproject.toml` points to `frit.frontend.cli.__main__:main`.
`main()` performs two steps:

1. Calls `frit.core.util.raise_open_file_limit()` so commands that open many archive members or companion files do not
   hit low default OS file-descriptor soft limits.
2. Invokes `core.CLI()`, returning Click's result.

`__main__.py` uses Python 3.15 lazy imports (`lazy from ...`) for `raise_open_file_limit` and `core`, keeping import
overhead minimal.

#### Lazy Command Group (`Group` in `_group.py`)

All command groups in `frit.frontend.cli` inherit from `Group(click.RichGroup)`.

- **Lazy loading:** `Group` stores a `frozendict` mapping subcommand names to `'module.path.attr'` strings in
  `__lazy_commands` (exposed read-only via `lazy_commands`). `list_commands()` returns eager commands followed by sorted
  lazy command names without importing lazy modules. `get_command()` delegates lazy names to `@functools.cache`
  `_lazy_load()`, which imports the module, fetches the attribute, and validates that it is a `click.Command` (raising
  `ValueError` otherwise).
- **Context wrapping:** `Group.__init__` wraps `callback` with `@click.pass_context` and `@functools.wraps(callback)`
  and sets `add_help_option=True`, `no_args_is_help=False`, and `short_help` defaulting to the first line of `help`.
- **Hiding `--help`:** `parse_args()` calls `hide_help_option(self, ctx)` before Click parses arguments, and
  `get_command()` calls `hide_help_option(command, ctx)` on every resolved subcommand.

#### Root Group (`_RootGroup` and `CLI` in `core.py`)

`CLI` is the singleton `_RootGroup` instance named `'frit'`. It registers `HelpCommand()` eagerly via
`CLI.add_command()` and registers 14–15 top-level commands lazily: `cache`, `config`, `container`, `dat`, `db`,
`features`, `hash`, `lr`, `manage`, `patch`, `plugins`, `ra`, `rom`, `version`, plus `mcp`
(`frit.frontend.mcp.cli.main`) only when `importlib.util.find_spec('frit.frontend.mcp') is not None`.

`_RootGroup` overrides three `RichGroup` hooks to control execution before and after the root callback:

1. **`parse_args(ctx, args)`:** replaces an empty argument list with `['help']`. If `ctx` is a `click.RichContext` and
   stdout is missing, not a TTY, or `NO_COLOR` is non-empty, replaces `ctx.help_config` with `color_system=None`.
2. **`_generate_rich_help_config()`:** configures rich-click's post-context error formatting (used when errors are
   rendered after the command context closes) using stderr's `isatty()` and `NO_COLOR`.
3. **`resolve_command(ctx, args)`:** runs after global options are parsed and before `cb()` executes. It calls
   `_resolve_path()` to walk through nested `Group` instances (handling `--` option terminators) and records three flags
   in `ctx.meta`:
   - `_MCP_INVOCATION_KEY`: `True` when invoking the lazy `mcp` command.
   - `_QUIET_INVOCATION_KEY`: `True` when `help` or `--help` appears in the command path or option args (before `--`),
     when the path is `('version',)`, `('rom', 'fs', 'cat')`, or `('container', 'cat')`, or when `--quiet` appears in
     option args.
   - `_CONFIG_INVOCATION_KEY`: `True` only when a concrete leaf command will actually run (`not (help_requested or leaf
     is None or isinstance(leaf, click.Group))`) and `_uses_loaded_config(path, option_args)` returns `True`.
     `_uses_loaded_config()` returns `False` for `_CONFIG_FREE_COMMANDS` (`config check`, `config set`, `config setup`,
     `version`), any `hash` subcommand, and `config get` with `--raw` or `--default`.
   - If a concrete command will run, is not quiet, is not `mcp`, and `--output-format` is `human`, `resolve_command()`
     calls `start_status(ctx, ' '.join(('frit', *map(str, path))))` to start an OSC 7501 status report.
4. **`invoke(ctx)`:** wraps `super().invoke(ctx)` in a `try`/`except BaseException` block so `status.finish(exc)` or
   `status.finish(None)` always runs when the command ends.

#### Global Options and Root Callback (`cb()` in `core.py`)

`CLI` defines five global options (parsed before the subcommand name):

| Option | Type | Default | Role |
| --- | --- | --- | --- |
| `--config-file`, `-c` | Existing file `Path` | `None` | Explicit config file path (overrides search) |
| `--log-file` | Writable file `Path` | `None` | File destination for log messages |
| `--log-level`, `-l` | Choice (`DEBUG`..`CRITICAL`, `NONE`, case-insensitive) | `NONE` | Minimum log level |
| `--units` | `SizeUnit` choice | `iec` | Size display units in human output |
| `--output-format` | `OutputFormat` choice (case-insensitive) | `human` | Stdout serialization format |

`cb()` executes in four phases:

1. **MCP bypass:** returns immediately if `_MCP_INVOCATION_KEY` is set.
2. **Configuration load and override merge:** stores `OUTPUT_FORMAT_KEY` and `CONFIG_FILE_KEY` in `ctx.meta`. If
   `_CONFIG_INVOCATION_KEY` is set, calls `_load_config()` (wrapping `ConfigError` as `click.BadParameter` attributed to
   `--config-file`). Uses `ctx.get_parameter_source()` to apply CLI values only when explicitly provided, falling back
   to `config.logging.file`, `config.logging.level`, and `config.cli.units`. Calls `apply_core_settings(config)` to set
   process-wide `frit.core` limits (SQLite journal settings, `concurrency.reader_threads`, `max_expanded_size`,
   `file_check_seconds`, `verify_container_hashes`, and temp-file settings). Stores the merged `Config` in
   `ctx.meta[CONFIG_KEY]` with `logging.file` converted to `.absolute()` so `frit config dump` does not produce relative
   paths tied to the wrong base directory.
3. **Logging configuration:** sets `ctx.meta[LOG_THRESHOLDS_KEY]` to `None` when `log_level == 'NONE'`, or to
   `(threshold, logging.ERROR if log_file is not None else threshold)`. When enabled, configures `logging.config.dictConfig()`
   with a `rich.logging.RichHandler` targeting `Console(stderr=True)` and, if `log_file` is set, creates missing parent
   directories (`mkdir(parents=True, exist_ok=True)`) and adds a `logging.FileHandler` using the `basic` formatter. If
   `log_file` is set and `log_level` is `CRITICAL` (`50`), `root_level` is lowered to `ERROR` so the console handler
   still receives `ERROR` messages while the file handler filters to `CRITICAL`. Directory creation or file open errors
   are reported as `click.BadParameter` attributed to either `'logging.file' in the configuration file` or `'--log-file'`.
4. **Plugin loading:** returns early if `config is None` or `ctx.invoked_subcommand == 'plugins'` (the `plugins` command
   manages its own isolated inspection). Otherwise calls `load_plugin_modules(ctx.meta[CONFIG_KEY])` inside
   `processing_status('Loading plugins', quiet=...)`, translating `ConfigError` into `click.UsageError`.

### Layer 2: Built-In `help` and `version` Commands

#### `help` Command (`_help.py`)

`HelpCommand(click.RichCommand)` implements `frit help [COMMAND...]`:

- Starts at `target_ctx = ctx.find_root()` so rendered usage strings begin with `frit` rather than `frit help`.
- Iterates through positional `command` names. If the current `target` is not a `click.Group`, raises
  `click.UsageError(f'{target_ctx.command_path} has no subcommand {name!r}.')`. If `target.get_command(target_ctx, name)`
  returns `None`, raises `click.UsageError(f'No such command {name!r}.')`. Otherwise constructs a child context via
  `subcommand.context_class(...)` and descends.
- Calls `hide_help_option(target, target_ctx)`, writes `target_ctx.get_help()` to stdout via `click.echo()`, and exits
  with `ExitStatus.SUCCESS`.

`hide_help_option(command, ctx)` looks up `command.get_help_option(ctx)` and sets `option.hidden = True`. Because Click
still registers the parameter, `--help` remains functional on the command line while staying out of rendered option
tables.

#### `version` Command (`version.py`)

`version` is a Click command that lazily imports `frit.core.version.VERSION` and `emit_output`, and calls
`emit_output(f'frit {VERSION}')`. Because `('version',)` is in `_CONFIG_FREE_COMMANDS` and `_QUIET_INVOCATION_KEY`, it
runs without loading config or plugins, emits no status reports, and honors `--output-format` (plain text in `human` and
`shell`, quoted YAML string in `yaml`, JSON string in `json` and `json-terse`).

### Layer 3: Output Rendering, Exit Statuses, and Terminal UX

#### Output Formats (`OutputFormat` and `emit_output()` in `util.py`)

`emit_output(data)` dispatches on `get_output_format()` (defaulting to `OutputFormat.HUMAN` when invoked outside the
root group):

- **`human` (`_emit_human_output`):** prints non-collection scalars directly with `click.echo()`. Renders `dict`,
  `list`, and `tuple` values as a Rich `Tree` (rooted at `'Results'`, or `'{}'` / `'[]'` when empty). Mapping keys and
  nested sequence indices are styled in `cyan`; non-printable or empty strings are escaped with `repr()`. Integer values
  whose key is `'size'`, `'length'`, `'freed'`, or ends with `'_size'` or `'_bytes'` are formatted with `_format_size()`
  using `get_config().cli.units` (rounding to one decimal digit in integer arithmetic to preserve precision above exact
  float limits), except inside `'header'` and `'headers'` subtrees where raw integer values are preserved. Color is
  disabled when stdout is not a TTY or `NO_COLOR` is non-empty. When stdout is not a TTY, `console.width` is set to the
  tree's measured maximum width so long paths are not wrapped.
- **`yaml`:** emits strict YAML via `yaml.dump(..., default_flow_style=False, explicit_start=True, explicit_end=True,
  sort_keys=False, width=float('inf'))`, quoting top-level strings with `default_style="'"`.
- **`json` / `json-terse`:** emits `json.dumps(data, indent=2) + '\n'` or `json.dumps(data, separators=(',', ':')) +
  '\n'`.
- **Syntax highlighting (`_emit_structured_output`):** `yaml`, `json`, and `json-terse` pass through Rich's `Syntax`
  with theme `'ansi_dark'` only when stdout is a TTY and `Console(file=stdout)` has a non-`None` `color_system` and
  `no_color` is `False`; otherwise plain text is written with `click.echo(output, nl=False)`.
- **`shell` (`_emit_shell_output`):** if `data` is a `str` or a sequence of `str` items, prints one unquoted string per
  line with embedded `\r` and `\n` escaped as `\\r` and `\\n`. For other structured data, `_shell_leaves()` flattens
  nested dicts and sequences into `<js-path>: <json-value>` lines (using dot notation for `[a-zA-Z_$][a-zA-Z0-9_$]*` keys
  and `["..."]` bracket notation otherwise; empty containers emit no lines).

#### Logging Diagnostics (`log_message()` in `util.py`)

`log_message(log, level, msg)` ensures command errors (`level >= logging.ERROR`) are always visible on stderr even when
logging is disabled (`NONE`) or set to `CRITICAL`: if no Click context or `LOG_THRESHOLDS_KEY` is present, it delegates
to `log.log()`; if `level >= logging.ERROR` and either logging is disabled, `level < console_threshold`, or the logger
is disabled for `level`, it writes directly via `click.echo(msg, err=True)`; for lower levels it returns early when
logging is disabled or below the overall threshold.

#### Exit Status Taxonomy (`ExitStatus` in `util.py`)

`ExitStatus` is a `@unique IntEnum` defining 16 process exit codes:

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

#### OSC 7501 Terminal Status Reporting (`_status.py`)

`StatusReport` wraps an `osc7501.working(app='frit', title=title)` job and synchronizes all state transitions with a
`threading.Lock`:

- `start_status(ctx, title)` creates and stores a `StatusReport` at `ctx.meta[STATUS_KEY]` only when `sys.stderr` is
  attached to a TTY.
- `progress(percent)` records the latest percentage (`0..100` or `None`) and forwards it to `self.__job.update()`,
  deferring emission while any `waiting()` context is active so blocked prompts are not overwritten by progress updates.
- `waiting(kind)` (exposed to commands via `awaiting_input(secret=...)`) increments a nesting counter and emits
  `blocked(kind='auth' | 'question', progress=...)`; on exit, when the counter returns to zero, it restores
  `update(progress=...)`.
- `finish(exc)` maps `None`, Click exit code `0`, or `SystemExit(0 | None)` to `done()`; `KeyboardInterrupt` or
  `click.Abort` to `idle()`; and all other exceptions to `error(msg=...)` (passing `exc.format_message()` for
  `click.ClickException`).

#### Transient Spinners and Progress Displays (`util.py`, `_progress.py`)

- **`processing_status(message, *, quiet=False)`:** yields `None` unless `not quiet`, output format is `human`, and
  `sys.stderr` is a TTY. Otherwise opens a Rich `console.status(message)` spinner on stderr (respecting `NO_COLOR`) and
  registers a `frit.core.file.patch.observe_patching()` hook that temporarily updates the spinner title to
  `'Detecting automatic patches'` or `'Applying Patch'` during softpatching.
- **`progress_option()` and `show_progress(stream)`:** adds `--progress/--no-progress` (`default=None`,
  `expose_value=False`, stored in `ctx.meta[PROGRESS_KEY]`). `show_progress()` returns `False` for non-`human` output or
  `stream is None`; otherwise returns `stream.isatty()` when unset or the explicit boolean override.
- **`make_progress(stream, counter, *columns, groups=None, redirect_stderr=False)`:** constructs either a
  `ReportingProgress` or `GroupedProgress` (both in `_progress.py`) with `expand=True`, `TextColumn`, full-width
  `BarColumn(bar_width=None)`, `counter`, extra columns, `TimeElapsedColumn()`, and `TimeRemainingColumn()`. Uses
  `force_terminal=True` so `--progress` renders even on redirected streams, while setting `color_system=None` when
  `stream` is not a TTY. Redirects stderr above the progress display when `redirect_stderr` is set or `stream` is a TTY
  `sys.stderr`.
  - **Thread-reservation exemption:** Rich starts a background refresh thread (`refresh_per_second=4`) so elapsed and
    remaining times advance between updates. Because this thread performs only terminal redrawing and no data
    processing, it is deliberately not reserved with `frit.core.threads.reserve_threads()`. `ReportingProgress` reports
    overall percentage to `StatusReport` only from `refresh()` and `advance()` (never from Rich's redraw thread) and
    clears progress in `stop()`.
  - **`UnitCountColumn`:** renders `DownloadColumn` for tasks with `unit='bytes'` and `MofNCompleteColumn` otherwise.
  - **`GroupedProgress`:** sorts rendered task rows by their `group` field order (then `task.id`) so multi-stage
    commands (such as `frit manage` or `frit db update`) keep task rows visually stable.
- **`copy_progress(description, total)`:** lazily evaluates `total()` only after the progress bar is shown, avoiding
  size-measurement work when progress is disabled.

### Layer 4: Shared Command Infrastructure

#### Deferred Format ID Parameters (`format_id.py`)

Because plugins are loaded inside `cb()` after CLI modules are imported, command parameters cannot hard-code format
choices at import time. `FormatIDType(registry, kind)` takes a zero-argument callable returning a `FormatRegistry`
protocol object (`__iter__`, `aliases`, `normalize_excluded`).

- `choices` computes `format_ids(self._registry())` (sorted union of canonical IDs and aliases) on demand, triggering
  lazy plugin loading for that registry's `PluginKind`.
- `convert()` matches input case-insensitively and returns the registered spelling, or fails with
  `Unknown {kind} format ID: {value!r}`.
- `shell_complete()` filters `choices` case-insensitively by prefix and delegates to `click.Choice`.
- `resolve_format_id(registry, value)` provides the same case-insensitive lookup outside Click parameter conversion.

#### Archive-Member Path Resolution (`_paths.py`)

`ArchivePath(click.Path)` validates both on-disk paths and paths inside container archives:

- `split_container_path(value)` first checks if `Path(value)` exists on disk; otherwise walks `path.parents` looking for
  an existing file (handling `archive.zip/member`), and if none is found scans backwards for `#` whose prefix is an
  existing file (handling `archive.zip#member`). Trailing separators are preserved so directory-only semantics hold.
- `ArchivePath.convert()` handles trailing separators on archive files (`archive.zip/`), verifies `os.R_OK` on the
  container file, rejects `..` path traversal components in the member path, resolves the member via
  `frit.core.file.node.get_node()`, and enforces `file_okay` / `dir_okay` against `ArchiveMemberFile`,
  `ArchiveMemberDirectory`, and `Archive`.
- Companion helpers: `patch_input(path, ctx)` opens archive-stored patches as context-managed `FileObjectInfo` streams;
  `output_stem(name, source)` sanitizes archive member names with `portable_component()` while keeping on-disk stems
  intact; `open_raw_input(path)` opens on-disk files with `open_shared()` or archive members via `ArchiveMemberFile.open`.

#### Atomic File Output Publishing (`util.py`)

`new_output(path)` and `publish_new_output(temporary, path)` wrap `frit.core.util.new_output()` and
`frit.core.util.publish_new_output()`. `new_output()` checks `os.path.lexists(path)` up front, writes to a sibling
temporary file, and translates publication `FileExistsError` / `OSError` into `click.ClickException` while letting
caller-block `OSError` propagate unchanged so commands can report read or processing failures accurately.

#### Worker Process Pool and Log Forwarding (`util.py` and `frit.frontend._common.workers`)

`get_executor()` lazily creates a `ProcessPoolExecutor` stored on `ctx.find_root().meta[EXECUTOR_KEY]`, synchronized by
`_EXECUTOR_LOCK`:

- Returns `None` outside a Click context or when `config.concurrency.worker_processes == 0` (forcing in-process work).
- Creates a `multiprocessing` `Queue` and starts a `logging.handlers.QueueListener` backed by
  `frit.frontend._common.workers.ForwardHandler` (which forwards worker log records to the matching logger in the parent
  process and deduplicates repeated `WARNING+` messages from `_SHARED_LOGGERS`: `frit.core.rom.cache` and
  `frit.frontend._common.rom_cache`).
- Initializes each worker with `initialize_worker(config, log_queue, effective_level)`, which installs a `QueueHandler`,
  loads the configured plugin modules, and calls `apply_core_settings(config)`.
- Registers `_shutdown(pool, listener, log_queue)` via `root.call_on_close()` so workers are terminated, pending futures
  cancelled, and the log queue drained and closed when the CLI invocation ends.

#### Reusable Option Decorators and Helpers (`util.py`, `_report.py`, `_verify.py`)

- **`parse_flags(declared, values, kind, *, option='--flags')`:** parses `NAME[=VALUE]` format creation flags against
  declared `CreateFlag` metadata, supporting bare boolean flags, Python base-prefixed integers (`int(raw, 0)`), and
  rejecting unknown or duplicate flags with `click.BadParameter`.
- **`exclude_formats_option(registry, kind, config_default=None)`:** adds `--exclude-<kind>-formats`, defaulting to the
  configured list, accepting `'none'` (exclusively) to clear exclusions, and normalizing IDs through
  `registry().normalize_excluded()`.
- **`match_hashes_option()` and `warn_match_hashes()`:** adds `--match-hashes` delegating to
  `frit.frontend._common.match_hashes.select_match_hashes()` and emits stderr warnings for DATs recording none of the
  selected hashes.
- **`raw_fallback_option(default_help=None)`** and **`autopatch_option()`:** resolve boolean flags against
  `config.raw_fallback` and `config.cli.autopatch`.
- **`_report.py` (`run_scan`, `scan_display`, `report_output`, `write_report`, `REPORT_FORMAT_OPTION`):** provides the
  shared directory-scan progress display (`_ScanDisplay`), interactive tie-breaking prompt (`_FormatChooser`, caching
  choices per tied format tuple and refusing to prompt when non-human or non-TTY), `close_rom_caches()` cleanup, and
  atomic CSV/YAML/JSON report writing.
- **`_verify.py` (`run_verification`):** wraps verification callbacks with a step-based `TaskProgressColumn` progress
  bar, emits a `failed_verification()` report on structural `Exit` codes (`BAD_CONTAINER`, `BAD_ROM`,
  `AUTODETECTION_FAILED`), prints the verification result via `emit_output()`, and exits with `failure_status` when
  `result['passed'] is not True`.

## Alternatives Considered

### Alternative A: Eagerly Importing All Subcommands at Startup

Importing every command group module in `core.py` at module load time would eliminate `Group._lazy_load()` and string
import paths.

- **Rejected:** importing all 15 command groups eagerly pulls in click command trees, shared frontend modules, and
  optional dependencies on every invocation—even `frit version` or `frit help`—increasing startup latency and breaking
  clean optional detection of `frit.frontend.mcp`.

### Alternative B: Loading Configuration Unconditionally in `cb()`

Loading the configuration file in `cb()` for every invocation would avoid `_RootGroup._resolve_path()` and
`_CONFIG_FREE_COMMANDS`.

- **Rejected:** a syntax error or invalid option in `config.yaml` would prevent users from running `frit help`,
  `frit version`, `frit config check`, `frit config set`, or `frit config setup` to diagnose or fix the file.

### Alternative C: Using `click.Choice` Built at Import Time for Format IDs

Validating `--format` and `--exclude-*-formats` with static `click.Choice` lists computed at import time would avoid
`FormatIDType`.

- **Rejected:** third-party and configured plugins are loaded in `cb()` after the CLI module is imported. Static choices
  would either miss plugin-provided format IDs or force eager plugin loading before global options and configuration are
  parsed.

### Alternative D: Writing Status Messages or Progress Bars to Stdout

Rendering spinners, progress bars, or prompts on stdout would avoid stderr redirection logic.

- **Rejected:** mixing status output into stdout breaks pipelines (`frit --output-format json ... | jq`,
  `frit rom fs cat ... > out.bin`). Keeping all diagnostic, prompt, progress, and OSC 7501 output on stderr guarantees
  stdout contains only the command's result.

### Alternative E: Reserving Rich's Refresh Thread Against `concurrency.readers`

Treating Rich's 4 Hz progress-bar redraw thread as a core reader thread under `frit.core.threads.reserve_threads()`
would enforce a single uniform thread-accounting rule with no exceptions.

- **Rejected:** when `concurrency.readers` is set to `1`, reserving the redraw thread would starve actual processing
  work or block progress display entirely. Because the redraw thread performs no data processing and never triggers
  `StatusReport` updates, exempting it is safe and documented in `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`.

## Non-Functional Requirements

- **Startup performance:** invoking `frit version` or `frit help` must not import domain subcommand modules or load
  plugin modules.
- **Stdout purity:** in all non-`human` output formats and in raw-byte commands (`rom fs cat`, `container cat`), stdout
  must contain only the serialized command result with no spinners, progress bars, prompts, or OSC 7501 sequences.
- **Terminal accessibility (`NO_COLOR`):** whenever `NO_COLOR` is set to a non-empty value, rich-click help/error
  output, Rich trees, syntax-highlighted YAML/JSON, and status spinners must disable color output.
- **Thread safety:** `StatusReport` must be safe under concurrent updates from multiple threads; `get_executor()` must
  serialize pool creation with `_EXECUTOR_LOCK`. Single-threaded helpers (`_ScanDisplay`, `_FormatChooser`) document
  their thread-affinity constraints.
- **Cross-platform file safety:** output files must be published atomically via `new_output()` / `publish_new_output()`,
  and raw input reads must use `open_shared()` so Windows handles do not block concurrent renames or deletes.
- **Version lockstep:** `frit-frontend-cli` must declare exact version pins (`==<VERSION>`) on `frit-core`,
  `frit-config`, and `frit-frontend-common`.

## Risks & Mitigations

- **Pre-callback command path parsing drift:** `_RootGroup._resolve_path()` inspects raw `args` before Click parses
  subcommand options. If a subcommand introduces an option taking an argument before a nested subcommand name,
  `_resolve_path()` could stop early at the unknown token.
  - *Mitigation:* FRIT's command hierarchy places group options on the root group (already parsed by Click before
    `resolve_command()`) and leaf options after the full subcommand path; `_resolve_path()` also explicitly strips `--`
    before inspecting subcommand names.
- **Lazy import string typos or circular imports:** because `lazy_commands` maps names to import-path strings, a typo
  would fail only when that command is invoked.
  - *Mitigation:* `tests/frontend/cli/test_core.py` and `tests/frontend/cli/test__group.py` verify command registration,
    resolution, and non-command rejection.
- **Worker pool teardown on abnormal exit:** if a command fails mid-scan, orphaned worker processes or an unclosed
  `QueueListener` could hang process exit.
  - *Mitigation:* `get_executor()` registers `_shutdown()` on `root.call_on_close()`, which calls
    `pool.shutdown(wait=True, cancel_futures=True)`, stops the listener, and closes/joins the log queue.
- **Log-file error attribution ambiguity:** an unwritable log file can come from either `--log-file` or
  `logging.file` in the configuration file.
  - *Mitigation:* `cb()` tracks `log_file_from_config` via `ctx.get_parameter_source()` and passes it to
    `_log_file_error()`, attributing the `click.BadParameter` error accurately to the source that set it.

## Future Improvements

- **Shell completion documentation and scripts:** `FormatIDType` already implements `shell_complete()`, and Click
  provides built-in shell completion hooks; documenting or exposing completion installation helpers could improve
  interactive ergonomics.
- **Typed context state object:** replacing string-keyed `ctx.meta[...]` entries (`CONFIG_KEY`, `OUTPUT_FORMAT_KEY`,
  `STATUS_KEY`, `PROGRESS_KEY`, `EXECUTOR_KEY`, `LOG_THRESHOLDS_KEY`) with a single slotted dataclass stored on
  `ctx.obj` would reduce `cast()` calls and centralize invocation state.

## Additional Resources

- [Using the FRIT CLI](../user/cli/README.md)
- [Configuration Guide](../user/CONFIG.md)
- [FRIT Plugin APIs](plugin-api.md)
- [CLI Directory Rules](../../packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md)
- [OSC 7501 Program Status Reports Proposal](https://control-codes.page/proposals/osc-7501/)

## Detailed Implementation Plan

Because this document bootstraps the baseline design of an existing, implemented subsystem, the plan below records the
exact file inventory and verification suite that realize the design.

### Existing Implementation Inventory

#### 1. Package Definition and Entry Point

- `packages/frit-frontend-cli/pyproject.toml`: defines the `frit-frontend-cli` distribution, `frit` console script entry
  point (`frit.frontend.cli.__main__:main`), runtime dependencies (`frit-config`, `frit-core`, `frit-frontend-common`,
  `osc7501`, `pyyaml`, `rich`, `rich-click`, `tomli-w`), and optional extras (`all`, `mcp`, `native`, `remote`,
  `mount`).
- `packages/frit-frontend-cli/frit/frontend/cli/__init__.py`: package docstring and empty `__all__`.
- `packages/frit-frontend-cli/frit/frontend/cli/__main__.py`: `main()` entry point calling `raise_open_file_limit()` and
  `core.CLI()`.

#### 2. Root Group, Lazy Dispatch, and Built-In Commands

- `packages/frit-frontend-cli/frit/frontend/cli/_group.py`: `Group(click.RichGroup)` implementing `lazy_commands`,
  `list_commands()`, `parse_args()`, `get_command()`, and cached `_lazy_load()`.
- `packages/frit-frontend-cli/frit/frontend/cli/core.py`: `_RootGroup`, `_CONFIG_FREE_COMMANDS`,
  `_uses_loaded_config()`, `_load_config()`, `_log_file_error()`, `cb()`, and the `CLI` root group with global options
  and lazy subcommand registry.
- `packages/frit-frontend-cli/frit/frontend/cli/_help.py`: `hide_help_option()` and `HelpCommand(click.RichCommand)`.
- `packages/frit-frontend-cli/frit/frontend/cli/version.py`: `version` command printing `frit {VERSION}` via
  `emit_output()`.

#### 3. Output Rendering, Terminal Status, and Progress

- `packages/frit-frontend-cli/frit/frontend/cli/util.py`: `ExitStatus`, `OutputFormat`, `get_output_format()`,
  `emit_output()`, `_emit_human_output()`, `_format_size()`, `_emit_structured_output()`, `_emit_shell_output()`,
  `dump_yaml()`, `log_message()`, `processing_status()`, `progress_option()`, `show_progress()`, `make_progress()`,
  `copy_progress()`, `get_config()`, `get_executor()`, `new_output()`, `publish_new_output()`, `parse_flags()`,
  `exclude_formats_option()`, `match_hashes_option()`, `warn_match_hashes()`, `raw_fallback_option()`, and
  `autopatch_option()`.
- `packages/frit-frontend-cli/frit/frontend/cli/_status.py`: `STATUS_KEY`, `StatusReport`, `get_status()`,
  `start_status()`, and `awaiting_input()`.
- `packages/frit-frontend-cli/frit/frontend/cli/_progress.py`: `ReportingProgress`, `UnitCountColumn`, and
  `GroupedProgress`.

#### 4. Shared Command Helpers and Frontend-Common Worker Support

- `packages/frit-frontend-cli/frit/frontend/cli/format_id.py`: `FormatRegistry` protocol, `format_ids()`,
  `resolve_format_id()`, and `FormatIDType`.
- `packages/frit-frontend-cli/frit/frontend/cli/_paths.py`: `split_container_path()`, `ArchivePath`, `patch_input()`,
  `output_stem()`, and `open_raw_input()`.
- `packages/frit-frontend-cli/frit/frontend/cli/_report.py`: `REPORT_FORMATS`, `REPORT_FORMAT_OPTION`, `_ScanDisplay`,
  `_FormatChooser`, `scan_display()`, `run_scan()`, `report_output()`, and `write_report()`.
- `packages/frit-frontend-cli/frit/frontend/cli/_verify.py`: `run_verification()` and step progress helper `_progress()`.
- `packages/frit-frontend-common/frit/frontend/_common/workers.py`: `apply_core_settings()`, `ForwardHandler`,
  `send_logs_to_queue()`, and `initialize_worker()`.

#### 5. Test Suite Coverage

- `tests/frontend/cli/test___main__.py`: entry point and file-limit invocation.
- `tests/frontend/cli/test__group.py`: lazy command listing, caching, and non-command error handling.
- `tests/frontend/cli/test_core.py`: global options, config-free bypass, MCP bypass, logging setup, plugin loading, and
  `NO_COLOR` / TTY help config.
- `tests/frontend/cli/test__help.py`: `frit help` traversal, `--help` hiding, and usage errors.
- `tests/frontend/cli/test_version.py`: `frit version` across output formats and with broken config.
- `tests/frontend/cli/test_util.py`: output formats, size formatting, exit statuses, logging diagnostics, progress
  options, worker executor lifecycle, atomic outputs, and shared option decorators.
- `tests/frontend/cli/test__status.py`: OSC 7501 `StatusReport` lifecycle, `waiting()` nesting, and exception mapping.
- `tests/frontend/cli/test__progress.py`: `ReportingProgress`, `UnitCountColumn`, and `GroupedProgress`.
- `tests/frontend/cli/test_format_id.py`: `FormatIDType` conversion, case-insensitivity, and shell completion.
- `tests/frontend/cli/test__paths.py`: `ArchivePath`, `split_container_path()`, and archive-member helpers.
- `tests/frontend/cli/test__report.py`: scan progress, interactive format chooser, and report writing.

#### 6. Documentation

- `doc/user/cli/README.md`: user-facing CLI guide covering global options, output formats, status/progress behavior, and
  command overview.
- `packages/frit-frontend-cli/frit/frontend/cli/AGENTS.md`: terminal output, progress bar, `NO_COLOR`, and redraw-thread
  exemption rules.

### Verification Plan

Run the CLI base test suite and repository checks from the repository root:

```sh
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
  tests/frontend/cli/test__report.py
```

For documentation-only changes to this design document, run the required checks specified in `AGENTS.md`:

```sh
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```
