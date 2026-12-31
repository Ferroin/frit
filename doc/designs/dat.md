# FRIT DAT Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's DAT (ROM datafile) infrastructure: the normalized entry model (`frit.core.dat.types`,
`base.py`), `DATABASE_REGISTRY` and built-in DAT format plugins (`frit.core.dat.formats`), ROM-to-DAT matching and
filtering (`match.py`, `filter.py`, `flags.py`, `intl.py`, `collection.py`, `assembly.py`), the two-tier DAT disk
cache (`diskcache.py`, `frit_cache.py`, `lru.py`), and loss-tracked DAT conversion (`write.py`). It also covers the
shared frontend helpers (`frit.frontend._common`), CLI commands (`frit dat format`, `info`, `match`, `report`,
`convert`, `cache`), and MCP tools (`dat_format_*`, `dat_info`, `dat_match`, `dat_report`, `dat_convert`, `dat_cache`).

The FDAT UTF-8 JSON format specification is covered in [doc/designs/fdat.md](fdat.md). Managed external ROM database
plugins (`frit db`, `frit lr`, `frit ra`) are covered in `doc/designs/db.md` (planned). Collection management (which
consumes `GameAssembler`), ROM disk caching and `cache prune` policy, plugin loading, and shared CLI/MCP/config
frameworks are covered in [doc/designs/manage.md](manage.md), [doc/designs/disk-cache.md](disk-cache.md),
[doc/designs/plugin-api.md](plugin-api.md), [doc/designs/cli-base.md](cli-base.md),
[doc/designs/mcp-base.md](mcp-base.md), [doc/designs/rom.md](rom.md), and [doc/designs/config.md](config.md).
Per-format DAT documentation lives under `doc/formats/dat/`.

## Glossary

- **DAT (Datafile):** A catalog file describing expected ROM sets, filenames, sizes, checksums, and release metadata
  (such as Logiqx XML, ClrMamePro, MAME ListXML, Libretro RDB, or FDAT).
- **DAT Cache (`DiskCache` / `DATCache`):** Two-tier persistent cache storing parsed DATs as per-DAT
  `frit-dat-cache-v1` directories (`header.json` + SQLite `index.sqlite` with Zstandard-compressed entry chunks and
  lookup tables) tracked by an outer SQLite index (`DiskCache`).
- **Database Collection (`DatabaseCollection`):** A sequence of `ROMDatabase` objects loaded from files, directories,
  or archives, exposing unified `ROMMatcher` matching and filtering.
- **Entry Filter (`EntryFilter`):** Composable predicate tree (`FieldPattern`, `AnyOf`, `AllOf`, `Not`) implementing
  ROM entry filtering compatible with `igir` (a widely used ROM collection manager whose filtering rules match regions,
  languages, categories, release flags, and regular expressions), except for how some regions are found.
- **Game Assembler (`GameAssembler`):** Core multi-file set matcher (`assembly.py`) grouping matched ROM files into
  `AssembledGame`, `IncompleteGame`, and `UnusedSource` records, consumed by [doc/designs/manage.md](manage.md).
- **Match Kind (`MatchKind`):** Five-level ordered enum measuring ROM-to-DAT match strength: `NAME` (filename only) <
  `IDENTIFIER` (platform ID such as `retroachievements_hash`, `libretro_crc`, or serial) < `PARTIAL` (some files of a
  multi-file entry matched) < `DERIVED` (all files matched, at least one via derived data such as patched,
  header-stripped, extracted, or padded data, or CHD header SHA-1) < `EXACT` (all files matched exact stored bytes).
- **ROM View (`ROMView` / `SubjectView`):** Normalized data slice of a `ROM` (see [doc/designs/rom.md](rom.md))
  classified as `STORED` or `DERIVED`, wrapped as `SubjectView` by `MatchSubject` for DAT comparison.
- **Write Loss (`WriteLoss` / `WriteReport`):** Structured record of data omitted or altered during DAT conversion
  (such as dropped entries lacking size/file hashes, reparented clones, or unsupported metadata fields), failing
  conversion when `--strict` is set.

