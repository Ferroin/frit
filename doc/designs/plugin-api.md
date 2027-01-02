# FRIT Plugin APIs

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-25

--------------------------------------------------------------------------------

## Overview

FRIT is a Python library, command-line tool, and MCP server that identifies ROM files, inspects archives and patches,
parses ROM filenames, and matches collections against DAT (ROM catalog and checksum database) files and managed
databases. Almost all format support and managed database support in FRIT—including the built-in implementations—is
delivered through its plugin system.

This document is a baseline design document for the plugin APIs, updated to version `1.8`. It records the problem the plugin
system solves, its invariants, its architecture across three layers, the trade-offs behind the current design, and the
code inventory that implements it:

- **Core plugin framework (`frit.core.plugin`):** the plugin module protocol, API version negotiation, `FritPlugin`
  lifecycle and state machine, dependency resolution, `PluginManager` concurrency and import staging, entry-point
  discovery, and ROM cache invalidation hooks.
- **Plugin type specializations:** `FormatPlugin` and the autodetection registries (`FORMAT_REGISTRY`,
  `CONTAINER_REGISTRY`, `PATCH_REGISTRY`, `DATABASE_REGISTRY`), filename parser plugins and `NameInfoRegistry`,
  `DatabasePlugin` and managed database storage/discovery, and custom format plugin subclasses with runtime options such
  as decryption keys.
- **Configuration and frontend integration:** the `plugins` configuration section and `load_plugin_modules()` /
  `reload_plugin_modules()` in `frit.config`, manager-isolated inspection and validation in `frit.frontend._common.plugins`,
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
- **DAT:** a catalog of known ROMs with their sizes and hashes (such as No-Intro, Redump, or TOSEC databases) used to
  identify and match ROM collections.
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
3. **Order-independent detection and deterministic teardown:** when multiple plugins register formats—or when a
   long-lived process like the MCP server reloads configuration—autodetection must not depend on plugin load order, and
   unloading or failing a plugin must leave no dangling registrations or broken dependents.
4. **API evolution across third-party packages:** third-party plugins are released independently of `frit-core` and need a
   defined compatibility boundary so FRIT can reject incompatible modules deterministically and plugins can adapt to minor
   API additions.
5. **Cache validity across plugin changes:** persistent ROM caches must invalidate or refresh cached reports and hashes
   when plugins are added, removed, reconfigured, or upgraded, without forcing every unchanged format to re-hash files on
   every release.

## Goals

- **Uniform plugin model for built-in and third-party code:** deliver all built-in ROM, patch, container, DAT, filename
  parser, and managed database implementations through the same plugin API used by third-party packages, with no special
  built-in registration path (except `frit-dat-cache-v1` and built-in plugins defaulting to `ROMInfoCacheAction.KEEP`).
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
  `PluginManager` instances for plugin lifecycle and configuration via `ContextVar` activation (note that default format
  registries remain process-global unless isolated registries are wired explicitly; see Risks & Mitigations).
- **Versioned plugin API contract:** enforce inclusive `(major, minor)` API version bounds before invoking module
  factories, allowing backwards-compatible minor additions while rejecting incompatible majors. The additions so far are
  cache actions (`1.1`), output extensions (`1.2`), roles of auxiliary files (`1.3`), canonical data (`1.4`), the derived
  libretro ID (`1.5`), trimming rules with the hooks of `FlatROM` for data that follows a ROM (`1.6`), and whether the
  header of a ROM is required (`1.7`), and conversion options (`1.8`).
- **Manager-isolated inspection and validation:** let frontends (`frit plugins`, `frit config check`, `frit config setup`,
  and MCP config tools) inspect available plugins, validate configuration options, and report missing `config_requirements`
  without instantiating or loading plugins into `PLUGIN_MANAGER`.
- **Granular cache invalidation:** capture active plugin state and immutable configurations in a cached `Environment`
  snapshot and delegate per-format version transitions to `FritPlugin.rom_info_cache_action()`.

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
- **Proposing breaking changes to plugin API `1.8`:** this document captures the current as-implemented design as a
  baseline for future reviews and changes.

## Open Questions

None.

## Critical User Journeys (CUJs)

### CUJ 1: Third-party format plugin discovery and lazy loading

- **Given:** a user installs a third-party Python package that advertises a valid plugin module targeting plugin API `1.x`
  via the `frit.plugins` entry point group, and has not disabled that module in configuration.
- **When:** the user runs a CLI command such as `frit rom info game.xyz`.
- **Then:** FRIT discovers, validates, and initializes the module's plugins without running `plugin_load()` at startup.
  When ROM format autodetection first runs for `game.xyz`, FRIT loads only the ROM format plugins (and any plugins they
  require), registers the third-party format with the plugin as its owner, and detects `game.xyz` without eagerly loading
  unrelated plugin kinds.

### CUJ 2: Configuring plugin options, priorities, and output extensions

- **Given:** a user sets plugin options in their configuration file under `plugins.<module>.<plugin_id>` (for example,
  `wii_common_key`, `priorities`, `preferred_extensions`, or a relative path on a `PATH_OPTION` field).
- **When:** the user runs `frit config check` and then runs a FRIT command.
- **Then:** `frit config check` reports any invalid plugin options, unknown format IDs, or invalid output extensions
  without mutating `PLUGIN_MANAGER` or running `plugin_load()`. At runtime, FRIT resolves relative `PATH_OPTION` paths
  against the configuration file's directory (preserving `~` for the plugin to expand), initializes the plugin with its
  configuration, applies the overridden priorities and preferred extensions during format registration, and makes the
  configured options available to the format via `active_plugin_config()`.

### CUJ 3: Live configuration reload in the MCP server

- **Given:** the MCP server is running with loaded plugins, including a plugin B that declares a dependency on plugin A.
- **When:** the user edits the configuration file to change plugin A's options or disable plugin A, and reloads the
  server's configuration.
- **Then:** FRIT refreshes advertised modules and applies module/plugin disables, enables, and config updates in a single
  coordinated pass. Dependent plugin B is unloaded before A in reverse load order, its format registrations are removed,
  and B is left `BLOCKED` (if A was disabled) or automatically reloaded with its existing configuration once A reloads.

### CUJ 4: Cache compatibility across a plugin version upgrade

- **Given:** the ROM disk cache contains entries recorded under an older `FRIT_PLUGIN_VERSION` for a format plugin, while
  the active formats, priorities, and plugin configurations are otherwise unchanged.
