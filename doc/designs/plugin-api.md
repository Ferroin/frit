# FRIT Plugin APIs

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

FRIT is a Python library, command-line tool, and MCP server that identifies ROM files, inspects archives and patches,
parses ROM filenames, and matches collections against DAT files and managed databases. Almost all format support and
managed database support in FRIT—including the built-in implementations—is delivered through its plugin system.

This document is a baseline design document for the existing plugin APIs as implemented at plugin API version `1.2`. It
records the problem the plugin system solves, its invariants, its architecture across three layers, the trade-offs behind
the current design, and the code inventory that implements it:

- **Core plugin framework (`frit.core.plugin`):** the plugin module protocol, API version negotiation, `FritPlugin`
  lifecycle and state machine, dependency resolution, `PluginManager` concurrency and import staging, entry-point
  discovery, and ROM cache invalidation hooks.
- **Plugin type specializations:** `FormatPlugin` and the autodetection registries (`FORMAT_REGISTRY`,
  `CONTAINER_REGISTRY`, `PATCH_REGISTRY`, `DATABASE_REGISTRY`), filename parser plugins and `NameInfoRegistry`,
  `DatabasePlugin` and managed database storage/discovery, and custom format plugin subclasses with runtime options such
  as decryption keys.
- **Configuration and frontend integration:** the `plugins` configuration section and `load_plugin_modules()` /
  `reload_plugin_modules()` in `frit.config`, side-effect-free inspection and validation in `frit.frontend._common.plugins`,
  ROM cache environment snapshotting in `frit.frontend._common.rom_environment`, and how the CLI, MCP server, and worker
  processes apply plugin state.

Only one format in FRIT is not provided by a plugin: the internal `frit-dat-cache-v1` DAT cache format, which is
registered directly as a required format and cannot be disabled.

## Glossary

- **Plugin module:** an ordinary Python module identified by its absolute import name (such as `frit.core.formats`) that
  exposes `FRIT_PLUGIN_API_MIN_VERSION`, `FRIT_PLUGINS`, `FRIT_PLUGIN_MODULE_NAME`, `FRIT_PLUGIN_VERSION`, and optionally
  `FRIT_PLUGIN_API_MAX_VERSION`.
- **Plugin:** a concrete subclass of `FritPlugin` registered under a string **plugin ID** in a plugin module's
  `FRIT_PLUGINS` mapping, uniquely identified across a process by `(module, plugin_id)` or `PluginRef(module=...,
  plugin_id=...)`.
- **Plugin kind (`PluginKind`):** one of the six categories of capability a plugin can declare: `ROM`, `PATCH`,
  `CONTAINER`, `DAT`, `NAMING`, or `DATABASE`.
- **Default module:** a plugin module registered with `PluginManager.add_default_module()` (by default the six modules in
  `BUILTIN_MODULES`), loaded automatically without configuration on first plugin load unless already loaded or disabled.
- **Advertised module:** a third-party plugin module declared by an installed Python distribution via the `frit.plugins`
  entry point group (`PLUGIN_ENTRY_POINT_GROUP`).
- **Format plugin (`FormatPlugin`):** a `FritPlugin` subclass that registers format classes (or filename parsers) from one
  or more Python modules' `FORMATS` tuples into a tracked registry, with `priorities` and `preferred_extensions` overrides.
- **Database plugin (`DatabasePlugin`):** a `FritPlugin` subclass that fetches or discovers a managed ROM database, parses
  it into generationed `frit-dat-cache-v1` caches under `state_dir`, and optionally supports remote lookup or export.
- **Tracked registry:** a format or filename registry registered with `PluginManager.track_registry()` through a weak
  reference so that `unregister_owner(plugin)` removes all formats registered by a plugin when it fails to load or unloads.
- **Plugin snapshot / ROM environment (`Environment`):** the digest of active formats, priorities, plugin configurations,
  and module versions computed by `frit.frontend._common.rom_environment` to key and validate entries in the ROM cache.
- **Active plugin manager:** the `PluginManager` bound to the current execution context via `PluginManager.activate()` and
  read with `active_plugin_manager()`, defaulting to the process-wide `PLUGIN_MANAGER`.

## The Problem

FRIT supports dozens of console, computer, arcade, media, archive, patch, filename, DAT, and managed database formats, and
needs third-party packages to add new ones without modifying `frit-core`. Treating formats and databases as static,
import-time globals creates five concrete problems:

1. **Startup cost and eager imports:** importing every built-in format module at startup slows CLI invocations and pulls
   in optional dependencies even when a command only needs one kind of format (for example, DAT parsing without ROM
   formats).
2. **User control and isolation:** users need to disable broken or unwanted formats, override autodetection priorities or
   output file extensions, and supply per-plugin options (such as decryption keys or API keys) without editing code. Tests
   and library callers also need isolated plugin managers that do not leak configuration through module globals.
3. **Order-independent detection and clean teardown:** when multiple plugins register formats—or when a long-lived process
   like the MCP server reloads configuration—autodetection must not depend on plugin load order, and unloading or failing a
   plugin must leave no dangling registrations or broken dependents.
4. **API evolution across third-party packages:** third-party plugins are released independently of `frit-core` and need a
   defined compatibility boundary so FRIT can reject incompatible modules cleanly and plugins can adapt to minor API
   additions.
5. **Cache validity across plugin changes:** persistent ROM caches must invalidate or refresh cached reports and hashes
   when plugins are added, removed, reconfigured, or upgraded, without forcing every unchanged format to re-hash files on
   every release.

## Goals

- **Uniform plugin model for built-in and third-party code:** deliver all built-in ROM, patch, container, DAT, filename
  parser, and managed database implementations through the same plugin API used by third-party packages, with no special
  built-in registration path (except `frit-dat-cache-v1` and built-in default cache action `KEEP`).
- **Lazy, kind-scoped loading:** separate module import and plugin instantiation from `plugin_load()`, loading plugins
  only when a registry or caller requests a `PluginKind` they provide (or another plugin requires them).
- **Deterministic, order-independent format resolution:** ensure that for a given file, set of loaded plugins, and
  configuration, format autodetection produces the same set of matching formats regardless of plugin load order, and that
  ID/alias conflicts are resolved strictly by registered priority.
- **Explicit lifecycle, dependency graph, and live reload:** enforce a well-defined plugin state machine (`UNLOADED`,
  `LOADING`, `LOADED`, `UNLOADING`, `FAILED`, `BLOCKED`, `REMOVED`, `SHUT_DOWN`), transitive dependency loading and
  reverse-order teardown, and single-operation batch reload for long-lived frontends like the MCP server.
- **Thread safety and multi-manager isolation:** make `PluginManager` and all tracked registries safe under concurrent
  threads (including free-threaded CPython) without holding manager locks across Python imports, and support isolated
  `PluginManager` instances via `ContextVar` activation.