## The Problem

ROM preservation catalogs exist in over a dozen incompatible formats (XML, ClrMamePro text, Ares BML, binary RDB,
JSON, SMDB), frequently distributed as large directories or ZIP archives containing hundreds of megabytes of text.
Matching ROMs against these catalogs and converting between formats introduces four recurring challenges:

1. **Parsing latency on large text DATs:** Re-parsing multi-hundred-megabyte MAME ListXML or No-Intro XML catalogs on
   every CLI invocation or MCP call incurs repeated parsing latency without native parser acceleration and an on-disk
   parsed cache safe for concurrent processes.
2. **Multi-level ROM-to-DAT matching:** A single ROM may match a DAT entry by exact stored bytes, by derived bytes
   (header-stripped, patched, or extracted from a disc image), partially (some tracks of a multi-file set), by platform
   identifier (`retroachievements_hash`, `libretro_crc`, serial), or by name only.
3. **Filtering and clone/parent integrity:** Curators filter DAT entries by region, language, category, or flags (as in
   `igir`), which can drop a parent entry while keeping its clones—requiring deterministic clone reparenting.
4. **Loss-aware DAT conversion:** Converting between DAT formats drops fields unsupported by the target format; users
   need explicit loss reporting and a `--strict` mode that aborts without publishing on any loss.

## Goals

- **Normalized DAT model across 12 built-in formats:** Parse 11 lazy `PluginKind.DAT` plugins plus the required
  internal `frit-dat-cache-v1` (`frit_cache`) format into uniform `DatabaseMetadata`, `DatabaseEntry`, and `EntryItem`
  objects.
- **Indexed, concurrent DAT caching:** Cache parsed DATs in `DiskCache` using `frit-dat-cache-v1` directories with
  SQLite lookup indexes, cross-process reader leases, and optional first-party Rust acceleration (`frit-native-dat`)
  for `logiqx-xml`, `mame-listxml`, and `fdat`.
- **Ranked matching and set assembly:** Match `ROMView`s and identifiers against `ROMMatcher` / `DatabaseCollection`
  across five `MatchKind` levels, configurable match hashes, and shared `GameAssembler` primitives for `manage`.
- **Loss-tracked DAT conversion and filtering:** Support writing `clrmamepro-txt`, `fdat`, and `logiqx-xml` via
  `WritableDatabase` with igir-compatible `EntryFilter`, clone reparenting, `WriteReport` loss tracking, and
  `--strict` enforcement.
- **Consistent CLI and MCP surfaces:** Expose format queries, inspection, matching, directory reporting, conversion,
  and cache pre-population across both CLI and MCP.

## Non-Goals

- **FDAT UTF-8 JSON format specification:** Covered by [doc/designs/fdat.md](fdat.md).
- **Managed external database fetching and `db`/`lr`/`ra` commands:** Covered by `doc/designs/db.md` (planned).
- **Collection file reorganization (`manage`) and `cache prune` policy:** Covered by [doc/designs/manage.md](manage.md)
  and [doc/designs/disk-cache.md](disk-cache.md).
- **Softpatching DAT files:** `FileDatabase` explicitly rejects `patches` and `autopatch=True` with `TypeError`
  (inherited generic loader kwargs are disallowed because DATs are never softpatched).

## Open Questions

None. This document captures the existing implementation of FRIT's DAT infrastructure, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting and Detecting DAT Formats (CLI and MCP)

- **Given:** A DAT file `snes.dat` (or a DAT inside a ZIP archive on the CLI).
- **When:** The user runs `frit dat format detect snes.dat` and `frit dat info snes.dat` (or calls `dat_format_detect`
  and `dat_info` in MCP).
- **Then:** FRIT identifies the canonical DAT format ID (e.g., `logiqx-xml`), parses header metadata and entry counts
  (reusing `DiskCache` on CLI `dat info`, or parsing directly in MCP `dat_info`), and emits structured metadata.

### CUJ 2: Matching a ROM Against Local DATs or Managed Databases (CLI and MCP)

