# Keyword Options for ROM Conversion

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2027-01-02

--------------------------------------------------------------------------------

## Overview

FRIT converts ROM images between formats through `ROM.convert()` and
`ROMConverter` ([rom.md](rom.md)), exposed to end users via
`frit rom convert`, `frit manage` ([manage.md](manage.md)), and the MCP
server. Today, ROM converters accept only a source `ROM` and a target `Path`;
callers have no way to control format-specific output parameters.

This design adds a metadata-declared conversion option system to
`ROMConverter` and `ROM.convert()`, sharing a common option descriptor with
FRIT's existing container and patch `create_flags` mechanism. It exposes
conversion options across the Python API, CLI (`rom convert`, `manage`, and
`rom format info`), MCP server, and plugin configuration
([config.md](config.md), [plugin-api.md](plugin-api.md)), and implements the
initial format use cases from
[issue #177](https://github.com/Ferroin/frit/issues/177).

## Glossary

- **ConversionOption:** Frozen metadata descriptor on `ROMConverter`
  declaring an option's name, value type (`bool`, `int`, `str`, or
  `tuple[str, ...]`), default, documentation, and optional static choices.
- **`create_flags` / `CreateFlag`:** Existing metadata-declared flag system
  used by writable containers and patches.
- **`active_plugin_manager()` / `active_plugin_config()`:** Helpers in
  `frit.core.plugin` that return the currently active `PluginManager` and a
  loaded plugin's active configuration dataclass.
- **`FROM=TO` rule:** A conversion rule in `frit manage` specifying that
  source format `FROM` should be converted to target format `TO`.
- **Rom Weaver trimmed-format auto-expansion:** Behavior in
  `frit.frontend._common.manage._conversions()` where a `--convert FROM=TO`
  rule automatically expands to also convert the Rom Weaver trimmed variant
  of `FROM` to `TO` (or to the trimmed variant of `TO` when `--no-untrim` is
  set).
- **CHD hunk size:** The compression unit size in bytes of a CHD image
  (`--hunksize` in `chdman`), which must be a positive multiple of the
  underlying media unit/sector size.
- **`CODECS`:** The registry of supported CHD v5 compression codec tags in
  `frit.core.rom.optical.chd.codec` (e.g., `cdlz`, `cdzl`, `cdfl`, `cdzs`,
  `lzma`, `zlib`, `huff`, `flac`, `zstd`).
- **GDI area:** Either the low-density (tracks 1–2) or high-density
  (tracks 3+, starting at LBA 45000) region of a Dreamcast GD-ROM disc.

## The Problem

Many ROM formats have multiple valid on-disk representations that trade off
emulator compatibility, file layout, and storage size:

- Text-based disc sheets (such as `.cue` and `.gdi`) do not mandate a single
  line ending, yet some emulators and tools expect LF or CRLF.
- BIN/CUE and GDI disc images can be written with one BIN file per track, per
  session/area, or per ROM, depending on user preference and emulator
  compatibility.
- Raw CHD files can represent different media types (CD, DVD, GD-ROM, HD,
  raw), hunk sizes, and compression codec stacks, which users currently
  cannot override.
- Compressed ROM formats such as RVZ, compressed 3DS (Z3DS), QCOW2, and TD0
  support different compression algorithms and parameters that users cannot
  tune.

Because `ROMConverter` has no option-passing or discovery mechanism, users
must rely on external tools (such as `chdman`, Dolphin, or custom scripts)
whenever FRIT's hardcoded conversion behavior does not match their target
emulator or storage policy.

## Goals

- **Compatible defaults:** Every conversion option defaults to a widely
  compatible output (e.g., one BIN per track for BIN/CUE and GDI,
  `chdman`-matching defaults for CHD, uncompressed for TD0). When
  compatibility is not a consideration, `zstd` is preferred for compression.
- **Discoverable option metadata:** `ROMConverter` declares supported
  conversion options (`bool`, `int`, `str`, and `tuple[str, ...]`),
  automatically exposed through `ROM.META.info`, `frit rom format info`, and
  MCP format info tools.
- **Consistent validation and shared helpers:** Source-independent validation
  runs before I/O (including in `frit config check` and `frit manage` before
  scanning), while source-dependent defaults and checks run in conversion
  functions using shared helpers for reused options (such as line endings and
  TD0 compression).