- **Versioned plugin API contract:** enforce inclusive `(major, minor)` API version bounds before invoking module
  factories, allowing backwards-compatible minor additions (such as `1.1` cache actions and `1.2` output extensions) while
  rejecting incompatible majors.
- **Side-effect-free inspection and validation:** let frontends (`frit plugins`, `frit config check`, `frit config setup`,
  and MCP config tools) inspect available plugins, validate configuration options, and report missing `config_requirements`
  without instantiating or loading plugins into `PLUGIN_MANAGER`.
- **Safe cache invalidation:** capture active plugin state and immutable configurations in a cached `Environment` snapshot
  and delegate per-format version transitions to `FritPlugin.rom_info_cache_action()`.

## Non-Goals

- **Sandboxing or untrusted code isolation:** plugins are standard Python modules imported into the FRIT process; the
  plugin API does not restrict filesystem, network, or process access by plugin code.
- **Hot-reloading Python module source code (`importlib.reload`):** `unload_plugin_module()` and `reload_plugin_module()`
  tear down and re-instantiate plugin instances with new configuration, but leave the Python module imported in
  `sys.modules`.
- **Automatic runtime installation of third-party packages:** FRIT discovers installed distributions via `frit.plugins` entry
  points and loads configured module names, but does not install or manage Python packages.
- **User-facing CLI or MCP command plugins:** the plugin API covers the six `PluginKind` capabilities (`ROM`, `PATCH`,
  `CONTAINER`, `DAT`, `NAMING`, `DATABASE`). Adding new CLI subcommands or MCP tools is out of scope.
- **Proposing breaking changes to plugin API `1.2`:** this document captures the current as-implemented design as a
  baseline for future reviews and changes.

## Open Questions

None at this stage; this document baselines the existing implementation at plugin API version `1.2`. Any observed gaps or
future design work discovered during drafting will be recorded under Future Improvements or surfaced here for review.

## Critical User Journeys (CUJs)

### CUJ 1: Third-party format plugin discovery and lazy loading

- **Given:** a user installs a third-party Python package that declares a `[project.entry-points."frit.plugins"]` entry
  pointing to a valid plugin module targeting plugin API `1.x`, and has not disabled that module in `config.plugins`.
- **When:** the user runs a CLI command such as `frit rom info game.xyz`.
- **Then:** `frit.config.load_plugin_modules()` discovers the advertised module, imports and validates it, and instantiates
  its plugins in `UNLOADED` state without running `plugin_load()`. When `FORMAT_REGISTRY` is first read to detect
  `game.xyz`, it calls `PLUGIN_MANAGER.load_plugins(PluginKind.ROM)`, which stages format module imports outside the
  manager lock, loads required dependencies first, calls `plugin_load()` to register the format with the plugin as owner,
  and makes the format available for autodetection.

### CUJ 2: Configuring plugin options, priorities, and output extensions

- **Given:** a user sets plugin options in their configuration file under `plugins.<module>.<plugin_id>` (for example,
  `wii_common_key`, `priorities`, `preferred_extensions`, or a relative path on a `PATH_OPTION` field).
- **When:** the user runs `frit config check` and then runs a FRIT command.
- **Then:** `plugin_problems()` imports the enabled plugin modules and validates each plugin's dataclass configuration and
  `validate_format_options()` without modifying `PLUGIN_MANAGER`. At runtime, `load_plugin_modules()` resolves relative
  `PATH_OPTION` values against the config file directory (preserving `~` for the plugin to expand), instantiates the plugin
  with its frozen dataclass config, and registers formats with the overridden priorities and preferred extensions. Formats
  retrieve runtime options from the active manager via `active_plugin_config()`.

### CUJ 3: Live configuration reload in the MCP server

- **Given:** the MCP server is running with loaded plugins, including a plugin B that declares `requires=(PluginRef(...A),)`
  on plugin A.
- **When:** the user edits the configuration file to change plugin A's options or disable plugin A, and triggers a config
  reload.
- **Then:** `reload_plugin_modules(old, new)` refreshes advertised modules and applies disables, enables, batch reloads
  (`reload_plugins()`), and plugin unloads in order. Dependent plugin B is unloaded before A in reverse load order, its
  registrations are removed from tracked registries, and B is re-instantiated with its previous configuration as `BLOCKED`
  (if A was disabled) or automatically reloaded immediately once A reloads successfully.

### CUJ 4: Cache compatibility across a plugin version upgrade

- **Given:** the ROM disk cache contains entries recorded under an older `FRIT_PLUGIN_VERSION` for a format plugin, with
  matching `selection_signature` and `content_signature`.
- **When:** FRIT runs after upgrading the plugin and looks up a cached ROM entry.
- **Then:** `check_environment()` detects the version difference and calls `plugin.rom_info_cache_action(format_id,
  previous_version, current_version)` for each changed plugin, combining answers by taking the strongest invalidation
  (`REFRESH_ALL` > `REFRESH_METADATA` > `KEEP`). Built-in plugins default to `KEEP` and declare explicit version-crossing
  refreshes; third-party plugins default to `REFRESH_ALL` unless they override the hook.

### CUJ 5: Managed database fetch, populate, and inspection

- **Given:** a `DatabasePlugin` is enabled and `state-dir` is configured.
- **When:** a user runs `frit db update <db_id>` and later matches ROMs against `<db_id>`.
- **Then:** `load_plugin_modules()` injects `state_dir` and `cache.dat.mem_entries` into the plugin's
  `DatabasePluginConfig` (unless explicitly overridden). `fetch()` acquires cross-process and in-process locks (staging
  into a generation directory when `staged_fetch=True`), `populate()` parses sources into a new generation under
  `<state_dir>/<db_id>/parsed/` and atomically updates `current.json`, and `collection` serves a `_ParsedCollection` that
  keeps its generation alive until readers release it.

## Technical Plan (Architecture)

### High-Level System Architecture

FRIT separates plugin management into three layers that follow the repository's package dependency rules (`frit.core`
never imports `frit.config` or `frit.frontend`; `frit.config` imports only `frit.core`; frontends share code through
`frit.frontend._common`):