- **When:** FRIT runs after upgrading the plugin and looks up a cached ROM entry.
- **Then:** FRIT asks each upgraded plugin via `rom_info_cache_action(format_id, previous_version, current_version)`
  whether cached data can be kept (`ROMInfoCacheAction.KEEP`), needs metadata refreshed
  (`ROMInfoCacheAction.REFRESH_METADATA`), or must be fully recomputed (`ROMInfoCacheAction.REFRESH_ALL`), applying the
  strongest invalidation requested by any changed plugin. Built-in plugins default to `ROMInfoCacheAction.KEEP` with
  explicit refresh rules; third-party plugins default to `ROMInfoCacheAction.REFRESH_ALL`.

### CUJ 5: Managed database fetch, populate, and inspection

- **Given:** a managed database plugin is enabled and `state-dir` is configured.
- **When:** a user runs `frit db update <db_id>` and later matches ROMs against `<db_id>`.
- **Then:** FRIT supplies the configured `state_dir` and DAT cache memory limit to the plugin by default, serializes
  fetching and parsing across threads and processes, publishes the parsed DAT caches atomically as a new generation under
  `<state_dir>/<db_id>/parsed/`, and keeps any generation currently open by readers intact until those readers finish.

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
`minimum <= PLUGIN_API_VERSION <= maximum` (currently `(1, 8)`). Version bounds are checked **before** invoking a
`FRIT_PLUGINS` factory, so plugins can branch on `(major, minor)` and defer version-specific imports inside the factory.
Each entry in the resulting mapping is validated against three rules:

- Plugin IDs must match `[A-Za-z0-9_-]+`.
- Values must be concrete (non-abstract) `FritPlugin` subclasses that define their own `META` (that is, declared `name`
  directly on the class, not inherited).
- A plugin cannot list itself in `requires`.

`validate_plugin_module()` returns an immutable `ValidatedPluginModule` snapshot with `FRIT_PLUGINS` frozen as a
`frozendict`.

#### Plugin Class Definition and Metadata (`FritPlugin`)

`FritPlugin[ConfigT = None]` uses `__init_subclass__` class parameters to declare static metadata stored on `cls.META`
(which plugin base classes can extend by passing a custom metadata subclass via `meta=`):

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
`plugin_provides_naming_formats`, `plugin_provides_databases`), corresponding one-to-one with `PluginKind`.
Plugins implement `plugin_load()` (abstract), optionally override `plugin_unload()` (no-op by default), and optionally
override `rom_info_cache_action(format_id, previous_version, current_version)` (returning a `ROMInfoCacheAction` value,
defaulting to `ROMInfoCacheAction.KEEP` for modules under `BUILTIN_MODULES` and `ROMInfoCacheAction.REFRESH_ALL` for
third-party modules).

#### Lifecycle and State Machine (`PluginState`)

Each known plugin `(module, plugin_id)` in a `PluginManager` has at most one live instance at a time and moves through
eight explicit states:

```text
  module loaded / instantiated
               |
               v
          +----------+  missing dep / cycle / hook error   +--------+
  +------>| UNLOADED |------------------------------------>| FAILED |
  |  +--->+--+----+--+                                     +---+----+
  |  |       |    |                                          ^      |
  |  | deps  |    | load_plugins() / reload                  |      |
  |  | avail |    v                                          |      |
  |  |  +----+  +---------+                                  |      |
  |  |  |       | LOADING |----------------------------------+      |
  |  |  |       +----+----+   plugin_load() raises                  |
  |  |  |            | success                                      |
  |  |  | dep        v                                              |
  |  |  | unavail +---------+  unload / shutdown  +-----------+     |
  |  |  |         | LOADED  |-------------------->| UNLOADING |     |
  |  |  |         +---------+                     +--+-----+--+     |
  |  v  |                                            |     |        |
  | +---------+                       unload_plugin()|     |shutdown()
  +-| BLOCKED |                                      v     v        |
    +---------+                                +---------+ +-----------+
       |                                       | REMOVED | | SHUT_DOWN |
       | (reload return to UNLOADED)           +----+----+ +-----------+
       |                                            |               |
       +--------------------------------------------+---------------+
             reload_plugin(s) / reload_plugin_module()
             (from REMOVED or FAILED; SHUT_DOWN is terminal)
```

Note: `shutdown()` transitions all `LOADED` plugins through `UNLOADING` to `SHUT_DOWN` in reverse load order and marks
the manager closed (non-`LOADED` plugins are not unloaded and no further loads are permitted).

Key lifecycle invariants:

- **Instantiation vs. loading:** `load_plugin_module()` imports the module, constructs each non-excluded plugin's config
  dataclass, instantiates `plugin(config)`, and records the instance as `UNLOADED`. If config construction fails or
  `__init__()` raises `PluginUnavailable` (the exception a plugin raises when required runtime or system dependencies
  are missing, logged at `INFO` level rather than as an unexpected error) or another exception, the error is logged and
  the plugin is skipped without aborting the rest of the module. Because skipped plugins have no instance in the manager
  while their module is loaded, a dependent plugin that requires one sees it as `FAILED` (indistinguishable from a
  missing plugin ID).
- **At-most-once hooks per instance:** `plugin_load()` runs at most once per instance; `plugin_unload()` runs at most
  once and only if `plugin_load()` completed without raising.
- **Registry cleanup guarantee:** if `plugin_load()` raises or after `plugin_unload()` runs (even if `plugin_unload()`
  raises), `PluginManager` calls `unregister_owner(plugin)` on every tracked registry.
- **Hook reentrancy guard:** calling `load_plugins()` from inside `plugin_load()` is permitted (the currently `LOADING`
  plugin is skipped, and unstaged imports are deferred as described under Concurrency below). Calling unload, reload, or
  `refresh_advertised_modules()` inside `plugin_load()` or `plugin_unload()` raises `PluginException`.

#### Dependency Resolution and Transitive Teardown

When `PluginManager` loads an `UNLOADED` plugin:

1. Each dependency `ref` in `plugin.META.requires` is resolved first:
   - If `ref.module` is not loaded, it is automatically loaded without configuration if it is not disabled and is either
     a default module or an advertised module. Otherwise the dependency is unavailable and the dependent becomes `BLOCKED`.
   - If `ref.module` is loaded but does not provide `ref.plugin_id`, the dependent is marked `FAILED`.
   - If a dependency cycle is detected on the active resolution stack, every plugin in the cycle is marked `FAILED`.
   - If the dependency is `UNLOADED`, it is loaded recursively first.
2. Once all dependencies are `LOADED`, the plugin transitions to `LOADING`, executes `plugin_load()`, and on success
   transitions to `LOADED` and is appended to the manager's load order.
3. If any dependency is unavailable, the plugin becomes `BLOCKED`, records the blocking refs in `PluginInfo.blocked_on`,
   and—if it was previously `LOADED` or requested by an explicit reload (`reload_plugins()` / `reload_plugin_module()`,
   as opposed to lazy `load_plugins()`)—is queued to reload automatically as soon as all dependencies become available
   again.

