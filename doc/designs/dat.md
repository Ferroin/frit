# FRIT DAT Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's DAT (ROM datafile) infrastructure—the normalized entry model (`frit.core.dat.types`,
`base.py`), `DATABASE_REGISTRY` and built-in DAT format plugins (`frit.core.dat.formats`), ROM-to-DAT matching and
igir-compatible filtering (`match.py`, `filter.py`, `flags.py`, `intl.py`, `collection.py`, `assembly.py`), the
SQLite-indexed DAT disk cache (`diskcache.py`, `lru.py`), DAT writing and conversion (`write.py`), and the user-facing
CLI commands (`frit dat format`, `info`, `match`, `report`, `convert`, `cache`) and MCP tools (`dat_format_*`,
`dat_info`, `dat_match`, `dat_report`, `dat_convert`, `dat_cache`).

The FDAT binary format wire specification is covered in [doc/designs/fdat.md](fdat.md). Managed external ROM database
plugins (`frit db`, `frit lr`, `frit ra`) are covered in `doc/designs/db.md` (planned). Collection management,
persistent ROM disk caching, plugin loading, and shared CLI/MCP/config frameworks are covered in
[doc/designs/manage.md](manage.md), [doc/designs/disk-cache.md](disk-cache.md),
[doc/designs/plugin-api.md](plugin-api.md), [doc/designs/cli-base.md](cli-base.md),
[doc/designs/mcp-base.md](mcp-base.md), and [doc/designs/config.md](config.md). Per-format DAT documentation lives
under `doc/formats/dat/`.

## Glossary

- **DAT (Datafile):** A catalog file describing expected ROM sets, filenames, sizes, checksums, and release metadata
  (such as Logiqx XML, ClrMamePro, MAME ListXML, Libretro RDB, or FDAT).
- **DAT Cache (`DiskCache` / `DATCache`):** Persistent SQLite-indexed on-disk cache storing parsed DAT files in the
  required internal `frit_cache` (`DATCache`) format to accelerate repeated loading and matching across runs.
- **Database Collection (`DatabaseCollection`):** A sequence of `ROMDatabase` objects loaded from files, directories,
  or archives, exposing unified `ROMMatcher` matching, filtering, and cache population.
- **Entry Filter (`EntryFilter`):** Composable predicate tree (`FieldPattern`, `AnyOf`, `AllOf`, `Not`) implementing
  igir-compatible ROM entry filtering (regions, languages, categories, flags, and Python regular expressions).
- **Game Assembler (`GameAssembler`):** Multi-file set matcher (`assembly.py`) that groups matched ROM files into
  `AssembledGame`, `IncompleteGame`, and `UnusedSource` records for collection management.
- **Match Kind (`MatchKind`):** Five-level ordered enum measuring ROM-to-DAT match strength: `NAME`, `IDENTIFIER`,
  `PARTIAL`, `DERIVED`, and `EXACT`.
- **Write Loss (`WriteLoss` / `WriteReport`):** Structured record of data omitted or altered during DAT conversion
  (such as dropped entries lacking size/hashes, reparented clones, or unsupported metadata fields), failing conversion
  when `--strict` is set.

## The Problem

ROM preservation catalogs exist in over a dozen incompatible formats (XML, ClrMamePro, BML, binary RDB, JSON, SMDB),
frequently distributed as large directories or ZIP archives containing hundreds of megabytes of text. Matching ROMs
against these catalogs and converting between formats introduces four recurring challenges:

1. **Parsing latency on large text DATs:** Re-parsing multi-hundred-megabyte MAME ListXML or No-Intro XML catalogs on
   every CLI invocation or MCP call is prohibitively slow without native XML acceleration and an on-disk parsed cache
   safe for concurrent processes.
2. **Nuanced ROM-to-DAT matching:** A single ROM may match a DAT entry by exact stored bytes, by derived bytes
   (header-stripped, patched, or extracted from a disc image), partially (some tracks of a multi-file set), by platform
   identifier (`ra_hash`, `lr_crc`, serial), or by name only.
3. **Filtering and clone/parent integrity:** Curators filter DAT entries by region, language, category, or flags (as in
   `igir`), which can drop a parent entry while keeping its clones—requiring deterministic clone reparenting.