```text
+-------------------------------------------------------------------------+
| Frontends (frit-frontend-cli, frit-frontend-mcp, worker processes)      |
|  - Startup/reload: frit.config.{load,reload}_plugin_modules()           |
|  - Inspection/validation: frit.frontend._common.plugins                 |
|  - ROM cache keying: frit.frontend._common.rom_environment              |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
| Configuration Integration (frit.config.model, frit.config.plugins)      |
|  - Parses `plugins` section; resolves PATH_OPTION against base_dir      |
|  - Injects state_dir & cache.dat.mem_entries into DatabasePlugin config |
|  - Orchestrates initial load and 4-phase live reload on PluginManager   |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
| Core Plugin Framework (frit.core.plugin)                                |
|  - FritPluginModule protocol & API version check (PLUGIN_API_VERSION)   |
|  - FritPlugin base class, PluginRef dependency graph, PluginState FSM   |
|  - PluginManager (thread-safe, staged imports, weakref registry cleanup)|
|  - Entry-point discovery (group "frit.plugins") & BUILTIN_MODULES       |
+-----------------+----------------------------------+--------------------+
                  |                                  |
                  v                                  v
+--------------------------------------+  +-------------------------------+
| FormatPlugin & Tracked Registries    |  | DatabasePlugin                |
|  - FORMAT_REGISTRY    (ROM)          |  |  - frit.core.dat.plugin       |
|  - CONTAINER_REGISTRY (CONTAINER)    |  |  - database_plugins()         |
|  - PATCH_REGISTRY     (PATCH)        |  |  - fetch/discover/populate    |
|  - DATABASE_REGISTRY  (DAT)          |  |  - generationed DAT caches    |
|  - NameInfoRegistry   (NAMING)       |  |  - remote_collection / export |
+--------------------------------------+  +-------------------------------+
```

### Layer 1: Core Plugin Framework (`frit.core.plugin`)

#### Plugin Module Protocol and API Version Negotiation

A plugin module is an ordinary Python module matching the runtime-checkable `FritPluginModule` protocol:

- `FRIT_PLUGIN_API_MIN_VERSION`: `int | tuple[int, int]` (required). A bare integer `M` expands to `(M, 0)`.
- `FRIT_PLUGIN_API_MAX_VERSION`: `int | tuple[int, int]` (optional). A bare integer `M` expands to `(M, 2**32 - 1)`. If
  omitted, it defaults to `(min_major, 2**32 - 1)`.
- `FRIT_PLUGINS`: either a `Mapping[str, type[FritPlugin]]` or a callable factory `(major: int, minor: int) -> Mapping`.
- `FRIT_PLUGIN_MODULE_NAME`: display name string.
- `FRIT_PLUGIN_VERSION`: module version string (used for logging, reporting, and ROM cache compatibility checks).

`validate_plugin_module()` enforces that `major >= 1`, `0 <= minor <= 2**32 - 1`, `minimum <= maximum`, and
`minimum <= PLUGIN_API_VERSION <= maximum` (currently `(1, 2)`). Version bounds are checked **before** invoking a
`FRIT_PLUGINS` factory, so plugins can branch on `(major, minor)` and defer version-specific imports inside the factory.
Each entry in the resulting mapping is validated by `_validate_plugin()`:

- Plugin IDs must match `[A-Za-z0-9_-]+`.
- Values must be concrete (non-abstract) `FritPlugin` subclasses that define their own `META` (that is, declared `name`
  directly on the class, not merely inherited).
- A plugin cannot list itself in `requires`.

`validate_plugin_module()` returns an immutable `ValidatedPluginModule` snapshot with `FRIT_PLUGINS` frozen as a
`frozendict`.

#### Plugin Class Definition and Metadata (`FritPlugin`)

`FritPlugin[ConfigT = None]` uses `__init_subclass__` class parameters to declare static metadata stored on `cls.META`
(`_PluginMeta`, or a subclass passed via `meta=`):

- `name`: required on loadable plugin classes; omitted on intermediate base classes (which may not declare `config`,
  `requires`, or `config_requirements`).
- `config`: a dataclass type (should be frozen and keyword-only) or `None`.
- `requires`: sequence of unique, valid `PluginRef(module=..., plugin_id=...)` dependencies.
- `config_requirements`: mapping of init-able config field names to non-empty user-facing descriptions of the
  functionality lost when the option is omitted.

Fields in a config dataclass that hold a path or sequence of paths carry `metadata=PATH_OPTION`
(`frozendict({'frit.path': True})`), queried by `path_options(schema)`.

Plugins declare what capabilities they provide via six boolean properties (`plugin_provides_rom_formats`,
`plugin_provides_patch_formats`, `plugin_provides_container_formats`, `plugin_provides_dat_formats`,
`plugin_provides_naming_formats`, `plugin_provides_databases`), mapped to `PluginKind` by `_PROVIDES_PROPERTIES`.
Plugins implement `plugin_load()` (abstract), optionally override `plugin_unload()` (no-op by default), and optionally
override `rom_info_cache_action(format_id, previous_version, current_version)` (defaulting to `KEEP` for modules under
`BUILTIN_MODULES` and `REFRESH_ALL` for third-party modules).

#### Lifecycle and State Machine (`PluginState`)

Each known plugin `(module, plugin_id)` in a `PluginManager` has at most one live instance at a time and moves through
eight explicit states:

```text
  module loaded / instantiated
               |
               v
          +----------+  missing dep / cycle / hook error   +--------+
     +--->| UNLOADED |------------------------------------>| FAILED |
     |    +----+-----+                                     +---+----+
     |         |                                               ^
     |         | dep unavailable                               | plugin_load()
     |         v                                               | raises
     |    +----------+                                         |
     |    | BLOCKED  | (deps available -> UNLOADED;            |
     |    +----+-----+  if in _resume -> queued in _pending)   |
     |         |                                               |
     |         | unload / reload                               |
     |         |                                               |
     |    +----+-----+  load_plugins() / reload  +---------+   |
     |    | UNLOADED |-------------------------->| LOADING |---+
     |    +----------+                           +----+----+
     |                                                | success
     |                                                v
     |    +----------+                           +---------+
     |    | REMOVED  |<-- unload_plugin() -------| LOADED  |
     |    +----+-----+    (via UNLOADING)        +----+----+
     |         |                                      |
     |         | reload_plugin(s) /                   | shutdown()
     +---------+ reload_plugin_module()               v (via UNLOADING)
                                                +-----------+
                                                | SHUT_DOWN |
                                                +-----------+
```

Key lifecycle invariants:

- **Instantiation vs. loading:** `load_plugin_module()` imports the module, builds each non-excluded plugin's config
  dataclass (`_build_config()`), instantiates `plugin(config)`, and records the instance as `UNLOADED`. If config
  construction fails or `__init__()` raises `PluginUnavailable` or another exception, the error is logged and the plugin
  is skipped without aborting the rest of the module.
- **At-most-once hooks per instance:** `plugin_load()` runs at most once per instance; `plugin_unload()` runs at most
  once and only if `plugin_load()` completed without raising.
- **Registry cleanup guarantee:** if `plugin_load()` raises or after `plugin_unload()` runs (even if `plugin_unload()`
  raises), `PluginManager._cleanup(plugin)` calls `unregister_owner(plugin)` on every tracked registry.
- **Hook reentrancy guard:** `self._hooks` tracks active lifecycle hooks. Calling `load_plugins()` from inside
  `plugin_load()` is permitted (the currently `LOADING` plugin is skipped and dependents are `DEFERRED`), whereas
  unloading, reloading, or calling `refresh_advertised_modules()` inside a hook raises `PluginException`.

#### Dependency Resolution and Transitive Teardown