When unloading or reloading plugins (`unload_plugin()`, `reload_plugins()`, or `unload_plugin_module()`):

- `PluginManager` computes the transitive closure of plugins with live instances requiring any target.
- Every `LOADED` plugin in that closure is unloaded in **reverse load order**.
- Unloaded targets become `REMOVED` and their instances are discarded.
- Non-failed dependents that were `LOADED` are re-instantiated with their previous configuration, marked `BLOCKED`, and
  flagged to resume automatically once their dependencies are available again.
- `reload_plugins(changes)` accepts a mapping from `(module, plugin_id)` pairs to new keyword-argument mappings, `None`
  for no configuration, or the `frit.core.plugin.KEEP` sentinel to reuse the plugin's last configuration. Any plugin
  provided by a loaded module—including `REMOVED`, `BLOCKED`, `FAILED`, or previously excluded plugins—may be reloaded.
  All targets are unloaded together, re-instantiated, unblocked dependents are re-evaluated, targets are loaded, and
  resumed dependents are loaded. Any target failures are collected into a single `PluginReloadError(failures)` raised
  after dependents have been processed.

#### Concurrency, Import Staging, and Multi-Manager Isolation

Python acquires per-module import locks during `importlib.import_module()`. Holding `PluginManager`'s reentrant lock
across imports would risk deadlock if another thread imported a module that called back into `PluginManager`.

`PluginManager` avoids this with a two-phase import-staging protocol:

1. Under the manager lock, it inspects current state and plans which plugin modules and `FormatPlugin` format modules
   must be imported for the operation (including transitive `requires` targets).
2. Outside the manager lock, it performs those imports, skipping any module still mid-initialization so circular or
   cross-thread imports never consume incomplete declarations.
3. The planning loop repeats until no more imports are needed, then holds the manager lock for the state transitions and
   passes the staged declarations to `FormatPlugin.plugin_load()` via a context variable. Nested operations triggered from
   inside a hook do not re-run the import loop while the lock is held; unstaged module loads are deferred until after the
   outermost operation releases the lock.
4. `add_default_module()` uses an independent leaf lock so module import code can register defaults without contending on
   the main manager lock; pending default additions are settled once the manager lock is released.
5. `track_registry()` and `untrack_registry()` use a dedicated lock and store weak references to `TrackedRegistry`
   instances so temporary or isolated registries can be garbage-collected without leaking.

A process-wide `PLUGIN_MANAGER` is pre-populated with the six `BUILTIN_MODULES` as default modules and registered with
`atexit.register(PLUGIN_MANAGER.shutdown)`. Isolated managers (for tests or library callers) use `with manager.activate():`,
which binds a `ContextVar` read by `active_plugin_manager()` and `active_plugin_config(modname, plugin_id)` (which
returns the `config` of the specified loaded plugin from the active manager, or `None` if not loaded).

#### Entry-Point Discovery

`discover_plugin_modules()` queries `importlib.metadata.entry_points(group='frit.plugins')`, rejects any entry point
whose value contains `:` (object references are logged and skipped because entry points must name modules), and returns
a sorted, deduplicated tuple of module names without importing them. `PluginManager` caches the discovered set until
`refresh_advertised_modules()` is called.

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
- `conversion: Mapping[str, Mapping[str, OptionValue]]`: per-canonical-format-ID conversion options (added in API `1.8`), only
  accepted for `PluginKind.ROM` and validated with `ROMConverter.check_options()`. `ROM.convert()` gets them from
  `conversion_defaults()`, which looks up the plugin that provides the format in the active manager.

During `plugin_load()`, `FormatPlugin` reads the staged format declarations, validates configured IDs and extensions
against the plugin's declared formats, and registers each format with `owner=self` (passing `priority` and
`preferred_extension` only when configured, preserving compatibility with pre-1.2 registries). On any exception,
`registry.unregister_owner(self)` rolls back partial registrations before re-raising.

Built-in ROM plugins that need additional runtime configuration or custom cache invalidation live in
`frit.core.formats._plugin/` (for example `WiiPlugin`, `DSPlugin`, `PSPPlugin`, `NeoSDPlugin`, `GameCubePlugin`,
`chd_plugin()`, and `PlatformDetectionPlugin`, a shared `FormatPlugin` base class for built-in platform plugins whose
`rom_info_cache_action()` returns `ROMInfoCacheAction.REFRESH_ALL` when upgrading across a release that changed format
detection). Their format classes read configuration from the active manager via `active_plugin_config()` (for example
`wii_keys()`), rather than storing config in module globals.

#### Autodetection Registries (`AutodetectionRegistry` and `LiteAutodetectionRegistry`)

`FORMAT_REGISTRY` (`ROMAutodetectionRegistry` / `AutodetectionRegistry`, `PluginKind.ROM`), `CONTAINER_REGISTRY`
(`LiteAutodetectionRegistry`, `PluginKind.CONTAINER`), `PATCH_REGISTRY` (`AutodetectionRegistry`, `PluginKind.PATCH`),
and `DATABASE_REGISTRY` (`DatabaseRegistry` / `LiteAutodetectionRegistry`, `PluginKind.DAT`) share the same registry
contract in `frit.core.types.format`. `AutodetectionRegistry` supports `CompoundFormat` groups alongside concrete format
classes (needed for ROMs and patches), while `LiteAutodetectionRegistry` holds only concrete format classes (sufficient
for containers and DATs):

- **Lazy loading and ownership:** setting `plugin_manager` automatically calls `track_registry()`. Every read operation
  (lookups, iteration, `detect_format()`, `detection_signature()`, `init()`) triggers `manager.load_plugins(plugin_kind)`
  first. Each registration records its list of `owners`; a format stays registered until every owner has unregistered it.
- **Order-independent resolution and shadowing:** registrations are resolved by ascending registered `priority`. Two
  different formats claiming the same canonical ID or alias with the same priority raise `FormatConflict`. A format with
  a lower numeric priority shadows one with a higher numeric priority (logged at `INFO` level); unregistering the
  higher-priority format restores the shadowed one. Formats registered with `required=True` (such as `DATCache` for
  `frit-dat-cache-v1`) cannot be shadowed or unregistered.
- **Lazy view rebuild and generation counter:** registering or unregistering invalidates the derived lookup/extension
  view lazily. The next read rebuilds an immutable view (active claims, extensions map, detection order, case-insensitive
  lookup) and increments `generation` if active claims changed.
- **Output extension selection (API `1.2`):** `output_extension(fmt)` returns the registered `preferred_extension`, else
  the sole entry of `fmt.META.output_extensions`, else `''` for `any_extension` formats, else the shortest (then
  lexically first) output extension with a one-time warning per registration.
