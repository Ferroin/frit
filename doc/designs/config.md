# FRIT Configuration System, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

FRIT's configuration subsystem provides a shared, validated configuration schema for all frontends (`frit.frontend.cli`
and `frit.frontend.mcp`), packaged as the independently publishable `frit-config` distribution for Python 3.15 and
newer. It parses YAML, TOML, and JSON configuration files, resolves relative paths and human-readable byte sizes,
supports Python/JSON-style key-path querying and mutation, and exposes configuration inspection and editing through
five CLI subcommands (`frit config check`, `dump`, `get`, `set`, `setup`) and four MCP tools (`config_dump`,
`config_get`, `config_set`, `config_setup`).

This baseline design document covers the configuration subsystem across three layers:

- **Core configuration library (`frit.config`):** Pydantic v2 schema models (`model.py`), platform-specific file
  discovery and multi-format loading (`loader.py`), Python/JSON-style key-path parsing and schema canonicalization
  (`keys.py`), and configuration-driven plugin loading hooks (`plugins.py`, detailed in [plugin-api.md](plugin-api.md)).
- **Shared frontend query and atomic edit engine (`frit.frontend._common.config` and
  `frit.frontend.mcp._configuration`):** key-path resolution across effective/file/default sources, plugin option
  redaction, schema-guided CLI value parsing, recursive secret-option blocking, TOML `null`-equivalence handling, and
  cross-process locked atomic file writes.
- **CLI commands and MCP tools (`frit.frontend.cli.config`, `frit.frontend.mcp.tools.config`,
  `frit.frontend.mcp.server`):** validation (`check`), serialization (`dump` / `config_dump`), key-path reads
  (`get` / `config_get`), key-path writes (`set` / `config_set`), and interactive editing (`setup` via Rich menus;
  `config_setup` via MCP form elicitation).

The `features` and `plugins` diagnostic commands/tools are covered in [features-cmds.md](features-cmds.md), and the
underlying plugin lifecycle is covered in [plugin-api.md](plugin-api.md).

## Glossary

- **Base directory (`base_dir` / `BASE_DIR_KEY`):** the directory containing the loaded configuration file, passed
  through Pydantic's validation context so relative paths in configuration options and `PATH_OPTION`-annotated plugin
  options resolve relative to the configuration file rather than the process working directory.
- **Canonical key path (`KeyPath` / `WriteKeyPath`):** a tuple of normalized configuration segments produced by
  `canonicalize_config_key()`, converting underscored Python field names to their hyphenated aliases (for example,
  `cache.rom.max_size` -> `('cache', 'rom', 'max-size')`), with optional terminal `ListWriteOp` (`APPEND` `[]` or
  `EXTEND` `[+]`).
- **Config-free command:** a CLI command (`config check`, `config set`, `config setup`, and `config get --raw` or
  `--default`) for which the CLI root group skips loading the active configuration file so users can inspect or repair
  an invalid file.
- **Effective configuration:** the validated `Config` object with built-in defaults applied, relative paths resolved,
  and (in the CLI) global command-line overrides (`--log-file`, `--log-level`, `--units`) merged on top.
- **Raw document:** the unvalidated `dict` parsed directly from a configuration file (without defaults or path
  resolution), used by `config get --raw`, `config set`, `config setup`, and `config_setup` so saving writes back only
  explicitly set options and preserves relative paths.
- **Secret option:** a configuration option (typically on a non-format plugin dataclass, such as `api_key`) whose
  dataclass field declares `repr=False`. Secret options are masked as `<hidden>` in `frit config setup` and rejected by
  MCP `config_set`.

## The Problem

A multi-frontend tool supporting YAML, TOML, and JSON configuration files alongside dynamically loaded plugins faces
five problems:

1. **Multi-format parsing and TOML `null` limitations:** users expect to write configuration in YAML, TOML, or JSON
   using human-readable sizes (`64MiB`) and relative paths, while TOML cannot represent `null` values natively. Saving
   edits back to TOML must omit `null` entries only when doing so preserves exact validated semantics.
2. **Recovering from broken files without losing data:** a syntax error or invalid plugin option must not prevent users
   from diagnosing or repairing their configuration file, and editing a single key must validate the entire resulting
   document (including plugin option schemas) before replacing the file atomically under cross-process locking.
3. **Programmatic key-path access across heterogeneous schemas:** users and scripts need to read and update individual
   settings—including dotted plugin module names (`plugins["frit.core.formats"].nintendo_wii.rvz_compression`) and list
   items (`hashes[0]`, `hashes[]`, `hashes[+]`)—without hand-editing files or memorizing whether a key uses hyphens or
   underscores.
4. **Preventing secret leakage over MCP:** configuration files store sensitive plugin options (API keys, encryption
   keys). MCP tools must allow agents to inspect and update general server settings while never exposing plugin option
   values (`config_dump`, `config_get`) and blocking secret writes (`config_set`).