- **Given:** A ROM `game.sfc` and a DAT file, directory of DATs, configured `default` DAT path, or managed database
  selector (`db:ID` / `db:all`, defined in `doc/designs/db.md`).
- **When:** The user runs `frit dat match /dats/ game.sfc` (with optional `--min-match`, `--match-hashes`, and
  igir-style filter options) or an MCP client calls `dat_match`.
- **Then:** FRIT computes the required ROM hashes/views, matches against the loaded `DatabaseCollection`, filters
  results by `MatchKind` (default `IDENTIFIER`) and `EntryFilter`, and emits matched `DatabaseMatch` records.

### CUJ 3: Generating a Collection DAT Report (CLI and MCP)

- **Given:** A local directory of ROMs and a DAT source (file, directory, or managed database IDs).
- **When:** The user runs `frit dat report /dats/ /roms report.csv` or an MCP client calls `dat_report`.
- **Then:** FRIT scans the ROM directory, matches each ROM against the DAT collection with configured filters and
  `--min-match` (including `MISSING` to report unmatched DAT entries), writes the CSV/YAML/JSON report without
  overwriting an existing file (or returns inline text in MCP when `output_path` is omitted), and reports summary
  counts (`matched`/`reported`, `ignored`, `filtered`, `filtered_entries`, `missing`, and `errors`).

### CUJ 4: Converting and Pre-Caching DATs (CLI and MCP)

- **Given:** A source DAT file or managed database (`--db`) and a writable target format (`logiqx-xml`,
  `clrmamepro-txt`, or `fdat`).
- **When:** The user runs `frit dat convert --strict source.dat fdat out/` or `frit dat cache /dats/` (or calls
  `dat_convert` / `dat_cache` in MCP).
- **Then:** `dat convert` applies any `EntryFilter` (reparenting clones whose parent was filtered out), records any
  `WriteLoss` items in `WriteReport`, aborts without publishing any files if `--strict` fails, and otherwise writes the
  converted DAT(s) without overwriting existing files. `dat cache` pre-populates `DiskCache` and reports counts of
  added, updated, evicted, broken, and missing entries plus any load errors.

## Technical Plan (Architecture)