4. **Loss-aware DAT conversion:** Converting between DAT formats inevitably drops fields unsupported by the target
   format; users need explicit loss reporting and a `--strict` mode that aborts without writing on any loss.

## Goals

- **Normalized DAT model across 12 built-in formats:** Parse 11 lazy `PluginKind.DAT` plugins (`ares_bml`,
  `bizhawk_gamedb`, `clrmamepro`, `doscenter`, `fdat`, `libretro_rdb`, `logiqx`, `mame_listxml`, `openmsx`, `ra_json`,
  `smdb`) plus the required internal `frit_cache` format into uniform `DatabaseMetadata`, `DatabaseEntry`, and
  `EntryItem` objects.
- **Fast, concurrent DAT caching:** Cache parsed DATs in `DiskCache` using `DATCache` files with SQLite metadata
  indexing, cross-process lease tracking, and fingerprint invalidation, plus optional `frit-native-dat` XML
  acceleration.
- **Ranked matching and multi-file assembly:** Match `ROMView`s and identifiers against `ROMMatcher` /
  `DatabaseCollection` with five `MatchKind` levels, configurable match hashes, and `GameAssembler` set assembly.
- **Loss-tracked DAT conversion and filtering:** Support writing `clrmamepro`, `fdat`, and `logiqx` via
  `WritableDatabase` with igir-compatible `EntryFilter`, clone reparenting, `WriteReport` loss tracking, and
  `--strict` enforcement.
- **Consistent CLI and MCP surfaces:** Expose format queries, inspection, matching, directory reporting, conversion,
  and cache pre-population across both CLI and MCP.

## Non-Goals

- **FDAT binary format specification:** Covered by [doc/designs/fdat.md](fdat.md).
- **Managed external database fetching and `db`/`lr`/`ra` commands:** Covered by `doc/designs/db.md` (planned).
- **Collection file reorganization (`manage`):** Covered by [doc/designs/manage.md](manage.md).
- **Softpatching DAT files:** `FileDatabase` explicitly rejects `patches` and `autopatch=True` with `TypeError`.

## Open Questions

None. This document captures the existing implementation of FRIT's DAT infrastructure, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting and Detecting DAT Formats (CLI and MCP)

- **Given:** A DAT file `snes.dat` (or a DAT inside a ZIP archive on the CLI).
- **When:** The user runs `frit dat format detect snes.dat` and `frit dat info snes.dat` (or calls `dat_format_detect`
  and `dat_info` in MCP).
- **Then:** FRIT identifies the DAT format (e.g., `logiqx`), parses header metadata and entry counts (reusing the DAT
  disk cache when enabled), and emits structured metadata.

### CUJ 2: Matching a ROM Against Local DATs or Managed Databases (CLI and MCP)

- **Given:** A ROM `game.sfc` and a DAT file, directory of DATs, configured `default` DAT path, or `db:ID` / `db:all`
  managed database selection.
- **When:** The user runs `frit dat match game.sfc /dats/` (with optional `--min-match`, `--match-hashes`, and
  igir-style filter options) or an MCP client calls `dat_match`.
- **Then:** FRIT computes the required ROM hashes/views, matches against the loaded `DatabaseCollection`, filters
  results by `MatchKind` (default `IDENTIFIER`) and `EntryFilter`, and emits matched `DatabaseMatch` records.

### CUJ 3: Generating a Collection DAT Report (CLI and MCP)

- **Given:** A local directory of ROMs and a DAT source (file, directory, or managed database IDs).
- **When:** The user runs `frit dat report /roms /dats/ report.csv` or an MCP client calls `dat_report`.
- **Then:** FRIT scans the ROM directory, matches each ROM against the DAT collection with configured filters and
  `--min-match`, writes the CSV/YAML/JSON report without overwriting an existing file, and reports matched, filtered,
  ignored, and error counts.

### CUJ 4: Converting and Pre-Caching DATs (CLI and MCP)

- **Given:** A source DAT file or managed database (`--db`) and a writable target format (`logiqx`, `clrmamepro`, or
  `fdat`).
- **When:** The user runs `frit dat convert --strict source.dat fdat out/` or `frit dat cache /dats/` (or calls
  `dat_convert` / `dat_cache` in MCP).