- **Plugin-configured defaults:** Per-format default conversion options are
  configurable via `FormatPluginConfig.conversion` (a top-level `conversion`
  key with per-format subkeys keyed by canonical format ID, shared across all
  source formats for that target) and read via the active plugin manager so
  Python API callers and frontends behave consistently.
- **Full frontend coverage:** Conversion options are supported in
  `ROM.convert()`, `frit rom convert`, `frit manage` (both per target format
  and per `FROM=TO` rule, with rule-specific options overriding target-format
  options and config defaults), and the MCP server.
- **Initial format coverage (Issue #177):** Implement conversion options for:
  1. Plain-text line endings in formats that include plain-text files without
     a fixed line ending (e.g., CUE in BIN/CUE, GDI).
  2. BIN file count/layout for BIN/CUE disc images (one per track, one per
     session, or one per ROM).
  3. BIN file count/layout for GDI disc images (one per track, one per area,
     or one per ROM).
  4. CHD type selection for raw CHD files (`unknown-chd`; default inferred
     from source), extending the CHD writer to cover all CHD types.
  5. CHD hunk size selection (default matching `chdman` for the CHD type).
  6. CHD compression codec selection (default set matching `chdman` for the
     CHD type; empty list for uncompressed).
  7. Internal compression type and parameters for RVZ, compressed 3DS (all
     Z3DS formats), QCOW2, and TD0 (across all platforms with convertible
     source formats).

## Non-Goals

- Retrofitting formats outside the seven issue #177 use cases (the option
  mechanism is open to all formats, but other formats are not modified in
  this effort).
- Adding format conversion support for `hd` or `raw` CHD types to any format
  other than the generic CHD format (`unknown-chd`).
- Option-aware `--overwrite invalid` re-encoding in `frit manage` (existing
  outputs are checked for structural validity in the target format, not
  re-encoded because conversion options changed).
- Nested or structured option value types beyond `bool`, `int`, `str`, and
  string lists (`tuple[str, ...]`).

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting and using conversion options on a single ROM

- **Given:** A user has a BIN/CUE disc image and wants to convert it to CHD
  with custom compression codecs.
- **When:** The user runs `frit rom format info chd` to list available
  conversion options, then runs
  `frit rom convert game.cue chd game.chd --flag codecs=cdzs,cdfl` (or passes
  `options={'codecs': ('cdzs', 'cdfl')}` in Python / MCP).
- **Then:** `frit rom format info chd` lists `codecs` with its type, default
  behavior, and description; `frit rom convert` validates the option and
  writes `game.chd` using the requested codecs.

### CUJ 2: Setting per-format defaults in config and overriding in `frit manage`

- **Given:** A user configures default CHD codecs under the plugin's
  `conversion.<format_id>` mapping, and runs `frit manage` converting both
  BIN/CUE and ISO sources to CHD.
- **When:** The user passes a per-target-format option
  (`--convert-option chd:hunk-size=4096`) and a rule-specific override
  (`--convert-option bincue=chd:codecs=`) to leave BIN/CUE-to-CHD conversions
  uncompressed.
- **Then:** ISO-to-CHD conversions use the configured codecs and
  `hunk-size=4096`, while BIN/CUE-to-CHD conversions override `codecs` to
  empty (uncompressed) while still inheriting `hunk-size=4096`.

### CUJ 3: Writing a GDI or BIN/CUE image with custom layout and line endings

- **Given:** A user converts a CHD disc image to BIN/CUE or GDI for an
  emulator that expects LF line endings and a single BIN file.
- **When:** The user passes `--flag line-ending=lf --flag bin-layout=rom` to
  `frit rom convert`.
- **Then:** FRIT writes the `.cue` or `.gdi` sheet with LF line endings and
  combines track data into `<stem>.bin`, with documentation noting that
  non-zero GDI offsets are incompatible with MAME/`chdman`.

## Technical Plan (Architecture)

### 1. Shared Option Descriptor & `ROMConverter` (`frit.core.types`, `frit.core.rom.convert`)

To avoid duplicating `CreateFlag`, a shared option/flag descriptor protocol
(or base) in `frit.core.types` is shared by `CreateFlag` (containers/patches)
and `ConversionOption` (`frit.core.rom.convert`):