FRIT's DAT subsystem separates format parsing, matching/filtering/assembly, two-tier persistent caching, and
loss-tracked conversion in `frit.core.dat`, bridged to CLI and MCP frontends by `frit.frontend._common`.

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
      | frit.frontend._common (dat_source, dat_filter, dat_load,       |
      |   match_hashes; shared with manage.md and db.md)               |
      +-------------------------------+--------------------------------+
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
+-----------------------------------+    +------------------------------------+
| frit.core.dat.base & formats      |    | frit.core.dat.diskcache & lru      |
| - ROMDatabase / FileDatabase      |    | - DiskCache (outer SQLite index)   |
| - 11 lazy plugins + frit_cache    |    | - frit-dat-cache-v1 (per-DAT dir)  |
| - frit-native-dat (Rust accel)    |    | - Cross-process leases & LRUCache  |
+-----------------------------------+    +------------------------------------+
```

### Normalized Data Model and Built-In DAT Formats

- **Normalized types (`frit.core.dat.types`, `base.py`):** Every DAT exposes `DatabaseMetadata` and lazily loaded
  `DatabaseEntry` records containing `EntryItem` objects (classified by `ItemKind`, `DumpStatus`, and `SupportStatus`).
  `FileDatabase` probes files using a shared prefix (`4 KiB`), records `path_fingerprint()` before reading to detect
  concurrent modification (`SourceChanged`), rejects `patches`/`autopatch=True` with `TypeError`, and optionally uses
  an in-memory `LRUCache` (`lru.py`, sized by `cache.dat.mem-entries`, default `16`) for entry tuples.
- **Registry, autodetection, and plugins (`registry.py`, `formats/__init__.py`):** `DATABASE_REGISTRY` shares probe
  prefixes across formats, requires `FormatMatch.STRUCTURE_MATCH` or higher, and breaks equal-priority ties lexically
  by canonical ID for plugin-load-order independence. It registers 11 lazy `PluginKind.DAT` plugins plus `DATCache`
  (`frit-dat-cache-v1`, registered with `required=True` so it cannot be disabled). An optional first-party Rust
  extension (`frit-native-dat`) accelerates `logiqx-xml` and `mame-listxml` (`parse_xml`) plus `fdat` (`parse_fdat`),
  falling back to pure Python when absent.

| Category | Built-In Canonical Format IDs (Module Names) |
| --- | --- |
| Read-only plugins | `ares-bml` (`ares_bml`), `bizhawk-gamedb` (`bizhawk_gamedb`), `doscenter` (`doscenter`), `libretro-rdb` (`libretro_rdb`), `mame-listxml` (`mame_listxml`), `openmsx-xml` (`openmsx`), `smdb` (`smdb`) |
| Read + write (`WritableDatabase`) | `clrmamepro-txt` (`clrmamepro`), `fdat` (`fdat`), `logiqx-xml` (`logiqx`) |
| Native Rust-accelerated (`frit-native-dat`) | `logiqx-xml`, `mame-listxml`, `fdat` |
| Internal formats (non-convertible sources) | `frit-dat-cache-v1` (`frit_cache`, required), `frit-ra-json` (`ra_json`, plugin) |

### Matching, Filtering, Collection Loading, and Assembly

- **ROM matching (`match.py`):** `MatchSubject` wraps a `ROM`'s `ROMView`s as `SubjectView`s, lazily computing hashes
  (integrating with `ROM.hashes` and the ROM disk cache) and supporting CHD header SHA-1 matching for MAME disks.
  `entry_kind()` ranks matches across five `MatchKind` values (`NAME` < `IDENTIFIER` < `PARTIAL` < `DERIVED` <
  `EXACT`). Callers can restrict hash algorithms via `match-hashes` config, CLI `--match-hashes`, or MCP `match_hashes`
  (bridged by `frit.frontend._common.match_hashes`). `unmatched_items()` gives the required files that are missing, and
  the sheets that cannot be checked, which limit a match to `DERIVED` (see
  [doc/designs/dat-generate.md](dat-generate.md#items-without-data)). For a ROM whose data a database does not have,
  `DatabaseCollection` then looks for the full dump that it may have been trimmed from (see
  [doc/designs/trim-detection.md](trim-detection.md#the-padding-search)).
- **Entry filtering (`filter.py`, `flags.py`, `intl.py`):** `EntryFilter` composes `FieldPattern`, `AnyOf`, `AllOf`,
  and `Not` predicates over normalized release flags (`flags.py`) and region/language codes (`intl.py`), matching
  `igir` filtering semantics with Python regular expressions, except for some regions:
  - Names that are not in the region table are ignored in a list that also has known ones, so `(USA, Poland)` counts as
    `USA`. Lists in which every name is known take precedence. `igir` ignores such mixed lists.
  - `SCA` is a code for Scandinavia, for which `igir` has none.
  - `UK` is a name of the United Kingdom, also in lists such as `(UK, Australia)`.
  - Languages that are derived from the regions of an entry can differ from those of `igir` for the same reasons.
- **Entry classification (`flags.py`, `intl.py`):** `entry_type()` returns the single `EntryType` of an entry, in the
  order that `igir` checks them, and `entry_regions()` and `entry_languages()` return its codes in the order in which
  they are found. The latter two MUST agree with `region_pattern()` and `language_pattern()`, which the filters use, so
  that the `--dir-template` tokens of [doc/designs/manage.md](manage.md) never contradict a filter.
- **Collection scanning (`collection.py`):** `DatabaseCollection` scans files, directories, and archives (enforcing
  `safe_member()` path checks), caches format-detection results in `DiskCache`, and isolates unreadable DATs as
  `ScanError` records (unless `strict=True`). The module-level function `populate_cache()` pre-populates `DiskCache`
  and returns `CachePopulateResult`.
- **Multi-file set assembly (`assembly.py`):** `GameAssembler` is a shared core primitive that consumes `MatchRecord`s
  to group multi-file sets into `AssembledGame`, `IncompleteGame`, and `UnusedSource` (tagged with `UnusedReason`); its
  collection-management workflow lives in [doc/designs/manage.md](manage.md). Its `coverage()` instead yields an
  `EntryCoverage` with the missing files of every entry, for the fixdats described in
  [doc/designs/fixdat.md](fixdat.md).

### Two-Tier Persistent DAT Disk Cache

FRIT uses a two-tier on-disk cache (`frit.core.dat.diskcache` + `frit_cache.py`) under `cache.dat_path`
(`cache.path / 'dat-v1'`, bounded by `cache.dat.disk-entries`, default `1000`):

- **Per-DAT `frit-dat-cache-v1` (`DATCache`) directories:** Each cached DAT is stored as a directory containing
  `header.json` and an indexed SQLite database (`index.sqlite`) holding Zstandard-compressed entry chunks and
  pre-built hash/identifier/size lookup tables. This lets FRIT match ROMs directly against on-disk indexes without
  materializing all DAT entries in RAM, and also serves as the on-disk substrate for managed databases (`db.md`).
- **Outer `DiskCache` SQLite index and leases:** `DiskCache` maps source paths to `DATCache` directories, recording
  `source_mtime` (ns), `format_revision`, and dependency states (`[nearest_path, mode, size, mtime]`) to detect stale
  entries. Readers acquire file-backed cross-process leases so concurrent eviction or `cache prune` (whose policy is
  owned by [doc/designs/disk-cache.md](disk-cache.md)) does not delete directories actively held by another process.
  Corrupt index files trigger automatic index reset and re-parsing on subsequent loads.

### DAT Writing and Loss-Tracked Conversion

DATs that list the ROMs in a directory are written by the same code. [dat-generate.md](dat-generate.md) describes how they
are made.

`WritableDatabase` (`write.py`) is implemented by three formats: `clrmamepro-txt`, `fdat`, and `logiqx-xml`.

- **Conversion pipeline:** `convert_database()` and `convert_collection()` reject internal FRIT formats
  (`frit-dat-cache-v1` and `frit-ra-json`) via `check_source_format()`, drop entries lacking any item with a size or
  standard file hash (`FILE_HASHES`, widened to all registered hashes by `FDATFile`), and apply optional `EntryFilter`
  via `filter_entries()`. When filtering removes a parent entry while retaining clones, `filter_entries()` walks up to
  the nearest retained ancestor first and promotes the first retained clone (in source order) only if no ancestor
  remains, rewriting `romof`/`cloneofid` and stripping `merge` while recording `WriteLoss` items in `LossRecorder`.
- **Strict mode and staged publishing:** `WritableDatabase.write()` writes to the target stream and then raises
  `DATWriteLossError` if `strict=True` and any loss was recorded. `convert_database()` writes via `new_output()` and
  `convert_collection()` stages all outputs in a sibling `TemporaryDirectory` before publishing via `publish_outputs()`
  (removing newly created target directories on failure), so a `--strict` failure publishes nothing to disk. Target
  filenames in directory output mode are sanitized via `output_file()` / `output_name()` and never overwrite existing
  files.

### Shared Frontend Layer, CLI, and MCP Surfaces

`frit.frontend._common` provides `dat_source.py` (resolving `default`, `db:ID`, `db:all`, `none`), `dat_filter.py`,
`dat_load.py`, and `match_hashes.py`. CLI commands support `ArchivePath` inputs and ROM softpatching (`--patch` /
`--autopatch` on `dat match`/`report`); MCP tools accept Base64 uploads or server-local paths (see
[doc/designs/mcp-base.md](mcp-base.md)), do not softpatch ROMs in `dat_match`, and return Base64 from `dat_convert`
when `output_path` is omitted.

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit dat format list` | `dat_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit dat format info` | `dat_format_info` | Includes `preferred_extension` and format `write_flags` |
| Detect format | `frit dat format detect` | `dat_format_detect` | All-matches, ignore-extensions; CLI adds `--quiet` |
| Inspect DAT | `frit dat info` | `dat_info` | Emits DAT metadata/counts; CLI uses `DiskCache`, MCP parses directly |
| Match ROM | `frit dat match` | `dat_match` | Default `IDENTIFIER`, `match_hashes`, filters; CLI adds softpatching/`--quiet` |
| Collection report | `frit dat report` | `dat_report` | Supports `MISSING`; MCP is local-only and can return inline text |
| Convert DAT | `frit dat convert` | `dat_convert` | `--flags`/`flags`, `--strict`, `--db`/`--dat`, igir filters; MCP returns Base64 |
| Pre-populate cache | `frit dat cache` | `dat_cache` | Populates `DiskCache`; CLI validates `db:ID` then returns zero counts |