- **Then:** `dat convert` applies any `EntryFilter` (reparenting clones whose parent was filtered out), records any
  `WriteLoss` items in `WriteReport`, aborts without writing if `--strict` is set and any loss occurs, and otherwise
  writes the converted DAT(s) without overwriting existing files. `dat cache` pre-populates `DiskCache` and reports
  counts of added, updated, evicted, broken, and missing entries plus any load errors.

## Technical Plan (Architecture)

FRIT's DAT subsystem separates format parsing, matching/filtering/assembly, persistent caching, and loss-tracked
conversion in `frit.core.dat`, consumed by `frit.frontend._common` and parallel CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit dat`)                  |    | MCP (`dat_*`)                      |
| format, info, match, report,      |    | dat_format_*, info, match, report, |
| convert, cache                    |    | convert, cache (+ _filter.py)      |
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.dat (collection, match, filter, assembly, write)     |
      | - DatabaseCollection, ROMMatcher, MatchKind, EntryFilter       |
      | - GameAssembler, WritableDatabase, LossRecorder, WriteReport   |
      +-------------------------------+--------------------------------+
                                      |
                +---------------------+---------------------+
                |                                           |
                v                                           v
+----------------------------------+     +------------------------------------+
| frit.core.dat.base & formats     |     | frit.core.dat.diskcache & lru      |
| - ROMDatabase / FileDatabase     |     | - DiskCache (SQLite + DATCache)    |
| - 11 lazy plugins + frit_cache   |     | - Cross-process leases & pruning   |
| - frit-native-dat XML accel      |     | - In-memory entry LRUCache         |
+----------------------------------+     +------------------------------------+
```

### Normalized Data Model and Built-In DAT Formats

- **Normalized types (`frit.core.dat.types`, `base.py`):** Every DAT exposes `DatabaseMetadata` and lazily loaded
  `DatabaseEntry` records containing `EntryItem` objects (classified by `ItemKind`, `DumpStatus`, and `SupportStatus`).
  `FileDatabase` probes files via `PROBE_SIZE` (`4 KiB`), records `path_fingerprint()` before reading to detect
  concurrent modification (`SourceChanged`), rejects `patches`/`autopatch=True` with `TypeError`, and optionally
  shares an in-memory `LRUCache` (`lru.py`, sized by `cache.dat.mem_entries`) for loaded entry tuples.
- **Registry and plugins (`frit.core.dat.registry`, `formats/__init__.py`):** `DATABASE_REGISTRY` registers 11 lazy
  `PluginKind.DAT` plugins (`ares_bml`, `bizhawk_gamedb`, `clrmamepro`, `doscenter`, `fdat`, `libretro_rdb`, `logiqx`,
  `mame_listxml`, `openmsx`, `ra_json`, `smdb`) plus `DATCache` (`frit_cache`, registered with `required=True` so it
  cannot be disabled). Optional vendored `frit-native-dat` accelerates XML-based DAT parsing (`logiqx`, `mame_listxml`,
  `openmsx`, `bizhawk_gamedb`).

### Matching, Filtering, Collection Loading, and Assembly

- **ROM matching (`match.py`):** `MatchSubject` wraps a `ROM`'s `ROMView`s as `SubjectView`s and evaluates them against
  a `ROMMatcher` (`ROMDatabase` or `DatabaseCollection`). `entry_kind()` classifies matches across 5 ordered
  `MatchKind` values: `NAME` < `IDENTIFIER` < `PARTIAL` < `DERIVED` < `EXACT`. Callers can restrict hash algorithms via
  `match-hashes` / `--match-hashes`.
- **Entry filtering (`filter.py`, `flags.py`, `intl.py`):** `EntryFilter` composes `FieldPattern`, `AnyOf`, `AllOf`,
  and `Not` predicates over normalized release flags (`flags.py`) and region/language codes (`intl.py`), matching
  `igir` filtering semantics with Python regular expressions.
- **Collection scanning (`collection.py`):** `DatabaseCollection` scans files, directories, and archives (enforcing
  `safe_member()` path checks), caches format-detection results in `DiskCache`, isolates unreadable DATs as
  `ScanError` records (unless `strict=True`), and exposes `populate_cache()` returning `CachePopulateResult`.