When `_load(ident, stack, immediate=...)` runs:

1. Each dependency `ref` in `plugin.META.requires` is resolved via `_resolve(dep, stack)`:
   - If `dep.module` is not loaded, it is automatically loaded without configuration if it is not disabled and is either
     in `default_modules` or in `_advertised_modules()`. Otherwise it returns `BLOCKED`.
   - If `dep.module` is loaded but does not provide `dep.plugin_id`, it returns `MISSING` (marking the dependent `FAILED`).
   - If `dep` is already on `stack`, a dependency cycle is detected: every plugin in the cycle is marked `FAILED`.
   - If `dep` is `UNLOADED`, `_load()` is called recursively.
2. If all dependencies are `LOADED`, the plugin transitions to `LOADING`, executes `plugin_load()`, and on success
   transitions to `LOADED` and appends `ident` to `_load_order`.
3. If any dependency is `BLOCKED`, the plugin becomes `BLOCKED`, records the blocking refs in `_blocked_on`, and (when
   `immediate=True`) adds itself to `_resume` so it will load automatically once unblocked.

When `_unload(targets)` runs (for `unload_plugin()`, `reload_plugins()`, or `unload_plugin_module()`):

- `_dependents(targets)` computes the transitive closure of plugins with live instances requiring any target.
- Every `LOADED` plugin in `targets | dependents` is unloaded in **reverse `_load_order`**.
- Targets become `REMOVED` (and their instances are discarded).
- Non-failed dependents that were `LOADED` are immediately re-instantiated with their stored config (`_configs`), added
  to `_resume`, and marked `BLOCKED` with updated `_blocked_on` refs.
- In `reload_plugins(changes)`, all targets are unloaded together, re-instantiated with new or `KEEP` configs, `_retry_blocked()`
  unblocks dependents whose requirements are satisfied, targets are loaded, and `_drain()` loads resumed dependents. Any
  target failures are collected into a single `PluginReloadError(failures)` raised after dependents have been processed.

#### Concurrency, Import Staging, and Multi-Manager Isolation

Python acquires per-module import locks during `importlib.import_module()`. Acquiring `PluginManager._lock` (`RLock`)
around imports would risk deadlock if another thread imported a module that called back into `PluginManager`.

`PluginManager._operation()` avoids this with a two-phase staging loop:

1. Under `self._lock`, `_imports_needed()` inspects current state and plans which plugin modules and `FormatPlugin`
   format modules must be imported for the operation (including transitive `requires` targets).
2. Outside `self._lock`, `_PreparedImports.read()` performs those imports using `_import_complete_module()`, which checks
   `getattr(module.__spec__, '_initializing', False)` to avoid consuming partially initialized modules during circular or
   cross-thread imports.
3. The loop repeats until `_imports_needed()` returns empty, then holds `self._lock` for the actual state transitions,
   publishing prepared declarations via the `_FORMAT_IMPORTS` `ContextVar` while `plugin_load()` runs.
4. `add_default_module()` uses a separate leaf lock (`_defaults_lock`) so module import code can register defaults
   without contending on `_lock`; `_settle()` drains `_defaults_changed` once `_lock` is released.
5. `track_registry()` / `untrack_registry()` use `_registries_lock` and store `weakref`s keyed by `id(registry)` so
   temporary or isolated registries can be garbage-collected without leaking.

A process-wide `PLUGIN_MANAGER` is pre-populated with the six `BUILTIN_MODULES` as default modules and registered with
`atexit.register(PLUGIN_MANAGER.shutdown)`. Isolated managers (for tests or library callers) use `with manager.activate():`,
which sets the `_ACTIVE_MANAGER` `ContextVar` read by `active_plugin_manager()` and `active_plugin_config()`.

#### Entry-Point Discovery

`discover_plugin_modules()` queries `importlib.metadata.entry_points(group='frit.plugins')`, rejects any entry point
whose value contains `:` (object references are logged and skipped because entry points must name modules), and returns
a sorted, deduplicated tuple of module names without importing them. `PluginManager` caches this set in `_advertised`
until `refresh_advertised_modules()` is called.

### Layer 2: Plugin Type Specializations and Registries

#### `FormatPlugin` and `FormatPluginConfig`

`FormatPlugin` is the standard base class for plugins of kinds `ROM`, `PATCH`, `CONTAINER`, `DAT`, and `NAMING`
(`PluginKind.DATABASE` is rejected). Subclasses declare `kind`, `registry` (zero-argument callable returning a
`FormatRegistry`), and `modules` (sequence of module names, each exporting a `FORMATS` sequence). `format_plugin()`
generates concrete `FormatPlugin` subclasses dynamically for plugin modules that expose many format modules.

Unless a subclass declares its own config dataclass, `FormatPlugin` defaults to `FormatPluginConfig`, which provides:

- `priorities: Mapping[str, int]`: per-canonical-format-ID priority overrides, validated to be integers `<= PRIORITY_LAST_RESORT`
  (`9999`) and converted to `frozendict`.
- `preferred_extensions: Mapping[str, str]`: per-canonical-format-ID output extension overrides (added in API `1.2`),
  rejected for `PluginKind.NAMING` and validated against `fmt.META.output_extensions`.

During `plugin_load()`, `FormatPlugin` reads the staged `_FormatDeclaration`, validates configured IDs and extensions
against the plugin's actual formats, and registers each format with `owner=self` (passing `priority` and
`preferred_extension` only when configured, preserving compatibility with pre-1.2 registries). On any exception,
`registry.unregister_owner(self)` rolls back partial registrations before re-raising.

Built-in ROM plugins that need additional runtime configuration or custom cache invalidation live in
`frit.core.formats._plugin/` (for example `WiiPlugin`, `DSPlugin`, `PSPPlugin`, `NeoSDPlugin`, `GameCubePlugin`,
`chd_plugin()`, and `PlatformDetectionPlugin`). Their format classes read configuration from the active manager via
`active_plugin_config()` (for example `wii_keys()`), rather than storing config in module globals.

#### Autodetection Registries (`_RegistryBase`)

`FORMAT_REGISTRY` (`ROMRegistry` / `AutodetectionRegistry`, `PluginKind.ROM`), `CONTAINER_REGISTRY`
(`LiteAutodetectionRegistry`, `PluginKind.CONTAINER`), `PATCH_REGISTRY` (`AutodetectionRegistry`, `PluginKind.PATCH`),
and `DATABASE_REGISTRY` (`DatabaseRegistry` / `LiteAutodetectionRegistry`, `PluginKind.DAT`) all inherit from
`_RegistryBase` in `frit.core.types.format`:

- **Lazy loading and ownership:** setting `plugin_manager` automatically calls `track_registry()`. Every read operation
  (lookups, iteration, `detect_format()`, `detection_signature()`, `init()`) calls `_load_plugins()` first, triggering
  `manager.load_plugins(self._plugin_kind)`. Each registration records its list of `owners`; a format stays registered
  until every owner has unregistered it.