## Alternatives Considered

### Alternative A: Re-Parsing Raw DAT Files on Every Run Without an On-Disk Parsed Cache

Keeping only an in-memory `LRUCache` of parsed entries instead of persisting parsed DATs in `DiskCache`
(`frit-dat-cache-v1`).

- **Pros:** Eliminates SQLite index management, `DATCache` format maintenance, and cross-process lease files.
- **Cons:** Short-lived CLI invocations (`frit dat match`, `frit dat report`) would re-parse hundreds of megabytes of
  XML/ClrMamePro text on every command.
- **Reason for Rejection:** Persisting parsed DATs in `DiskCache` avoids re-parsing unchanged text DATs on every CLI
  invocation while providing automatic invalidation when source timestamps change.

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
- **Cons:** Fails to match headered/softpatched ROMs, compressed optical images (such as CHD or RVZ), partial
  multi-track sets, or identifier-only catalogs (RetroAchievements, Libretro serials).
- **Reason for Rejection:** Ranked `MatchKind` levels (`NAME` through `EXACT`) let users choose the exact precision
  needed via `--min-match`.

## Non-Functional Requirements

- **Non-destructive DAT reading and matching:** `dat format`, `dat info`, `dat match`, `dat report`, `dat cache` (and
  their MCP counterparts `dat_format_*`, `dat_info`, `dat_match`, `dat_report`, `dat_cache`) MUST NOT modify source
  DAT files or ROM files.