- **Multi-file set assembly (`assembly.py`):** `GameAssembler` consumes `MatchRecord`s to group multi-file sets into
  `AssembledGame`, `IncompleteGame`, and `UnusedSource` (tagged with `UnusedReason`) for collection management
  ([doc/designs/manage.md](manage.md)).

### Persistent DAT Disk Cache

`DiskCache` (`frit.core.dat.diskcache`) stores parsed DATs as `DATCache` (`frit_cache`) directories indexed by SQLite
under `cache.dat_path` (bounded by `cache.dat.disk_entries`):

- **Freshness and invalidation:** Each cached entry records the source file's fingerprint and dependency states;
  stale or modified sources are re-parsed automatically, and damaged index files (`_DamagedIndex`) trigger recovery.
- **Cross-process concurrency:** Readers acquire file-backed leases (`_Lease`, `_SharedReader`, `_InUse`) so concurrent
  eviction or `cache prune` does not delete directories actively held by another process.

### DAT Writing and Loss-Tracked Conversion

`WritableDatabase` (`write.py`) is implemented by 3 formats: `clrmamepro`, `fdat`, and `logiqx`.

- **Conversion pipeline:** `convert_database()` and `convert_collection()` reject internal FRIT formats
  (`check_source_format()`), drop entries without any item having a size or hash (`writable_entry()`), apply optional
  `EntryFilter` via `filter_entries()` (reparenting clones to the first retained clone when their parent is filtered
  out), and record every omission/change in `LossRecorder` (`LossKind`, `WriteLoss`, `WriteReport`).
- **Strict mode and naming:** When `strict=True`, any recorded `WriteLoss` raises `DATWriteLossError` before writing
  anything to disk. Target filenames in directory output mode are sanitized via `portable_component()` / `output_name()`
  and never overwrite existing files.