- **Cache signatures:** `detection_signature()` returns a deterministic sorted tuple of `(id, priority, aliases,
  member_class_qualnames)` used by `rom_environment`.

#### Filename Parser Plugins (`NameInfo` and `NameInfoRegistry`)

Filename parsers (`frit.core.file.naming`) use `FormatPlugin` with `PluginKind.NAMING` and the global
`frit.core.file.naming.REGISTRY` instance of `NameInfoRegistry`. `NameInfoRegistry` is deliberately separate from the
file autodetection registries because filename parsers operate on filename strings and return **every** matching parser
in order, rather than sniffing binary file headers, extensions, `FormatMatch` levels (the ordered match strengths
returned by binary format detection), or `CompoundFormat` groups (multiple related formats exposed under one user-facing
format ID). Unlike `FormatBase` subclasses, `NameInfo` subclasses declare `ID` and `_PRIO` directly rather than `META`,
do not support `preferred_extensions`, and signal non-matches by raising `ValueError`. `NameInfoRegistry` implements
`TrackedRegistry` and `FormatRegistry`, resolves duplicate IDs by lowest priority (rejecting equal priorities or
priorities above `PRIORITY_LAST_RESORT`), runs `parse_names()` in ascending `(priority, ID)` order, and exposes
`generation`, `init()`, `registrations(owner)`, and `detection_signature()` for `rom_environment`.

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
  serialize across threads with per-path locks (`KeyedLock`) and across processes with advisory file locks (`FileLock`).
- **Reader-safe generations and crash cleanup:** `collection` returns a `DatabaseCollection` of `DATCache` objects
  backed by an OS-level advisory `FileLock` per generation and reference-counted in-process leases released via
  finalizers when readers finish, preventing `populate()` from deleting files still open by readers (including on
  Windows). If a reader process crashes, the OS releases its advisory file lock automatically, and the next `populate()`
  or `clean()` deletes any non-current generation whose lock can be acquired exclusively.
- **Hooks:** subclasses customize behavior by capability group—fetching, local discovery and default search paths, parse
  source/path/option/key overrides, export generation, `--match` option mapping, and remote collections (documented in
  `doc/PLUGIN_DEVELOPMENT.md`)—and report progress via `FetchProgress` / `PopulateProgress`.

### Layer 3: Configuration and Frontend Integration

#### Configuration Schema and Loading (`frit.config`)

`Config.plugins` in `frit.config.model` maps validated Python module names to `PluginModuleSettings`:

- `False` or `None` (normalized to `False`): disable the entire module.
- `True`: enable the module with default settings.
- `Mapping[str, bool | None | Mapping[str, Any]]`: per-plugin-ID settings, where `False`/`None` excludes the plugin,
  `True` enables it with defaults, and a mapping supplies keyword arguments for its config dataclass.

`frit.config.plugins` synchronizes `Config` with a `PluginManager` using per-manager serialization:

- **Load order:** `load_plugin_modules(config, manager)` iterates `(*manager.default_modules, *config.plugins,
  *discover_plugin_modules())` in deduplicated order.
- **Path resolution & database defaults:** relative paths on fields marked with `PATH_OPTION` are resolved against
  `config.base_dir` (leaving `~`-prefixed paths untouched for the plugin to expand), and `state_dir=config.state_dir`
  and `mem_entries=config.cache.dat.mem_entries` are injected into non-excluded `DatabasePlugin` configs unless
  explicitly overridden.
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

#### Manager-Isolated Inspection and Validation (`frit.frontend._common.plugins`)

Frontends need to inspect available plugins and validate configuration files without mutating `PLUGIN_MANAGER` or
running `plugin_load()` hooks. `frit.frontend._common.plugins` imports modules directly and calls
`validate_plugin_module()` (which executes module import code and any `FRIT_PLUGINS` factory, but leaves `PLUGIN_MANAGER`
untouched) to build immutable `ModuleDescription` and `PluginDescription` records:

- `describe_module()` / `describe_modules()`: lists default, advertised, and configured modules and records import or
  validation errors per module.
- `plugin_errors()` / `plugin_problems(config)`: instantiates each configured plugin's config dataclass and calls
  `validate_format_options()` for `FormatPlugin` subclasses, separating fatal errors from unknown-plugin-ID warnings.
- `plugin_report(config)`: produces the structured status report (module/plugin enabled status and `config_requirements`
  `specified`/`unspecified` status, omitting option values so secrets such as decryption keys are not emitted in status
  reports).

These helpers back `frit plugins`, `frit config check`, `frit config setup`, and the MCP server's configuration tools.

#### ROM Cache Environment Snapshotting (`frit.frontend._common.rom_environment`)

`frit.core.rom.cache` defines the generic `RecordEnvironment` and `EnvironmentCheck` contract without coupling
`frit.core.rom` to frontend report schemas or the full set of registries a frontend uses. `rom_environment` lives in
`frit.frontend._common` because it bridges the ROM cache with the ROM report compatibility revision (an integer counter
incremented whenever changes to core-owned report, detection, or hash semantics invalidate cached reports in ways no
plugin hook covers), `frit.core.file.naming.REGISTRY` filename parser ordering, and the shared CLI/MCP cache policy.

`current_environment()` builds an `Environment` snapshot for the active plugin manager covering every loaded plugin that
registers into `FORMAT_REGISTRY`, `CONTAINER_REGISTRY`, `PATCH_REGISTRY`, or `frit.core.file.naming.REGISTRY`, plus any
plugin they transitively `require`:

- `selection_signature`: SHA-256 digest of the active registry detection signatures, participating plugin configs,
  the expanded size limit (the maximum decompressed size allowed when expanding compressed files or archives, queried
  via `get_max_expanded_size()`), and the ROM report compatibility revision.
- `content_signature`: SHA-256 digest of the participating plugin configs, the expanded size limit, and the ROM report
  compatibility revision (omitting format priorities, preferred extensions, and conversion options, which do not affect already-identified
  ROM content).
- `versions`: mapping of `module:plugin_id` to `FRIT_PLUGIN_VERSION`, excluded from both signatures so upgrades can be
  evaluated incrementally.
- `name_parsers`: ordered tuple of active filename parser IDs.

To avoid recomputing this snapshot on every cache lookup, `current_environment()` caches the `Environment` per
`PluginManager` via weak keys and reuses it while `(manager.generation, FORMAT_REGISTRY.generation,
CONTAINER_REGISTRY.generation, PATCH_REGISTRY.generation, frit.core.file.naming.REGISTRY.generation,
get_max_expanded_size())` match and every participating plugin still holds the same `config` object. Caching is disabled
for a manager if any participating plugin replaced `self.config` (`PluginInfo.config_replaced`) or has mutable values
anywhere in its config tree (verified recursively across frozen dataclasses, mappings, sequences, and sets).