5. **Isolating `frit.core` from configuration dependencies:** `frit.core` and `frit.native` must remain usable as
   standalone Python libraries without depending on Pydantic, PyYAML, or `platformdirs`.

## Goals

- **Strict package boundary:** isolate Pydantic/YAML/platformdirs configuration parsing in `frit-config` (depending
  only on `frit-core`), keeping `frit-core` and `frit-native-*` free of configuration dependencies.
- **Single typed schema as source of truth:** define all configuration sections, defaults, byte-size parsers, path
  resolvers, deprecation warnings, and user-facing option descriptions in `frit.config.model` so validation, CLI
  `config setup` menus, and `config get`/`set` share one schema.
- **Consistent multi-format discovery and atomic edits:** discover configuration files in deterministic precedence
  (`config.yaml`, `config.yml`, `config.toml`, `config.json`), preserve file permissions and symlinks during atomic
  `FileLock`-protected edits, and reject invalid changes before modifying disk.
- **Expressive, schema-aware key-path operations:** support Python/JSON-style key paths with alias/name normalization,
  list indexing, `[]` append, `[+]` extend, and `--unset` with empty-section pruning across both CLI and MCP.
- **Safe secret handling across frontends:** mask secrets in `frit config setup`, omit plugin option values in MCP
  `config_dump` and `config_get`, and block secret writes recursively in MCP `config_set`.
- **Safe error diagnostics:** attach path-free, input-redacted `.reason` messages to `ConfigError` so frontends can
  report parse and validation errors without leaking sensitive input values or server paths.

## Non-Goals

- **Preserving comments or custom formatting on programmatic writes:** `config set`, `config setup`, `config_set`, and
  `config_setup` re-serialize the raw configuration mapping; comments and whitespace layout are not preserved.
- **Implementing plugin lifecycle or format validation internals:** plugin state machines, registries, and
  `describe_module()` / `plugin_problems()` internals are covered in [plugin-api.md](plugin-api.md).
- **Live-reloading configuration inside the CLI:** only `frit.frontend.mcp` watches configuration files for live reload
  (see [mcp-base.md](mcp-base.md)); CLI invocations load configuration once per command.
- **Environment-variable overrides for arbitrary config keys:** configuration overrides come from explicit CLI flags
  (`--config-file`, `--log-file`, `--log-level`, `--units`, and per-command options), not `FRIT_*` environment
  variables.

## Open Questions

None. This document captures the baseline design of the existing configuration subsystem, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Loading configuration and resolving defaults at startup

- **Given:** a user has `~/.config/frit/config.yaml` with `version: 1`, `dats: ./dats`, and `limits.max-expanded-size:
  4GiB`, and runs `frit --log-level INFO rom info game.nes`.
- **When:** `load_config()` locates `config.yaml` via `find_config_file()`, parses it with `yaml.safe_load()`, and
  validates `Config` with `BASE_DIR_KEY = config.yaml.parent`.
- **Then:** `dats` resolves relative to `~/.config/frit`, `4GiB` parses to `4_294_967_296` bytes via `Decimal`,
  `--log-level INFO` overrides `logging.level` in the effective configuration, and `apply_core_settings()` propagates
  core limits into `frit.core`.

### CUJ 2: Scripted read and atomic update via `config get` and `config set`

- **Given:** a user or script runs `frit config set 'hashes[]' blake3` followed by `frit config get --raw hashes`.
- **When:** `set_config_key()` parses the key path, seeds `hashes` from its default list if unset in the file, appends
  `'blake3'`, validates the full document (including plugin options and optional MCP tool warnings), and atomically
  replaces the configuration file under a cross-process `FileLock`.
- **Then:** invalid values exit with `ExitStatus.BAD_CONFIGURATION` (`14`) without touching the file, valid changes
  persist atomically (preserving symlinks and file permissions), and `config get --raw hashes` reads back the updated
  list without requiring the rest of the CLI to load plugins.

### CUJ 3: Interactive repair of an invalid configuration file with `frit config setup`

- **Given:** a user has a configuration file with two invalid settings and runs `frit config setup`.
- **When:** `_Editor` opens the raw document, reports existing validation errors, and lets the user navigate numbered
  section and plugin menus (entering secret options without echo and viewing them as `<hidden>`).
- **Then:** each edit is accepted as long as it introduces no *new* validation errors (allowing incremental repair of
  multiple problems), concurrent external edits to the file are detected via `ConflictError` before overwriting, and
  saving writes only explicitly set keys atomically once all errors are resolved.

### CUJ 4: Remote-safe configuration inspection and updates over MCP

- **Given:** an MCP client connected with `mcp.local-files: true` calls `config_dump`, `config_get`, `config_set`, or
  `config_setup`.
- **When:** `config_dump` and `config_get` redact plugin option mappings to `True` (rejecting direct reads of plugin
  option keys), and `config_set` runs with `forbid_secrets=True`.
- **Then:** agents can inspect and modify general server settings (triggering live reload via the MCP file watcher),
  cannot read any plugin option values, and cannot write secret plugin options either directly or nested inside an
  enclosing mapping.