- `type ConversionOptionValue = bool | int | str | tuple[str, ...]`
- `ConversionOption` (frozen, slotted, `kw_only=True` dataclass):
  - `type: type[bool] | type[int] | type[str] | type[tuple]` (where `tuple`
    represents `tuple[str, ...]`)
  - `default: ConversionOptionValue | None` (`None` indicates a dynamic
    default resolved from the source ROM or other options)
  - `doc: str`
  - `choices: tuple[str, ...] = ()` (optional static choices for `str` or
    `tuple[str, ...]` elements)

`ROMConverter` is extended with:

- `options: Mapping[str, ConversionOption] = frozendict()`
- `validate_options: Callable[[Mapping[str, ConversionOptionValue]], None] | None = None`
  (optional Phase 1 source-independent validator hook for bounds and
  cross-option checks such as codec count or explicit `chd-type` vs.
  `codecs`).
- `check_options(options: Mapping[str, ConversionOptionValue | None]) -> frozendict[str, ConversionOptionValue]`:
  - Raises `ValueError` for unknown option names, invalid `choices`, empty
    string elements inside non-empty sequences, or non-empty `options` passed
    to a converter with empty `self.options`.
  - Raises `TypeError` for value type mismatches (rejecting `bool` for
    `int`), and normalizes `Sequence[str]` (excluding `str`/`bytes`) to
    `tuple[str, ...]`.
  - Keys whose value is `None` (either omitted with a dynamic default or
    explicitly passed as `None` to restore the dynamic default over a plugin
    config default) are omitted from the returned `frozendict`.
  - Invokes `self.validate_options(result)` when present.
- `info` property returning an `InfoDict` mapping each option name to
  `{'type': 'bool' | 'int' | 'str' | 'list[str]', 'default': opt.default, 'description': opt.doc}`
  (plus `'choices': opt.choices` when non-empty). `_ROMMeta.info` includes
  `'conversion_options': self.converter.info if self.converter is not None else {}`.
- **Dispatch & backwards compatibility:** `ROMConverter.__call__()` passes
  `options` to the underlying converter callable if and only if
  `bool(self.options)` is true; converters with empty `self.options` remain
  2-argument `(ROM, Path) -> None` callables. `PLUGIN_API_VERSION` is bumped
  from `(1, 7)` to `(1, 8)`.

`ROM.convert()` gains `options: Mapping[str, ConversionOptionValue | None] = frozendict()`
and `*, use_plugin_defaults: bool = True`. It reads plugin defaults via the
active plugin manager when `use_plugin_defaults` is `True`, merges explicit
`options` over them, runs `cls.META.converter.check_options()`, and invokes
the converter.

### 2. Two-Phase Option Resolution & Precedence

```text
  [Converter Built-in Defaults]
                |
                v
  [Plugin Config Defaults: conversion.<format_id> via active_plugin_config()]
                |
                v
  [frit manage: per-target-format options (TO:NAME=VALUE)]
                |
                v
  [frit manage: per-rule options (FROM=TO:NAME=VALUE)] / [rom convert / Python / MCP]
                |
                v
  Phase 1: ROMConverter.check_options() + validate_options()
           (static names, types, choices, source-independent bounds/cross-checks)
                |
                v
  Phase 2: Converter function + shared helpers
           (resolve omitted dynamic defaults from source ROM, source-dependent checks)
```

- **Phase 1 (Static):** Runs before any I/O—during `frit config check`,
  `frit config set`, `frit rom convert` option parsing, and `frit manage`
  `_conversions()` before scanning begins.
- **Phase 2 (Dynamic):** Inside each converter function, omitted dynamic
  defaults are resolved against `source` and other options, and
  source-dependent constraints are validated before writing output.

### 3. Plugin Configuration Defaults (`FormatPluginConfig.conversion`)

`FormatPluginConfig` adds a top-level `conversion` field matching its
existing `priorities` and `preferred_extensions` pattern:

- `conversion: Mapping[str, Mapping[str, ConversionOptionValue]] = frozendict()`
  keyed by canonical `format_id` (shared across all source formats for that
  target).
- **Config-time validation:** `plugin_problems()` / `FormatPluginConfig`
  validation delegates non-empty `conversion` entries through
  `FORMAT_REGISTRY[format_id].META.converter.check_options()` (normalizing
  YAML/JSON/TOML `list[str]` to `tuple[str, ...]`) so invalid option names,
  types, or values fail fast in `frit config check` and `frit config set`.