- **Order-independent resolution and shadowing:** `_resolve()` sorts registrations by ascending registered `priority`.
  Two different formats claiming the same canonical ID or alias with the same priority raise `FormatConflict`. A format
  with a lower numeric priority shadows one with a higher numeric priority (logged at `INFO` level); unregistering the
  higher-priority format restores the shadowed one. Formats registered with `required=True` (such as `DATCache` for
  `frit-dat-cache-v1`) cannot be shadowed or unregistered.
- **Lazy view rebuild and generation counter:** registering or unregistering only marks `_dirty = True`. The next read
  rebuilds an immutable `_RegistryView` (active claims, extensions map, `detection_order`, case-insensitive lookup) and
  increments `generation` if active claims changed.
- **Output extension selection (API `1.2`):** `output_extension(fmt)` returns the registered `preferred_extension`, else
  the sole entry of `fmt.META.output_extensions`, else `''` for `any_extension` formats, else the shortest (then
  lexically first) output extension with a one-time warning per registration.
- **Cache signatures:** `detection_signature()` returns a deterministic sorted tuple of `(id, priority, aliases,
  member_class_qualnames)` used by `rom_environment`.

#### Filename Parser Plugins (`NameInfo` and `NameInfoRegistry`)

Filename parsers (`frit.core.file.naming`) use `FormatPlugin` with `PluginKind.NAMING` and `NameInfoRegistry`. Unlike
`FormatBase` subclasses, `NameInfo` subclasses declare `ID` and `_PRIO` directly rather than `META`, do not support
`preferred_extensions`, and signal non-matches by raising `ValueError`. `NameInfoRegistry` implements `TrackedRegistry`
and `FormatRegistry`, resolves duplicate IDs by lowest priority (rejecting equal priorities or priorities above
`PRIORITY_LAST_RESORT`), runs `parse_names()` in ascending `(priority, ID)` order, and exposes `generation`, `init()`,
`registrations(owner)`, and `detection_signature()` for `rom_environment`.

#### Managed Database Plugins (`DatabasePlugin`)

`DatabasePlugin[ConfigT: DatabasePluginConfig = DatabasePluginConfig]` in `frit.core.dat.plugin` provides
`PluginKind.DATABASE` without registering into a format registry. Instead, `database_plugins(manager)` loads
`PluginKind.DATABASE` plugins and indexes loaded `DatabasePlugin` instances by `DB_INFO.db_id` (first loaded wins on
duplicate `db_id`, with a warning; `'all'` is reserved).

- **Class parameters:** `db_id` (`[a-z0-9][a-z0-9_-]*`), `description`, `dat_format`, `homepage`, plus optional `remote`
  (default `False`), `exportable` (default `True`), `fetchable` (default `True`), and `staged_fetch` (default `False`,
  incompatible with `fetchable=False`). `__init_subclass__` enforces that `fetchable=True` plugins implement `_fetch()`
  and `fetchable=False` plugins omit `_fetch()` and implement `_discover()`.
- **Configuration:** defaults to `DatabasePluginConfig` (`state_dir`, `source_url`, `discover_paths`, `mem_entries`);
  custom configs must subclass `DatabasePluginConfig`.
- **Storage and concurrency:** data lives under `<state_dir>/<db_id>/` in `dats/` (or generationed `fetched/` when
  `staged_fetch=True`) and `parsed/` (generation directories named by `current.json`). `fetch()` and `populate()`
  serialize across threads with `_PATH_LOCKS` (`KeyedLock[Path]`) and across processes with `FileLock` (`fetch.lock`,
  `populate.lock`, `manifest.lock`).
- **Reader-safe generations:** `collection` returns a `_ParsedCollection` of `DATCache` objects whose generation lock
  is held via `_SharedRelease` and released by `weakref.finalize` when no collection or `DATCache` references the
  generation, preventing `populate()` from deleting files still open by readers (including on Windows).
- **Hooks:** subclasses customize behavior through `_fetch()`, `_discover()`, `_default_discover_paths()`,
  `_parse_paths()`, `_parse_sources()`, `_parse_options()`, `_source_key()`, `_export_sources()`, `_match_options()`,
  and `_remote_collection()`, and report progress via `FetchProgress` / `PopulateProgress`.

### Layer 3: Configuration and Frontend Integration

#### Configuration Schema and Loading (`frit.config`)

`Config.plugins` in `frit.config.model` maps validated Python module names to `PluginModuleSettings`:

- `False` or `None` (normalized to `False`): disable the entire module.
- `True`: enable the module with default settings.
- `Mapping[str, bool | None | Mapping[str, Any]]`: per-plugin-ID settings, where `False`/`None` excludes the plugin,
  `True` enables it with defaults, and a mapping supplies keyword arguments for its config dataclass.

`frit.config.plugins` synchronizes `Config` with a `PluginManager` (serialized per manager via `_MANAGER_LOCKS`):

- **Load order:** `load_plugin_modules(config, manager)` iterates `(*manager.default_modules, *config.plugins,
  *discover_plugin_modules())` in deduplicated order.
- **Path resolution & database defaults:** `_module_args()` resolves relative paths on fields marked with `PATH_OPTION`
  against `config.base_dir` (leaving `~`-prefixed paths untouched for the plugin to expand), and injects
  `state_dir=config.state_dir` and `mem_entries=config.cache.dat.mem_entries` into non-excluded `DatabasePlugin` configs
  unless explicitly overridden.
- **Error policy:** failure to disable or load a default module or a module explicitly listed in `config.plugins` raises
  `ConfigError`. Failure to load an unlisted advertised module is logged as a warning so a broken third-party package
  does not prevent FRIT from starting.
- **Live reload (`reload_plugin_modules(old, new, manager)`):** refreshes advertised modules and applies changes in four
  ordered phases:
  1. Unload and disable newly disabled modules (warning about affected dependents).
  2. Enable and load newly enabled modules.
  3. Batch-reload plugins in staying modules whose config or enabled state changed via a single
     `manager.reload_plugins(changes)` call.
  4. Unload newly disabled individual plugins in staying modules (warning about affected dependents).

#### Side-Effect-Free Inspection and Validation (`frit.frontend._common.plugins`)

Frontends need to inspect available plugins and validate configuration files without mutating `PLUGIN_MANAGER` or
running `plugin_load()` hooks. `frit.frontend._common.plugins` imports modules directly and calls
`validate_plugin_module()` to build immutable `ModuleDescription` and `PluginDescription` records:

- `describe_module()` / `describe_modules()`: lists default, advertised, and configured modules and records import or
  validation errors per module.
- `plugin_errors()` / `plugin_problems(config)`: instantiates each configured plugin's config dataclass and calls
  `validate_format_options()` for `FormatPlugin` subclasses, separating fatal errors from unknown-plugin-ID warnings.