## Technical Plan (Architecture)

### High-Level System Architecture

`frit-config` sits above `frit-core` and below `frit-frontend-common`, `frit-frontend-cli`, and `frit-frontend-mcp`.
Per root `AGENTS.md`, `frit.core` and `frit.native` never import `frit.config`, options exclusive to one frontend live
in its dedicated section (`cli`, `mcp`), and shared frontend query/edit logic lives in `frit.frontend._common.config`.

```text
+-----------------------------------+   +-----------------------------------+
| CLI: frit.frontend.cli.config     |   | MCP: frit.frontend.mcp            |
|  - check, dump, get, set          |   |  - tools/config.py:               |
|  - setup/ (Rich menu editor)      |   |    config_dump, config_get,       |
|                                   |   |    config_set                     |
|                                   |   |  - server.py: config_setup        |
+--------+-----------------+--------+   +--------+-----------------+--------+
         |                 |                     |                 |
         | (get/set)       | (setup/_document)   | (get/set)       | (setup)
         v                 |                     v                 v
+--------------------------+---------------------+---+ +--------------------+
| frit.frontend._common.config                       | | mcp._configuration |
|  - query_config_value(), set_config_key()          | |  - update_config() |
|  - edit_config_file(), prepare_toml_document()     | |  - serialize_config|
|  - inspect_target_schema(), redact_plugin_options()| +---------+----------+
+--------------------------+-------------------------+           |
                           |                                     |
                           v                                     v
+---------------------------------------------------------------------------+
| frit.config (frit-config distribution)                                    |
|  - model.py: Config & section Pydantic models, byte sizes, path resolvers |
|  - loader.py: config_dir(), find_config_file(), load_config(), ConfigError|
|  - keys.py: parse/format/canonicalize/resolve_config_key(), ListWriteOp   |
|  - plugins.py: load_plugin_modules(), reload_plugin_modules()             |
+-------------------------------------+-------------------------------------+
                                      |
                                      v
+---------------------------------------------------------------------------+
| frit.core (defaults, hashes, FileLock, replace_file, plugin validation)   |
+---------------------------------------------------------------------------+
```

### Layer 1: Core Configuration Package (`frit.config`)

#### Schema Models and Validation (`model.py`)

All configuration models inherit from `_Model(BaseModel)` (`extra='ignore'`, `frozen=True`, `serialize_by_alias=True`),
which logs warnings for unrecognized keys without failing startup. `Config` requires `version: Literal[1]` (strictly an
`int`, rejecting `True` or `1.0`) and organizes settings into 16 top-level fields:

| Section / Field | Model / Type | Purpose |
| --- | --- | --- |
| `version` | `Literal[1]` | Required schema version (`CONFIG_VERSION = 1`) |
| `concurrency` | `ConcurrencyConfig` | `readers` (`-1` -> 2..8 half-CPUs), `workers` (`-1` -> min(CPUs, 4), `0` inline) |
| `dats` | `Path \| None` | Default DAT file or directory (relative to `base_dir`) |
| `logging` | `LoggingConfig` | `file` (relative to `base_dir`), `level` (`DEBUG`..`CRITICAL`, `NONE`, case-insensitive) |
| `exclude-formats` | `ExcludeFormatsConfig` | Format ID/alias exclusion lists (`rom`, `patch`, `container`, `dat`) |
| `limits` | `LimitsConfig` | `max-expanded-size` (default 16 GiB) and nested `patch` (`PatchLimitsConfig`) |
| `hashes` | `tuple[str, ...]` | Default ROM info hashes normalized via `normalize_hash_names()` |
| `raw-fallback` | `StrictBool` | Enable `unknown-raw` fallback for unrecognized files (default `True`) |
| `verify-container-hashes` | `StrictBool` | Recompute vs. trust container-recorded digests (default `False`) |
| `mcp` | `MCPConfig` | MCP-only: `disabled-tools`, `transport`, `host`, `port`, `local-files`, `max-cat-size`, `max-submission-size`, `submission-cache` (`SubmissionCacheConfig`) |
| `cli` | `CliConfig` | CLI-only: `autopatch` (default `True`), `units` (`SizeUnit`, default `'iec'`) |
| `cache` | `CacheConfig` | `path`, `dat` (`DatCacheConfig`), `rom` (`ROMCacheConfig`), legacy `rom-info` (`ROMInfoCacheConfig`), `file-check-interval` |
| `sqlite` | `SQLiteConfig` | `journal_mode`, `journal_size_limit` |
| `temp-files` | `TempFilesConfig` | `compression-level` (validated against zstd bounds), `max-memory-size` |
| `state-dir` | `Path` | Managed database storage root (relative to `base_dir`, default `user_state_path`) |
| `plugins` | `frozendict[str, PluginModuleSettings]` | Module/plugin enable selectors and per-plugin option mappings |

Key schema invariants:

- **Byte-size limits:** `_parse_size_limit()` accepts nonnegative integers, human-readable strings (`B`, `K`/`Ki`/`KiB`,
  `kB` through `E`/`Ei`/`EiB`/`EB`, computed with `Decimal`), and `-1` or `null` (normalized to `None` for unlimited or
  computed default).
- **Relative path resolution:** `dats`, `logging.file`, `cache.path`, `mcp.submission-cache.path`, `state-dir`, and
  `PATH_OPTION`-marked plugin options resolve relative to `BASE_DIR_KEY` (`Config.base_dir` `PrivateAttr`, excluded
  from `Config.__eq__` so equivalent configs from different paths compare equal).
- **Deprecation and migration:** `_check_removed()` warns and strips removed top-level `libretro` and
  `retroachievements` sections with migration instructions; `CacheConfig.rom_settings(filesystem_size)` applies legacy
  `cache.rom-info` settings when `cache.rom` fields are unset and reports ignored legacy keys; `_check_plugins()`
  normalizes `null` module/plugin selectors to `False` so `exclude_none=True` dumps preserve disabled entries.
- **Self-documenting fields:** every field defines a `description` written in config-file terminology (`null`, `-1`),
  consumed directly by `frit config setup`.

#### Discovery and Multi-Format Loading (`loader.py`)

- `config_dir()` returns `platformdirs.user_config_path('frit', None, roaming=True)`.
- `find_config_file(directory=None)` checks `CONFIG_FILE_NAMES` in strict precedence: `config.yaml`, `config.yml`,
  `config.toml`, `config.json`.
- `load_config_file(path)` dispatches by suffix (`.yaml`/`.yml` -> `yaml.safe_load`, `.toml` -> `tomllib.loads`,
  `.json` -> `json.loads`) and validates `Config.model_validate(data, context={BASE_DIR_KEY: path.parent})`.
- `load_config(path=None)` returns default `Config(version=CONFIG_VERSION)` when `path is None` and no file exists.
- `ConfigError` carries a path-free, value-redacted `.reason` string (`_parse_reason()` strips source text/keys from
  YAML/TOML errors; `_validation_reason()` omits input values, context, URLs, and plugin keys/custom validator text).

#### Key-Path Parsing and Canonicalization (`keys.py`)

`frit.config.keys` implements Python/JSON-style key paths:

- `parse_config_key(expr, *, allow_list_write_ops=False)` parses dotted identifiers (`[A-Za-z_][A-Za-z0-9_-]*`),
  single- or double-quoted bracket keys (`plugins["frit.core.formats"]`), signed base-10 integer indices (`hashes[-1]`),
  and (when enabled) terminal list write operators `[]` (`ListWriteOp.APPEND`) and `[+]` (`ListWriteOp.EXTEND`).
- `canonicalize_config_key(path, model=Config)` walks Pydantic model annotations (unwrapping `TypeAliasType`,
  `Annotated`, and `Optional`/unions), accepting field names, hyphenated aliases, and underscored aliases and
  normalizing them to canonical serialized keys while rejecting unknown model fields or invalid container indexing.
- `resolve_config_key(document, path)` traverses a mapping/sequence document, raising `ConfigKeyError` (including a
  hint to quote dotted plugin module names when a missing key under `plugins` matches a dotted prefix).
- `format_config_key(path)` formats canonical segments back to a Python/JSON-style string.

### Layer 2: Shared Frontend Query and Atomic Edit Engine

#### Shared Engine (`frit.frontend._common.config`)

- **Target resolution (`target_config_path`):** selects explicit `--config-file`, else `find_config_file()`, else
  `config_dir() / 'config.yaml'`.
- **Querying (`query_config_value`):** resolves a key path against `source='effective'` (active `Config`), `'file'`
  (raw file via `load_raw_config_file()`, matching either alias or Python field name in `populate_by_name` sections via
  `_raw_path()`), or `'default'` (built-in defaults plus plugin dataclass defaults via `_plugin_defaults_dict()`). When
  `redact_plugins=True`, collapses plugin option mappings to `True` (`redact_plugin_options()`) and refuses paths at
  depth >= 4 under `plugins`.
- **Schema introspection and CLI parsing (`inspect_target_schema`, `parse_cli_value_candidates`):** classifies target
  fields (`ValueKind`: `SECTION`, `BOOL`, `CHOICE`, `LIST`, `MAPPING`, `TEXT`, `VALUE`) across both `Config` Pydantic
  models and plugin configuration dataclasses (treating `repr=False` fields as `secret=True`). Generates ordered
  candidate Python values for CLI string inputs (supporting `yes`/`no`/`on`/`off`, case-insensitive choices,
  comma-separated or YAML lists, and `null`).
- **Mutation and secret blocking (`apply_key_change`, `set_config_key`):**
  - Supports replace, `[]` append, `[+]` extend (seeding unset lists from schema defaults or `[]`), and `unset=True`
    (removing all accepted alias/name spellings, deleting indexed list items, pruning empty parent dicts, and refusing
    to unset `version`). Automatically expands `plugins[mod]: true` or `plugins[mod][pid]: true` to `{}` when setting a
    nested option.
  - When `forbid_secrets=True` (used by MCP `config_set`), checks both the target path and recursively inspects any
    nested mapping/list values (`_contains_secret()` / `_writes_secret()`) to block modifying `repr=False` options.