- **Non-overwriting outputs and `--strict` staging:** `dat convert`, `dat_convert`, `dat report`, and `dat_report`
  MUST NOT overwrite existing output files; `convert_database()` and `convert_collection()` MUST publish nothing to
  disk when `--strict` fails with `DATWriteLossError`.
- **No DAT patching:** `FileDatabase` MUST reject `patches` and `autopatch=True` with `TypeError`.
- **Required internal cache format:** `DATCache` (`frit-dat-cache-v1`) MUST remain registered (`required=True`) in
  `DATABASE_REGISTRY`, and internal formats (`frit-dat-cache-v1`, `frit-ra-json`) MUST be rejected as conversion
  sources.
- **Concurrent cache safety:** `DiskCache` MUST track active reader leases so concurrent pruning or eviction does not
  remove in-use cached DAT directories.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Mtime-only `DiskCache` freshness checks:** `DiskCache` validates the primary source DAT only by `source_mtime` (ns)
  and `format_revision` (omitting size and inode/dev), so rewrites within filesystem timestamp granularity or
  mtime-preserving copies (`cp -p`, `rsync -a`) can serve stale cached DATs.
  - *Mitigation:* Callers can pass `--force` to `frit dat cache` (or prune the cache) to force re-parsing.
- **Orphaned cache directories and fail-closed lease corruption:** `DiskCache.prune()` never deletes directories
  unreferenced by the SQLite index, so a crash between writing a `DATCache` directory and committing the index (or an
  index reset after corruption) leaves orphaned UUID directories on disk. Additionally, any unreadable or corrupt lease
  `.json` file causes `_InUse` to treat all cache directories as leased, halting pending cleanup.
  - *Mitigation:* Index corruption recovers automatically on subsequent opens; adding orphan reclamation and resilient
    lease cleanup is tracked under Future Improvements.
