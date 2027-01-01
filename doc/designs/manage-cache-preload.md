# `frit manage`: ROM cache pre-loading

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-31

--------------------------------------------------------------------------------

## Overview

This document extends [manage.md](manage.md) to pre-load ROMs written by `frit manage` into the shared SQLite ROM disk
cache ([Ferroin/frit#179](https://github.com/Ferroin/frit/issues/179)), and to fix an existing cache-key bug in
`rom info` where relative and absolute paths do not share cached metadata.

After `frit manage` finishes writing games and auxiliary files to `TARGET`, it pre-populates the ROM cache for the ROMs
that were written or replaced, using the same patching and format exclusion settings as the `manage` run. Three
modes—`none`, `reuse` (default), and `full`—let users choose between disabling pre-loading, reusing all data already
known from the source cache and scan without extra hashing I/O, or performing full post-write hashing across the union
of `config.hashes` and `--match-hashes` while still reusing known data.

The default mode is configurable through `cache.rom.preload` in `frit.config` and overridable per invocation with
`--cache-preload` on the CLI and `cache_preload` on the MCP server. `ManageSummary` reports how many ROMs were
pre-loaded and how many reused existing data.

## The Problem

Today, `frit manage` uses the ROM cache while scanning `SOURCE`, but writes nothing to the cache for the files it
creates in `TARGET`:

- **Redundant detection and hashing on `TARGET`:** Immediately after organizing a collection with `frit manage`, any
  subsequent FRIT command run on `TARGET`—such as `dat report`, `dat fixdat`, `dat match`, `rom info`, RetroAchievements
  (`ra`) reports, libretro (`lr`) reports, or a second `frit manage` run—must detect formats and hash every newly
  written ROM from scratch, even when `manage` just read and hashed the exact same bytes in `SOURCE`.
- **Wasted work for transformed outputs:** When `manage` packs new archives (`--container`), converts formats
  (`--convert`), applies patches, untrims ROMs, or runs without DATs (`--dat none`), no source cache entry matches the
  written output directly. Users who want `TARGET` to be immediately warm for follow-up commands must run a separate
  pass over `TARGET`.
- **Relative vs. absolute path misses in `rom info`:** `LoadSettings.variant` currently hashes `str(self.path)` and
  patch paths as typed rather than as normalized absolute paths, because `ROM.info` embeds those typed path strings.
  Running `rom info` on `TARGET/game.nes` with a relative path misses metadata cached under its absolute path (and vice
  versa), reducing cache reuse across commands and working directories.

## Goals

1. **Three pre-load modes (`none`, `reuse`, `full`).** Default to `reuse`, configurable via `cache.rom.preload` in
   `frit.config` and overridable per run via CLI (`--cache-preload`) and MCP (`cache_preload`).
   - `none`: behaves identically to today (no cache pre-loading for `TARGET`).
   - `reuse`: reuses all valid data already known when a ROM is written (existing source ROM cache entries and
     scan/DAT-matched digests) to pre-populate the cache for `TARGET`, with zero extra hashing I/O.
   - `full`: produces the same cached `content` and `selection` records as running `manage` and `rom info` on the
     written output with the same patching and exclusion settings, computing the union of `config.hashes` and the run's
     `--match-hashes` (including all `match_views`) while reusing any data already available.
2. **Predictable repeat-run cache hits.** When all entries fit in the cache and nothing changes between runs, a second
   `manage` run with the same options using `TARGET` as the new `SOURCE` and a separate target directory achieves:
   - a 100% cache hit rate on cache-eligible ROMs in `full` mode;
   - a cache hit on every pre-loaded ROM in `reuse` mode (with `content` hits on extension-renamed ROMs whose
     `Selection` was not cached, and both `Selection` and `content` hits on unchanged-extension ROMs).
3. **Cross-command cache reuse.** Pre-loaded `content` records are shared with every FRIT command that uses the ROM
   cache (`dat report`, `dat match`, `dat fixdat`, `rom info`, `ra report`, `lr report`, and `manage`).
4. **Correct ordering with auxiliary files and partial runs.** Pre-loading runs after auxiliary files are written, uses
   the same patching and format exclusion settings as the `manage` run, and covers only newly written or replaced ROMs.
   If writing stops early on `CANCELLED`, all pre-loading is skipped. If writing stops early on `DISK_FULL` or
   `WORKER_LOST`, Phase B (`full` hashing) is skipped, while Phase A (`reuse`) still attempts to flush already-committed
   ROMs (degrading quietly if the cache volume is full or busy).
5. **Honor existing cache limits and mode-specific failure handling.** Normal ROM cache exclusions
   (`cache.rom.min-hash-size`, `PRIORITY_LAST_RESORT` selection exclusion for the `unknown-raw` fallback format,
   `cache.rom.max-size: 0`) and cleanup rules apply. A busy cache or write failure skips affected ROMs quietly in
   `reuse` mode and emits a warning in `full` mode.
6. **Observability and progress.** `ManageSummary` reports `cache_preloaded` (count of written or replaced ROMs whose
   cache records were committed) and `cache_reused` (count of committed ROMs for which any data was reused from the
   source cache or scan, so `cache_reused <= cache_preloaded`). `full` mode exposes its own progress phase in the CLI
   and MCP (`JobPhase.CACHE`) and honors cancellation without losing the write-phase `ManageSummary`.
7. **Fix `rom info` relative/absolute cache key parity.** Normalize path representation in `ROM.info` and `FlatROM.info`
   so `paths.primary_path` (and `path` when equal to `primary_path`) is stored as a normalized absolute path and all
   other paths (`paths.secondary_paths`, `paths.auxiliary_paths`, `patches[*].path`, and `path` when different from
   `primary_path`) are relative to the primary file's directory, while keying `LoadSettings.variant` on normalized
   absolute paths. Because this changes `rom info` path output for relative invocations, it is documented as a breaking
   output format change.

## Non-Goals

- Pre-loading existing untouched files (`PRESENT`), rolled-back (`RESTORED`) or failed (`FAILED`) games, or auxiliary
  files themselves.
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
  - `ManageSummary` reports `cache_preloaded` and `cache_reused` counts matching the committed pre-loaded ROMs.
  - The follow-up command reuses the pre-loaded cache entries instead of re-hashing the copied ROMs.

### CUJ 2: Convert or pack a collection in `full` mode for a warm output tree

- **Given:** Disc images in `SOURCE` organized with `frit manage --convert cue=chd --cache-preload full SOURCE TARGET`
  (or `--container zip --cache-preload full`).
- **When:** Writing completes and `manage` enters its cache pre-loading phase.
- **Then:**
  - CLI and MCP report progress for the pre-loading phase, and cancellation stops it while preserving the write-phase
    `ManageSummary`.
  - For each written ROM, `manage` reuses any valid known hashes first and computes any missing hashes in
    `config.hashes ∪ match_hashes` (including `match_views`).
  - A subsequent `frit manage` run with the same options using `TARGET` as `SOURCE` hits the cache for 100% of
    cache-eligible ROMs, and `rom info` / `ra report` / `lr report` on `TARGET` hit the cached hashes and selection
    records for 100% of cache-eligible ROMs.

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
  - When the cache is busy or a write fails, `reuse` mode skips affected ROMs without warning, while `full` mode emits
    a warning and continues without failing the `manage` run.

### CUJ 5: Consistent `rom info` cache hits across relative and absolute paths

- **Given:** A ROM at `/collection/Game.nes` cached by an earlier `frit rom info /collection/Game.nes`.
- **When:** The user changes directory to `/collection` and runs `frit rom info ./Game.nes`.
- **Then:**
  - `rom info` hits the cached metadata and hash records instead of re-reading the ROM, keeping the primary ROM path
    absolute and rendering secondary, auxiliary, and patch paths relative to the primary file's directory.

## Technical Plan (Architecture)

The design adds a post-write cache pre-loading stage to `frit manage`, extends `ROMDiskCache` with nullable view sizes
and explicit commit accounting, and normalizes path output in `ROM.info` alongside absolute-path `LoadSettings.variant`
keys.

```text
 SOURCE ──► scan (carry match_level) ──► selection ──► plan ──► _run_plan (games + auxiliaries)
                                                                       │
                              mode=none or CANCELLED ──────────────────┼──► done (0 pre-loaded)
                                                                       ▼
                                                       preload_written_roms (post-auxiliary)
                                                       ├── Phase A (reuse & full; also DISK_FULL / WORKER_LOST):
                                                       │   batch source cache lookup + known digests
                                                       │   remap views per ROM unit -> main-thread commit
                                                       │   partition: Complete (skip Phase B) vs. Incomplete
                                                       └── Phase B (full only, if not stopped, progress & cancel):
                                                           wave 1 (copy #1 / unique ROMs): read-only worker scan
                                                             + compute missing (config.hashes ∪ match_hashes)
                                                             -> return ROMResults -> main-thread commit
                                                           wave 2 (plan.copies): reuse copy #1 via Phase A
                                                                       │
                                                                       ▼
                                                       ManageSummary (cache_preloaded, cache_reused)
```

### Glossary of Cache and Hash Concepts Used Below

- **Hash view:** A named byte stream or identifier scope stored in `ROMDiskCache`'s `hash` table (`HashValue.view`):
  - `rom`: the whole ROM stream (for `FlatROM`, the patched stream when patches are applied, or the raw stream
    otherwise) and identifier hashes (`ra_hash`, `lr_crc`, `libretro_derived_id`).
  - `rom/components/<name>`: an individual component inside a multi-component ROM (such as a track or file).
  - `match/<part>/<role>/<size>/<name>`: a derived DAT-matching view produced by `_match_view_id(view)` in
    `frit.core.rom.hash` (for example, an untrimmed padding view `match/<padding.part>/derived/<size>/<name>`). Because
    the view ID embeds `view.name`, `match/...` views cannot be copied verbatim across a DAT rename.
  - `container/<name>`: a checksum recorded by an enclosing container (such as a ZIP member CRC32).
- **`PRIORITY_LAST_RESORT` / `unknown-raw`:** FRIT's fallback format (priority 9999) for files that match no other
  format. `CachedROM._result()` excludes `PRIORITY_LAST_RESORT` from cached `Selection` records when `settings.format
  is None` so adding a new format plugin later still detects those files.
- **`plan.copies`:** When `--dir-template` expands multi-valued tokens (`{region}`, `{language}`, `{category}`), a game
  is written to multiple folders. `Plan.copies` maps each later copy's output index to the earlier copy output indices
  that hold identical bytes.
- **`TrimResult.UNVERIFIED`:** A trimmed ROM whose padding was restored from a Rom Weaver footer without a DAT
  confirming the full dump (see `manage.md` C3). Its untrimmed part still holds the exact bytes written to `TARGET`.
- **`RESTORED`:** A file that was replaced during a multi-file game write, then rolled back to its previous file after
  another file in the same game failed.

### 1. Configuration, CLI, and MCP Interface

- **`frit.config` (`ROMCacheConfig`):** Add `type ROMCachePreload = Literal['none', 'reuse', 'full']` and field
  `preload: ROMCachePreload = 'reuse'` under `cache.rom` (`cache.rom.preload`), strictly lowercase (matching
  `ROMCompression`) with a non-empty `Field(description=...)` that uses `` `null` ``/plain terms rather than
  `` `None` ``. Leave `ROMCacheSettings` unchanged so `open_rom_cache()` never closes and reopens SQLite connections
  when `preload` changes.
- **Shared model (`frit.frontend._common`):** Add `CachePreload(StrEnum)` (`NONE = 'none'`, `REUSE = 'reuse'`,
  `FULL = 'full'`). Add `cache_preload: CachePreload | None = None` to `ManageOptions` (`None` resolves directly from
  `config.cache.rom.preload`). Add `cache_preloaded: int = 0` and `cache_reused: int = 0` to `ManageSummary` and
  `ManageSummary.data`.
- **CLI (`frit.frontend.cli.manage`):** Add `--cache-preload none|reuse|full` (default `None`, falling back to
  `cache.rom.preload`). Add a `preloading(total)` context manager on `ManageFrontend` (rendering a separate Rich
  progress bar on TTY and `processing_status('Pre-loading ROM cache')` on non-TTY during `full` mode).
- **MCP (`frit.frontend.mcp`):** Add `cache_preload: Literal['none', 'reuse', 'full'] | None = None` to the `manage`
  tool. Add `JobPhase.CACHE = 'cache'` to `JobPhase` in `_jobs.py`, handle it in `_progress_message()` and update
  `job_status`/`job_cancel` docstrings in `tools/_job.py`, and enter it from `_Frontend.preloading(total)` during
  `full` mode.

### 2. `ROMDiskCache` Extensions (`frit.core.rom.cache`)

Two minimal additions are needed in `ROMDiskCache` without changing the SQLite schema (`_SCHEMA_VERSION = 1`):

1. **Nullable `HashValue.size` for carried-over cached hashes:**
   `ROMDiskCache.lookup()` currently returns `HashValue(..., size=0)`, colliding with actual 0-byte views when
   `ROMDiskCache.__prepare()` checks `value.size < self.__min_hash_size`. Change `HashValue.size` to `int | None = None`
   (matching `value: str | None` and `valid: bool | None` on the same dataclass):
   - `_decode_hash()` sets `size=None` for values read from SQLite.
   - `ROMDiskCache.__prepare()` skips the `min_hash_size` check when `value.size is None` (since the hash already passed
     `min_hash_size` when originally cached), while still enforcing `value.size < self.__min_hash_size` for concrete
     integer sizes (including `0`) and still validating UTF-8 view names and file fingerprints.
   - Phase A populates concrete `size` whenever the target file or archive member size is known, and leaves `size=None`
     only for multi-view component hashes whose individual sizes are not stored in SQLite v1.
2. **Explicit commit accounting and quiet failure handling:**
   `ROMDiskCache.store()` auto-flushes every `_BATCH` (32) items and keeps uncommitted results in `self.__results`
   (which later trigger `warn=True` inside `cache.close()`), `__prepare()` silently drops filtered items while
   `flush()` returns `None`, and `__save(1)` returns `True` even when `self.__off` or `self.__full` is set. Add a
   dedicated method `ROMDiskCache.commit(self, results: Iterable[ROMResult], /, *, warn: bool = True) -> tuple[int, bool]`:
   - Prepares each result through `__prepare()` (counting only results that actually have a `Selection` or at least one
     surviving hash/metadata row, so `min_hash_size`-filtered and `PRIORITY_LAST_RESORT` empty results are never
     overcounted).
   - Stores and flushes them in a single-writer transaction batch on the calling thread, returning `(committed_count,
     ok)`: `ok` is `False` if the database is busy, disabled (`self.__off`), full (`self.__full`), or failed.
   - When `warn=False`, does not log the built-in busy warning, does not set `self.__warned = True`, and discards any
     uncommitted results from this `commit()` call so they never leak into a later batch or trigger a warning inside
     `cache.close()`.

### 3. Retaining Source Metadata and Grouping Committed ROMs

To avoid re-detecting source files during `reuse` mode without bloating `Plan` memory or altering `run_plan()`'s public
signature:

- **Carry `match_level` and patch format IDs from the source scan:** Add `match_level: int | None = field(default=None,
  compare=False)` and `patch_formats: tuple[str, ...] = field(default=(), compare=False)` (paired 1-to-1 with `patches`)
  on `SourceRef`, propagated through `_scan()`, `_LoadedROM`, `FoundROM`, and all four `SourceRef` construction sites
  in `selection.py`. Using `compare=False` preserves existing `SourceRef` equality, dict-keying, and deduplication.
- **Internal `_run_plan()` returning ROM-grouped `WrittenOutput`s:** Split an internal `_run_plan(...) ->
  tuple[ManageSummary, tuple[WrittenOutput, ...]]` in `write.py` that `run_plan()` delegates to (keeping `run_plan()`'s
  public signature unchanged). `_run_plan()` groups committed outputs (final state `_State.WRITTEN` or `_State.REPLACED`
  only—never `PRESENT`, `RESTORED`, `FAILED`, or auxiliary outputs) into ROM-unit `WrittenOutput` records:
  - Single-file or multi-file loose ROM (`.cue`/`.bin`, split WBFS/CCI, whole-set directory): grouped by target primary
    ROM path with all primary and secondary target `Path`s and their corresponding `PlannedOutput`s. If only some of
    its files were written, the group also has the `PRESENT` ones, with fingerprints from before they were compared. It
    is `verified` unless `--overwrite never` kept them without comparing them with the source. An unverified ROM
    neither receives hashes from the source or another copy nor passes its own on, and is only scanned in `full` mode.
  - Archive (`PlannedArchive`): target archive `Path`, `copy` flag, and member `PlannedOutput`/`PlannedConversion`
    entries.
  - Converted ROM (`PlannedConversion`): target `paths: tuple[Path, ...]` (ordered with primary file last, matching
    `BuiltOutput.names`) and `output_index` for `plan.copies` tracking.

### 4. Post-Auxiliary Pre-Loading Stage (`frit.frontend._common.manage_cache`)

Pre-loading lives in `packages/frit-frontend-common/frit/frontend/_common/manage_cache.py`, called by `run_manage()`
immediately after `_run_plan()` finishes writing games and auxiliary files. All target paths are rooted at
`scan_root(options.target)` (normalizing `..` via `os.path.abspath()`) so cache keys match a repeat `manage` run.

#### Early-Stop and Disable Guards

- Open the cache via `open_rom_cache(config.cache)`. If `effective_mode is CachePreload.NONE`, the cache is `None`
  (disabled via `cache.rom.max-size: 0` or legacy `cache.rom-info.disk-entries: 0`), `summary.stopped is
  StopReason.CANCELLED`, or no ROMs were written/replaced, skip pre-loading and return `PreloadResult(0, 0)`.
- If `summary.stopped` is `StopReason.DISK_FULL` or `StopReason.WORKER_LOST`, run Phase A (`reuse`) for already
  committed ROMs and skip Phase B (`full`).

#### Target `LoadSettings` Parity

- Target cache entries use the exact `LoadSettings` profile that a repeat `manage` run on `TARGET` with the same
  options produces: `scanned=True`, `all_formats=False` (matching `manage.py:_select()`), `autopatch=options.autopatch`,
  `raw_fallback=last_resort`, `skip_formats=options.exclude_rom_formats`,
  `skip_patch_formats=options.exclude_patch_formats`, `skip_container_formats=options.exclude_container_formats`,
  `patch_limits=config.limits.patch.to_patch_limits()`, and `format=None`.
- Keeping `format=None` preserves `PRIORITY_LAST_RESORT` (`unknown-raw`) selection exclusion via a shared helper
  extracted from `CachedROM` in `rom_cache.py` (avoiding duplicated selection/dependency rules).

#### Phase A — Reuse Transfer (Runs in Both `reuse` and `full` Modes)

1. Look up source `content` records in `ROMDiskCache` in batches via `lookup_many()` for all committed ROM units with a
   reusable source, constructing each source `Selection.patches` from `(source.patches, source.patch_formats)`.

2. For each committed ROM unit, map source hashes and `Selection` metadata according to the transformation safety
   matrix below:

   | Output kind | Reusable hashes | `container/*` checksums | `Selection` record |
   |---|---|---|---|
   | Unchanged loose ROM / reflink (`source.part is None`) | Source `content` hashes (dropping `match/...` if filename changed) + `output.digests` under `view='rom'` | None (strip if extracted from archive) | Reuse if extension unchanged, `match_level` known, not `PRIORITY_LAST_RESORT`, and no autopatch present in `TARGET`; otherwise skip |
   | Patched loose ROM (`source.part == 'patched'`) | Source `view='rom'` hashes (which hold `FlatROM`'s patched stream) + `output.digests` under `view='rom'` | Strip | Skip (patches can alter headers/magic bytes and change format or `match_level`) |
   | Untrimmed ROM (`TrimResult.UNTRIMMED` / `UNVERIFIED`) | Only the exact written padding view (`match/<padding.part>/...`) mapped to `view='rom'` + `output.digests`, with target `format_id = untrimmed_format(source.format)` (never source trimmed `rom` hashes) | Strip | Skip (format/header/footer changed, e.g., Rom Weaver footer removed) |
   | Direct archive copy (`PlannedArchive`, `copy is not None`) | Source archive member `content` records 1-to-1 with target archive path and member path | Keep | Reuse per member if member extension unchanged, `match_level` known, not `PRIORITY_LAST_RESORT`, and no autopatch present |
   | Newly packed archive (`PlannedArchive`, `copy is None`) | Source `content` hashes + `output.digests` for `PlannedOutput` members (`ROMResult.path = archive_path`, `Selection.member = member_path` for multi-file archives or single-file archive member, `dependencies = archive_fingerprint`); none for `PlannedConversion` members | Strip (new archive has new container checksums) | Reuse per `PlannedOutput` member if member extension unchanged, `match_level` known, not `PRIORITY_LAST_RESORT`, and no autopatch present |
   | Converted ROM (`PlannedConversion`) | None for copy #1; later copies (`plan.copies`) reuse copy #1's newly cached data in Phase B wave 2 | Strip | None in `reuse` mode; populated by Phase B in `full` mode |

3. Stat all target files of the ROM unit (`primary_path` + all `secondary_paths`, or the archive file) to record
   complete post-write `dependencies`. When `autopatch=True`, stat `autopatch_names(target_path)` to record absent
   sidecar patches in `selection_dependencies`; if an unexpected pre-existing patch file exists beside the target path,
   skip reusing unpatched hashes for that ROM (in `full` mode, Phase B loads it normally).

4. Commit target `ROMResult`s on the main thread via `cache.commit(results, warn=False)`:
   - In `reuse` mode, `cache_preloaded` increments by `committed_count` and `cache_reused` increments by the number of
     committed ROMs that reused at least one hash or selection (so `cache_reused <= cache_preloaded`). If `ok` is
     `False`, uncommitted ROMs are discarded quietly without warning.
   - In `full` mode, partition all written ROMs into **Complete** (valid `Selection` committed and every hash in
     `config.hashes ∪ options.match_hashes` already present) and **Incomplete** (conversions, newly packed archives,
     extension renames, patched/untrimmed outputs, or any ROM whose Phase A commit failed or lacked required hashes).
     Complete ROMs skip Phase B entirely.

#### Phase B — Full Top-Up (`full` Mode Only, When Not Stopped Early)

1. Split Incomplete ROMs into two waves for `plan.copies`:
   - **Wave 1:** Unique primary ROMs and copy #1 of each multi-copy game.
   - **Wave 2:** Dependent later copies (`plan.copies`) whose copy #1 succeeded in Wave 1, handled on the main thread via
     Phase A reuse logic without re-hashing.
2. Enter `frontend.preloading(total)` (CLI progress bar / MCP `JobPhase.CACHE`) and wrap Phase B in a local handler for
   `CancelledError`, `RunCancelled`, and `BrokenExecutor` so `run_manage()` never discards the completed write-phase
   `ManageSummary`. If cancelled during Phase B, set `summary.stopped = StopReason.CANCELLED`; if `BrokenExecutor`
   occurs, set `summary.stopped = StopReason.WORKER_LOST` and warn via `frontend.warn(...)`.
3. Dispatch Wave 1 target paths in batches to `executor` (the same pool used by `_select`, bounded by `max_pending`, or
   inline when `executor is None`), checking `cancelled()` between batches and advancing progress per ROM:
   - Workers open `ROMDiskCache` in read-only mode (via `open_rom_cache()` + `cached_roms()` + `ScanCache` without
     calling `flush()`, avoiding `cached_scan()`'s unconditional `flush(warn=True)` and eliminating cross-worker SQLite
     write contention).
   - Each worker runs `scan_path()` on the target ROM's primary path (or archive path, recursively expanding
     `ScanResult.children` for non-whole-set archives so every member of a newly packed archive is processed, and
     resolving any `ScanResult.tied` formats non-interactively with `first_format`).
   - For each loaded ROM, workers compute any missing hashes from `config.hashes` (standard digests and identifier
     hashes `ra_hash`, `lr_crc`, `libretro_derived_id`) and any missing `options.match_hashes` across all
     `rom.match_views`, then return the resulting `ROMResult`s to the main thread.
   - The main thread commits each completed batch sequentially via `cache.commit(batch_results, warn=False)`. If `ok` is
     `False`, emit a warning via `frontend.warn(...)` once per failed batch and do not count uncommitted ROMs in
     `cache_preloaded`.
4. After Wave 1 commits, run Wave 2 on the main thread to copy copy #1's newly committed cache entries to dependent
   `plan.copies`. Each committed ROM increments `cache_preloaded` once (never double-counted between Phase A and Phase
   B), and increments `cache_reused` once if any data was reused for it.

### 5. Normalizing `ROM.info` Paths and Fixing `LoadSettings.variant`

To keep `rom_info() == rom.serializable_info_with_hashes()` parity across CLI, MCP (including `mcp/_worker.py` when
`cache is None`), and direct Python API callers:

1. **Normalize paths in `ROM.info` and `FlatROM.info` (`frit.core.rom`):**
   - Normalize `primary_path` using `os.path.abspath(self.primary_path)` (normalizing `..` without following symlinks).
   - Determine the relative base directory: `Path(abs_primary).parent` for loose files; for an archive member, use the
     enclosing archive file's parent directory for on-disk sibling/patch paths and `Path(abs_primary).parent` for
     sibling members inside the same archive.
   - Report `paths.primary_path` (and `path` when `os.path.abspath(self.path) == abs_primary`) as `Path(abs_primary)`.
   - Report `paths.secondary_paths`, `paths.auxiliary_paths`, `patches[*].path` (in `FlatROM.info`), and `path` (when
     different from `primary_path`) via `os.path.relpath(os.path.abspath(p), base)`, catching `ValueError` (Windows
     cross-drive paths) and falling back to `os.path.abspath(p)`.
   - Nested ROMs inherit the same normalization automatically from their own `ROM.info`.
2. **Key `LoadSettings.variant` on normalized absolute paths (`rom_cache.py`):**
   - Change `LoadSettings.variant` to hash `os.path.abspath(self.path)` and
     `[os.path.abspath(path) for path in self.patches]`.
3. **Cache compatibility revision (`rom_environment.py`):**
   - Increment `_REPORT_COMPATIBILITY` from `6` to `7` (per [AGENTS.md](../../AGENTS.md)) so older cached `metadata`
     rows stored before path normalization are refreshed.

## Alternatives Considered

### Alternative A: Binary opt-in/opt-out flag

- **Pros:** Simpler CLI, MCP, and configuration surface (`--preload-cache` / `--no-preload-cache`).
- **Cons:** Forces a single behavior for all users—either always paying full post-write hashing I/O on conversions and
  new archives, or never offering a way to warm transformed outputs for immediate follow-up commands.
- **Reason for Rejection:** Users need to distinguish between disabling pre-loading (`none`), zero extra hashing I/O
  reuse of known data (`reuse`), and full post-write hashing (`full`).

### Alternative B: Synthesize `ROMResult` manually in `full` mode instead of reusing `scan_path`

- **Pros:** Avoids running `scan_path()` on written targets and could skip format detection for known target formats.
- **Cons:** Duplicates `LoadSettings` key construction, `PRIORITY_LAST_RESORT` exclusion, autopatch dependency
  tracking, and multi-file claiming logic, making it easy to drift from how a second `manage` run queries the cache and
  breaking the 100% repeat-run hit-rate invariant.
- **Reason for Rejection:** Reusing `scan_path()` on incomplete targets seeded by Phase A guarantees key, dependency,
  and claiming parity with a real second `manage` run without duplicating detection or cache logic.

### Alternative C: Rewrite paths in `rom_info.py` instead of `ROM.info`, or change `variant` without normalizing paths

- **Pros:** Changing only `LoadSettings.variant` is a one-line edit; rewriting inside `rom_info.py` avoids touching
  `frit-core`.
- **Cons:** Changing `variant` alone leaves cached reports returning whichever path spelling populated the cache first.
  Rewriting serialized dicts in `rom_info.py` breaks `rom_info() == rom.serializable_info_with_hashes()`, diverges from
  `mcp/_worker.py` when `cache is None`, and hardcodes JSON path keys outside `ROM.info`.
- **Reason for Rejection:** Normalizing paths directly in `ROM.info` and `FlatROM.info` keeps core, CLI, MCP, cached,
  and uncached reports identical.

### Alternative D: Place the default pre-load mode in a new top-level `manage` config section

- **Pros:** Groups `manage`-specific defaults under a `manage` key.
- **Cons:** FRIT intentionally has no `manage` section in `frit.config` (consistent with [manage-aux.md](manage-aux.md)),
  and `cache.rom` already owns every other ROM cache setting (`max-size`, `min-hash-size`, `compression`).
- **Reason for Rejection:** Placing the option at `cache.rom.preload` keeps all ROM cache settings together.

### Alternative E: Reuse source `Selection` records across extension renames or patched copies in `reuse` mode

- **Pros:** Could yield a `Selection` cache hit in `reuse` mode even when a DAT renames a ROM's extension or a patch is
  applied.
- **Cons:** A different extension (such as `.bin` renamed to `.md`) or a patch that alters magic bytes or headers can
  change format detection `match_level` or the detected format. Storing the old `Selection` without re-detecting risks
  poisoning the selection cache, while re-detecting would add extra file reads to `reuse` mode.
- **Reason for Rejection:** Skipping `Selection` on extension renames and patched copies (storing only `content` hashes)
  keeps `reuse` strictly zero extra hashing I/O and accurate; `full` mode populates `Selection` via Phase B.

### Alternative F: Add `HashValue.prevalidated: bool` instead of `HashValue.size: int | None`

- **Pros:** Keeps `HashValue.size` typed as `int`.
- **Cons:** Introduces two overlapping, potentially contradictory fields (`size=10, prevalidated=True`) alongside the
  existing `size=0` sentinel and leaks cache-admission policy onto a core domain type.
- **Reason for Rejection:** Typing `HashValue.size: int | None = None` fixes the `size=0` sentinel collision at its root
  and matches `value: str | None` and `valid: bool | None` on the same dataclass.

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Cached `HashValue.size == 0` silently drops reused hashes | Type `HashValue.size: int | None = None` (`None` = size unknown / already validated in cache) and populate known target byte sizes where available |
| Reusing `Selection` after extension rename or patching stores wrong format or `match_level` | Skip `Selection` in Phase A for extension renames, patched copies, and untrimmed ROMs; Phase B populates `Selection` via `scan_path()` |
| Sidecar patch written during auxiliary phase invalidates pre-loaded entry | Pre-loading runs strictly after `_write_auxiliaries()` with the run's `autopatch` setting; Phase A checks `autopatch_names(target_path)` before reusing unpatched hashes |
| Parallel Phase B workers contend on SQLite's single writer lock (especially during `__clean()`) | Workers run read-only against `ROMDiskCache` and return `ROMResult`s to the main thread for sequential batched commits via `cache.commit()` |
| `SOURCE` + `TARGET` working set exceeds `cache.rom.max-size` and triggers mid-run eviction | Normal `ROMDiskCache` eviction bounds cache growth; document in `doc/user/cli/manage.md` that 100% repeat-run hits require `cache.rom.max-size` to fit the `TARGET` working set |
| Cancellation or `BrokenExecutor` in Phase B discards the write-phase `ManageSummary` | Catch `CancelledError`, `RunCancelled`, and `BrokenExecutor` locally in `preload_written_roms()`, preserving all write-phase summary fields |
| `ROM.info` path normalization changes `rom info` output for relative invocations | Document as a breaking output format change, bump `_REPORT_COMPATIBILITY` (`6` -> `7`), and update affected unit tests |
| Windows cross-drive `os.path.relpath()` raises `ValueError` | Catch `ValueError` in `ROM.info` path helper and fall back to the normalized absolute path |

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is structured as two sequential pull requests, listed together below so every touched file is enumerated in
one unified plan.

### Target Files to Create/Modify

#### PR 1: `fix(rom)!: normalize paths in ROM.info and key rom info cache metadata on absolute paths`

##### 1. `packages/frit-core/frit/core/rom/base.py` and `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** Core `ROM.info` and `FlatROM.info` path representation.
- **Proposed Changes:**
  - Add a shared path-formatting helper on `ROM` that normalizes `primary_path` with `os.path.abspath()`, computes the
    base directory (`Path(abs_primary).parent` for loose files; for archive members, the archive file's parent directory
    for on-disk paths and `Path(abs_primary).parent` for sibling archive members), keeps `paths.primary_path` (and
    `path` when equal to `primary_path`) as `Path(abs_primary)`, and formats `paths.secondary_paths`,
    `paths.auxiliary_paths`, and non-primary `path` via `os.path.relpath(os.path.abspath(p), base)` with fallback to
    `os.path.abspath(p)` on `ValueError` (Windows cross-drive).
  - In `FlatROM.info`, format each applied patch's `'path'` using the same helper.
- **Why:** Makes `ROM.info` independent of relative vs. absolute invocation while preserving
  `rom_info() == rom.serializable_info_with_hashes()` parity across core, CLI, and MCP (including `mcp/_worker.py` when
  `cache is None`).

##### 2. `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` (Modify)

- **Type / Scope:** Shared frontend ROM cache key generation.
- **Proposed Changes:** Update `LoadSettings.variant` to hash `os.path.abspath(self.path)` and
  `[os.path.abspath(path) for path in self.patches]` instead of `str(self.path)` and
  `[str(path) for path in self.patches]`. Update the docstring of `variant`.
- **Why:** Fixes the bug where relative and absolute (or `..`-containing) invocations of `rom info` for the same ROM
  miss each other's cached metadata records.

##### 3. `packages/frit-frontend-common/frit/frontend/_common/rom_environment.py` (Modify)

- **Type / Scope:** Shared ROM cache compatibility revision.
- **Proposed Changes:** Increment `_REPORT_COMPATIBILITY` from `6` to `7`.
- **Why:** Required by [AGENTS.md](../../AGENTS.md) whenever ROM report semantics change, so cached metadata rows
  stored before path normalization are refreshed.

##### 4. ROM info and cache tests (Modify)

- **Files:** `tests/frontend/_common/test_rom_cache.py`, `tests/frontend/_common/test_rom_info.py`,
  `tests/frontend/_common/test_rom_environment.py`, and core `ROM.info` tests under `tests/core/rom/`.
- **Type / Scope:** Unit tests for cache keys, normalized report paths, and cache compatibility.
- **Proposed Changes:**
  - Update `test_variant` and `test_relative_path_shares_hashes` in `test_rom_cache.py` to assert that relative,
    `..`-containing, and absolute paths produce identical `variant` keys and share cached metadata.
  - Add tests in `test_rom_info.py` and `tests/core/rom/` verifying absolute `primary_path`, relative-to-primary
    secondary/auxiliary/patch paths, archive-member base-directory handling, Windows cross-drive `ValueError` fallback,
    and cache hits between relative and absolute `rom info` calls.
  - Update `test_rom_environment.py` (`_REPORT_COMPATIBILITY` assertions `6`/`5` -> `7`/`6`).
- **Why:** Verifies the fix and prevents regressions in path normalization across cached and uncached reports.

#### PR 2: `feat(manage): pre-load written ROMs into the ROM cache`

##### 5. `packages/frit-core/frit/core/rom/cache.py` (Modify)

- **Type / Scope:** Core SQLite ROM disk cache API.
- **Proposed Changes:**
  - Change `HashValue.size` to `int | None = None`; set `size=None` in `_decode_hash()`; in `ROMDiskCache.__prepare()`,
    skip the `value.size < self.__min_hash_size` filter when `value.size is None` (while still filtering concrete sizes
    below `min_hash_size`, including `0`, and validating UTF-8 view names and file fingerprints).
  - Add `ROMDiskCache.commit(self, results: Iterable[ROMResult], /, *, warn: bool = True) -> tuple[int, bool]` which
    prepares results through `__prepare()`, counts accepted records, commits them in a batch on the calling thread,
    and returns `(committed_count, ok)` where `ok` is `False` if the database is busy, disabled (`self.__off`), full
    (`self.__full`), or failed. When `warn=False`, suppress the built-in busy warning, leave `self.__warned` unchanged,
    and discard uncommitted items from this call so `cache.close()` never warns on them.
- **Why:** Fixes the `size=0` sentinel collision at its root and provides exact commit accounting and quiet-skip
  semantics without breaking existing `store()`/`flush()` callers.

##### 6. `packages/frit-config/frit/config/model.py` (Modify)

- **Type / Scope:** Configuration schema (`ROMCacheConfig`).
- **Proposed Changes:** Add `type ROMCachePreload = Literal['none', 'reuse', 'full']` (exported in `__all__`) and field
  `preload: ROMCachePreload = Field(default='reuse', description=...)` on `ROMCacheConfig` (exposed as
  `cache.rom.preload`, strictly lowercase, with a non-empty description avoiding `` `None` ``). Leave
  `ROMCacheSettings` unchanged.
- **Why:** Makes the default pre-load mode (`reuse`) configurable in `frit.config` without causing `open_rom_cache()` to
  close and reopen SQLite handles when `preload` changes.

##### 7. `packages/frit-frontend-common/frit/frontend/_common/rom_cache.py` (Modify)

- **Type / Scope:** Shared `Selection` eligibility and dependency helper.
- **Proposed Changes:** Extract a shared helper from `CachedROM._result()` for checking `PRIORITY_LAST_RESORT` selection
  exclusion and building `autopatch_names()` selection dependencies so both `CachedROM` and `manage_cache.py` use the
  same rules.
- **Why:** Avoids duplicating `CachedROM` selection-exclusion and autopatch-dependency logic in `manage_cache.py`.

##### 8. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** Source scanning and selection metadata.
- **Proposed Changes:** Add `match_level: int | None = field(default=None, compare=False)` and
  `patch_formats: tuple[str, ...] = field(default=(), compare=False)` to `SourceRef`. Propagate `match_level` and patch
  format IDs through `_scan()`, `_LoadedROM`, `FoundROM`, and all four `SourceRef` construction sites (`_describe`,
  `_set_files`, `_rom_files`, `_record_source`).
- **Why:** Enables Phase A to construct valid `Selection` records (`match_level is not None`) and source `content_key`s
  for patched ROMs without breaking `SourceRef` equality or deduplication.

##### 9. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Type / Scope:** Plan execution, ROM-grouped written outputs, and `ManageSummary`.
- **Proposed Changes:**
  - Add `cache_preloaded: int = 0` and `cache_reused: int = 0` to `ManageSummary` and `ManageSummary.data` (with `0`
    defaults in `ManageSummary.unwritten()`).
  - Add frozen dataclass `WrittenOutput` (exported in `__all__`) representing one committed ROM unit (`output_indices:
    tuple[int, ...]`, `paths: tuple[Path, ...]` with primary file last for conversions and primary file first for loose
    multi-file ROMs, and the associated `PlannedOutput` tuple, `PlannedArchive`, or `PlannedConversion`).
  - Split internal `_run_plan(...) -> tuple[ManageSummary, tuple[WrittenOutput, ...]]` that collects ROM-grouped
    `WrittenOutput`s for final states `_State.WRITTEN` and `_State.REPLACED` only (excluding `PRESENT`, `RESTORED`,
    `FAILED`, and auxiliary outputs). Have public `run_plan()` delegate to `_run_plan()` and return only `ManageSummary`.
- **Why:** Keeps public `run_plan()` unchanged while giving `manage_cache.py` canonical ROM-unit groupings for both
  single-file and multi-file ROMs, archives, and conversions.

##### 10. `packages/frit-frontend-common/frit/frontend/_common/manage_cache.py` (Create)

- **Type / Scope:** Dedicated post-auxiliary ROM cache pre-loading module (`GPL-3.0-or-later`).
- **Proposed Changes:**
  - Define `CachePreload(StrEnum)` (`NONE = 'none'`, `REUSE = 'reuse'`, `FULL = 'full'`, exported in `__all__`) and
    frozen dataclass `PreloadResult(preloaded: int = 0, reused: int = 0, stopped: StopReason | None = None)`.
  - Implement `preload_written_roms(...) -> PreloadResult`:
    - Return `PreloadResult(0, 0)` immediately if mode is `NONE`, `open_rom_cache(config.cache) is None`,
      `stopped is StopReason.CANCELLED`, or `written` is empty.
    - Root all target paths at `scan_root(options.target)` and construct target `LoadSettings` with `scanned=True`,
      `all_formats=False`, `format=None`, and the run's `autopatch`, `raw_fallback`, and format exclusions.
    - **Phase A (runs in `reuse` and `full`, including when `stopped` is `DISK_FULL` or `WORKER_LOST`):**
      - Look up source `content` records in batches via `lookup_many()` using `(source.patches, source.patch_formats)`.
      - Apply the transformation safety matrix (mapping `view='rom'`, exact matched padding view with
        `untrimmed_format(source.format)`, stripping `container/*` on extraction/repack, skipping `Selection` on
        extension renames, patched copies, untrimmed ROMs, and `PRIORITY_LAST_RESORT`).
      - Stat all target files of each ROM unit (plus `autopatch_names(target_path)` when `autopatch=True`, skipping
        reuse if a pre-existing patch is present in `TARGET`).
      - Commit on the main thread via `cache.commit(results, warn=False)`.
      - Partition targets into Complete (valid `Selection` + all hashes in `config.hashes ∪ options.match_hashes`
        committed) vs. Incomplete.
    - **Phase B (`full` mode only, skipped if `stopped is not None`):**
      - Split Incomplete ROMs into Wave 1 (unique primaries / copy #1) and Wave 2 (dependent `plan.copies`).
      - Enter `frontend.preloading(total)` and catch `CancelledError`, `RunCancelled`, and `BrokenExecutor` locally so
        write-phase `ManageSummary` is preserved (`stopped = StopReason.CANCELLED` or `StopReason.WORKER_LOST` with
        warning).
      - Dispatch Wave 1 batches to `executor` (bounded by `max_pending`, or inline when `executor is None`), checking
        `cancelled()` between batches. Workers run read-only against `ROMDiskCache` (using `open_rom_cache()` +
        `cached_roms()` + `ScanCache` without auto-flushing), call `scan_path()` (recursively expanding
        `ScanResult.children` for non-whole-set archives and resolving `ScanResult.tied` with `first_format`), compute
        missing hashes in `config.hashes ∪ options.match_hashes` (including `match_views`), and return `ROMResult`s to
        the main thread.
      - Commit each completed batch sequentially on the main thread via `cache.commit(batch_results, warn=False)`; if
        `ok` is `False`, emit a warning via `frontend.warn(...)` once per failed batch.
      - Run Wave 2 on the main thread via Phase A reuse logic for dependent `plan.copies`.
      - Return `PreloadResult` counting each committed ROM once in `preloaded` and once in `reused` if any data was
        reused.
- **Why:** Isolates pre-loading outside `write.py`, eliminates worker SQLite write contention, and matches a repeat
  `manage` run's keys and claiming rules.

##### 11. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Type / Scope:** `ManageOptions`, `ManageFrontend`, and `run_manage()` orchestration.
- **Proposed Changes:** Add `cache_preload: CachePreload | None = None` to `ManageOptions`. Add
  `preloading(self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]` (defaulting to
  `nullcontext()`) to `ManageFrontend`. In `_run()`, call `_run_plan()` to obtain `(summary, written)`, resolve the
  effective `CachePreload` mode from `options.cache_preload or CachePreload(config.cache.rom.preload)`, call
  `preload_written_roms(...)`, and return `replace(summary, cache_preloaded=result.preloaded,
  cache_reused=result.reused, stopped=summary.stopped or result.stopped)`.
- **Why:** Wires pre-loading into the shared orchestration layer so CLI and MCP behave identically.

##### 12. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Modify)

- **Type / Scope:** CLI command options and progress display.
- **Proposed Changes:** Add `--cache-preload` (`click.Choice(('none', 'reuse', 'full'), case_sensitive=False)`,
  `default=None`), lowercasing into `CachePreload(...)` when given, with help text explaining the three modes and
  `cache.rom.preload` default. Implement `_Frontend.preloading(total)` with a Rich progress bar (`Pre-loading ROM
  cache`) on TTY and `processing_status('Pre-loading ROM cache')` on non-TTY, matching `_Frontend.writing()`.
- **Why:** Exposes per-run mode override and dedicated `full`-mode progress reporting in the CLI.

##### 13. `packages/frit-frontend-mcp/frit/frontend/mcp/_jobs.py`, `tools/_job.py`, and `tools/manage.py` (Modify)

- **Type / Scope:** MCP job phase enum, progress formatting, and `manage` tool interface.
- **Proposed Changes:**
  - In `_jobs.py`, add `CACHE = 'cache'` to `JobPhase`.
  - In `tools/_job.py`, add `case JobPhase.CACHE: return f'Pre-loading ROM cache: {status.completed} of {status.total}
    done'` to `_progress_message()`, and update `job_status()` and `job_cancel()` docstrings to list the `cache` phase
    and `cache_preloaded`/`cache_reused` summary fields.
  - In `tools/manage.py`, add `cache_preload: Literal['none', 'reuse', 'full'] | None = None` to `manage()`, convert to
    `CachePreload(cache_preload)` when not `None`, document it in the tool docstring, and implement
    `_Frontend.preloading(total)` calling `self.__job.begin(JobPhase.CACHE, total)` and returning
    `nullcontext(self.__job.advance)`.
- **Why:** Exposes per-run mode override and dedicated `full`-mode job phase tracking in the MCP server while keeping
  exhaustive phase matching valid for mypy.

##### 14. Tests (Create and Modify)

- `tests/core/rom/test_cache.py` (Modify): Test `HashValue.size=None` preserving carried-over hashes across
  `commit()`/`lookup()` while `size=0` is still filtered by `min_hash_size`, and test `commit(warn=False)` /
  `commit(warn=True)` committed counts, `ok=False` on busy/`__off`/`__full`, warning suppression, and discarding
  uncommitted items so `close()` does not warn.
- `tests/config/test_model.py` and `tests/config/test_keys.py` (Modify): Test `cache.rom.preload` default (`'reuse'`),
  strict lowercase valid values (`'none'`, `'reuse'`, `'full'`), rejection of invalid/uppercase values, and field
  description checks.
- `tests/frontend/_common/test_manage_cache.py` (Create, `GPL-3.0-or-later`): Synthetic tests grouped by concern:
  - *Modes & transformations:* `none`, `reuse`, and `full` across loose copy, reflink, patched ROM (verifying `Selection`
    skipped in `reuse`), untrimmed ROM (`UNTRIMMED` and `UNVERIFIED`), direct archive copy (`--copy-containers`), newly
    packed multi-file archive (`--container`, verifying `ScanResult.children` recursion in `full`), converted ROM
    (`--convert`), multi-file ROM (`.cue`/`.bin`), and multi-copy `--dir-template` (verifying Wave 1 / Wave 2).
  - *Settings & exclusions:* `--no-autopatch --auxiliary-files +autopatch` (post-auxiliary ordering, patch left
    unapplied), extension renames (`Selection` skipped in `reuse`, populated in `full`), `cache.rom.min-hash-size`,
    `unknown-raw` exclusion, `cache.rom.max-size: 0`, and `scan_root(options.target)` with `..` path components.
  - *Failures & cancellation:* busy cache lock (quiet skip in `reuse`, warning in `full`, `cache_reused <=
    cache_preloaded`), early stop (`CANCELLED` skips all; `DISK_FULL`/`WORKER_LOST` flushes Phase A and skips Phase B),
    and cancellation/`BrokenExecutor` during Phase B preserving write-phase `ManageSummary`.
  - *Accounting & repeat-run hit-rate invariants:* per-ROM `cache_preloaded`/`cache_reused` counts (including multi-ROM
    archives and overlap in `full` mode), 100% repeat-run `manage` hit rate in `full` mode, hit count equal to
    `cache_preloaded` in `reuse` mode, and follow-up `rom info` and `dat report` cache hits.
- `tests/frontend/_common/test_manage.py` and `tests/frontend/_common/test_write.py` (Modify): Verify `ManageOptions`
  default resolution from `config.cache.rom.preload`, `ManageSummary.data` keys, and `_run_plan()` ROM-unit grouping
  excluding `PRESENT`, `RESTORED`, `FAILED`, and auxiliary outputs.
- `tests/frontend/cli/test_manage.py` (Modify): Verify `--cache-preload` parsing, TTY/non-TTY progress phase, and
  summary output.
- `tests/frontend/mcp/test_jobs.py` and `tests/frontend/mcp/tools/test_manage.py` (Modify): Verify `JobPhase.CACHE`,
  `_progress_message()`, `cache_preload` forwarding, and cancellation during the `CACHE` phase.

##### 15. Documentation (Modify)

- `doc/user/CONFIG.md` (Modify): Document `cache.rom.preload` (`none`, `reuse`, `full`, default `reuse`).
- `doc/user/cli/manage.md` (Modify): Document `--cache-preload`, `cache_preloaded` / `cache_reused` summary fields,
  busy-cache behavior, `cache.rom.max-size` working-set sizing note, and interaction with `cache.rom.preload`.
- `doc/user/mcp/README.md` (Modify): Document `cache_preload`, `JobPhase.CACHE` (`cache` phase in `job_status`), and
  the new summary counters.
- `doc/DEVELOPERS.md` (Modify): Update the `frit.core.rom.cache` summary (lines 102–113) for `HashValue.size: int |
  None` and `ROMDiskCache.commit()`, and note the breaking `ROM.info` path normalization change.

### Verification Plan

- **Required checks (per [AGENTS.md](../../AGENTS.md), `reuse lint` last):**
  - `uv run --no-group pex-bootstrap --locked pytest` (primary Python environment, all other supported Python minor
    versions via `--isolated --python X.Y`, and the newest supported free-threaded build `X.Yt` verifying GIL disabled)
  - `uv run --no-group pex-bootstrap --locked ruff check`
  - `uv run --no-group pex-bootstrap --locked mypy`
  - `uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r .`
  - `uv run --no-group pex-bootstrap --locked rumdl check .`
  - `uv run --no-group pex-bootstrap --locked typos .`
  - `uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files`
  - `uv run --no-group pex-bootstrap --locked reuse lint`
- **Windows test system:** Push branch to `win-test` and run the full pytest suite on Windows (verifying SQLite
  lock-contention behavior, cross-drive `os.path.relpath()` fallback, and worker process reads).
- **Coverage:** Evaluate combined Linux + Windows deterministic coverage via `pytest --cov`; target 100% across all
  new and modified modules (including `manage_cache.py`, `rom_cache.py`, `cache.py`, `base.py`, and `flat.py`),
  documenting any platform-specific uncovered paths.
- **End-to-end hit-rate verification:** Run `frit manage` on a synthetic collection with `--cache-preload reuse` and
  `--cache-preload full`, then run a second `frit manage` with the same options using `TARGET` as `SOURCE` (and a
  separate target), plus `frit rom info` (relative and absolute paths) and `frit dat report TARGET`, verifying a 100%
  cache hit rate on cache-eligible ROMs in `full` mode and a cache hit count equal to `cache_preloaded` in `reuse` mode.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