- **TOML `null` handling (`prepare_toml_document`):** converts `null` plugin/module selectors to `false`, strips `null`
  table entries, re-validates the stripped document, and compares it against the intended `Config` (including plugin
  dataclass defaults via `_same_toml_config()`), raising `ConfigError` if omitting `null` changes the effective
  configuration.
- **Atomic file editing (`edit_config_file`):** resolves symlinks via `os.path.realpath()` (preserving symlinks on
  save), acquires a cross-process `FileLock` on `.<target.name>.lock`, reads the current file via `read_shared_text()`,
  tries candidate documents until one passes `Config.model_validate()` + `plugin_problems()` + `extra_warnings`, writes
  to a sibling `NamedTemporaryFile` with `flush()` + `os.fsync()`, preserves existing file mode bits, and publishes via
  `frit.core.util.replace_file()`.

#### MCP Elicitation Helper (`frit.frontend.mcp._configuration`)

`update_config(path, changes)` implements JSON-object deep merge (`_merge()`) for `config_setup`: parses the JSON
object, acquires `FileLock`, loads/merges the existing file, validates against `Config` and `plugin_problems()`, runs
TOML `null`-omission checking, serializes, and atomically replaces `path` with `fsync` + mode preservation.
(`serialize_config()` also backs MCP `config_dump`.)

### Layer 3: CLI Commands and MCP Tools

#### CLI `config` Group (`frit.frontend.cli.config`)

Registered lazily under `frit config` with five subcommands:

- **`frit config check` (`check.py`):** config-free. Loads `--config-file` or `find_config_file()` (reporting default
  config when none exists), validates with `load_config_file()` and `plugin_problems()`, optionally checks
  `mcp.disabled-tools` via `frit.frontend.mcp.unknown_disabled_tools()` when `frit-frontend-mcp` is installed, prints
  warnings to stderr, and exits with `ExitStatus.BAD_CONFIGURATION` (`14`) on errors.
- **`frit config dump yaml|toml|json` (`dump.py`):** uses loaded effective `Config` (with global CLI overrides merged),
  dumps with `exclude_none=True` in the named format (ignoring `--output-format`; YAML includes `---`).
- **`frit config get [--effective|--raw|--default] KEY` (`get.py`):** `--raw` and `--default` are config-free. Enforces
  flag mutual exclusion, calls `query_config_value()`, emits via `emit_output()`, and exits `14` on `ConfigError`.
- **`frit config set [--unset] KEY [VALUE]` (`set.py`):** config-free. Calls `set_config_key(...,
  explicit_yaml_start=True, extra_warnings=_disabled_tools_warnings)`, prints warnings to stderr, and exits `14` on
  `ConfigError` or `OSError`.
- **`frit config setup [PATH]` (`setup/__init__.py`, `setup/_document.py`, `setup/_plugins.py`):** config-free.
  Rich menu-driven interactive editor operating on the raw document:
  - Introspects Pydantic models (`options()`, skipping required `version` and evaluating data-dependent defaults like
    `mcp.local-files`) and plugin dataclasses (`plugin_options()`, cached; masks `repr=False` options as `<hidden>` and
    prompts without echo for non-`FormatPlugin` plugins—format plugin keys such as console encryption keys remain
    visible and echoed as documented in `doc/user/cli/README.md`).
  - Wraps prompts with `awaiting_input(secret=...)` for OSC 7501 `blocked` status reporting.
  - Validates changes incrementally (`_new_errors()`), allowing users to fix multi-error broken files one option at a
    time while blocking edits that add new errors; requires zero errors before saving.
  - Detects concurrent external file edits on save (`ConflictError` by comparing raw bytes loaded at start against
    current disk bytes under `FileLock`) and prompts before overwriting.

#### MCP Config Tools (`frit.frontend.mcp.tools.config`, `frit.frontend.mcp.server`)

- **`config_dump(format='json'|'toml'|'yaml')`:** always available (not in `LOCAL_ONLY_TOOLS`); dumps effective
  `Config` with `exclude_none=True` and plugin option dicts collapsed to `True` (adding `---\n` for YAML).
- **`config_get(key, source='effective'|'file'|'default')`:** in `LOCAL_ONLY_TOOLS`; calls `query_config_value(...,
  redact_plugins=True)`.
- **`config_set(key, value=UNSET, unset=False)`:** in `LOCAL_ONLY_TOOLS`; uses the `UNSET` sentinel (with
  `_omit_default` JSON schema hook) so omitting `value` is distinct from JSON `null`, and calls `set_config_key(...,
  forbid_secrets=True, extra_warnings=_disabled_tools_warnings)`.