### CLI and MCP Surfaces

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit dat format list` | `dat_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit dat format info` | `dat_format_info` | Includes `preferred_extension` and `write_flags` |
| Detect format | `frit dat format detect` | `dat_format_detect` | All-matches, ignore-extensions; CLI adds `--quiet` |
| Inspect DAT | `frit dat info` | `dat_info` | Emits `dat.serializable_info` (uses disk cache) |
| Match ROM | `frit dat match` | `dat_match` | Default `--min-match IDENTIFIER`, `match_hashes`, filters |
| Collection report | `frit dat report` | `dat_report` | Local directory scan + DAT matching to CSV/YAML/JSON |
| Convert DAT | `frit dat convert` | `dat_convert` | `--flags`/`flags`, `--strict`, `--db`/`--dat`, igir filters |
| Pre-populate cache | `frit dat cache` | `dat_cache` | Populates `DiskCache`; `db:ID`/`db:all` are no-ops on CLI |

## Alternatives Considered

### Alternative A: Re-Parsing Raw DAT Files on Every Run Without an On-Disk Parsed Cache

Keeping only an in-memory `LRUCache` of parsed entries instead of persisting parsed DATs in `DiskCache` (`frit_cache`).

- **Pros:** Eliminates SQLite index management, `DATCache` format maintenance, and cross-process lease files.
- **Cons:** Short-lived CLI invocations (`frit dat match`, `frit dat report`) would re-parse hundreds of megabytes of
  XML/ClrMamePro text on every command.
- **Reason for Rejection:** Persisting parsed DATs in `DiskCache` makes repeated CLI matching and reporting orders of
  magnitude faster while preserving transparent invalidation when source files change.

### Alternative B: Silent Lossy DAT Conversion Without `WriteReport` / `--strict`

Writing target DAT files directly while silently discarding unsupported metadata or filtered parents.

- **Pros:** Simpler writer implementations without `LossRecorder`.
- **Cons:** Users converting preservation catalogs would silently lose metadata, empty entries, or parent/clone
  relationships without warning.
- **Reason for Rejection:** Explicit `WriteLoss` recording and `--strict` give users deterministic visibility and
  opt-in lossless enforcement.

### Alternative C: Matching Only Exact Stored File Checksums

Restricting DAT matching to `EXACT` stored-file hashes rather than supporting five `MatchKind` levels.

- **Pros:** Simpler matching logic without `ROMView` derivation tracking or identifier fallbacks.
- **Cons:** Fails to match headered/softpatched ROMs, compressed optical images (CHD/RVZ), partial multi-track sets,
  or identifier-only catalogs (RetroAchievements, Libretro serials).
- **Reason for Rejection:** Ranked `MatchKind` levels (`NAME` through `EXACT`) let users choose the exact precision
  needed via `--min-match`.

## Non-Functional Requirements

- **Non-destructive DAT reading and matching:** `dat format`, `dat info`, `dat match`, `dat report`, and `dat cache`
  MUST NOT modify source DAT files or ROM files.
- **Non-overwriting conversion outputs:** `dat convert` and `dat_convert` MUST NOT overwrite existing output files and
  MUST write nothing when `--strict` fails with `DATWriteLossError`.
- **No DAT patching:** `FileDatabase` MUST reject `patches` and `autopatch=True` with `TypeError`.
- **Required internal cache format:** `DATCache` (`frit_cache`) MUST remain registered (`required=True`) in
  `DATABASE_REGISTRY` and MUST be rejected as a source format by `dat convert`.
- **Concurrent cache safety:** `DiskCache` MUST track active reader leases so concurrent pruning or eviction does not
  remove in-use cached DAT directories.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Source DAT modified during lazy loading:** A DAT file could be edited between metadata load and entry loading.
  - *Mitigation:* `FileDatabase` records `path_fingerprint()` before reading and raises `SourceChanged` if the source
    changes before or during cache storage.
- **Damaged `DiskCache` SQLite index or orphaned cache directories:** Abrupt process termination could leave partial
  cache directories or a corrupt index.
  - *Mitigation:* `DiskCache` tracks complete directories (`_complete()`), recovers from `_DamagedIndex`, and reports
    `broken`/`missing` cleanup counts in `CachePopulateResult` and `PruneResult`.
- **Partial writes during multi-DAT collection conversion:** Converting a managed database with `convert_collection()`
  writes one file per DAT; an error on a later DAT can leave earlier converted files in the output directory.
  - *Mitigation:* `--strict` validates losses per DAT before writing that file, and existing files are never
    overwritten.

### Security Implications

- **Malicious XML/text DATs and archive path traversal:** Untrusted DAT archives could contain path traversal member
  names or XML entity expansion attacks.
  - *Mitigation:* `collection.py` enforces `safe_member()` checks on archive entries, container expansion is bounded by
    `limits.max-expanded-size`, and XML parsers disable external entity resolution.
- **Unauthorized server filesystem access via MCP:** `dat_cache`, `dat_report`, and local `dat_path` / `output_path`
  arguments touch the server filesystem.
  - *Mitigation:* `dat_cache` and `dat_report` are registered in `LOCAL_ONLY_TOOLS` (gated by `mcp.local-files`, see
    [doc/designs/mcp-base.md](mcp-base.md)).

### Scalability Limits

- **Memory usage when matching large DAT collections:** Loading many large DATs simultaneously consumes RAM for
  in-memory entry tuples and hash lookup tables.
  - *Mitigation:* `FileDatabase` loads entries lazily through an `LRUCache` bounded by `cache.dat.mem_entries`, and
    `DiskCache` bounds on-disk entries via `cache.dat.disk_entries`.
- **Slow parsing without native XML acceleration:** Pure-Python XML parsing is significantly slower on large MAME or
  Redump XML catalogs.
  - *Mitigation:* Optional vendored `frit-native-dat` accelerates XML parsing transparently, and `DiskCache` avoids
    re-parsing unchanged DATs across runs.

## Future Improvements

- **Additional writable DAT formats:** Expand `WritableDatabase` support beyond `clrmamepro`, `fdat`, and `logiqx` if
  demand warrants it.
- **Transactional multi-DAT `convert_collection()` staging:** Stage all converted files in a collection before
  publishing to eliminate partial directory outputs if a later DAT fails `--strict`.

## Additional Resources

- FDAT binary format design: [doc/designs/fdat.md](fdat.md)
- DAT format documentation: `doc/formats/dat/` (see [doc/formats/README.md](../formats/README.md))
- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Collection management design: [doc/designs/manage.md](manage.md)
- ROM disk cache design: [doc/designs/disk-cache.md](disk-cache.md)
- Plugin API design: [doc/designs/plugin-api.md](plugin-api.md)
- CLI framework design: [doc/designs/cli-base.md](cli-base.md)
- MCP server design: [doc/designs/mcp-base.md](mcp-base.md)
- Configuration design: [doc/designs/config.md](config.md)

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This is a baseline design document for an existing implementation; no code changes are proposed here. Future changes
to Markdown files under `doc/` (`doc/**.md`) are covered by `REUSE.toml` (`CC-BY-SA-4.0`,
`Copyright (c) 2026 Austin S. Hemmelgarn`).

### Existing Implementation Inventory

#### 1. Core DAT Model, Matching, Filtering, Assembly, Caching, and Conversion

- **`packages/frit-core/frit/core/dat/types.py`, `base.py`, `registry.py`, `lru.py`**: Implement `DatabaseMetadata`,
  `DatabaseEntry`, `EntryItem`, `DumpStatus`, `ItemKind`, `SupportStatus`, `ROMDatabase`, `FileDatabase`,
  `SourceChanged`, `DATABASE_REGISTRY`, and `LRUCache`.
- **`packages/frit-core/frit/core/dat/match.py`, `collection.py`, `assembly.py`**: Implement `MatchKind`,
  `MatchSubject`, `SubjectView`, `ROMMatcher`, `ItemMatch`, `DatabaseMatch`, `DatabaseCollection`, `populate_cache()`,
  `ScanError`, `FilteredMatches`, `CachePopulateResult`, and `GameAssembler`.
- **`packages/frit-core/frit/core/dat/filter.py`, `flags.py`, `intl.py`**: Implement igir-compatible `EntryFilter`,
  release flag parsing, and region/language normalization.
- **`packages/frit-core/frit/core/dat/diskcache.py`**: Implements `DiskCache`, `CacheStats`, `PruneResult`,
  `StoreResult`, cross-process lease tracking, and `delete_old_cache()`.
- **`packages/frit-core/frit/core/dat/write.py`**: Implements `WritableDatabase`, `LossKind`, `WriteLoss`,
  `WriteReport`, `LossRecorder`, `DATConversionError`, `DATWriteLossError`, `filter_entries()`, `convert_database()`,
  `convert_collection()`, `portable_component()`, and `output_file()`.

#### 2. Built-In DAT Format Plugins and Native Acceleration

- **`packages/frit-core/frit/core/dat/formats/`**: Registers 11 lazy `PluginKind.DAT` plugins (`ares_bml`,
  `bizhawk_gamedb`, `clrmamepro`, `doscenter`, `fdat`, `libretro_rdb`, `logiqx`, `mame_listxml`, `openmsx`, `ra_json`,
  `smdb`) plus required `frit_cache` (`DATCache`). Writable formats: `clrmamepro`, `fdat`, `logiqx`.
- **`packages/frit-native-dat/`**: Optional vendored native XML acceleration extension for DAT parsing.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/dat/__init__.py`, `format.py`, `info.py`, `match.py`, `report.py`,
  `convert.py`, `cache.py`, `util.py`**: Implement `frit dat format list|info|detect`, `info`, `match`, `report`,
  `convert`, `cache`, and shared DAT path/filter helpers.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`, `report.py`, `_filter.py`**: Implement
  `dat_format_list`, `dat_format_info`, `dat_format_detect`, `dat_info`, `dat_match`, `dat_convert`, `dat_cache`,
  `dat_report`, and MCP filter translation.

#### 4. Documentation and Test Suite Coverage

- **`doc/formats/dat/`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`**: DAT format and user documentation.
- **`tests/core/dat/test_*.py` and `tests/core/dat/formats/`**: Test DAT types, base classes, registry, LRU cache,
  matching, filtering, flags, intl, collection loading, assembly, disk cache, writing/conversion, all 12 DAT formats,
  and XML acceleration.
- **`tests/frontend/cli/dat/`**: Tests CLI `dat format`, `info`, `match`, `report`, `convert`, `cache`, and utilities.
- **`tests/frontend/mcp/test_tools.py`, `test_workflows.py`, and `tools/test_report.py`**: Test MCP DAT tools and
  `dat_report`.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` MUST run last so
all modified files are checked):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting DAT infrastructure, commands, or tools, run the targeted test suite alongside static
analysis:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/dat/formats/ \
  tests/core/dat/test_*.py \
  tests/frontend/cli/dat/ \
  tests/frontend/mcp/test_tools.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_report.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