- **Mid-publish race in `convert_collection()`:** Although `convert_collection()` pre-checks existing paths and stages
  all DATs in a sibling `TemporaryDirectory` before calling `publish_outputs()`, publishing moves files sequentially,
  so a concurrent `FileExistsError` or mid-publish `OSError` can leave a partially published directory.
  - *Mitigation:* Staging guarantees `--strict` failures leave zero files in the destination directory, and existing
    files are never overwritten.
- **Source DAT modified during lazy loading:** A DAT file could be edited between metadata load and entry loading.
  - *Mitigation:* `FileDatabase` records `path_fingerprint()` before reading and raises `SourceChanged` if the source
    changes.

### Security Implications

- **`dat_cache` MCP exposure when `mcp.local-files` is false:** Unlike `dat_report` (which is registered in
  `LOCAL_ONLY_TOOLS`), `dat_cache` is currently exposed even when `mcp.local-files = false` (only its `file_path`
  argument is gated). Remote callers can invoke `dat_cache()` with no arguments to scan `cfg.dats` and receive
  unredacted server paths in `errors`, or submit Base64 data to evict legitimate entries from the shared `DiskCache`.
  - *Mitigation:* Local `dat_path` / `output_path` / `file_path` arguments on `dat_info`, `dat_match`, `dat_convert`,
    and `dat_format_detect` are gated by `mcp.local-files` via `ToolInputs` / `ToolOutputs` (see
    [doc/designs/mcp-base.md](mcp-base.md)); adding `dat_cache` to `LOCAL_ONLY_TOOLS` is tracked under Future
    Improvements.
- **Regular-expression DoS (ReDoS) in `EntryFilter`:** User-supplied filter regexes are compiled directly with Python's
  backtracking `re` engine without length or timeout bounds, which can pin an MCP worker on large DAT collections.
  - *Mitigation:* MCP servers exposed to untrusted clients should bound worker timeouts or restrict filter inputs;
    regex complexity bounds are tracked under Future Improvements.
- **Malicious DAT archives, XML entities, and `#include` directives:** Untrusted DATs can contain path traversal member
  names, XML entity expansions, or recursive includes.
  - *Mitigation:* `collection.py` enforces `safe_member()` checks, container expansion is bounded by
    `limits.max-expanded-size`, XML parsers disable external entities, and `BizHawkGameDB` enforces `#include` path
    confinement and cycle detection.

### Scalability Limits

- **Unbounded `FileDatabase._index` memory vs. `DATCache` on-disk indexes:** For non-`DATCache` `FileDatabase`
  instances, `ROMDatabase._index` is a pinned `@cached_property` holding full in-memory hash/serial/name lookup dicts
  for the lifetime of the database object (not evicted by `LRUCache`, which only evicts raw entry tuples and lacks
  per-key deduplication locks on concurrent loads). Only `DATCache` avoids in-memory `_DatabaseIndex` via its on-disk
  SQLite index (capped at 256 idle FDs + `cache.dat.mem-entries` chunk cache).
  - *Mitigation:* Prefer `DiskCache` (`DATCache`) for large collections and bound disk entries via
    `cache.dat.disk-entries`.
- **Higher parsing latency without native Rust acceleration:** Pure-Python XML/JSON parsing incurs higher CPU and
  wall-clock latency on large MAME, Redump, or FDAT catalogs.
  - *Mitigation:* Optional first-party `frit-native-dat` accelerates `logiqx-xml`, `mame-listxml`, and `fdat` parsing,
    and `DiskCache` avoids re-parsing unchanged DATs across runs.

## Future Improvements

- **Gate `dat_cache` in `LOCAL_ONLY_TOOLS`:** Move `dat_cache` into `LOCAL_ONLY_TOOLS` (or redact paths and disable
  temp-file caching when `mcp.local-files = false`) to close the remote path-leak and cache-eviction vector.
- **Harden `DiskCache` invalidation and cleanup:** Include source size/inode alongside `source_mtime`, reclaim orphaned
  UUID directories during `prune()`, and prevent a single corrupt lease file from blocking all pending deletions.
