# `frit manage`: ROM cache pre-loading

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-31

--------------------------------------------------------------------------------

## Overview

This document extends [manage.md](manage.md) to pre-load ROMs written by `frit manage` into the shared SQLite ROM disk
cache (`Ferroin/frit#179`), and to fix an existing cache-key bug in `rom info` where relative and absolute paths do not
share cached metadata.

After `frit manage` finishes writing games and auxiliary files to `TARGET`, it pre-populates the ROM cache for the ROMs
that were written or replaced, using the same patching and format exclusion settings as the `manage` run. A ternary
mode—`none`, `reuse` (default), or `full`—lets users choose between disabling pre-loading, reusing all data already
known from the source cache and scan without extra hashing I/O, or performing full post-write hashing across the union
of `config.hashes` and `--match-hashes` while still reusing known data.

The default mode is configurable through `cache.rom.preload` in `frit.config` and overridable per invocation with
`--cache-preload` on the CLI and `cache_preload` on the MCP server. `ManageSummary` reports how many ROM items were
pre-loaded and how many reused existing data.

## The Problem

Today, `frit manage` uses the ROM cache while scanning `SOURCE`, but writes nothing to the cache for the files it
creates in `TARGET`:

- **Redundant detection and hashing on `TARGET`:** Immediately after organizing a collection with `frit manage`, any
  subsequent FRIT command run on `TARGET`—such as `dat report`, `dat fixdat`, `dat match`, `rom info`, `ra report`,
  `lr report`, or a second `frit manage` run—must detect formats and hash every newly written ROM from scratch, even
  when `manage` just read and hashed the exact same bytes in `SOURCE`.
- **Wasted work for transformed outputs:** When `manage` packs new archives (`--container`), converts formats
  (`--convert`), applies patches, untrims ROMs, or runs without DATs (`--dat none`), no source cache entry matches the
  written output directly. Users who want `TARGET` to be immediately warm for follow-up commands must run a separate
  pass over `TARGET`.
- **Relative vs. absolute path misses in `rom info`:** `LoadSettings.variant` currently hashes `str(self.path)` and
  patch paths as typed rather than as absolute paths. Running `rom info` on `TARGET/game.nes` with a relative path
  misses metadata cached under its absolute path (and vice versa), reducing cache reuse across commands and working
  directories.

## Goals

1. **Ternary pre-load mode (`none`, `reuse`, `full`).** Default to `reuse`, configurable via `cache.rom.preload` in
   `frit.config` and overridable per run via CLI (`--cache-preload`) and MCP (`cache_preload`).
   - `none`: behaves identically to today (no cache pre-loading for `TARGET`).
   - `reuse`: reuses all valid data already known when a ROM is written (existing source ROM cache entries and
     scan/DAT-matched digests) to pre-populate the cache for `TARGET`, with zero extra hashing I/O.
   - `full`: produces the equivalent cached data to running `manage` / `rom info` hashing on the written output with
     the same patching and exclusion settings, computing the union of `config.hashes` and the run's `--match-hashes`
     (including `match_views`) while reusing any data already available.
2. **Predictable repeat-run hit rates.** Under ideal conditions (all entries fit in the cache, normal cache exclusions
   are honored, and nothing changes between runs), a second `manage` run with the same options using `TARGET` as the
   new `SOURCE` and a separate target directory achieves:
   - a 100% cache hit rate on cache-eligible ROMs in `full` mode;
   - a cache hit rate equal to the number of pre-loaded ROMs in `reuse` mode.
3. **Cross-command cache reuse.** Pre-loaded `content` records are shared with every FRIT command that uses the ROM
   cache (`dat report`, `dat match`, `dat fixdat`, `rom info`, `ra report`, `lr report`, and `manage`).
4. **Correct ordering with auxiliary files and partial runs.** Pre-loading runs after auxiliary files are written, uses
   the same patching and format exclusion settings as the `manage` run, covers only newly written or replaced ROMs, and
   is skipped if writing stopped early (`CANCELLED`, `WORKER_LOST`, or `DISK_FULL`).
5. **Honor existing cache limits and mode-specific failure handling.** Normal ROM cache exclusions
   (`cache.rom.min-hash-size`, `PRIORITY_LAST_RESORT` selection exclusion, `cache.rom.max-size: 0`) and cleanup rules
   apply. A busy cache or write failure skips that entry quietly in `reuse` mode and emits a warning in `full` mode.
6. **Observability and progress.** `ManageSummary` reports `cache_preloaded` and `cache_reused` (counted per cached
   ROM, where `cache_reused` increments whenever any data was reused and `cache_preloaded` increments for each
   pre-loaded ROM). `full` mode exposes its own progress phase in the CLI and MCP (`JobPhase`) and honors cancellation.
7. **Fix `rom info` relative/absolute cache key parity.** Store absolute paths in `LoadSettings.variant` and cached
   report templates, and on render rewrite every path except the path to the primary file of the ROM itself to be
   relative to the primary file of the ROM.

## Non-Goals