- `plugin_report(config)`: produces the structured status report (module/plugin enabled status and `config_requirements`
  `specified`/`unspecified` status, omitting actual option values so secrets such as decryption keys are never exposed).

These helpers back `frit plugins`, `frit config check`, `frit config setup`, and the MCP server's configuration tools.

#### ROM Cache Environment Snapshotting (`frit.frontend._common.rom_environment`)

`current_environment()` builds an `Environment` snapshot for the active plugin manager covering every loaded plugin that
registers into `FORMAT_REGISTRY`, `CONTAINER_REGISTRY`, `PATCH_REGISTRY`, or `NAME_REGISTRY`, plus any plugin they
transitively `require`:

- `selection_signature`: SHA-256 digest of `('selection', registry_detection_signatures, plugin_configs,
  max_expanded_size, _REPORT_COMPATIBILITY)`.
- `content_signature`: SHA-256 digest of `('content', plugin_configs, max_expanded_size, _REPORT_COMPATIBILITY)`
  (omitting format priorities and preferred extensions, which do not affect already-identified ROM content).
- `versions`: mapping of `module:plugin_id` to `FRIT_PLUGIN_VERSION`, excluded from both signatures so upgrades can be
  evaluated incrementally.
- `name_parsers`: ordered tuple of active filename parser IDs.

To avoid recomputing this snapshot on every cache lookup, `_KEPT` caches `(Environment, counters, configs)` per
`PluginManager` in a `WeakKeyDictionary`. The cached snapshot is reused while `(manager.generation,
FORMAT_REGISTRY.generation, CONTAINER_REGISTRY.generation, PATCH_REGISTRY.generation, NAME_REGISTRY.generation,
get_max_expanded_size())` match and every plugin still holds the same `config` object. Caching is disabled for a manager
if any participating plugin replaced `self.config` (`PluginInfo.config_replaced`) or has mutable values anywhere in its
config tree (`_is_fixed()` checks frozen dataclasses, hashability, and recursive immutability of mappings/sequences/sets).

`check_environment(entry, kind, format_id)` compares the stored `RecordEnvironment` against `current_environment()`:

1. A signature mismatch (`selection_signature` for selection records and playlists, `content_signature` otherwise) returns
   `REFRESH_ALL`.
2. Identical `VERSION` and `versions` return `KEEP`.
3. A downgrade (cached `entry.version >= VERSION`) or changed plugin set returns `REFRESH_ALL`.
4. Otherwise, `_version_action()` calls `plugin.rom_info_cache_action(name, previous, version)` for each plugin whose
   version changed (for `format_id` if registered by that plugin, else for all formats registered by that plugin) and
   returns the strongest action (`REFRESH_ALL` > `REFRESH_METADATA` > `KEEP`), memoized in `_ACTIONS` (capped at 16,384
   entries per environment).

#### Frontend Startup and Worker Processes

- **CLI (`frit.frontend.cli.core`):** calls `load_plugin_modules(config)` once during command initialization.
- **MCP server (`frit.frontend.mcp.server`):** calls `load_plugin_modules(config)` at startup and
  `reload_plugin_modules(old, new)` on configuration reloads.
- **Worker processes (`frit.frontend._common.workers`, `frit.frontend.mcp._dispatch`):** because `PluginManager` state
  and `_ACTIVE_MANAGER` do not cross process boundaries, each spawned worker process initializes its own `PLUGIN_MANAGER`
  by calling `load_plugin_modules(config)` before scanning or processing ROMs.

## Alternatives Considered

### Alternative A: Import-Time Auto-Registration of Formats

Format classes could register themselves into global registries automatically in `__init_subclass__` or via a class
decorator when their module is imported.

- **Pros:** Less boilerplate for format authors; no need for `FORMATS` tuples or `FormatPlugin` wrappers.
- **Cons:** Importing any format module mutates process-wide registries immediately, which breaks lazy loading, prevents
  users from disabling built-in formats before they register, leaks state across isolated `PluginManager` instances, and
  leaves no owner record for automatic cleanup on unload or failed load.
- **Reason for Rejection:** Rejected by author: explicit plugin-owned registration in `plugin_load()` keeps module
  imports side-effect-free, supports multi-manager isolation, and guarantees cleanup via `unregister_owner()`.

### Alternative B: Holding `PluginManager._lock` Across Python Module Imports

`PluginManager` could hold its `RLock` throughout `load_plugin_module()`, `load_plugins()`, and `reload_plugins()` while
calling `importlib.import_module()`.

- **Pros:** Simpler implementation with no `_PreparedImports`, `_imports_needed()` planning loop, or `_FORMAT_IMPORTS`
  context variable.
- **Cons:** Python holds per-module import locks during `import_module()`. Acquiring `_lock` before Python's import lock
  creates a classic lock-order inversion deadlock whenever another thread imports a module whose initialization calls
  into `PluginManager` (for example `add_default_module()` or reading a registry), especially on free-threaded CPython.
- **Reason for Rejection:** Rejected by author: two-phase staging in `_operation()` keeps all imports outside `_lock`
  and guards against partially initialized modules via `__spec__._initializing`.

### Alternative C: Load-Order-Dependent (Last-Registered-Wins) Format Resolution

Registries could allow any newly registered format to overwrite an existing format with the same ID or alias based on
registration order.

- **Pros:** Plugin authors would not need to choose distinct priorities when overriding an existing ID or alias.
- **Cons:** Format lookup and autodetection would depend on plugin load order, which varies with entry-point discovery
  and user configuration order. Accidental ID collisions between third-party plugins would silently shadow formats, and
  unloading an overriding plugin would not cleanly restore the previous format.
- **Reason for Rejection:** Rejected by author: priority-based shadowing with `FormatConflict` on equal priority makes
  active format resolution independent of load order and restores shadowed formats automatically when a higher-priority
  plugin unloads.

### Alternative D: Module-Level Globals for Plugin Configuration

Plugins such as `WiiPlugin` could write parsed options (for example decryption keys) into module-level globals read by
format classes.

- **Pros:** Direct variable access inside format classes with no `ContextVar` lookup.
- **Cons:** Multiple `PluginManager` instances in the same process (such as concurrent tests or library callers) would
  overwrite each other's configuration, and unloading a plugin would require custom global teardown logic prone to races.
- **Reason for Rejection:** Rejected by author: `active_plugin_manager()` and `active_plugin_config()` scope runtime
  configuration to the active `PluginManager` while defaulting transparently to `PLUGIN_MANAGER`.

### Alternative E: Relying Solely on Package Metadata (`frit-core` Version Specifiers) for Compatibility

Plugin compatibility could be enforced only through Python distribution dependency specifiers (`frit-core>=X,<Y`) rather
than explicit `FRIT_PLUGIN_API_MIN_VERSION` / `FRIT_PLUGIN_API_MAX_VERSION` module attributes.