`check_environment(entry, kind, format_id)` compares the stored `RecordEnvironment` against `current_environment()`,
using the ROM cache record `kind` (`selection` vs. content, not `PluginKind`) and `frit.core.version.VERSION` (the
shared version string of FRIT's distributions):

1. A signature mismatch returns `ROMInfoCacheAction.REFRESH_ALL`. Selection records (cached format, archive member, and
   patch choices) and playlists (whose first entry is detected dynamically) are checked against `selection_signature`;
   all other records are checked against `content_signature` (see `doc/designs/disk-cache.md`).
2. Identical `VERSION` and `versions` return `ROMInfoCacheAction.KEEP`.
3. A changed set of participating plugins, a FRIT downgrade (when `entry.version != VERSION` and the cached version is
   not older than `VERSION`), or an unparsable version returns `ROMInfoCacheAction.REFRESH_ALL`.
4. Otherwise, `check_environment()` queries `plugin.rom_info_cache_action()` for each plugin whose version changed and
   returns the strongest action (`ROMInfoCacheAction.REFRESH_ALL` > `ROMInfoCacheAction.REFRESH_METADATA` >
   `ROMInfoCacheAction.KEEP`), memoized per `Environment`.

#### Frontend Startup and Worker Processes

- **CLI (`frit.frontend.cli.core`):** calls `load_plugin_modules(config)` once during command initialization.
- **MCP server (`frit.frontend.mcp.server`):** calls `load_plugin_modules(config)` at startup. On live configuration
  reload, the server pauses/cancels running background jobs, acquires an exclusive writer lock so in-flight tool calls do
  not observe intermediate states, calls `reload_plugin_modules(old, new)`, and updates tool state.
- **Worker processes (`frit.frontend._common.workers`, `frit.frontend.mcp._dispatch`):** because `PluginManager` state
  and the active plugin manager `ContextVar` do not cross process boundaries, each spawned worker process initializes its
  own `PLUGIN_MANAGER` by calling `load_plugin_modules(config)`. In the MCP server, worker processes are pooled across
  requests; on live reload, `ToolState.update()` stops the existing pool (waiting for in-flight worker calls to finish)
  so new worker processes are spawned lazily with the reloaded configuration on the next request.

## Alternatives Considered

### Alternative A: Import-Time Auto-Registration of Formats

Format classes could register themselves into global registries automatically in `__init_subclass__` or via a class
decorator when their module is imported.

- **Pros:** Less boilerplate for format authors; no need for `FORMATS` tuples or `FormatPlugin` wrappers.
- **Cons:** Importing any format module mutates process-wide registries immediately, which breaks lazy loading, prevents
  users from disabling built-in formats before they register, prevents isolated registry and plugin-lifecycle setups, and
  leaves no owner record for automatic cleanup on unload or failed load.
- **Reason for Rejection:** Explicit plugin-owned registration in `plugin_load()` keeps module imports free of registry
  mutation and guarantees cleanup via `unregister_owner()`.

### Alternative B: Holding the Manager Lock Across Python Module Imports

`PluginManager` could hold its reentrant lock throughout `load_plugin_module()`, `load_plugins()`, and `reload_plugins()`
while calling `importlib.import_module()`.

- **Pros:** Simpler implementation with no two-phase import planning loop or staged declaration handoff.
- **Cons:** Python holds per-module import locks during `import_module()`. Acquiring the manager lock before Python's
  import lock creates a lock-order inversion deadlock whenever another thread imports a module whose initialization calls
  into `PluginManager` (for example `add_default_module()` or reading a registry), especially on free-threaded CPython.
- **Reason for Rejection:** Two-phase import staging keeps Python imports outside the manager lock (see Concurrency,
  Import Staging, and Multi-Manager Isolation) and guards against partially initialized modules still mid-initialization.

### Alternative C: Load-Order-Dependent (Last-Registered-Wins) Format Resolution

Registries could allow any newly registered format to overwrite an existing format with the same ID or alias based on
registration order.

- **Pros:** Plugin authors would not need to choose distinct priorities when overriding an existing ID or alias.
- **Cons:** Format lookup and autodetection would depend on plugin load order, which varies with entry-point discovery
  and user configuration order. Accidental ID collisions between third-party plugins would silently shadow formats, and
  unloading an overriding plugin would not restore the previous format deterministically.
- **Reason for Rejection:** Priority-based shadowing with `FormatConflict` on equal priority makes active format
  resolution independent of load order and restores shadowed formats automatically when a higher-priority plugin unloads.

### Alternative D: Module-Level Globals for Plugin Configuration

Plugins such as `WiiPlugin` could write parsed options (for example decryption keys) into module-level globals read by
format classes.

- **Pros:** Direct variable access inside format classes with no `ContextVar` lookup.
- **Cons:** Multiple `PluginManager` instances in the same process (such as concurrent tests or library callers) would
  overwrite each other's configuration, and unloading a plugin would require custom global teardown logic prone to races.
- **Reason for Rejection:** `active_plugin_manager()` and `active_plugin_config()` scope runtime configuration to the
  active `PluginManager` while defaulting transparently to `PLUGIN_MANAGER`.

### Alternative E: Relying Solely on Package Metadata (`frit-core` Version Specifiers) for Compatibility

Plugin compatibility could be enforced only through Python distribution dependency specifiers (`frit-core>=X,<Y`) rather
than explicit `FRIT_PLUGIN_API_MIN_VERSION` / `FRIT_PLUGIN_API_MAX_VERSION` module attributes.

- **Pros:** No custom version-negotiation protocol or `FRIT_PLUGINS` factory signature.
- **Cons:** Packaging metadata does not protect against manually configured modules, local source modules, or mismatched
  environments, and cannot let a single plugin module branch across minor API additions (such as `1.1` cache actions or
  `1.2` output extensions) while still supporting `1.0`.
- **Reason for Rejection:** Checking inclusive `(major, minor)` bounds against `PLUGIN_API_VERSION` before calling a
  `FRIT_PLUGINS(major, minor)` factory provides deterministic runtime validation and gradual minor-API adoption.

### Alternative F: Always Invalidating Cached ROM Entries on Any Plugin Version Change

`rom_environment` could include `FRIT_PLUGIN_VERSION` directly in `selection_signature` and `content_signature` instead
of delegating version transitions to `rom_info_cache_action()`.

- **Pros:** Simpler cache validation logic with zero risk of a plugin omitting a required invalidation rule.
- **Cons:** Every patch or minor release of `frit-core` bumps `frit.core.version.VERSION` for all six
  `BUILTIN_MODULES`, which would invalidate every cached ROM entry and force users to re-hash entire collections even
  when a format did not change.
- **Reason for Rejection:** Separating versions from signatures and calling `rom_info_cache_action()` avoids re-hashing
  unchanged built-in formats (`ROMInfoCacheAction.KEEP` by default with explicit refresh transitions) while defaulting
  third-party plugins to full invalidation (`ROMInfoCacheAction.REFRESH_ALL`).

## Non-Functional Requirements

- **Security and Privacy:**
  - Plugins are trusted local Python code executed in-process; no sandboxing is provided or claimed.
  - Sensitive plugin options (such as console decryption keys or API keys) are marked `repr=False` on their config
    dataclasses, are hashed into SHA-256 digests in `rom_environment` rather than stored in plaintext in the ROM cache,
    and are not emitted by `plugin_report()` (which reports only `specified` or `unspecified` for `config_requirements`).
- **Performance and Latency:**
  - Lazy loading defers importing format modules until a registry of that `PluginKind` is read.
  - Autodetection registries cache their derived active-format view until registrations change.
  - `current_environment()` caches the `Environment` snapshot per `PluginManager` via `generation` counters when all
    participating plugins use deeply immutable configurations, avoiding full registry signature and recursive config-tree
    SHA-256 recomputation on every ROM cache lookup.
- **Concurrency and Cross-Platform Correctness:**
  - `PluginManager`, autodetection registries, `NameInfoRegistry`, and `DatabasePlugin` are thread-safe under both
    standard GIL CPython and free-threaded CPython builds.
  - `DatabasePlugin` coordinates `fetch()` and `populate()` across threads (`KeyedLock`) and processes (`FileLock`), and
    uses generationed directories with atomic `current.json` replacement and reference-counted reader leases so open
    reader handles on Windows do not block updates or observe partial writes.
- **Backward Compatibility:**
  - `PLUGIN_API_VERSION` follows `(major, minor)` compatibility: minor increments are backwards-compatible and must not
    break existing `1.x` plugins or registries (for example, `FormatPlugin.plugin_load()` passes `preferred_extension`
    to `registry.register()` only when configured).

## Risks & Mitigations

- **Ambient entry-point code execution:** `load_plugin_modules()` and inspection commands (`frit plugins`,
  `frit config check`) import installed `frit.plugins` modules and execute their `FRIT_PLUGINS` factories using a
  deny-list only (`describe_modules()` even imports modules disabled in `config.plugins`). Mitigated by treating the
  Python environment's installed packages as trusted local code (consistent with the no-sandboxing Non-Goal) and allowing
  users to disable unwanted modules from runtime loading in `config.plugins`.
- **Eager plugin-module import at startup:** Although `plugin_load()` and format-module imports are deferred,
  `load_plugin_modules()` imports every enabled plugin module and executes each plugin's `__init__()` at startup, so
  startup cost scales linearly with the number of installed plugin modules. Mitigated by keeping top-level plugin module
  imports minimal (`lazy import` in built-in modules) and deferring format-module imports to `plugin_load()`.
- **Stale ROM cache on built-in plugin changes:** Because built-in plugins default to `ROMInfoCacheAction.KEEP`, a
  change to format detection, hashing, or metadata that omits an update to `rom_info_cache_action()` can serve stale
  cached entries. Runtime safeguards are `PlatformDetectionPlugin` (which returns `ROMInfoCacheAction.REFRESH_ALL` across
  releases that changed detection), the ROM report compatibility revision counter in
  `frit.frontend._common.rom_environment`, and third-party plugins defaulting to `ROMInfoCacheAction.REFRESH_ALL`;
  keeping built-in transition rules up to date relies on contributor review conventions rather than an automated check.
- **Cache lookup overhead from mutable plugin configs:** If a third-party plugin uses a non-frozen dataclass, stores a
  mutable container in its config, or replaces `self.config` after `__init__`, `current_environment()` disables snapshot
  caching for that manager and recomputes registry signatures and recursive config digests on every ROM cache lookup.
  Mitigated by developer guidance in `doc/PLUGIN_DEVELOPMENT.md` and defensive immutability and `config_replaced`
  detection.
- **Duplicate `db_id` tie-breaking in `database_plugins()`:** Unlike format registries (which raise `FormatConflict` on
  equal-priority collisions), `database_plugins()` keeps the first loaded plugin for a given `db_id` in
  `PluginManager.plugins()` order and logs a warning. Mitigated today by disabling the conflicting plugin or module in
  `config.plugins`; see Future Improvements for tracked-registry unification.
- **Multi-manager isolation vs. process-global registries:** `PluginManager.activate()` isolates plugin lifecycle state
  and `active_plugin_config()` per manager, but the default registries (`FORMAT_REGISTRY`, `CONTAINER_REGISTRY`,
  `PATCH_REGISTRY`, `DATABASE_REGISTRY`, `frit.core.file.naming.REGISTRY`) remain process-global singletons bound to
  `PLUGIN_MANAGER`, and built-in `FormatPlugin` subclasses reference those globals via their `registry` callable. Callers
  needing full registry isolation today must construct isolated registries and wire custom plugin subclasses (or
  override the registry callable) explicitly.
- **Non-atomic live reload and Phase 4 ordering:** `reload_plugin_modules()` mutates the active manager in place across
  four sequential phases. In the MCP server, an exclusive writer lock prevents in-flight tool calls from observing
  intermediate phases, and worker pools are drained and restarted on `ToolState.update()`. However, because Phase 4
  unloads newly disabled individual plugins *after* Phase 3 reloads staying plugins, a single config edit that disables
  one plugin and re-prioritizes another for the same format ID at the same priority can hit `FormatConflict`, and a
  `ConfigError` in a later phase leaves the manager partially transitioned without automatic rollback. Mitigated today by
  splitting conflicting disable-and-reprioritize edits across two reloads or restarting the MCP server after a failed
  reload.
- **Orphaned `DatabasePlugin` generations on reader crash:** If a process reading a `DatabasePlugin.collection` crashes
  abnormally, its in-process finalizer does not run. Mitigated by OS-level advisory `FileLock`s per generation, which the
  OS releases on process termination so the next `populate()` or `clean()` removes unreferenced generations.
- **No Python source hot-reload:** `reload_plugin_module()` re-instantiates plugins with updated configuration but keeps
  the imported Python module object in `sys.modules`. Users upgrading installed packages while the MCP server is running
  must restart the server to pick up new Python code.

## Future Improvements

- **Loading a ROM with its padding (planned for version `2.0`):** Formats state how to restore trimmed ROMs with
  `trimming` rules, and FRIT exposes the full data as a named part of the ROM, such as `untrimmed-8388608-ff`. Version `2.0`
  is planned to replace these parts with an argument for loading a ROM with its padding, as patches are applied today, so
  that the whole ROM behaves as the full dump and converters need no temporary file. This needs a major version, as every
  ROM format has to support the argument. See [doc/designs/trim-detection.md](trim-detection.md).
- **Manager-scoped or context-aware registries:** Bind format and naming registries to each `PluginManager` (or route
  top-level registry lookups through `active_plugin_manager()`) so `PluginManager.activate()` isolates format
  registrations, priorities, and preferred extensions alongside plugin lifecycle and configuration.
- **Ordered or shadow-manager live reload:** Fold newly disabled individual plugins (Phase 4) into the unload phase
  before enabling/reloading targets (Phases 2–3) to eliminate spurious `FormatConflict` collisions, and—once registries
  are manager-scoped—stage a fresh `PluginManager` for atomic swap and rollback without partial state on failure.
- **Enforcing frozen plugin configs:** Surface a diagnostic warning in `frit config check` when a loaded format or
  naming plugin uses a mutable configuration that disables `rom_environment` snapshot caching, and consider rejecting
  mutable configs in a future major API version (simpler than maintaining a two-tier segmented snapshot cache).
- **Decoupled format cache revisions:** Separate a built-in plugin's distribution release version (`FRIT_PLUGIN_VERSION`)
  from a per-plugin or per-format behavior revision that increments only when detection, hashing, or metadata semantics
  change, allowing built-in and third-party plugins to share one consistent invalidation default without re-hashing
  unchanged formats on every `frit-core` release.
- **Explicit lifecycle state for instantiation failures:** Record plugins whose config construction or `__init__()` fails
  during `load_plugin_module()` as explicit `FAILED` / `UNAVAILABLE` entries carrying static metadata and the failure
  cause, rather than omitting them so dependents cannot distinguish an initialization failure from a missing plugin ID.
- **Tracked registry for `PluginKind.DATABASE`:** Introduce a lightweight `TrackedRegistry` for managed database plugins
  so `db_id` conflict/priority resolution and owner cleanup follow the same deterministic, load-order-independent model as
  the other five plugin kinds.

## Additional Resources

- [doc/PLUGIN_DEVELOPMENT.md](../PLUGIN_DEVELOPMENT.md): developer guide for writing plugin modules, format plugins,
  database plugins, and filename parsers.
- [doc/user/PLUGINS.md](../user/PLUGINS.md): user overview and catalog of the six built-in plugin modules and their
  plugin IDs.
- [doc/user/CONFIG.md](../user/CONFIG.md): schema and user documentation for the `plugins` configuration section and
  format priorities.
- [doc/designs/disk-cache.md](disk-cache.md): design of the ROM disk cache and how `rom_environment` and
  `rom_info_cache_action()` interact with persistent cache entries.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Because this document describes the existing plugin APIs, no production code changes are proposed; the change
boundary for this document is `doc/designs/plugin-api.md` alone (`REUSE.toml` already covers `doc/**.md`, so no
licensing manifest update is needed). The inventory below maps the files that implement, integrate, test, and document
the current design.

### Existing Implementation Inventory

#### 1. Core Plugin Framework

- **`packages/frit-core/frit/core/plugin.py`**: defines `PLUGIN_API_VERSION` (`(1, 8)`), `PLUGIN_ENTRY_POINT_GROUP`,
  `KEEP`, `FritPlugin`, `FormatPlugin`, `FormatPluginConfig`, `format_plugin()`, `FritPluginModule`,
  `ValidatedPluginModule`, `validate_plugin_module()`, `validate_format_priorities()`, `validate_format_options()`,
  `PluginKind`, `PluginState`, `PluginRef`, `PluginInfo`, `PluginModuleInfo`, `PluginConfigRequirement`,
  `PluginException`, `PluginReloadError`, `PluginUnavailable`, `ROMInfoCacheAction`, `PATH_OPTION`, `path_options()`,
  `TrackedRegistry`, `FormatRegistry`, `PluginManager` (with two-phase import staging and transitive dependency
  resolution), `discover_plugin_modules()`, `BUILTIN_MODULES`, `PLUGIN_MANAGER`, `active_plugin_manager()`,
  `active_plugin_config()`, and module-level wrapper functions for `PLUGIN_MANAGER`.

#### 2. Plugin Type Specializations and Registries

- **`packages/frit-core/frit/core/types/format.py`**: defines `FormatBase`, `CompoundFormat`, `FormatMatch`,
  `FormatConflict`, `PRIORITY_*` constants, `AutodetectionRegistry`, and `LiteAutodetectionRegistry` (lazy plugin
  loading, weakref tracking, owner cleanup, priority shadowing, `generation`, `detection_signature()`,
  `output_extension()`).
- **`packages/frit-core/frit/core/registry.py`**: defines `ROMAutodetectionRegistry` and instantiates `FORMAT_REGISTRY`,
  `CONTAINER_REGISTRY`, and `PATCH_REGISTRY` bound to `PLUGIN_MANAGER`.
- **`packages/frit-core/frit/core/dat/registry.py`**: defines `DatabaseRegistry` and instantiates `DATABASE_REGISTRY`
  (`PluginKind.DAT`).
- **`packages/frit-core/frit/core/file/naming/_base.py`**: defines `NameInfo` and `NameInfoRegistry`
  (`PluginKind.NAMING`, priority ordering, `detection_signature()`, `generation`) and instantiates the global naming
  registry (`frit.core.file.naming.REGISTRY`).
- **`packages/frit-core/frit/core/dat/plugin.py`**: defines `MANIFEST`, `DatabasePlugin`, `DatabasePluginConfig`,
  `DatabaseInfo`, `FetchOptions`, `FetchProgress`, `PopulateProgress`, `PopulateResult`, `ProgressStep`, `ProgressUnit`,
  `DatabaseError`, `DatabaseConfigError`, `DatabaseParseError`, `copy_sources()`, generation-based fetch/parse storage
  with `FileLock` and reader-safe leases, and `database_plugins()` / `database_plugin()`.
- **`packages/frit-core/frit/core/formats/_plugin/`** (`__init__.py`, `cache.py`, `chd.py`, `ds.py`, `neosd.py`,
  `psp.py`, `rvz.py`, `wii.py`): custom `FormatPlugin` subclasses and config dataclasses for built-in ROM formats that
  require runtime options (such as decryption keys or conversion settings) or custom `rom_info_cache_action()` rules.

#### 3. Built-In Plugin Modules (`BUILTIN_MODULES`)

- **`packages/frit-core/frit/core/file/container/__init__.py`**: built-in container format plugins.
- **`packages/frit-core/frit/core/file/patch/__init__.py`**: built-in patch format plugins.
- **`packages/frit-core/frit/core/formats/__init__.py`**: built-in ROM format plugins.
- **`packages/frit-core/frit/core/file/naming/__init__.py`**: built-in filename parser plugins.
- **`packages/frit-core/frit/core/dat/formats/__init__.py`**: built-in DAT format plugins (and direct `required=True`
  registration of `DATCache`).
- **`packages/frit-core/frit/core/dat/databases/__init__.py`**: built-in managed database plugins.

#### 4. Configuration and Frontend Integration

- **`packages/frit-config/frit/config/model.py`**: defines `Config.plugins`, validates module names, normalizes `null`
  to `false`, and records `base_dir` for relative path resolution.
- **`packages/frit-config/frit/config/plugins.py`**: implements `configured_plugin_settings()`, `plugin_status()`,
  `requirement_status()`, `PATH_OPTION` resolution, `DatabasePlugin` default injection (`state_dir`, `mem_entries`),
  `load_plugin_modules()`, and 4-phase `reload_plugin_modules()`.
- **`packages/frit-config/frit/config/features.py`**: implements `feature_report()`, querying
  `active_plugin_manager().plugins()` to report `PluginInfo.config_requirements` and `PluginState` for CLI and MCP
  feature reports.
- **`packages/frit-frontend-common/frit/frontend/_common/plugins.py`**: provides manager-isolated `describe_module()`,
  `describe_modules()`, `plugin_errors()`, `plugin_problems()`, and `plugin_report()`.
- **`packages/frit-frontend-common/frit/frontend/_common/rom_environment.py`**: implements `Environment`, ROM report
  compatibility revision tracking, config immutability verification, per-manager snapshot caching,
  `current_environment()`, `record_environment()`, and `check_environment()`.
- **`packages/frit-frontend-common/frit/frontend/_common/config.py`**: implements shared config querying, plugin-option
  redaction (`redact_plugin_options()`), secret-option enforcement (`repr=False` on plugin config dataclasses), and
  atomic config editing (`edit_config_file()` / `set_config_key()`), calling `plugin_problems()` during config edits.
- **`packages/frit-frontend-common/frit/frontend/_common/workers.py`**: initializes plugins via `load_plugin_modules()`
  in spawned worker processes.
- **`packages/frit-frontend-cli/frit/frontend/cli/`** (`core.py`, `plugins.py`, `features.py`, `config/check.py`,
  `config/setup/__init__.py`, `config/setup/_plugins.py`): CLI startup loading, `frit plugins` and `frit features`
  reporting, `frit config check` validation, and interactive `frit config setup` plugin editing.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/`** (`server.py`, `_configuration.py`, `_dispatch.py`,
  `tools/config.py`): MCP startup loading, live configuration reload with worker pool draining, worker initialization,
  config validation, and plugin/feature status reporting.

#### 5. Test Suite Coverage

- **`tests/core/test_plugin.py`**: core `PluginManager`, module validation, API version bounds, lifecycle states,
  dependency resolution, cycles, reload, concurrency, and `FormatPlugin` options.
- **`tests/core/types/test_format.py`** and **`tests/core/test_registry.py`**: `AutodetectionRegistry`,
  `LiteAutodetectionRegistry`, `ROMAutodetectionRegistry`, `FormatConflict`, lazy plugin loading, owner cleanup, and
  priority shadowing.
- **`tests/core/dat/test_plugin.py`**: `DatabasePlugin` lifecycle, staging, locking, generations, discovery, export, and
  `database_plugins()`.
- **`tests/core/file/naming/test_plugins.py`**: `NameInfoRegistry` plugin registration, priorities, and cleanup.
- **`tests/config/test_plugins.py`**: `load_plugin_modules()`, `reload_plugin_modules()`, `PATH_OPTION` resolution, and
  database default injection.
- **`tests/frontend/_common/test_plugins.py`**, **`tests/frontend/_common/test_rom_environment.py`**,
  **`tests/frontend/_common/test_config.py`**, and **`tests/frontend/_common/test_workers.py`**: inspection, validation,
  redaction, worker plugin initialization, `Environment` snapshotting, immutability checks, and
  `rom_info_cache_action()` dispatch.
- **`tests/frontend/cli/test_plugins.py`**, **`tests/frontend/cli/config/test_check.py`**, and
  **`tests/frontend/cli/config/test_edit_plugins.py`**: CLI plugin reporting, `frit config check`, and setup flows.
- **`tests/frontend/mcp/test_server.py`** and **`tests/frontend/mcp/test_dispatch.py`**: MCP server live plugin reload
  and worker pool lifecycle.

#### 6. Documentation

- **`doc/designs/plugin-api.md`**: this baseline design document.
- **`doc/PLUGIN_DEVELOPMENT.md`**: developer guide for authoring plugin modules, format plugins, database plugins, and
  filename parsers.
- **`doc/user/PLUGINS.md`**: user overview and catalog of the six built-in plugin modules and their plugin IDs.
- **`doc/user/CONFIG.md`**: schema and user documentation for the `plugins` configuration section and format priorities.
- **`doc/designs/disk-cache.md`**: ROM disk cache design and `rom_environment` / `rom_info_cache_action()` integration.

### Verification Plan

For changes touching plugin Python code or this design document:

- **Targeted Unit Tests (when plugin code changes):**

  ```bash
  uv run --no-group pex-bootstrap --locked pytest \
    tests/core/test_plugin.py \
    tests/core/types/test_format.py \
    tests/core/test_registry.py \
    tests/core/dat/test_plugin.py \
    tests/core/file/naming/test_plugins.py \
    tests/config/test_plugins.py \
    tests/frontend/_common/test_plugins.py \
    tests/frontend/_common/test_rom_environment.py \
    tests/frontend/_common/test_config.py \
    tests/frontend/_common/test_workers.py \
    tests/frontend/cli/test_plugins.py \
    tests/frontend/cli/config/test_check.py \
    tests/frontend/cli/config/test_edit_plugins.py \
    tests/frontend/mcp/test_server.py \
    tests/frontend/mcp/test_dispatch.py
  ```

- **Full Test Suite, Static Checks, and Free-Threaded Verification (when plugin code changes):**
  - `uv run --no-group pex-bootstrap --locked pytest` (plus additional supported Python minor versions when applicable)
  - `uv run --no-group pex-bootstrap --locked --isolated --python X.Yt --all-extras pytest` (using the newest supported
    free-threaded CPython build, verifying that the GIL is disabled at startup)
  - `uv run --no-group pex-bootstrap --locked ruff check`
  - `uv run --no-group pex-bootstrap --locked mypy`
  - `uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r .`

- **Documentation & Repository Checks (for this design document and all changes):**
  - `uv run --no-group pex-bootstrap --locked rumdl check .`
  - `uv run --no-group pex-bootstrap --locked typos .`
  - `uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files`
  - `uv run --no-group pex-bootstrap --locked reuse lint` (must be run *after* every other required check has finished)

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM (Elephant-Goldfish Model).