- **Bound `EntryFilter` regexes and expand writable formats:** Add regex complexity/length guards for untrusted MCP
  filters, and evaluate additional `WritableDatabase` target formats.

## Additional Resources

- FDAT UTF-8 JSON format design: [doc/designs/fdat.md](fdat.md)
- DAT format documentation: `doc/formats/dat/` (see [doc/formats/README.md](../formats/README.md))
- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Collection management design: [doc/designs/manage.md](manage.md)
- ROM disk cache design: [doc/designs/disk-cache.md](disk-cache.md)
- ROM infrastructure design: [doc/designs/rom.md](rom.md)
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
  `ScanError`, `FilteredMatches`, `CachePopulateResult`, `MatchRecord`, `UnusedReason`, and `GameAssembler` (consumed
  by [doc/designs/manage.md](manage.md)).
- **`packages/frit-core/frit/core/dat/filter.py`, `flags.py`, `intl.py`**: Implement `EntryFilter`
  (compatible with `igir` except for some regions), release flag and type parsing, and region/language normalization.
- **`packages/frit-core/frit/core/dat/diskcache.py`**: Implements `DiskCache`, `CacheStats`, `PruneResult`,
  `StoreResult`, cross-process lease tracking (`_Lease`, `_SharedReader`, `_InUse`), `_DamagedIndex` recovery, and
  `delete_old_cache()`.
- **`packages/frit-core/frit/core/dat/write.py`**: Implements `WritableDatabase`, `LossKind`, `WriteLoss`,
  `WriteReport`, `LossRecorder`, `DATConversionError`, `DATWriteLossError`, `writable_entry()`, `filter_entries()`,
  `convert_database()`, `convert_collection()`, `portable_component()`, `output_name()`, and `output_file()`.

#### 2. Built-In DAT Format Plugins and Native Acceleration

- **`packages/frit-core/frit/core/dat/formats/`**: Registers 11 lazy `PluginKind.DAT` plugins (`ares_bml`,
  `bizhawk_gamedb`, `clrmamepro`, `doscenter`, `fdat`, `libretro_rdb`, `logiqx`, `mame_listxml`, `openmsx`, `ra_json`,
  `smdb`) plus required `frit_cache` (`DATCache` / `frit-dat-cache-v1`). Writable formats: `clrmamepro-txt`, `fdat`,
  `logiqx-xml`.
- **`packages/frit-native-dat/`**: Optional first-party Rust workspace package exporting `parse_xml` (for `logiqx-xml`
  and `mame-listxml`) and `parse_fdat` (for `fdat`).

#### 3. Frontend Common, CLI, and MCP Surfaces

- **`packages/frit-frontend-common/frit/frontend/_common/dat_source.py`, `dat_filter.py`, `dat_load.py`,
  `match_hashes.py`**: Shared DAT source selection (`default`, `db:ID`, `db:all`, `none`), filter construction, DAT
  loading, and match-hash helpers.
- **`packages/frit-frontend-cli/frit/frontend/cli/dat/__init__.py`, `format.py`, `info.py`, `match.py`, `report.py`,
  `convert.py`, `cache.py`, `util.py`**: Implement `frit dat format list|info|detect`, `info`, `match`, `report`,
  `convert`, `cache`, and shared DAT path/filter helpers.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`, `report.py`, `_filter.py`**: Implement
  `dat_format_list`, `dat_format_info`, `dat_format_detect`, `dat_info`, `dat_match`, `dat_convert`, `dat_cache`,
  `dat_report`, and MCP filter translation. (`tools/dat.py` also registers `db_*` and `cache_stat`/`cache_prune`,
  covered in `doc/designs/db.md` and [doc/designs/disk-cache.md](disk-cache.md).)

#### 4. Documentation and Test Suite Coverage

- **`doc/formats/dat/`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`**: DAT format and user documentation.
- **`tests/core/dat/test_*.py` and `tests/core/dat/formats/`**: Test DAT types, base classes, registry, LRU cache,
  matching, filtering, flags, intl, collection loading, assembly, disk cache, writing/conversion, all 12 DAT formats,
  and native parser acceleration.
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