- **`config_setup` (`server.py`):** in `LOCAL_ONLY_TOOLS`; inline async tool using MCP form elicitation
  (`ctx.elicit(..., ConfigChanges)`) and `_configuration.update_config()`, checking `local_files` under `read_lock()`
  both before and after elicitation.

## Alternatives Considered

### Alternative A: Editing Validated `Config` Objects Instead of Raw Documents

Loading a validated `Config`, mutating it, and dumping it back to disk in `config set` and `config setup`.

- **Pros:** eliminates raw-document manipulation (`_raw_path`, `apply_key_change`, `setup/_document.py`) and simplifies
  key lookup.
- **Cons:** writes out every built-in default value into the user's file (freezing defaults across future FRIT
  upgrades) and expands relative paths into absolute paths.
- **Reason for Rejection:** editing raw documents keeps configuration files minimal, preserves relative paths, and lets
  omitted options continue inheriting updated FRIT defaults.

### Alternative B: Storing Configuration Parsing Inside `frit.core`

Placing `model.py`, `loader.py`, and `keys.py` inside `frit-core` instead of a separate `frit-config` distribution.

- **Pros:** one fewer workspace distribution and no separate exact-version pin.
- **Cons:** forces every Python library user of `frit-core` to install `pydantic`, `pyyaml`, and `platformdirs` even
  when they configure `frit.core` programmatically.
- **Reason for Rejection:** isolating configuration in `frit-config` keeps `frit-core`'s dependency footprint minimal
  and enforces clean separation between library APIs and frontend configuration files.

### Alternative C: Rejecting Unknown Keys Strictly (`extra='forbid'`)

Setting `extra='forbid'` on `_Model` so any unrecognized key in a configuration file raises a `ValidationError`.

- **Pros:** catches typos immediately as hard errors.
- **Cons:** breaks forward compatibility when a user shares a configuration file between newer and older FRIT versions
  or downgrades after testing a new option.
- **Reason for Rejection:** `extra='ignore'` combined with `_warn_unknown_keys()` logs typos clearly while preserving
  cross-version compatibility.

### Alternative D: Rejecting All `null` Values in TOML Files Unconditionally

Failing with `ConfigError` whenever a TOML write contains `null` instead of running `prepare_toml_document()`.

- **Pros:** removes `_same_toml_config()` and TOML equivalence validation.
- **Cons:** prevents users with `config.toml` from clearing nullable options whose default is already `null` (such as
  `dats` or `logging.file`) or disabling plugins via `null` in `config_set`/`config_setup`.
- **Reason for Rejection:** `prepare_toml_document()` safely maps `null` plugin selectors to `false` and omits `null`
  fields only when re-validation proves identical semantics.

## Non-Functional Requirements

- **Runtime compatibility and package boundaries:** `frit-config` must run on Python 3.15 or newer, depend on
  exact-pinned `frit-core`, and never import from `frit.frontend`; `frit.core` and `frit.native` must never import from
  `frit.config`.
- **Atomic, concurrent-safe persistence:** every programmatic configuration write (`edit_config_file()`,
  `setup/_document.py`, `mcp._configuration.update_config()`) must hold an advisory cross-process `FileLock`, validate
  the full resulting configuration (including `plugin_problems()`), `fsync` a sibling temporary file, preserve existing
  file permissions, and replace via `frit.core.util.replace_file()`.
- **Secret protection on MCP:** MCP `config_dump` and `config_get` must never return configured plugin option values,
  and MCP `config_set` must reject writes to `repr=False` secret options (both direct and nested).
- **Recovery from broken files:** `frit config check`, `frit config set`, `frit config setup`, and `frit config get
  --raw` / `--default` must remain runnable when the active configuration file has syntax or validation errors.
- **Thread safety:** `Config` models are immutable (`frozen=True`), and file reads use `read_shared_text()` /
  `read_shared_bytes()` so concurrent readers on Windows do not block atomic replacement.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Code duplication across three config-editing implementations:** TOML `null`-omission checking, serialization,
  `FileLock` naming, and atomic write logic are duplicated across `frit.frontend._common.config`,
  `frit.frontend.cli.config.setup._document`, and `frit.frontend.mcp._configuration`. Notably:
  - `mcp._configuration.update_config()` does not resolve symlinks (`os.path.realpath()`) before locking/replacing, so
    saving via MCP `config_setup` on a symlinked config file replaces the symlink with a regular file (unlike
    `edit_config_file()`).
  - `mcp._configuration.update_config()` does not enforce `forbid_secrets=True` (relying on its docstring advising users
    not to enter credentials in the elicitation form).
  - *Mitigation:* both `config_set` and `config_setup` require `mcp.local-files: true`; consolidating
    `mcp._configuration` and `setup/_document.py` onto `frit.frontend._common.config` is tracked under Future
    Improvements.