- **Pros:** No custom version-negotiation protocol or `FRIT_PLUGINS` factory signature.
- **Cons:** Packaging metadata does not protect against manually configured modules, local source modules, or mismatched
  environments, and cannot let a single plugin module branch cleanly on minor API additions (such as `1.1` cache actions
  or `1.2` output extensions) while still supporting `1.0`.
- **Reason for Rejection:** Rejected by author: checking inclusive `(major, minor)` bounds against `PLUGIN_API_VERSION`
  before calling a `FRIT_PLUGINS(major, minor)` factory provides deterministic runtime validation and gradual minor-API
  adoption.

### Alternative F: Always Invalidating Cached ROM Entries on Any Plugin Version Change

`rom_environment` could include `FRIT_PLUGIN_VERSION` directly in `selection_signature` and `content_signature` instead
of delegating version transitions to `rom_info_cache_action()`.

- **Pros:** Simpler cache validation logic with zero risk of a plugin omitting a required invalidation rule.
- **Cons:** Every patch or minor release of `frit-core` bumps `VERSION` for all six `BUILTIN_MODULES`, which would
  invalidate every cached ROM entry and force users to re-hash entire collections even when a format did not change.
- **Reason for Rejection:** Rejected by author: separating versions from signatures and calling `rom_info_cache_action()`
  keeps built-in upgrades fast (`KEEP` by default with explicit refresh transitions) while keeping third-party plugins
  safe by default (`REFRESH_ALL`).

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Security and Privacy:**
  - Plugins are trusted local Python code executed in-process; no sandboxing is provided or claimed.
  - Sensitive plugin options (such as console decryption keys or API keys) are marked `repr=False` on their config
    dataclasses, are hashed into SHA-256 digests in `rom_environment` rather than stored in plaintext in the ROM cache,
    and are never emitted by `plugin_report()` (which reports only `specified` or `unspecified` for `config_requirements`).
- **Performance and Latency:**
  - Lazy loading defers importing format modules until a registry of that `PluginKind` is actually read.
  - `_RegistryBase` caches its derived `_RegistryView` until registrations change.
  - `current_environment()` caches the `Environment` snapshot per `PluginManager` via `generation` counters when all
    participating plugins use deeply immutable configurations (`_is_fixed()`), avoiding tens of milliseconds of snapshot
    recomputation on each ROM cache lookup.
- **Concurrency and Cross-Platform Correctness:**
  - `PluginManager`, `_RegistryBase`, `NameInfoRegistry`, and `DatabasePlugin` are thread-safe under both standard GIL
    CPython and free-threaded CPython builds.
  - `DatabasePlugin` coordinates `fetch()` and `populate()` across threads (`KeyedLock`) and processes (`FileLock`), and
    uses generationed directories with atomic `current.json` replacement and `_SharedRelease` / `weakref.finalize` so
    open reader handles on Windows never block updates or observe partial writes.
- **Backward Compatibility:**
  - `PLUGIN_API_VERSION` follows `(major, minor)` compatibility: minor increments are backwards-compatible and must not
    break existing `1.x` plugins or registries (for example, `FormatPlugin.plugin_load()` passes `preferred_extension`
    to `registry.register()` only when configured).

## Risks & Mitigations

- **Stale ROM cache on built-in plugin changes:** Because built-in plugins default to `ROMInfoCacheAction.KEEP`, a
  change to format detection, hashing, or metadata that forgets to update `rom_info_cache_action()` can serve stale
  cached entries. Mitigated by repository rules in `AGENTS.md`, `PlatformDetectionPlugin` helpers, the core-wide
  `_REPORT_COMPATIBILITY` revision counter, and third-party plugins defaulting to `REFRESH_ALL`.
- **Silent cache performance degradation from mutable plugin configs:** If a third-party plugin uses a non-frozen
  dataclass, stores a mutable container in its config, or replaces `self.config` after `__init__`, `current_environment()`
  disables snapshot caching for that manager to stay correct, adding tens of milliseconds per lookup. Mitigated by
  explicit guidance in `doc/PLUGIN_DEVELOPMENT.md` and defensive `_is_fixed()` / `config_replaced` detection.
- **Duplicate `db_id` tie-breaking in `database_plugins()`:** Unlike format registries (which raise `FormatConflict` on
  equal-priority collisions), `database_plugins()` keeps the first loaded plugin for a given `db_id` in
  `PluginManager.plugins()` order and logs a warning. If two third-party plugins claim the same `db_id`, the winner
  depends on module load order.
- **No Python source hot-reload:** `reload_plugin_module()` re-instantiates plugins with updated configuration but keeps
  the imported Python module object in `sys.modules`. Users upgrading installed packages while the MCP server is running
  must restart the server to pick up new Python code.

## Future Improvements

- **Deterministic collision handling for `DatabasePlugin` IDs:** Consider raising `PluginException` or introducing
  explicit priority/conflict rules if third-party database plugins frequently overlap on `db_id`.
- **Warning or diagnostic on non-frozen plugin configs:** `frit config check` or `plugin_problems()` could surface a
  diagnostic warning when a loaded format/naming plugin uses a mutable configuration that disables `rom_environment`
  snapshot caching.

--------------------------------------------------------------------------------

### Additional Resources

- `doc/PLUGIN_DEVELOPMENT.md`: developer guide for writing plugin modules, format plugins, database plugins, and
  filename parsers.
- `doc/user/PLUGINS.md`: user overview and catalog of the six built-in plugin modules and their plugin IDs.
- `doc/user/CONFIG.md`: schema and user documentation for the `plugins` configuration section and format priorities.
- `doc/designs/disk-cache.md`: design of the ROM disk cache and how `rom_environment` and `rom_info_cache_action()`
  interact with persistent cache entries.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Because this document baselines the existing plugin APIs at version `1.2`, no production code changes are proposed. The
inventory below maps every file that implements, integrates, documents, and tests the current design.

### Existing Implementation Inventory

#### 1. Core Plugin Framework

- **`packages/frit-core/frit/core/plugin.py`** (Implemented): defines `PLUGIN_API_VERSION` (`(1, 2)`), `FritPlugin`,
  `FormatPlugin`, `FormatPluginConfig`, `format_plugin()`, `FritPluginModule`, `ValidatedPluginModule`,
  `validate_plugin_module()`, `validate_format_priorities()`, `validate_format_options()`, `PluginKind`, `PluginState`,
  `PluginRef`, `PluginInfo`, `PluginModuleInfo`, `PluginConfigRequirement`, `ROMInfoCacheAction`, `PATH_OPTION`,
  `path_options()`, `TrackedRegistry`, `FormatRegistry`, `PluginManager` (with `_operation()` import staging and
  dependency resolution), `discover_plugin_modules()`, `BUILTIN_MODULES`, `PLUGIN_MANAGER`, `active_plugin_manager()`,
  `active_plugin_config()`, and the module-level convenience functions.

#### 2. Plugin Type Specializations and Registries