- Pre-loading existing untouched files (`PRESENT`), rolled-back or failed games, or auxiliary files themselves.
- Pre-loading serialized `rom info` metadata reports (`metadata` table) during `manage`.
- Changing the SQLite schema version of `cache-v1.sqlite3`, its eviction algorithm, or `cache.rom.max-size` /
  `cache.rom.min-hash-size` semantics.
- Hashing unhashed source files during `manage` in `reuse` mode (for example under `--dat none` when no hashes were
  computed during the scan).

## Open Questions

None at present.

## Critical User Journeys (CUJs)

### CUJ 1: Organize a collection in default `reuse` mode and verify `TARGET`

- **Given:** A collection of cartridge ROMs in `SOURCE` whose hashes were computed during `manage` (or were already in
  the ROM cache), default `cache.rom.preload: reuse`, and a No-Intro DAT.
- **When:** The user runs `frit manage SOURCE TARGET`, followed by `frit dat report TARGET` or a second
  `frit manage TARGET TARGET2` with the same options.
- **Then:**
  - `manage` copies the ROMs and pre-populates the ROM cache for every eligible written ROM without re-reading the
    output files.
  - `ManageSummary` reports `cache_preloaded` and `cache_reused` counts matching the pre-loaded ROMs.
  - The follow-up command reuses the pre-loaded cache entries instead of re-hashing the copied ROMs.

### CUJ 2: Convert or pack a collection in `full` mode for a warm output tree

- **Given:** Disc images in `SOURCE` organized with `frit manage --convert cue=chd --cache-preload full SOURCE TARGET`
  (or `--container zip --cache-preload full`).
- **When:** Writing completes and `manage` enters its cache pre-loading phase.
- **Then:**
  - CLI and MCP report progress for the pre-loading phase, and cancellation stops it cleanly.
  - For each written ROM, `manage` reuses any valid known hashes first and computes any missing hashes in
    `config.hashes ∪ match_hashes` (including `match_views`).
  - A subsequent `frit manage` run with the same options using `TARGET` as `SOURCE`, or `rom info` / `ra report` /
    `lr report` on `TARGET`, hits the cache for 100% of cache-eligible ROMs.

### CUJ 3: Preserve unapplied autopatches during pre-loading

- **Given:** `SOURCE` containing `game.nes` and `game.ips`, and the user runs
  `frit manage --no-autopatch --auxiliary-files +autopatch --cache-preload full SOURCE TARGET`.