- **Different `FileLock` filenames across editors:** `edit_config_file()` locks `.<target.name>.lock` on the resolved
  realpath, while `setup/_document.py` and `mcp._configuration.update_config()` lock `.<path.name>.lock` on the
  unresolved path—meaning concurrent writes via a symlink from different editors could acquire different lock files.
  - *Mitigation:* `setup` also performs optimistic raw-byte conflict detection (`ConflictError`) before overwriting;
    consolidating onto one atomic-write helper eliminates the lock-path divergence.
- **Loss of comments and formatting on save:** programmatic edits (`config set`, `config setup`, `config_set`,
  `config_setup`) re-serialize the parsed mapping, dropping comments and custom formatting.
  - *Mitigation:* explicitly documented in CLI help text, MCP tool docstrings, and `doc/user/cli/README.md`.
- **Invalid plugin module import during validation:** `plugin_problems()` and `inspect_target_schema()` import enabled
  plugin modules via `describe_module()`, executing module top-level code.
  - *Mitigation:* consistent with [plugin-api.md](plugin-api.md) (plugins are trusted Python code); import exceptions
    are caught and reported as validation errors.

### Security Implications

- **Secret writes via MCP `config_setup` elicitation:** unlike `config_set` (which enforces `forbid_secrets=True`
  recursively), `config_setup` merges arbitrary JSON objects via `mcp._configuration.update_config()` without blocking
  `repr=False` plugin options.
  - *Mitigation:* `config_setup` is in `LOCAL_ONLY_TOOLS` (disabled by default on network transports), uses interactive
    client form elicitation rather than agent-supplied arguments, and warns users not to enter credentials in the form.
- **Secret leakage in `ConfigError` messages:** `str(ConfigError)` includes the file path and raw Pydantic/YAML/TOML
  details for local CLI diagnostics, while `ConfigError.reason` strips paths, input values, and plugin keys.
  - *Mitigation:* remote-facing error paths should prefer `.reason`; MCP `config_get`/`config_set`/`config_setup` are
    gated behind `mcp.local-files`.
- **Format plugin encryption keys visible in `frit config setup`:** `setup/_plugins.py` sets
  `hide_secrets=not issubclass(plugin.plugin, FormatPlugin)`, so format plugin options (such as console keys) are
  displayed and echoed while non-format plugin secrets (such as RetroAchievements API keys) are hidden.
  - *Mitigation:* intentional UX choice documented in `doc/user/cli/README.md`; MCP `config_set` still blocks all
    `repr=False` plugin options regardless of plugin subclass.

### Scalability Limits

- **Full-document re-validation on every edit:** `edit_config_file()` and `setup`'s `_Editor._apply()` re-validate the
  entire `Config` and all enabled plugin modules via `plugin_problems()` on every single key edit.
  - *Mitigation:* configuration files are small (typically < 10 KiB) and Python caches imported plugin modules in
    `sys.modules`, keeping validation latency low.

## Future Improvements

- **Consolidate config file editing onto `frit.frontend._common.config`:** unify `mcp._configuration.update_config()`
  and `setup/_document.py`'s `save_document()` onto `edit_config_file()` so symlink preservation, `FileLock` naming,
  TOML `null` handling, and optional secret blocking share one implementation.
- **Enforce `forbid_secrets` in MCP `config_setup`:** apply `_contains_secret()` to the merged JSON patch in
  `config_setup` for parity with `config_set`.
- **Round-trip comment preservation:** optional future support for comment-preserving YAML/TOML editors if user demand
  justifies the extra dependency.

## Additional Resources

- [doc/user/CONFIG.md](../user/CONFIG.md): authoritative user reference for every configuration option, file discovery
  precedence, and MCP reload behavior.
- [doc/user/cli/README.md](../user/cli/README.md): CLI usage for `config check`, `dump`, `get`, `set`, and `setup`.
- [doc/user/mcp/README.md](../user/mcp/README.md): MCP documentation for `config_dump`, `config_get`, `config_set`,
  and `config_setup`.
- [doc/designs/plugin-api.md](plugin-api.md): plugin configuration schema, `load_plugin_modules()`, and
  `reload_plugin_modules()`.
- [doc/designs/cli-base.md](cli-base.md): CLI global option overrides and config-free command bypass.
- [doc/designs/mcp-base.md](mcp-base.md): MCP live reload, `ToolState`, and `LOCAL_ONLY_TOOLS` gating.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This section documents the baseline implementation of an existing subsystem. No source code changes are proposed by this
document; `doc/designs/config.md` is covered by the existing `doc/**.md` `CC-BY-SA-4.0` annotation in `REUSE.toml`.

### Existing Implementation Inventory

#### 1. Core Configuration Package (`frit-config`)

- **`packages/frit-config/pyproject.toml`**: distribution metadata and dependencies (`frit-core==<VERSION>`,
  `platformdirs`, `pydantic`, `pyyaml`).