- **Legacy CHD/RVZ plugin config migration:** Existing fields on
  `CHDCDPluginConfig`, `CHDDVDPluginConfig`, `CHDPluginConfig`
  (`chd_cd_compression`, `chd_cd_hunk_size`, `chd_dvd_compression`,
  `chd_dvd_hunk_size`) and `RVZPluginConfig` (`rvz_compression`,
  `rvz_block_size`) are retained as deprecated aliases that log migration
  warnings (matching `config.md`'s precedent), with `conversion.<format_id>`
  taking precedence when both are set.
- **Worker process propagation:** In `frit manage` and MCP, plugin defaults
  are resolved in the coordinator when building per-rule option mappings
  (or initialized in worker processes via the active plugin manager) before
  dispatching picklable `frozendict` option mappings to worker processes.

### 4. Frontends (CLI, `_common`, and MCP)

- **CLI `parse_flags()` (`frit.frontend.cli.util`):** Extended to accept the
  shared option/flag protocol and support `tuple` (`tuple[str, ...]`):
  - Bare `NAME` (no `=`): sets `bool` options to `True`; raises
    `click.BadParameter` for non-`bool` options.
  - `NAME=` (empty value): produces `()` (empty tuple) for `tuple` options.
  - `NAME=a, b, c`: splits on `,`, trims surrounding whitespace on each item,
    and produces `('a', 'b', 'c')`.
  - Empty elements inside a non-empty list (e.g., `NAME=a,,b` or `NAME=a, `)
    raise `click.BadParameter`.
- **CLI `frit rom convert` (`frit.frontend.cli.rom.convert`):** Adds
  `--flag` / `--flags` (`multiple=True`, `metavar='NAME[=VALUE]'`), matching
  `frit container create` and `frit patch create`. Catches `ValueError` and
  `TypeError` from `check_options()` as `click.BadParameter`.
- **CLI `frit manage` (`frit.frontend.cli.manage`) &
  `frit.frontend._common.manage`:**
  - Adds `--convert-option` (`multiple=True`,
    `metavar='TARGET:NAME[=VALUE]'`, using a scoped flag name to avoid
    ambiguity among `manage`'s many flags).
  - Parsing rules: split on the first `:` (`maxsplit=1`) so colons in values
    are preserved; resolve format aliases in `TARGET` (`TO` or `FROM=TO`) via
    `FORMAT_REGISTRY`; raise `click.BadParameter` if `(TARGET, NAME)` is
    repeated, if `TARGET` does not match any `--convert` rule, or if `TO` has
    no converter or does not support `FROM`.
  - `ManageOptions` adds:
    - `convert_options: Mapping[str, Mapping[str, ConversionOptionValue]] = frozendict()`
      (per-target-format options)
    - `convert_rule_options: Mapping[tuple[str, str], Mapping[str, ConversionOptionValue]] = frozendict()`
      (per-`FROM=TO` rule options)
  - During `_conversions()` resolution, per-rule options override per-target
    options, and per-rule options propagate to auto-expanded Rom Weaver
    trimmed-format rules.
- **CLI `frit rom format info`:** Automatically displays `conversion_options`
  via `_ROMMeta.serializable_info` without code changes to `format.py`.
- **MCP (`frit.frontend.mcp`):**
  - `rom_convert` adds
    `options: dict[str, bool | int | str | list[str] | None] | None = None`.
  - `manage` adds
    `convert_options: dict[str, dict[str, bool | int | str | list[str] | None]] | None = None`
    (keys are `"TO"` or `"FROM=TO"`).
  - `null` values restore the default of an option over the configured one.
  - `list[str]` values are normalized to `tuple[str, ...]` by
    `check_options()`. `rom_format_info` exposes `conversion_options`
    automatically via `_ROMMeta.info`.

### 5. Initial Format Options (Issue #177)

1. **Plain-text line endings (BIN/CUE, GDI, and future text-sheet formats):**
   - Shared helper in `frit.core.rom.convert`: `LINE_ENDING_OPTION`
     (`line-ending`, `str`, choices `('lf', 'crlf', 'native')`, default
     `'lf'`) and `resolve_line_ending()`.
2. **BIN/CUE BIN layout:**
   - Option: `bin-layout` (`str`, choices `('track', 'session', 'rom')`,
     default `'track'`).
   - Output filenames: `'track'` -> `<stem> (Track NN).bin` (or `<stem>.bin`
     for single-track); `'session'` -> `<stem> (Session NN).bin`; `'rom'` ->
     `<stem>.bin`.
3. **GDI BIN layout:**
   - Option: `bin-layout` (`str`, choices `('track', 'area', 'rom')`, default
     `'track'`).
   - Output filenames: `'track'` -> `<stem> (Track NN).bin`/`.raw` (offset 0,
     compatible default); `'area'` -> `<stem> (Low-Density).bin` and
     `<stem> (High-Density).bin`; `'rom'` -> `<stem>.bin`. Option doc
     explicitly warns that `'area'` and `'rom'` produce non-zero offsets
     ignored by MAME and `chdman`.
4. **Raw CHD type (`unknown-chd` only):**
   - Option: `chd-type` (`str`, choices `('cd', 'dvd', 'gd', 'hd', 'raw')`,
     default `None` -> inferred from source ROM).
   - CHD writer modules in `frit.core.rom.optical.chd` are extended to write
     all five CHD types (`cd`, `dvd`, `gd`, `hd`, `raw`), while `hd`/`raw`
     conversion support is exposed only on `unknown-chd`.
5. **CHD hunk size (all CHD targets):**
   - Option: `hunk-size` (`int`, default `None` -> `chdman` default for the
     resolved CHD type: `2448 * 8` for `cd`/`gd`, `2048 * 2` for `dvd`,
     `512 * 8` for `hd`, `4096` for `raw`; validated as a positive multiple
     of the type's unit size).
6. **CHD compression codecs (all CHD targets):**
   - Option: `codecs` (`tuple[str, ...]`, default `None` -> `chdman` default
     codec stack for the resolved CHD type: `('cdlz', 'cdzl', 'cdfl')` for
     `cd`/`gd`, `('lzma', 'zlib', 'huff', 'flac')` for `dvd`/`hd`/`raw`; `()`
     -> uncompressed). Validated against `CODECS` (max 4 codecs; CD-only
     `cd*` codecs rejected on non-CD/GD types).
7. **Internal compression (RVZ, Z3DS, QCOW2, TD0):**
   - **RVZ (`optical/convert.py`):** `compression` (`str`, choices
     `('none', 'bzip2', 'lzma', 'lzma2', 'zstd')`, default `'zstd'`),
     `compression-level` (`int`, default `None` -> algorithm default;
     rejected if `compression='none'`), `block-size` (`int`, default
     `RVZ_DEFAULT_CHUNK_SIZE`, validated via `validate_rvz_chunk_size()`).
   - **Compressed 3DS (`nintendo/n3ds.py` — all 5 Z3DS classes:
     `Nintendo3DSZCCI`, `Nintendo3DSZCCIRomWeaver`, `Nintendo3DSZCXI`,
     `Nintendo3DSZ3DSX`, `Nintendo3DSZCIA`):** `compression` (`str`, choices
     `('zstd',)`, default `'zstd'`), `compression-level` (`int`, default
     `None` -> zstd default, range 1–22), `block-size` (`int`, default `None`
     -> format default, positive power of two).
   - **QCOW2 (`ibm/pc.py`, `ibm-pc-qcow2`):** `compression` (`str`, choices
     `('none', 'zlib', 'zstd')`, default `'zstd'`), `compression-level`
     (`int`, default `None` -> algorithm default; rejected if
     `compression='none'`), `cluster-size` (`int`, default `65536`, power of
     two from `512` to `2_097_152`).
   - **TD0 (shared helper reused across `ibm/pc.py` and all platform TD0
     formats with convertible source formats):** `compression` (`str`,
     choices `('none', 'advanced')`, default `'none'`).

## Alternatives Considered

### Alternative A: Inline options on `frit manage --convert` (`FROM=TO:NAME=VALUE,...`)

- **Pros:** Keeps conversion rules and their options in a single CLI flag.
- **Cons:** Collides with `=` and `,` delimiters inside option values
  (especially comma-separated string lists like CHD codecs), complicates
  shell completion in `_ConversionType`, and cannot express per-target-format
  options that apply across multiple `FROM=TO` rules.
- **Reason for Rejection:** Separate `--convert-option` flags
  (`TO:NAME=VALUE` and `FROM=TO:NAME=VALUE`) avoid delimiter collisions and
  preserve shell completion.

### Alternative B: Per-`(source, target)` configuration defaults

- **Pros:** Would allow different config defaults depending on the source
  format being converted.
- **Cons:** Multiplies configuration surface area across every
  `(source, target)` pair and makes config discovery harder for users who
  want consistent output settings for a target format.
- **Reason for Rejection:** Per-format defaults live under
  `FormatPluginConfig.conversion.<format_id>` and are shared across all
  source formats for that target; per-rule overrides are handled at
  invocation time in `frit manage`.

### Alternative C: Frontend-only merging of plugin configuration defaults

- **Pros:** Keeps `ROM.convert()` free of any lookup against the active
  plugin manager.
- **Cons:** Direct Python API callers of `ROM.convert()` would not observe
  configured plugin defaults, creating behavioral drift between Python API
  usage and CLI/MCP frontends.
- **Reason for Rejection:** Defaults are read via the active plugin manager
  (with `use_plugin_defaults: bool = True` for isolated Python callers/tests)
  so that Python API callers and frontends behave consistently.

## Non-Functional Requirements

- **Backward Compatibility:** Existing `ROMConverter` callables with
  signature `(ROM, Path) -> None` continue to work without modification when
  no `options` are declared. Legacy CHD/RVZ plugin config fields remain
  supported as deprecated aliases with migration warnings.
  `PLUGIN_API_VERSION` is bumped from `(1, 7)` to `(1, 8)`.
- **Thread Safety & Concurrency:** Option metadata (`ConversionOption`,
  `ROMConverter.options`, normalized option mappings) uses frozen dataclasses
  and `frozendict`/`tuple` so concurrent conversions across threads
  (including free-threaded Python builds) share no mutable state.
- **No Hidden Global Mutation:** `active_plugin_config()` reads are
  read-only; explicit per-call options never mutate plugin configuration.

## Detailed Implementation Plan

### Target Files to Create/Modify

#### 1. `packages/frit-core/frit/core/types/options.py` (Create) and `packages/frit-core/frit/core/file/node.py` (Modify)

- **Type / Scope:** Shared option/flag descriptor (`frit-core`)
- **Proposed Changes:** Define a shared option/flag protocol (or base) in
  `frit.core.types` used by both `CreateFlag` in `frit.core.file.node` and
  `ConversionOption` in `frit.core.rom.convert` so CLI parsing and validation
  share one contract.

#### 2. `packages/frit-core/frit/core/rom/convert.py` (Modify)

- **Type / Scope:** Core ROM conversion framework (`frit-core`)
- **Proposed Changes:** Define
  `ConversionOptionValue = bool | int | str | tuple[str, ...]` and frozen
  slotted dataclass `ConversionOption`. Extend `ROMConverter` with `options`,
  optional `validate_options` Phase 1 hook, `check_options()` (raising
  `ValueError`/`TypeError`, omitting `None` dynamic defaults), `info`, and
  2-arg vs. 3-arg dispatch (`bool(self.options)`). Add shared helpers
  `LINE_ENDING_OPTION`, `resolve_line_ending()`, and shared TD0 compression
  option/converter helper.

#### 3. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Type / Scope:** Core ROM base class & metadata (`frit-core`)
- **Proposed Changes:** Add `conversion_options` to `_ROMMeta.info`. Update
  `ROM.convert(cls, source, target, options=frozendict(), *, use_plugin_defaults=True)`
  to read `FormatPluginConfig.conversion.<format_id>` via the active plugin
  manager when `use_plugin_defaults` is `True`, merge explicit `options`,
  validate via `check_options()`, and invoke the converter.

#### 4. `packages/frit-core/frit/core/plugin.py` (Modify)

- **Type / Scope:** Plugin API & configuration (`frit-core`)
- **Proposed Changes:** Bump `PLUGIN_API_VERSION` from `(1, 7)` to `(1, 8)`.
  Add `conversion: Mapping[str, Mapping[str, ConversionOptionValue]] = frozendict()`
  to `FormatPluginConfig`, validate entries in `plugin_problems()` via
  `ROMConverter.check_options()`, and add a lookup helper for active plugin
  conversion defaults.

#### 5. `packages/frit-core/frit/core/formats/_plugin/chd.py` and `packages/frit-core/frit/core/formats/_plugin/rvz.py` (Modify)

- **Type / Scope:** Built-in format plugin configuration (`frit-core`)
- **Proposed Changes:** Migrate CHD and RVZ conversion defaults to
  `FormatPluginConfig.conversion.<format_id>` while keeping legacy fields
  (`chd_cd_compression`, `chd_cd_hunk_size`, `chd_dvd_compression`,
  `chd_dvd_hunk_size`, `rvz_compression`, `rvz_block_size`) as deprecated
  aliases that emit migration warnings.

#### 6. `packages/frit-core/frit/core/rom/optical/chd/` (Modify / Create) and `packages/frit-core/frit/core/rom/optical/convert.py` (Modify)

- **Type / Scope:** CHD writers & optical disc converters (`frit-core`)
- **Proposed Changes:**
  - Extend CHD writers in `frit.core.rom.optical.chd` to support writing `hd`
    and `raw` CHD types alongside `cd`, `gd`, and `dvd`, with `chdman`
    default hunk sizes and codecs per type.
  - Attach `ConversionOption` declarations and `validate_options` hooks to
    `optical_converter()` for `cue`, `gdi`, `chd-cd`, `chd-dvd`, `chd-auto`,
    and `rvz`.
  - `_write_cue()`: implement `line-ending` and `bin-layout`
    (`track`/`session`/`rom`).
  - `_write_gdi()`: implement `line-ending` and `bin-layout`
    (`track`/`area`/`rom`, with MAME/`chdman` warning in option doc).
  - `_convert_chd()`: implement `chd-type` (for `unknown-chd`), `hunk-size`,
    and `codecs`.
  - `_convert_rvz()`: implement `compression`, `compression-level`, and
    `block-size`.

#### 7. `packages/frit-core/frit/core/formats/fallback/disc.py` (Modify)

- **Type / Scope:** Generic CHD format (`frit-core`)
- **Proposed Changes:** Expose `chd-type` (`cd`, `dvd`, `gd`, `hd`, `raw`),
  `hunk-size`, and `codecs` on `unknown-chd` conversion, inferring `chd-type`
  from the source ROM when omitted.

#### 8. `packages/frit-core/frit/core/formats/nintendo/n3ds.py` (Modify)

- **Type / Scope:** Compressed 3DS formats (`frit-core`)
- **Proposed Changes:** Add `compression` (`('zstd',)`, default `'zstd'`),
  `compression-level` (1–22), and `block-size` (positive power of two) to
  `_to_z3ds` across all five Z3DS classes (`Nintendo3DSZCCI`,
  `Nintendo3DSZCCIRomWeaver`, `Nintendo3DSZCXI`, `Nintendo3DSZ3DSX`,
  `Nintendo3DSZCIA`).

#### 9. `packages/frit-core/frit/core/formats/ibm/pc.py` and Platform TD0 Format Modules (Modify)

- **Type / Scope:** QCOW2 and TD0 converters (`frit-core`)
- **Proposed Changes:**
  - Add `compression` (`none`/`zlib`/`zstd`, default `'zstd'`),
    `compression-level`, and `cluster-size` (default `65536`) to
    `_convert_to_qcow2` (`ibm-pc-qcow2`).
  - Add shared TD0 `compression` (`none`/`advanced`, default `'none'`) option
    and conversion support to `PCTeleDisk` (`ibm-pc-td0`) and every other
    platform TD0 format that has convertible source formats on the same
    platform (`amstrad/cpc.py`, `fujitsu/fmtowns.py`, `microsoft/msx.py`,
    `nec/pc88.py`, `sinclair/zx_spectrum.py`).

#### 10. `packages/frit-frontend-common/frit/frontend/_common/manage.py` and `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Type / Scope:** Shared frontend management & writing
  (`frit-frontend-common`)
- **Proposed Changes:** Add `convert_options` and `convert_rule_options` to
  `ManageOptions`. In `_conversions()`, run Phase 1 static validation before
  scanning, resolve plugin defaults for worker dispatch, merge per-rule over
  per-target options, and propagate per-rule options to auto-expanded Rom
  Weaver trimmed-format rules. Pass resolved options to `ROM.convert()` in
  `write.py`.

#### 11. `packages/frit-frontend-cli/frit/frontend/cli/util.py` (Modify)

- **Type / Scope:** Shared CLI flag parsing (`frit-frontend-cli`)
- **Proposed Changes:** Extend `parse_flags()` to accept the shared
  option/flag protocol and parse `tuple` (`tuple[str, ...]`) values (`NAME=`
  -> `()`, comma-separated with whitespace trimmed, rejecting empty elements
  in non-empty lists).

#### 12. `packages/frit-frontend-cli/frit/frontend/cli/rom/convert.py` and `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Modify)

- **Type / Scope:** CLI ROM convert & manage commands (`frit-frontend-cli`)
- **Proposed Changes:**
  - Add `--flag` / `--flags` (`multiple=True`, `metavar='NAME[=VALUE]'`) to
    `frit rom convert`. (`frit rom format info` displays `conversion_options`
    automatically via `_ROMMeta.serializable_info`.)
  - Add `--convert-option` (`multiple=True`, `metavar='TARGET:NAME[=VALUE]'`)
    to `frit manage` with first-colon splitting, format alias resolution,
    duplicate/unused/non-convertible target errors, and `ManageOptions`
    wiring.

#### 13. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` and `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Modify)

- **Type / Scope:** MCP server tools (`frit-frontend-mcp`)
- **Proposed Changes:** Add
  `options: dict[str, bool | int | str | list[str] | None] | None = None` to
  `rom_convert` and
  `convert_options: dict[str, dict[str, bool | int | str | list[str] | None]] | None = None`
  to `manage`. Update in-band tool documentation for AI agents.

#### 14. Documentation Files (Modify)

- `doc/PLUGIN_DEVELOPMENT.md`: Document `ConversionOption`,
  `ROMConverter(options=..., validate_options=...)`, `PLUGIN_API_VERSION`
  `(1, 8)`, and `FormatPluginConfig.conversion`.
- `doc/user/CONFIG.md`: Document `conversion.<format_id>` plugin defaults and
  deprecation of legacy CHD/RVZ plugin config keys.
- `doc/user/cli/` and `doc/user/mcp/`: Document `--flag`/`--flags` on
  `frit rom convert`, `--convert-option` on `frit manage`, and MCP tool
  parameters.

#### 15. Test Files (Create / Modify)

- `tests/core/rom/test_convert.py` (Create/Modify): Unit tests for
  `ConversionOption`, `ROMConverter.check_options()`, `validate_options`,
  legacy 2-arg compatibility, `FormatPluginConfig.conversion` lookup and
  deprecation warnings, `use_plugin_defaults=False`, and `LINE_ENDING_OPTION`.
- `tests/core/rom/optical/test_convert.py` (Modify): Tests for BIN/CUE, GDI,
  CHD (`cd`, `dvd`, `gd`, `hd`, `raw`, `hunk-size`, `codecs` including `()`),
  and RVZ options.
- `tests/core/formats/nintendo/test_n3ds.py`,
  `tests/core/formats/ibm/test_pc.py`, and platform TD0 tests (Modify): Tests
  for all 5 Z3DS formats, QCOW2, and shared TD0 compression options.
- `tests/frontend/_common/test_manage.py`, `tests/frontend/cli/test_manage.py`,
  `tests/frontend/cli/test_rom.py`, `tests/frontend/cli/test_util.py`,
  `tests/frontend/mcp/test_rom.py`, `tests/frontend/mcp/test_manage.py`
  (Modify): Tests for CLI/MCP parsing, precedence, trimmed-format
  propagation, worker dispatch, and error handling.

### Verification Plan

- **Unit & Integration Tests:**
  `uv run --no-group pex-bootstrap pytest --cov` across all modified and new
  test modules (targeting 100% coverage per `AGENTS.md`), including
  sandbox-safety verification and remote Windows test run (`ssh win-test`) if
  available.
- **Static Analysis & Linting:**
  `uv run --no-group pex-bootstrap prek run --all-files` (covers ruff, mypy,
  typos, reuse, `uv lock --check`, and all configured pre-commit checks).

--------------------------------------------------------------------------------

Drafted with EGM.