- **`packages/frit-core/frit/core/types/format.py`** (Implemented): defines `FormatBase`, `_FormatMeta`,
  `CompoundFormat`, `FormatMatch`, `FormatConflict`, `PRIORITY_*` constants, `_RegistryBase` (lazy plugin loading,
  weakref tracking, owner cleanup, priority shadowing, `generation`, `detection_signature()`, `output_extension()`),
  `AutodetectionRegistry`, and `LiteAutodetectionRegistry`.
- **`packages/frit-core/frit/core/registry.py`** (Implemented): instantiates `FORMAT_REGISTRY` (`ROMRegistry`),
  `CONTAINER_REGISTRY`, and `PATCH_REGISTRY` bound to `PLUGIN_MANAGER`.
- **`packages/frit-core/frit/core/dat/registry.py`** (Implemented): defines `DatabaseRegistry` and instantiates
  `DATABASE_REGISTRY` (`PluginKind.DAT`).
- **`packages/frit-core/frit/core/file/naming/_base.py`** (Implemented): defines `NameInfo` and `NameInfoRegistry`
  (`PluginKind.NAMING`, priority ordering, `detection_signature()`, `generation`) and instantiates the global `_REGISTRY`.
- **`packages/frit-core/frit/core/dat/plugin.py`** (Implemented): defines `DatabasePlugin`, `DatabasePluginConfig`,
  `DatabaseInfo`, `_DatabasePluginMeta`, `FetchOptions`, `FetchProgress`, `PopulateProgress`, `PopulateResult`,
  `DatabaseError` / `DatabaseConfigError` / `DatabaseParseError`, generationed fetch/parse storage with `FileLock` and
  `_SharedRelease`, and `database_plugins()` / `database_plugin()`.
- **`packages/frit-core/frit/core/formats/_plugin/`** (`__init__.py`, `cache.py`, `chd.py`, `ds.py`, `neosd.py`,
  `psp.py`, `rvz.py`, `wii.py`) (Implemented): custom `FormatPlugin` subclasses and config dataclasses for built-in ROM
  formats that require runtime options (such as decryption keys or conversion settings) or custom `rom_info_cache_action()`
  rules.

#### 3. Built-In Plugin Modules (`BUILTIN_MODULES`)

- **`packages/frit-core/frit/core/file/container/__init__.py`** (Implemented): built-in container format plugins.
- **`packages/frit-core/frit/core/file/patch/__init__.py`** (Implemented): built-in patch format plugins.
- **`packages/frit-core/frit/core/formats/__init__.py`** (Implemented): built-in ROM format plugins.
- **`packages/frit-core/frit/core/file/naming/__init__.py`** (Implemented): built-in filename parser plugins.
- **`packages/frit-core/frit/core/dat/formats/__init__.py`** (Implemented): built-in DAT format plugins (and direct
  `required=True` registration of `DATCache`).
- **`packages/frit-core/frit/core/dat/databases/__init__.py`** (Implemented): built-in managed database plugins.

#### 4. Configuration and Frontend Integration

- **`packages/frit-config/frit/config/model.py`** (Implemented): defines `Config.plugins`, validates module names,
  normalizes `null` to `false`, and records `base_dir` for relative path resolution.
- **`packages/frit-config/frit/config/plugins.py`** (Implemented): implements `configured_plugin_settings()`,
  `plugin_status()`, `requirement_status()`, `PATH_OPTION` resolution, `DatabasePlugin` default injection (`state_dir`,
  `mem_entries`), `load_plugin_modules()`, and 4-phase `reload_plugin_modules()`.
- **`packages/frit-frontend-common/frit/frontend/_common/plugins.py`** (Implemented): side-effect-free
  `describe_module()`, `describe_modules()`, `plugin_errors()`, `plugin_problems()`, and `plugin_report()`.
- **`packages/frit-frontend-common/frit/frontend/_common/rom_environment.py`** (Implemented): implements `Environment`,
  `_REPORT_COMPATIBILITY`, `_is_fixed()` immutability checks, `_KEPT` snapshot caching, `current_environment()`,
  `record_environment()`, and `check_environment()`.
- **`packages/frit-frontend-common/frit/frontend/_common/config.py`** and **`workers.py`** (Implemented): validates
  plugin configuration during config checks and initializes plugins in spawned worker processes.
- **`packages/frit-frontend-cli/frit/frontend/cli/core.py`**, **`plugins.py`**, **`config/check.py`**, and
  **`config/setup/`** (`__init__.py`, `_plugins.py`) (Implemented): CLI startup loading, `frit plugins` reporting,
  `frit config check` validation, and interactive `frit config setup` plugin editing.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/server.py`**, **`_configuration.py`**, **`_dispatch.py`**, and
  **`tools/config.py`** (Implemented): MCP startup loading, live configuration reload, worker initialization, config
  validation, and plugin status reporting.

#### 5. Test Suite Coverage

- **`tests/core/test_plugin.py`**: core `PluginManager`, module validation, API version bounds, lifecycle states,
  dependency resolution, cycles, reload, concurrency, and `FormatPlugin` options.
- **`tests/core/dat/test_plugin.py`**: `DatabasePlugin` lifecycle, staging, locking, generations, discovery, export, and
  `database_plugins()`.
- **`tests/core/file/naming/test_plugins.py`**: `NameInfoRegistry` plugin registration, priorities, and cleanup.
- **`tests/config/test_plugins.py`**: `load_plugin_modules()`, `reload_plugin_modules()`, `PATH_OPTION` resolution, and
  database default injection.
- **`tests/frontend/_common/test_plugins.py`** and **`tests/frontend/_common/test_rom_environment.py`**: inspection,
  validation, `Environment` snapshotting, immutability checks, and `rom_info_cache_action()` dispatch.
- **`tests/frontend/cli/test_plugins.py`** and **`tests/frontend/cli/config/test_edit_plugins.py`**: CLI plugin report
  and setup flows.

### Verification Plan

For changes touching the plugin APIs or this design document:

- **Targeted Unit Tests (when plugin code changes):**
  `uv run --no-group pex-bootstrap --locked pytest tests/core/test_plugin.py tests/core/dat/test_plugin.py
  tests/core/file/naming/test_plugins.py tests/config/test_plugins.py tests/frontend/_common/test_plugins.py
  tests/frontend/_common/test_rom_environment.py tests/frontend/cli/test_plugins.py
  tests/frontend/cli/config/test_edit_plugins.py`
- **Full Test Suite & Free-Threaded Verification (when code changes):**
  `uv run --no-group pex-bootstrap --locked pytest` and free-threaded CPython run per `AGENTS.md`.
- **Documentation & Repository Checks (for this design document):**
  - `uv run --no-group pex-bootstrap --locked rumdl check .`
  - `uv run --no-group pex-bootstrap --locked typos .`
  - `uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files`
  - `uv run --no-group pex-bootstrap --locked reuse lint`

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