- **`packages/frit-config/frit/config/__init__.py`**: lazy re-exports and `SizeUnit` type alias.
- **`packages/frit-config/frit/config/model.py`**: `CONFIG_VERSION`, `BASE_DIR_KEY`, `Config`, `ConfigChanges`, and all
  section models (`ConcurrencyConfig`, `LoggingConfig`, `ExcludeFormatsConfig`, `LimitsConfig`, `PatchLimitsConfig`,
  `MCPConfig`, `SubmissionCacheConfig`, `CliConfig`, `CacheConfig`, `DatCacheConfig`, `ROMCacheConfig`,
  `ROMCacheSettings`, `ROMInfoCacheConfig`, `SQLiteConfig`, `TempFilesConfig`), plus byte-size and path validators.
- **`packages/frit-config/frit/config/loader.py`**: `CONFIG_FILE_NAMES`, `ConfigError` (with `.reason`), `config_dir()`,
  `find_config_file()`, `load_config_file()`, and `load_config()`.
- **`packages/frit-config/frit/config/keys.py`**: `ListWriteOp`, `KeySegment`, `AnyKeySegment`, `KeyPath`,
  `WriteKeyPath`, `ConfigKeyError`, `parse_config_key()`, `format_config_key()`, `canonicalize_config_key()`, and
  `resolve_config_key()`.
- **`packages/frit-config/frit/config/plugins.py`**: `configured_plugin_settings()`, `plugin_status()`,
  `requirement_status()`, `load_plugin_modules()`, and `reload_plugin_modules()`.

#### 2. Shared Frontend Config Engine and MCP Helper

- **`packages/frit-frontend-common/frit/frontend/_common/config.py`**: `CONFIG_EXTENSIONS`, `UNSET`, `ConfigSource`,
  `ValueKind`, `TargetSchema`, `target_config_path()`, `serialize_config()`, `load_raw_config_file()`,
  `redact_plugin_options()`, `inspect_target_schema()`, `query_config_value()`, `parse_cli_value_candidates()`,
  `prepare_toml_document()`, `apply_key_change()`, `edit_config_file()`, and `set_config_key()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_configuration.py`**: `serialize_config()` and `update_config()`
  backing MCP `config_dump` and `config_setup`.

#### 3. CLI `config` Commands and MCP `config_*` Tools

- **`packages/frit-frontend-cli/frit/frontend/cli/config/__init__.py`**: lazy `CONFIG` command group.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/check.py`**: `frit config check`.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/dump.py`**: `frit config dump yaml|toml|json`.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/get.py`**: `frit config get`.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/set.py`**: `frit config set`.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/setup/__init__.py`**: `frit config setup` Rich menu editor.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/setup/_document.py`**: raw document loading, model/dataclass
  option introspection, incremental validation, conflict detection (`ConflictError`), and atomic save.
- **`packages/frit-frontend-cli/frit/frontend/cli/config/setup/_plugins.py`**: plugin/module menu state and
  `plugin_options()` secret-masking policy.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/config.py`**: `config_dump`, `config_get`, and `config_set` MCP
  tools.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/server.py`**: inline async `config_setup` MCP form-elicitation tool.

#### 4. Test Suite Coverage

- **`tests/config/test_model.py`**: Pydantic model validation, defaults, byte-size parsing, relative path resolution,
  legacy `cache.rom-info` and removed-section handling, and plugin selector normalization.
- **`tests/config/test_loader.py`**: file discovery precedence, YAML/TOML/JSON parsing, and `ConfigError.reason`
  redaction.
- **`tests/config/test_keys.py`**: key-path parsing, formatting, canonicalization, resolution, and `ListWriteOp` errors.
- **`tests/config/test_plugins.py`**: `load_plugin_modules()`, `reload_plugin_modules()`, `PATH_OPTION` resolution, and
  database plugin config injection.
- **`tests/frontend/_common/test_config.py`**: `query_config_value()`, `set_config_key()`, `edit_config_file()`,
  `prepare_toml_document()`, secret blocking, symlink preservation, and `FileLock` concurrency.
- **`tests/frontend/cli/config/test_check.py`**, **`test_dump.py`**, **`test_get.py`**, **`test_set.py`**: CLI
  `config` subcommands, exit code `14`, and global option interactions.
- **`tests/frontend/cli/config/test_edit.py`**, **`test_edit_docs.py`**, **`test_edit_plugins.py`**: `frit config
  setup` menus, incremental repair, conflict detection, secret masking, and plugin editing.
- **`tests/frontend/mcp/test__configuration.py`** and **`tests/frontend/mcp/test_config_tools.py`**: MCP
  `update_config()`, `config_dump`, `config_get`, `config_set`, redaction, and secret rejection.

#### 5. Documentation

- **`doc/designs/config.md`**: this baseline design document.
- **`doc/user/CONFIG.md`**: full configuration reference.
- **`doc/user/cli/README.md`** and **`doc/user/mcp/README.md`**: CLI and MCP configuration command/tool usage.

### Verification Plan

Run the targeted configuration test suite from the repository root:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/config/ \
  tests/frontend/_common/test_config.py \
  tests/frontend/cli/config/ \
  tests/frontend/mcp/test__configuration.py \
  tests/frontend/mcp/test_config_tools.py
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