- **When:** `manage` writes `Game.nes` and then writes `Game.ips` during the auxiliary phase, followed by pre-loading.
- **Then:**
  - Pre-loading runs after `Game.ips` is in place and uses `autopatch=False` (matching the run's settings), so
    `Game.ips` is not applied during pre-loading and the cached entry matches the unpatched ROM.

### CUJ 4: Opt out with `none` or handle a busy cache

- **Given:** A user running `frit manage --cache-preload none SOURCE TARGET`, or another FRIT process holding the ROM
  cache write lock during a run.
- **When:** `manage` finishes writing files.
- **Then:**
  - In `none` mode, no target entries are written to the ROM cache and `cache_preloaded` / `cache_reused` are `0`.
  - When the cache is busy or a write fails, `reuse` mode skips affected entries without warning, while `full` mode
    emits a warning and continues without failing the `manage` run.

### CUJ 5: Consistent `rom info` cache hits across relative and absolute paths

- **Given:** A ROM at `/collection/Game.nes` cached by an earlier `frit rom info /collection/Game.nes`.
- **When:** The user changes directory to `/collection` and runs `frit rom info ./Game.nes`.
- **Then:**
  - `rom info` hits the cached metadata and hash records instead of re-reading the ROM, and renders secondary and patch
    paths relative to the primary file of the ROM.

## Technical Plan (Architecture)

The design adds a post-write cache pre-loading stage to `frit manage`, extends `ROMDiskCache` with carry-over and
flush-status support, and fixes `rom info` metadata caching to key on absolute paths.

```text
 SOURCE ──► scan (carry match_level) ──► selection ──► plan ──► run_plan (games + auxiliaries)
                                                                       │
                                              if stopped or mode=none  ├──► done (0 preloaded)
                                                                       ▼
                                                       preload_cache (post-auxiliary)
                                                       ├── Step 1 (reuse & full):
                                                       │   batch source cache lookup + known digests
                                                       │   filter/remap views -> store target records
                                                       └── Step 2 (full only, with progress & cancel):
                                                           worker-pool scan_path + cached_scan on targets
                                                           preload reused hashes -> compute missing
                                                           (config.hashes ∪ match_hashes + match_views)
                                                                       │
                                                                       ▼
                                                       ManageSummary (cache_preloaded, cache_reused)
```

### 1. Configuration, CLI, and MCP Interface

- **`frit.config` (`ROMCacheConfig`):** Add `preload: Literal['none', 'reuse', 'full'] = 'reuse'` under `cache.rom`
  (`cache.rom.preload`). `ROMCacheSettings` carries this default alongside `max_size`, `min_hash_size`, and
  `compression`.
- **Shared model (`frit.frontend._common`):** Add `CachePreload(StrEnum)` with `NONE = 'none'`, `REUSE = 'reuse'`, and
  `FULL = 'full'`. Add `cache_preload: CachePreload | None = None` to `ManageOptions` (`None` resolves to
  `config.cache.rom.preload`). Add `cache_preloaded: int = 0` and `cache_reused: int = 0` to `ManageSummary` and
  `ManageSummary.data`.
- **CLI (`frit.frontend.cli.manage`):** Add `--cache-preload none|reuse|full` (default `None`, falling back to
  `cache.rom.preload`). Add a `preloading(total)` context manager on `ManageFrontend` (rendering a separate progress bar
  in the CLI when in `full` mode).
- **MCP (`frit.frontend.mcp`):** Add `cache_preload: Literal['none', 'reuse', 'full'] | None = None` to the `manage`
  tool. Add `JobPhase.CACHE = 'cache'` to `JobPhase` in `_jobs.py`, entered by `_Frontend.preloading(total)` during
  `full`-mode pre-loading so `job_status` and progress notifications track it separately from `WRITE`.

### 2. `ROMDiskCache` Extensions (`frit.core.rom.cache`)

Two minimal additions are needed in `ROMDiskCache` without changing the SQLite schema (`_SCHEMA_VERSION = 1`):

1. **Carry-over of already-accepted cached hashes (`HashValue.size == 0` trap):**
   `ROMDiskCache.lookup()` returns `HashValue(..., size=0)`, while `ROMDiskCache.__prepare()` drops non-container,
   non-playlist hashes whose `size < min_hash_size`. Add an optional boolean field `prevalidated: bool = False` on
   `HashValue` (or set `size` from the known byte size of the view when building target `ROMResult`s, and use
   `prevalidated=True` only for hashes carried directly from an existing valid cache record where the component/view
   size is not separately known). `__prepare()` keeps `prevalidated=True` hashes without re-checking `min_hash_size`
   (since they already passed `min_hash_size` when originally cached), while still validating UTF-8 view names and file
   fingerprints.
2. **Flush status and quiet mode for busy/failed writes:**
   Extend `ROMDiskCache.flush(*, warn: bool = True) -> bool` (and internal batch flushing) to return `True` if all
   pending results were committed and `False` if the database was busy, turned off, or full/failed, logging the
   built-in busy warning only when `warn=True`. This lets `reuse` mode skip busy/failed entries quietly (`warn=False`)
   and lets `full` mode route a warning through `ManageFrontend.warn()`, while keeping `cache_preloaded` accurate.

### 3. Retaining Source Metadata for `reuse` Mode

To avoid re-detecting source files during `reuse` mode without bloating `Plan` memory:

- **Carry `match_level` from the source scan:** `FoundROM` and `SourceRef` carry `match_level: int | None` (already
  computed during `scan_path()`), so `reuse` mode can construct valid `Selection` records that `scan.py:_detect()`
  accepts (`cached.selection is not None and cached.match_level is not None`).
- **Return written-output records from `run_plan()`:** `run_plan()` already tracks each output's final `_State` and
  `writer.__converted` (the actual files published for each `PlannedConversion`). An internal helper (or return value
  used by `run_manage()`) exposes the list of target ROMs whose final state is `WRITTEN` or `REPLACED`, paired with
  their `PlannedOutput` / `PlannedArchive` / `PlannedConversion` metadata. Outputs in state `PRESENT`, `RESTORED`, or
  `FAILED`, and auxiliary outputs, are never included.

### 4. Post-Auxiliary Pre-Loading Stage (`frit.frontend._common.manage_cache`)

Pre-loading lives in a dedicated module `packages/frit-frontend-common/frit/frontend/_common/manage_cache.py` called by
`run_manage()` immediately after `run_plan()` finishes writing games and auxiliary files.

**Early-stop and disable guards:**

- If `effective_mode is CachePreload.NONE`, `config.cache.rom_settings(...).max_size == 0`, `summary.stopped is not
  None` (`CANCELLED`, `WORKER_LOST`, or `DISK_FULL`), or no outputs were written/replaced, pre-loading is skipped and
  `cache_preloaded = cache_reused = 0`.

**Target `LoadSettings` parity:**

- Target cache entries use the exact `LoadSettings` profile that a repeat `manage` run on `TARGET` with the same
  options will produce: `scanned=True`, `all_formats=bool(dats)`, `autopatch=options.autopatch`,
  `raw_fallback=last_resort`, `skip_formats=options.exclude_rom_formats`,
  `skip_patch_formats=options.exclude_patch_formats`, `skip_container_formats=options.exclude_container_formats`,
  `patch_limits=config.limits.patch.to_patch_limits()`, and `format=None`.
- Keeping `format=None` preserves the `PRIORITY_LAST_RESORT` (`unknown-raw`) selection exclusion in `CachedROM`.

**Phase A — Reuse transfer (runs in both `reuse` and `full` modes):**

1. Batch-look up source `content` records in `ROMDiskCache` via `lookup_many()` for all written outputs that have a
   reusable source (`PlannedOutput` and `PlannedArchive` members/copies).
2. For each target ROM, build target `HashValue`s according to the transformation safety matrix:

| Output kind | Reusable hashes | `container/*` checksums | `Selection` record |
|---|---|---|---|
| Unchanged loose copy / reflink (`source.part is None`) | Source `content` hashes + `output.digests` | Keep if loose-to-loose (none); strip if extracted from archive | Reuse if extension unchanged and no autopatch present in `TARGET`; otherwise skip |
| Patched loose copy (`source.part == 'patched'`) | Source patched-view hashes (`match/patched` mapped to target `rom` / `match/raw`) + `output.digests` | Strip | Reuse if extension unchanged and no autopatch present in `TARGET`; otherwise skip |
| Untrimmed ROM (`TrimResult.UNTRIMMED` / `UNVERIFIED`) | Source untrimmed-view hashes + `output.digests` (never source trimmed `rom` hashes) | Strip | Skip (format/header/footer changed, e.g., Rom Weaver footer removed) |
| Direct archive copy (`PlannedArchive`, `copy is not None`) | Source archive member `content` records 1-to-1 with target archive path | Keep | Reuse per member if extension unchanged and no autopatch present |
| Newly packed archive (`PlannedArchive`, `copy is None`) | Source `content` hashes + `output.digests` for `PlannedOutput` members; none for `PlannedConversion` members | Strip (new archive has new container checksums) | Reuse per `PlannedOutput` member if member extension unchanged |
| Converted ROM (`PlannedConversion`) | None for copy #1; later copies (`plan.copies`) reuse copy #1's newly cached data in `full` mode | Strip | None in `reuse` mode; populated by Phase B in `full` mode |

3. Stat each target file (and for `Selection`, stat `autopatch_names(target_path)` when `autopatch=True` to record
   absent sidecar patches in `selection_dependencies`). If `autopatch=True` and an unexpected pre-existing patch file
   exists beside the target path, skip reusing unpatched hashes for that target (in `full` mode, Phase B loads it
   normally).
4. Store target `ROMResult`s in batches and call `cache.flush(warn=False)`.
   - Each ROM with at least one valid reused hash or selection increments `cache_reused`.
   - In `reuse` mode, each ROM whose record committed to the cache increments `cache_preloaded`; if `flush()` returns
     `False`, affected items are skipped quietly without incrementing `cache_preloaded`.

**Phase B — Full top-up (`full` mode only):**

1. Identify all written target ROMs (primary file paths and archives, deduplicated by primary path and handling
   multi-copy `plan.copies` so copy #1 is processed before later copies, which then reuse copy #1's hashes via Phase A
   logic without re-hashing).
2. Enter `frontend.preloading(total)` (CLI progress bar / MCP `JobPhase.CACHE`).
3. Compute the target hash set:
   - `info_hashes = config.hashes` (all configured `rom info` hashes, including `ra_hash`, `lr_crc`,
     `libretro_derived_id`, and standard digests).
   - `match_hashes = options.match_hashes` (all DAT matching hashes for this run).
   - `union_standard = (info_hashes ∪ match_hashes) - IDENTIFIER_HASHES`.
4. Dispatch target paths in batches to `executor` (or run inline when `executor is None`), checking `cancelled()`
   between batches and advancing progress after each item:
   - Open `cached_scan(target_scan_options)` so `scan_path()` automatically picks up any `Selection` and `content`
     hashes already seeded by Phase A via `Hashes.preload()`.
   - For each loaded ROM, compute any missing hashes from `info_hashes` (via `rom.hashes.info` under
     `select_hashes(info_hashes)`) and any missing `match_hashes` on `rom.match_views` (via `rom.hashes.match_digests()`
     for every view), so that both `rom info` and a repeat `manage` with `--match-hashes` get 100% cache hits.
   - Flush `ROMDiskCache` at the end of each worker batch with `warn=False`; if `flush()` returns `False`, return a
     busy/failure flag to the main thread, which calls `frontend.warn(...)` once per failed batch and does not count
     uncommitted items in `cache_preloaded`.
   - Each ROM committed in Phase A or Phase B increments `cache_preloaded` once (never double-counted).

### 5. Fixing `rom info` Relative vs. Absolute Cache Keys (`LoadSettings.variant` & `rom_info.py`)

In `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` and
`packages/frit-frontend-common/frit/frontend/_common/rom_info.py`:

1. **Key `variant` on absolute paths:** Change `LoadSettings.variant` to hash `str(self.path.absolute())` and
   `[str(path.absolute()) for path in self.patches]` instead of `str(self.path)` and `[str(path) for path in
   self.patches]`.
2. **Store absolute paths in cached report templates:** Before storing `cached.report` in `rom_info()`, normalize all
   path fields in the report (`path`, `paths.primary_path`, `paths.secondary_paths`, `paths.auxiliary_paths`, and
   `patches[*].path`, plus nested ROM reports where present) to absolute paths.
3. **Rewrite non-primary paths on render:** When rendering a report in `rom_info()` (both on cache hit and on cache
   miss, so output is identical whether cached or not), keep the primary file path (`paths.primary_path`, and `path`
   when it equals `primary_path`) as stored, and rewrite every other path (`paths.secondary_paths`,
   `paths.auxiliary_paths`, `patches[*].path`, and `path` if it differs from `primary_path`, such as an archive member
   or secondary file) to be relative to the directory of `primary_path` (`os.path.relpath(p, primary_path.parent)`).
4. **Cache compatibility revision:** Because the stored report template path layout changes, increment the ROM report
   compatibility revision in `frit.frontend._common.rom_environment` so older cached `metadata` rows are refreshed
   cleanly instead of rendering stale path formats.

### 6. Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Cached `HashValue.size == 0` silently drops all reused hashes | Add `prevalidated` flag on `HashValue` (and/or restore known sizes) so `ROMDiskCache.__prepare()` retains valid carried-over hashes while still applying `min_hash_size` to newly computed ones |
| Reusing `Selection` after a DAT renames a file extension stores wrong format or `match_level` | In `reuse` mode, skip `Selection` whenever the file extension changed; in `full` mode, Phase B runs `scan_path()` on the target path to record the true `Selection` |
| Sidecar patch written during auxiliary phase invalidates pre-loaded entry | Pre-loading runs strictly after `_write_auxiliaries()` and uses the run's `autopatch` setting; Phase A checks `autopatch_names(target_path)` before reusing unpatched hashes |
| `full` mode hashing large converted CHDs/RVZs blocks cancellation | Dispatch in batches with `cancelled()` checks between batches and report progress via `ManageFrontend.preloading()` / `JobPhase.CACHE` |
| Cache size limit exceeded on very large collections | Normal `ROMDiskCache` eviction and cleanup apply; no special bypass, so cache stays bounded by `cache.rom.max-size` |
| `ROMDiskCache.flush()` logs warnings in `reuse` mode when another process holds the lock | Add `warn: bool = True` and `bool` return value to `ROMDiskCache.flush()` so `reuse` stays quiet and `full` routes warnings through `ManageFrontend.warn()` |
| Existing `rom info` tests expect typed relative paths in `variant` and report | Update `tests/frontend/_common/test_rom_cache.py` and `rom_info` tests to verify absolute-path `variant` sharing and relative-to-primary rendering |

## Alternatives Considered

### Alternative A: Binary opt-in/opt-out flag

- **Pros:** Simpler CLI, MCP, and configuration surface (`--preload-cache` / `--no-preload-cache`).
- **Cons:** Forces a single behavior for all users—either always paying full post-write hashing I/O on conversions and
  new archives, or never offering a way to warm transformed outputs for immediate follow-up commands.
- **Reason for Rejection:** Rejected by author. Users need to distinguish between disabling pre-loading (`none`),
  zero-extra-I/O reuse of known data (`reuse`), and full post-write hashing (`full`).

### Alternative B: Synthesize `ROMResult` manually in `full` mode instead of reusing `scan_path` / `cached_scan`

- **Pros:** Avoids running `scan_path()` on written targets and could skip format detection for known target formats.
- **Cons:** Duplicates `LoadSettings` key construction, `PRIORITY_LAST_RESORT` exclusion, autopatch dependency
  tracking, and multi-file claiming logic, making it easy to drift from how a second `manage` run actually queries the
  cache and violating the 100% repeat-run hit-rate invariant.
- **Reason for Rejection:** Reusing `scan_path()` and `cached_scan()` seeded by Phase A guarantees key, dependency, and
  claiming parity with a real second `manage` run without duplicating detection or cache logic.

### Alternative C: Key `LoadSettings.variant` on absolute paths without render-time path rewriting

- **Pros:** One-line change in `LoadSettings.variant` with no changes to `rom_info.py` report rendering or report
  compatibility revision.
- **Cons:** Cached `rom info` reports would return whichever path spelling happened to populate the cache first (for
  example returning relative paths from an earlier working directory when queried later from another directory),
  producing inconsistent output.
- **Reason for Rejection:** Rejected by author. Storing absolute paths in the cached template and rewriting every path
  except the path to the primary ROM file to be relative to the primary file on render keeps output consistent across
  invocations.

### Alternative D: Place the default pre-load mode in a new top-level `manage` config section

- **Pros:** Groups `manage`-specific defaults under a `manage` key.
- **Cons:** FRIT intentionally has no `manage` section in `frit.config` (consistent with [manage-aux.md](manage-aux.md)),
  and `cache.rom` already owns every other ROM cache setting (`max-size`, `min-hash-size`, `compression`).
- **Reason for Rejection:** Rejected by author. Placing the option at `cache.rom.preload` keeps all ROM cache settings
  together.

### Alternative E: Reuse source `Selection` records across file extension renames in `reuse` mode

- **Pros:** Could yield a `Selection` cache hit in `reuse` mode even when a DAT renames a ROM to a different extension.
- **Cons:** A different extension (such as `.bin` renamed to `.md`) can change format detection `match_level` or even
  the detected format. Storing the old `Selection` without re-detecting risks poisoning the selection cache, while
  re-detecting would add I/O to `reuse` mode.
- **Reason for Rejection:** Skipping `Selection` on extension renames (storing only `content` hashes) keeps `reuse`
  strictly zero-extra-I/O and accurate; `full` mode populates `Selection` via Phase B.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is structured as two sequential pull requests, listed together below so every touched file is enumerated in
one unified plan.

### Target Files to Create/Modify

#### PR 1: `fix(frontend): key rom info cache metadata on absolute paths`

##### 1. `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` (Modify)

- **Type / Scope:** Shared frontend ROM cache key generation.
- **Proposed Changes:** Update `LoadSettings.variant` to hash `str(self.path.absolute())` and
  `[str(path.absolute()) for path in self.patches]` instead of `str(self.path)` and
  `[str(path) for path in self.patches]`. Update the docstring of `variant` to reflect that metadata reports normalize
  paths rather than embedding typed path spellings.
- **Why:** Fixes the bug where relative and absolute invocations of `rom info` for the same ROM miss each other's
  cached metadata records.

##### 2. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Type / Scope:** Shared `rom info` report splitting and rendering.
- **Proposed Changes:** Normalize all path fields in the report (`path`, `paths.primary_path`, `paths.secondary_paths`,
  `paths.auxiliary_paths`, `patches[*].path`, and nested ROM entries where present) to absolute paths before storing
  the split template in `cached.report`. On render (both cache hit and cache miss), keep the primary file path
  (`paths.primary_path`, and `path` when equal to `primary_path`) as stored and rewrite all other paths to be relative
  to `primary_path.parent` using `os.path.relpath()`.
- **Why:** Ensures cached and uncached `rom info` reports produce identical, working-directory-independent output while
  sharing metadata across relative and absolute invocations.

##### 3. `packages/frit-frontend-common/frit/frontend/_common/rom_environment.py` (Modify)

- **Type / Scope:** Shared ROM cache compatibility revision.
- **Proposed Changes:** Increment the ROM report compatibility revision constant.
- **Why:** Required by `AGENTS.md` whenever core/frontend-owned ROM report semantics change, so cached metadata rows
  stored before the path-normalization fix are refreshed cleanly.

##### 4. ROM cache, info, and environment tests (Modify)

- **Files:** `tests/frontend/_common/test_rom_cache.py`, `tests/frontend/_common/test_rom_info.py`, and
  `tests/frontend/_common/test_rom_environment.py`.
- **Type / Scope:** Unit tests for cache keys, report rendering, and cache compatibility.
- **Proposed Changes:** Update `test_variant` and `test_relative_path_shares_hashes` in `test_rom_cache.py` to assert
  that relative and absolute paths produce identical `variant` keys and share cached metadata. Add tests in
  `test_rom_info.py` verifying that relative and absolute `rom info` calls hit the same cache entry and render
  secondary, auxiliary, and patch paths relative to the primary ROM file while keeping the primary path absolute.
  Update `test_rom_environment.py` if it asserts the exact compatibility revision value.
- **Why:** Locks in the bug fix and prevents regressions in path normalization across cache hits and misses.

#### PR 2: `feat(manage): pre-load written ROMs into the ROM cache`

##### 5. `packages/frit-core/frit/core/rom/cache.py` (Modify)

- **Type / Scope:** Core SQLite ROM disk cache API.
- **Proposed Changes:**
  - Add `prevalidated: bool = False` to `HashValue`. In `ROMDiskCache.__prepare()`, skip the `value.size <
    self.__min_hash_size` filter when `value.prevalidated` is `True` (still validating UTF-8 view names and file
    fingerprints).
  - Update `ROMDiskCache.flush(self, *, warn: bool = True) -> bool` to return `True` when all pending results were
    committed and `False` when the database was busy, disabled, or failed, logging the built-in busy warning only when
    `warn=True`.
- **Why:** Cached `HashValue`s returned by `lookup()` have `size=0` and would otherwise be silently dropped on
  re-store; returning a boolean status with optional warning suppression lets `reuse` skip quietly and `full` emit a
  frontend warning while keeping `cache_preloaded` accurate.

##### 6. `packages/frit-config/frit/config/model.py` (Modify)

- **Type / Scope:** Configuration schema (`ROMCacheConfig` and `ROMCacheSettings`).
- **Proposed Changes:** Add `type ROMCachePreload = Literal['none', 'reuse', 'full']` and field `preload:
  ROMCachePreload = Field(default='reuse', ...)` on `ROMCacheConfig` (exposed as `cache.rom.preload`). Carry `preload`
  through `ROMCacheSettings` returned by `CacheConfig.rom_settings()`.
- **Why:** Makes the default pre-load mode (`reuse`) configurable in `frit.config` alongside `max-size`,
  `min-hash-size`, and `compression`.

##### 7. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** Source scanning and selection metadata.
- **Proposed Changes:** Carry `match_level: int | None = None` on `SourceRef` (populated from `CachedROM.match_level` /
  `best_formats()` during `select_with_dats()` and `select_by_detection()`).
- **Why:** `scan.py:_detect()` ignores cached `Selection` records with `match_level is None`; retaining the already
  computed `match_level` allows `reuse` mode to write valid `Selection` records with zero extra format detection.

##### 8. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Type / Scope:** Plan execution and `ManageSummary`.
- **Proposed Changes:**
  - Add `cache_preloaded: int = 0` and `cache_reused: int = 0` to `ManageSummary` and expose them in
    `ManageSummary.data` (with `0` defaults in `ManageSummary.unwritten()`).
  - Add a frozen dataclass `WrittenOutput` (holding the plan output index, target `Path` / converted file paths, and
    the corresponding `PlannedFile | PlannedArchive`) and an internal helper or optional collector populated by
    `run_plan()` with all outputs whose final state is `_State.WRITTEN` or `_State.REPLACED` (excluding `PRESENT`,
    `RESTORED`, `FAILED`, and auxiliary outputs).
- **Why:** Gives the post-auxiliary pre-loader the exact set of committed ROM outputs (including actual converted file
  paths) without duplicating writer state tracking.

##### 9. `packages/frit-frontend-common/frit/frontend/_common/manage_cache.py` (Create)

- **Type / Scope:** Dedicated post-auxiliary ROM cache pre-loading module (`GPL-3.0-or-later`).
- **Proposed Changes:**
  - Define `CachePreload(StrEnum)` (`NONE = 'none'`, `REUSE = 'reuse'`, `FULL = 'full'`) and `PreloadResult(preloaded:
    int, reused: int)`.
  - Implement `preload_written_roms(...) -> PreloadResult`:
    - Return `(0, 0)` immediately if mode is `NONE`, cache is disabled (`max_size == 0`), `stopped is not None`, or no
      outputs were written/replaced.
    - **Phase A (both `reuse` and `full`):** Batch-look up source `content` records via `lookup_many()`; apply the
      transformation safety matrix (loose copy/reflink, patched, untrimmed, direct archive copy, newly packed archive,
      converted ROM); strip `container/*` checksums when leaving or rebuilding an archive; skip `Selection` when the
      file extension changed or when `PRIORITY_LAST_RESORT` applies; check `autopatch_names(target_path)` when
      `autopatch=True` (skipping reuse if a pre-existing patch is present in `TARGET`); store records and call
      `cache.flush(warn=False)`. Track per-ROM reuse (`cache_reused`) and committed pre-loads (`cache_preloaded`).
    - **Phase B (`full` only):** Order written ROMs so copy #1 of multi-copy games (`plan.copies`) is processed before
      later copies (which then reuse copy #1's newly cached hashes via Phase A logic). Enter `frontend.preloading(total)`
      and dispatch batches to `executor` (or inline), checking `cancelled()` between batches. Each batch runs
      `cached_scan()` + `scan_path()` with `manage`'s target `LoadSettings` (`format=None`, same `autopatch`,
      `raw_fallback`, and format exclusions), computes missing hashes in `config.hashes ∪ options.match_hashes`
      (including `match_views` digests), and calls `cache.flush(warn=False)`. On flush failure in `full` mode, emit a
      warning via `frontend.warn()` and do not count uncommitted ROMs in `cache_preloaded`.
- **Why:** Isolates all pre-loading logic cleanly outside `write.py` and reuses `scan_path` / `cached_scan` so `full`
  mode matches a repeat `manage` run's keys and claiming rules identically.

##### 10. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Type / Scope:** `ManageOptions`, `ManageFrontend`, and `run_manage()` orchestration.
- **Proposed Changes:** Add `cache_preload: CachePreload | None = None` to `ManageOptions`. Add
  `preloading(self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]` (defaulting to
  `nullcontext()`) to `ManageFrontend`. In `_run()`, collect written outputs from `run_plan()`, resolve the effective
  `CachePreload` mode from `options.cache_preload` or `config.cache.rom_settings(...).preload`, invoke
  `preload_written_roms(...)` after `run_plan()` completes (when `summary.stopped is None`), and return the updated
  `ManageSummary` with `cache_preloaded` and `cache_reused`.
- **Why:** Wires pre-loading into the shared orchestration layer so CLI and MCP stay identical in behavior.

##### 11. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Modify)

- **Type / Scope:** CLI command options and progress display.
- **Proposed Changes:** Add `--cache-preload` (`click.Choice(('none', 'reuse', 'full'), case_sensitive=False)`,
  `default=None`) with help text explaining the three modes and `cache.rom.preload` default. Implement
  `_Frontend.preloading(total)` with a Rich progress bar (`Pre-loading ROM cache`) matching `_Frontend.writing()`.
- **Why:** Exposes per-run mode override and dedicated `full`-mode progress reporting in the CLI.

##### 12. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py` and `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Modify)

- **Type / Scope:** MCP job phase enum and `manage` tool interface.
- **Proposed Changes:** Add `CACHE = 'cache'` to `JobPhase` in `_jobs.py`. Add `cache_preload: Literal['none', 'reuse',
  'full'] | None = None` to `manage()` in `tools/manage.py`, document it in the tool's in-band docstring, pass it into
  `ManageOptions`, and implement `_Frontend.preloading(total)` calling `self.__job.begin(JobPhase.CACHE, total)` and
  advancing the job counter per item.
- **Why:** Exposes per-run mode override and dedicated `full`-mode job phase tracking in the MCP server.

##### 13. Tests (Create and Modify)

- `tests/core/rom/test_cache.py` (Modify): Test `HashValue.prevalidated=True` preserving hashes with `size=0` across
  `store()`/`lookup()`, and `flush(warn=False)` / `flush(warn=True)` return values and warning suppression on a locked
  database.
- `tests/config/test_model.py` and `tests/config/test_keys.py` (Modify): Test `cache.rom.preload` default (`'reuse'`),
  valid values (`'none'`, `'reuse'`, `'full'`), and rejection of invalid values.
- `tests/frontend/_common/test_manage_cache.py` (Create, `GPL-3.0-or-later`): Synthetic tests covering `none`, `reuse`,
  and `full` modes across: loose copy, reflink, patched ROM, untrimmed ROM (`UNTRIMMED` and `UNVERIFIED`), direct
  archive copy (`--copy-containers`), newly packed archive (`--container`), converted ROM (`--convert`), multi-file ROM
  (`.cue`/`.bin`), multi-copy `--dir-template`, `--no-autopatch --auxiliary-files +autopatch` (verifying pre-load runs
  after auxiliaries and leaves patch unapplied), extension renames (skipping `Selection` in `reuse`, populating in
  `full`), `cache.rom.min-hash-size` cutoff, `unknown-raw` exclusion, `cache.rom.max-size: 0`, busy cache lock (quiet
  skip in `reuse`, warning in `full`), early stop (`CANCELLED`/`DISK_FULL`/`WORKER_LOST`) skipping pre-load,
  cancellation during `full` mode, `ManageSummary` `cache_preloaded`/`cache_reused` per-ROM counts (including
  multi-ROM archives and overlap in `full` mode), and the **ideal-condition repeat `manage` run hit-rate invariant**
  (100% hit rate in `full` mode; hit rate equal to `cache_preloaded` in `reuse` mode, plus cache hits from `rom info`
  and `dat report`).
- `tests/frontend/_common/test_manage.py` and `tests/frontend/_common/test_write.py` (Modify): Verify `ManageOptions`
  default resolution from `config.cache.rom.preload`, `ManageSummary.data` keys, and written-output tracking excluding
  `PRESENT`, `RESTORED`, `FAILED`, and auxiliary outputs.
- `tests/frontend/cli/test_manage.py` (Modify): Verify `--cache-preload` parsing, progress phase invocation, and
  summary output.
- `tests/frontend/mcp/test_jobs.py` and `tests/frontend/mcp/tools/test_manage.py` (Modify): Verify `JobPhase.CACHE`,
  `cache_preload` argument forwarding, worker cache flushing, and cancellation during `CACHE` phase.

##### 14. Documentation (Modify)

- `doc/user/CONFIG.md` (Modify): Document `cache.rom.preload` (`none`, `reuse`, `full`, default `reuse`).
- `doc/user/cli/manage.md` (Modify): Document `--cache-preload`, `cache_preloaded` / `cache_reused` summary fields,
  busy-cache behavior, and interaction with `cache.rom.preload`.
- `doc/user/mcp/README.md` (Modify): Document `cache_preload`, `JobPhase.CACHE` (`cache` phase in `job_status`), and
  the new summary counters.
- `doc/DEVELOPERS.md` (Modify): Note `HashValue.prevalidated` and `ROMDiskCache.flush()` return value/warning option if
  `ROMDiskCache` is summarized there.

### Verification Plan

- **Required checks (per `AGENTS.md`, `reuse lint` last):**
  - `uv run --no-group pex-bootstrap --locked pytest` (in primary Python environment, all other supported Python minor
    versions via `--isolated --python X.Y`, and the newest supported free-threaded build `X.Yt` verifying GIL disabled)
  - `uv run --no-group pex-bootstrap --locked ruff check`
  - `uv run --no-group pex-bootstrap --locked mypy`
  - `uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r .`
  - `uv run --no-group pex-bootstrap --locked rumdl check .`
  - `uv run --no-group pex-bootstrap --locked typos .`
  - `uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files`
  - `uv run --no-group pex-bootstrap --locked reuse lint`
- **Windows test system:** Push branch to `win-test` and run the full pytest suite on Windows (especially busy-lock
  file-locking behavior, `os.path.relpath()` path separators, and worker process cache flushing).
- **Coverage:** Evaluate combined Linux + Windows deterministic coverage via `pytest --cov`; target 100% on new and
  modified modules (`manage_cache.py`, `rom_info.py`, `rom_cache.py`, `cache.py`), documenting any platform-specific
  uncovered paths.
- **End-to-end hit-rate verification:** Run `frit manage` on a synthetic collection with `--cache-preload reuse` and
  `--cache-preload full`, then run a second `frit manage` with the same options using `TARGET` as `SOURCE` (and a
  separate target), plus `frit rom info` (relative and absolute paths) and `frit dat report TARGET`, verifying 100%
  cache hits on cache-eligible ROMs in `full` mode and exact `cache_preloaded` hits in `reuse` mode.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
