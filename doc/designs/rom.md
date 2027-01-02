# FRIT ROM Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's (Flexible ROM Inspection Tool's) core ROM representation, format detection, hashing,
verification, conversion, and directory-scanning infrastructure, along with the user-facing CLI commands
(`frit rom format`, `frit rom info`, `frit rom verify`, `frit rom convert`, `frit rom report`, `frit ra hash`, and
`frit lr crc`) and MCP tools (`rom_format_*`, `rom_info`, `rom_verify`, `rom_convert`, `rom_report`, `ra_hash`, and
`lr_crc`).

Related subsystems are documented separately: plugin loading and `FORMAT_REGISTRY` in
[doc/designs/plugin-api.md](plugin-api.md), persistent ROM disk caching in [doc/designs/disk-cache.md](disk-cache.md),
collection management in [doc/designs/manage.md](manage.md), automatic softpatching in
[doc/designs/autopatch.md](autopatch.md), ROM filesystem browsing and mounting in [doc/designs/fs-cmds.md](fs-cmds.md),
and shared CLI/MCP/config frameworks in [doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md),
and [doc/designs/config.md](config.md). Container codecs and container verification live in `doc/designs/container.md`
(planned), and per-platform ROM format details live under `doc/formats/`.

## Glossary

- **Compound ROM Format (`CompoundROMFormat`):** A registry entry grouping multiple related `ROM` subclasses under one
  format ID so detection selects the matching variant while callers reference a single logical ID.
- **Container Hash (`ContainerHash`):** A checksum recorded in an enclosing container's metadata (such as a ZIP CRC32
  or CHD SHA1) surfaced on `Hashes.container`, with an optional `valid` verification flag.
- **DAT (Datafile):** A ROM catalog/database file (such as No-Intro, Redump, or Libretro DATs) used to identify and
  match ROMs by checksum and metadata.
- **Deferred Hash (`DeferredHash`):** A ROM hash computed once from the loaded `ROM` object after streamed `FullHash`
  digests finish (for example full-disc RetroAchievements hashes or Libretro disc serials).
- **Format Match (`FormatMatch`):** Ordered confidence level returned by format detection (`UNDETECTABLE`, `NO_MATCH`,
  `POSSIBLE_MATCH`, up to exact header/signature matches), combined with format priority tiers.
- **Full Hash (`FullHash`):** A streaming digest updated sequentially with data blocks, supporting parallel execution
  across multiple algorithms on worker threads.
- **Last-Resort Fallback (`unknown-raw`):** The generic fallback ROM format (`UnknownRaw`, plugin `fallback_raw`) used
  when unrecognized files would otherwise fail detection, toggled by the `raw-fallback` configuration key and
  `--raw-fallback/--no-raw-fallback`.
- **ROM Part (`ROMPart`):** A named binary stream or embedded filesystem exposed by a `ROM` mapping (such as `raw`,
  `patched`, `data`, `track01`, or a `ROMFSImage`).
- **ROM View (`ROMView`):** A normalized data slice of a `ROM` pointing to a `ROMPart` and classified by `ROMViewRole`
  as `STORED` (exact on-disk bytes) or `DERIVED` (with `ViewDerivation` flags: `PATCHED`, `HEADER_REMOVED`,
  `EXTRACTED`, `DECOMPRESSED`, `PADDING_RESTORED`), used by DAT matching and hash caching.
- **Verification (`Verification`):** A structured report (`format`, `passed`, `checks`) of container integrity, ROM
  structure, file-size constraints, and header/format-specific checks where each check's `passed` flag is true, false,
  or indeterminate (`None` in Python / `null` in JSON).

## The Problem

Retro gaming software spans hundreds of hardware platforms and storage media—single-file cartridge dumps with or
without copier headers, multi-track optical disc sheets, compressed disc images, magnetic floppy/tape images, and
directory/archive bundles. Users, curators, and automation tools need a single consistent interface to:

1. **Identify and inspect heterogeneous ROMs:** Autodetect formats across regular files, compressed streams, archive
   members, and multi-file sets with ranked match confidence that minimizes false positives, while still handling
   unrecognized files via `unknown-raw` fallback when requested.
2. **Compute configurable digests in a single streaming pass:** Support standard cryptographic and non-cryptographic
   checksums (with optional `blake3`/`xxhash` accelerators) alongside emulator-specific identifiers for
   RetroAchievements (`retroachievements_hash`, used by the RetroAchievements achievement service) and Libretro
   (`libretro_crc`, used by RetroArch/Libretro databases) without re-reading large images for each algorithm.
3. **Verify structural and storage integrity:** Validate enclosing containers, file-size constraints, and embedded
   headers/checksums consistently across CLI and MCP without aborting on the first failed check.
4. **Convert between compatible formats:** Convert byte orders, strip headers, or transcode optical images without
   overwriting existing outputs.
5. **Scale inspection across whole collections:** Recursively scan directories and archives, deduplicate multi-file
   ROM secondary files (such as BIN tracks referenced by a CUE sheet), and emit structured reports.

## Goals

- **Uniform ROM abstraction:** Represent cartridge, optical, magnetic, playlist, and bundle ROMs behind a single `ROM`
  mapping interface exposing named parts, normalized `ROMView`s, metadata, path roles (`primary_path`,
  `secondary_paths`, `auxiliary_paths`), and lazy `Hashes`.
- **Declarative format building blocks:** Provide reusable base classes (`FlatROM`, `HeaderROM`, `OpticalROM`,
  `MagneticROM`), declarative header parsing/validation (`frit.core.rom.header`), embedded filesystem parsers
  (`frit.core.rom.fs`), and executable/media/playlist helpers (`frit.core.rom.helpers`).
- **Configurable, parallel hashing:** Compute selected `FullHash` algorithms in a single streaming pass with
  read-ahead and worker-thread overlap, plus platform-specific `ra_hash` and `lr_crc` identifiers, driven by
  `select_hashes()` and `apply_hash_selection()`.
- **Structured verification and non-overwriting conversion:** Provide non-destructive `verify_rom()` reporting and
  declarative `ROMConverter` format conversions across both CLI and MCP.
- **Collection reporting with multi-file deduplication:** Scan directories and archives with multi-file secondary-path
  deduplication, optional ROM disk caching, and CSV/YAML/JSON report output.

## Non-Goals

- **Documenting individual platform format specs:** Per-console header layouts and quirks live in `doc/formats/` and
  `frit.core.formats.*`.
- **Plugin discovery and lazy-loading lifecycle:** Covered by [doc/designs/plugin-api.md](plugin-api.md).
- **Persistent disk-cache storage schema:** Covered by [doc/designs/disk-cache.md](disk-cache.md).
- **Automatic softpatching and ROM filesystem commands:** Covered by [doc/designs/autopatch.md](autopatch.md) and
  [doc/designs/fs-cmds.md](fs-cmds.md).
- **Container codecs, DAT matching, and external database lookups:** Covered by `doc/designs/container.md`,
  `doc/designs/dat.md`, and `doc/designs/db.md` (planned).

## Open Questions

None. This document captures the existing implementation of FRIT's ROM infrastructure, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Identifying and Inspecting a ROM (CLI)

- **Given:** A ROM file `game.sfc` (or a multi-file disc `game.cue` + `game.bin`, or an archive member
  `pack.zip/game.sfc`).
- **When:** The user runs `frit rom format detect game.sfc`, `frit rom info --hashes crc32,sha1 game.sfc`,
  `frit ra hash game.sfc`, or `frit lr crc game.sfc`.
- **Then:** `format detect` reports matching format IDs and match levels (exiting non-zero if undetectable); `rom info`
  loads the ROM (through the ROM disk cache when enabled), computes only the selected hashes, and emits metadata and
  digests; `ra hash` and `lr crc` emit the platform-specific RetroAchievements hash and Libretro identifier.

### CUJ 2: Verifying a ROM and Its Container (CLI and MCP)

- **Given:** A ROM stored in a container (such as `game.nes.gz` or `game.chd`) with optional explicit patches.
- **When:** The user runs `frit rom verify game.nes.gz` or an MCP client calls `rom_verify`.
- **Then:** FRIT verifies enclosing container integrity, ROM structure, `FlatROM` file-size constraints, and format
  header validators, returning a structured `Verification` report with per-check `passed` status (`true`, `false`, or
  `null`) and exiting with `ExitStatus.BAD_ROM` on the CLI if any check reports `false`.

### CUJ 3: Converting a ROM Between Formats (CLI and MCP)

- **Given:** A source ROM in a format supported by the target format's `ROMConverter` (for example a byte-swapped N64
  ROM converted to `n64-z64`, or a CUE/BIN disc converted to CHD).
- **When:** The user runs `frit rom convert game.v64 n64-z64 out/` or an MCP client calls `rom_convert`.
- **Then:** FRIT validates converter compatibility, writes the converted output without overwriting existing files
  (deriving the filename from the source stem and preferred extension when `OUTPUTFILE` is a directory on the CLI, or
  returning Base64 / multi-file `files` mappings / writing to `output_path` in MCP), and prints nothing to stdout on
  CLI success.

### CUJ 4: Generating a Collection ROM Report (CLI and MCP)

- **Given:** A local directory tree containing mixed single-file ROMs, archives, and multi-file disc sets.
- **When:** The user runs `frit rom report /roms report.csv` or an MCP client calls `rom_report`.
- **Then:** FRIT scans the tree (across worker processes on the CLI, or sequentially inside the MCP worker for
  `rom_report`), deduplicates secondary files of multi-file ROMs, computes hashes (reusing the ROM disk cache when
  configured), and writes CSV/YAML/JSON output without overwriting an existing target file. CLI prints counts of
  matched, ignored, and errored files; MCP returns `reported`, `ignored`, an `errors` list of `{path, error}` objects,
  and either inline `report` text or the written `path`.

## Technical Plan (Architecture)

FRIT's ROM subsystem is layered into core format/hashing/verification/conversion abstractions in `frit-core`, shared
report/scan/cache orchestration in `frit-frontend-common`, and parallel CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit rom` / `ra` / `lr`)    |    | MCP (`rom_*`, `ra_hash`, `lr_crc`) |
| format, info, verify, convert,    |    | rom_format_*, rom_info, verify,    |
| report, ra hash, lr crc           |    | convert, rom_report, ra_hash/crc   |
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.frontend._common (rom_info, scan, selection; consumes     |
      |   rom_cache from disk-cache.md; scan shared with manage.md)    |
      +-------------------------------+--------------------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.rom & frit.core.verify                               |
      | - ROM / FlatROM / HeaderROM / OpticalROM / MagneticROM         |
      | - header/* (FixedHeader, VariableHeader) & fs/* parsers        |
      | - hash.py (FullHash, DeferredHash, Hashes, select_hashes)      |
      | - convert.py (ROMConverter) & verify.py (verify_rom)           |
      +-------------------------------+--------------------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.formats (lazy built-in plugins -> FORMAT_REGISTRY)   |
      +----------------------------------------------------------------+
```

### Core ROM Object Model and Specialization Hierarchy

- **`ROM` (`frit.core.rom.base`):** Abstract base class implementing `Mapping[str, ROMPart]` for named streams and
  embedded filesystems. Each subclass declares metadata on its `META` class attribute (`_ROMMeta`: platform, media,
  `ra_hash`, `lr_crc`, softpatching support, converter, multi-file/multi-image flags, optional CHD tuning, and—for
  `FlatROM`—`file_size` constraints) and registers into `FORMAT_REGISTRY` directly or via a `CompoundROMFormat`. Every
  `ROM` exposes:
  - **Path classification:** `primary_path` (main file/directory), `secondary_paths` (additional files belonging to a
    multi-file ROM, such as BIN tracks), and `auxiliary_paths` (related non-ROM files such as sidecar patches).
  - **Parts, views, and hashes data flow:** A `ROM` maps part names (such as `raw`, `patched`, `data`, or `track01`) to
    `ROMPart` streams. `ROM.views` wraps the matchable parts as `ROMView` records tagged by `ROMViewRole` (`STORED` vs.
    `DERIVED` with `ViewDerivation` flags). `ROM.hashes` (`Hashes`) computes and memoizes digests per view/component
    and exposes enclosing container checksums (`ContainerHash`) alongside ROM digests.
  - **Restoring trimmed data:** A format with `trimming` rules (`TrimRules` in `frit.core.rom.trim`) states the sizes and
    padding bytes of full dumps. `ROM.padding_candidates()` lists what the padding of a ROM could be, and
    `ROM.untrimmed_view()` gives the full data for a candidate, held by a part such as `untrimmed-8388608-ff` that is only
    built when it is asked for. See [doc/designs/trim-detection.md](trim-detection.md).
  - **Media enumerations:** `ROMMedia` (cartridge, digital file/dir/archive, firmware, unknown), `OpticalMedia`, and
    `MagneticMedia`.
- **Format base classes and reusable parsers:**
  - **`FlatROM` and `HeaderROM` (`frit.core.rom.flat`):** Single-file ROMs backed by `frit.core.file.open_file()`,
    supporting `FileSizeConstraint`, softpatching, and declarative headers (`FixedHeader`, `VariableHeader` in
    `frit.core.rom.header`) with typed fields and validators.
  - **`OpticalROM` (`frit.core.rom.optical`):** Multi-track disc sheets, raw/compressed optical containers, subchannel
    handling, and sector user-data/concatenated views.
  - **`MagneticROM` (`frit.core.rom.magnetic`):** Floppy disk and magnetic tape image formats.
  - **Embedded filesystems, helpers, and heuristics:** `frit.core.rom.fs` provides read-only embedded filesystem
    parsers; `frit.core.rom.helpers` provides executable, audio/media, playlist (`PlaylistROM`, backing M3U playlists),
    and ZIP-package helpers; `frit.core.rom.heuristics` provides CPU heuristics.
- **Built-in format plugins (`frit.core.formats`):** Registers lazy per-platform plugins into `FORMAT_REGISTRY` (see
  [doc/designs/plugin-api.md](plugin-api.md)), including fallback plugins such as `fallback_raw` (`unknown-raw`).

### Format Detection and Matching

`FORMAT_REGISTRY.detect_format()` evaluates candidate formats against a path (regular file, compressed file, archive
member, whole archive, or directory) and returns ranked `(format, FormatMatch)` pairs ordered by match level and
format priority tier:

- **Match levels and priorities:** Each format reports a `FormatMatch` confidence level (`UNDETECTABLE` when an archive
  holds multiple plausible ROM members, `NO_MATCH`, `POSSIBLE_MATCH`, up to strong header/signature matches). Priority
  tiers break ties between equal match levels; `unknown-raw` uses `PRIORITY_LAST_RESORT` so it only wins when no
  higher-priority format matches and `raw-fallback` is enabled.
- **`CompoundROMFormat` dispatch:** Compound formats delegate matching to their member subclasses and select the
  concrete variant on instantiation.
- **Options and exclusions:** Callers can restrict candidate formats (`--format`), exclude ROM/container formats,
  ignore filename extensions (`--ignore-extensions`), or request all match scores (`--all` / `include_all`).

### ROM Hashing Subsystem

`frit.core.rom.hash` separates digest computation into streaming and deferred models:

- **Standard digests (`FullHash`, 19 algorithms):** `crc32`, the standard `hashlib` family (including `blake2b_256` and
  fixed-output `shake_128`/`shake_256`), and 3 optional-dependency accelerators (`blake3`, `xxh3_64`, `xxh3_128`).
  Multiple `FullHash` instances run in a single streaming pass with read-ahead and worker-thread overlap bounded by
  `reserve_threads()` / `get_max_threads()`.
- **Platform identifiers (`ra_hash` and `lr_crc`):** Exposed in `Hashes` as `retroachievements_hash` and
  `libretro_crc`. Each ROM format declares its `ra_hash` and `lr_crc` classes, which may subclass either `FullHash`
  (streamed, such as `RAHeaderlessMD5` and `RATextMD5`) or `DeferredHash` (computed after full hashes from the loaded
  `ROM`, such as `RAFullMD5` and `LibRetroSerial`).

Hash selection is governed by `DEFAULT_HASHES` (`crc32`, `md5`, `sha1`, `sha256`, `ra_hash`, `lr_crc`), `default`,
`all`, and ordered `+name`/`-name` adjustments (`apply_hash_selection()`, `parse_hash_selection()`, `select_hashes()`).
Unselected standard digests are omitted from `Hashes.info` and `Hashes.components` (while direct mapping lookups via
`Hashes.__getitem__` remain unrestricted), and unselected `ra_hash`/`lr_crc` report `'Skipped'`. Enclosing container
checksums (`ContainerHash`) are always reported; `set_verify_recorded_hashes()` toggles whether those recorded
container digests are actively re-verified against the stream (a process-global setting that applies to newly computed
`Hashes.container` entries).

### Verification and Format Conversion

- **Verification (`frit.core.verify`, shared with `container.md`):** `verify_rom()` inspects enclosing containers
  (restricting storage checks to `submitted_path` descendants when set in MCP), verifies ROM structure, validates
  `FlatROM` file-size constraints against `META.file_size`, runs every declarative header field validator, and runs
  format-specific optical/ROM checks. `Verification['passed']` is fail-open with respect to indeterminate checks
  (`all(check['passed'] is not False for check in checks)`). `failed_rom_verification()` converts header parse errors
  (`BadHeader` / `HeaderValidationError`) into structured failed `Verification` reports.
- **Conversion (`frit.core.rom.convert`):** Target formats declare a `ROMConverter` mapping supported source format IDs
  to conversion functions (such as `convert_byte_order()`, `convert_strip_header()`, and optical CHD/RVZ converters),
  and optionally the options they accept ([rom-convert-opts.md](rom-convert-opts.md)).
  `META.info` dynamically computes `convertible_to` and `convertible_from` from `FORMAT_REGISTRY`. Single-file
  converters write via `new_output()`; multi-file conversions in MCP stage outputs through `output_files`.

### Frontend-Common Orchestration

`frit.frontend._common` centralizes ROM inspection and collection-scanning logic shared across CLI, MCP, and
[doc/designs/manage.md](manage.md) (consuming the persistent cache from [doc/designs/disk-cache.md](disk-cache.md)):

- **Cached ROM reporting (`rom_info.py`):** Splits and renders ROM metadata and selected hashes, serving cached hashes
  and reports when available without re-hashing unchanged files.
- **Directory and archive scanning (`scan.py`):** `run_scan()` and `scan_batch()` walk directories and archives,
  skipping recursion into directories or multi-file archives that match as a single ROM and deduplicating
  `secondary_paths` of multi-file ROMs. CLI `rom report` executes batches (`SCAN_BATCH_SIZE = 8`) across
  `concurrency.workers` processes with `max_pending = max(1, 4 * config.concurrency.worker_processes)`, prompting
  interactively on TTYs for ties above `NO_MATCH` (counting them as errors when non-interactive) and picking the
  lexically first ID for ties at or below `NO_MATCH`. MCP `rom_report` passes `executor=None` (running sequentially in
  one MCP worker) and resolves all ties silently via the lexically first format ID.

### CLI and MCP Surfaces

MCP ROM tools accept inputs as Base64 `data` + `filename`, multi-file `files` mappings, or server-local `file_path`
(gated by `mcp.local-files`, see [doc/designs/mcp-base.md](mcp-base.md)).

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit rom format list` | `rom_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit rom format info` | `rom_format_info` | Includes `preferred_extension`, `convertible_to/from` |
| Detect format | `frit rom format detect` | `rom_format_detect` | Both support all-matches & ignore-extensions; CLI adds `--quiet` |
| Inspect ROM | `frit rom info` | `rom_info` | CLI adds `--patch`/`--autopatch`; MCP caches only `file_path` |
| Verify ROM | `frit rom verify` | `rom_verify` | Both accept explicit patches; MCP passes `submitted_path` |
| Convert ROM | `frit rom convert` | `rom_convert` | CLI accepts dir output; MCP supports multi-file Base64/local |
| RA / LR IDs | `frit ra hash`, `frit lr crc` | `ra_hash`, `lr_crc` | MCP `ra_hash` follows M3U playlists only for local `file_path` |
| Directory report | `frit rom report` | `rom_report` | CLI: 12 fixed cols, 6 fixed hashes, multi-proc; MCP: full rows, `hashes`, 1-proc |

## Alternatives Considered

### Alternative A: Central Conversion Graph Instead of Target-Side `ROMConverter` Declarations

Maintaining a central conversion table mapping `(source_id, target_id)` pairs instead of declaring `ROMConverter` on
each target format's `META`.

- **Pros:** Global view of all conversions in one module.
- **Cons:** Couples core conversion dispatch to every built-in and third-party format plugin, forcing eager imports or
  manual registration outside the plugin providing the target format.
- **Reason for Rejection:** Declaring `ROMConverter` on target format classes keeps format plugins self-contained while
  letting `META.info` compute `convertible_to` and `convertible_from` dynamically from `FORMAT_REGISTRY`.

### Alternative B: Computing Each Hash Algorithm in a Separate Stream Pass

Reading the ROM stream once per selected hash algorithm instead of fanning out `FullHash` updates from a single
streaming pass.

- **Pros:** Simpler hashing code without read-ahead or thread-pool coordination.
- **Cons:** Multiplies decompression and disk I/O cost by the number of selected hashes—prohibitive on multi-gigabyte
  CHD, RVZ, or compressed optical images.
- **Reason for Rejection:** Single-pass streaming with overlapped worker updates minimizes decompression and I/O while
  still allowing lazy per-view caching.

### Alternative C: Throwing an Exception on the First Verification Failure

Raising an exception immediately when container verification or a header validator fails instead of accumulating
`Check` entries in a `Verification` report.

- **Pros:** Simpler error path in `verify_rom()`.
- **Cons:** Hides subsequent structural or checksum failures behind the first error and cannot distinguish indeterminate
  checks (`None`/`null`) from definite failures (`False`/`false`).
- **Reason for Rejection:** Accumulating structured `Check` entries gives users and MCP clients a complete diagnostic
  picture in one pass.

## Non-Functional Requirements

- **Non-destructive inspection and verification:** Format detection, `rom info`, `rom verify`, `ra hash`, `lr crc`, and
  `rom report` MUST NOT modify input ROMs, containers, or sidecar files.
- **Non-overwriting conversion outputs:** `rom convert` and `rom_convert` MUST NOT overwrite existing output files;
  single-file outputs MUST write via `new_output()` (atomic rename where supported by the host filesystem), and
  multi-file MCP conversions MUST stage outputs before publishing.
- **Optional digest isolation:** Selecting an unavailable optional hash (`blake3`, `xxh3_64`, `xxh3_128`) MUST raise a
  validation error rather than silently omitting it.
- **MCP playlist confinement:** MCP `ra_hash` MUST follow M3U playlist entries only when given a server-local
  `file_path`.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Multi-file MCP `rom_verify` skipping secondary storage checks:** `_worker.rom_verify` passes the primary file path
  as `submitted_path` to `verify_rom()`, which checks `path.is_relative_to(submitted_path)`. Sibling tracks of
  multi-file ROMs are not relative to the primary file, so they are skipped with `passed=None` (which fail-open
  aggregation treats as passing).
  - *Mitigation:* Passing the submission root directory (for staged uploads) or permitting verified local siblings is
    tracked under Future Improvements.
- **Format detection ambiguity on headerless or multi-format files:** Headerless ROMs may tie across multiple formats
  at `POSSIBLE_MATCH`.
  - *Mitigation:* Callers can specify `--format`/`format`, exclude formats, or resolve ties interactively in CLI
    `rom report`; `unknown-raw` is used only when no higher-priority format matches and `raw-fallback` is enabled.
- **Process-global `_VERIFY_RECORDED` state and memoized `Hashes.container`:** `set_verify_recorded_hashes()` mutates a
  process-global flag (not a `ContextVar`), and `Hashes.container` memoizes its result on first access, so toggling the
  flag concurrently or after caching does not re-verify already-cached ROMs.
  - *Mitigation:* Callers configure recorded-hash verification before loading ROMs; converting `_VERIFY_RECORDED` to a
    `ContextVar` is tracked under Future Improvements.
- **Filesystems reporting `st_ino == 0` during `ScanReport`:** `ScanReport.add()` tracks visited directories by
  `(st_dev, st_ino)` without guarding against `st_ino == 0`, causing subdirectories on filesystems without inode numbers
  to be skipped.
  - *Mitigation:* Adding the `st_ino != 0` guard used elsewhere in `scan.py` is tracked under Future Improvements.
- **CLI `rom convert` ignoring dynamic `NotImplemented` and multi-file partial writes:** Unlike MCP `rom_convert`, CLI
  `convert` does not check whether `R.convert()` returns `NotImplemented`, and multi-file conversions cannot be
  published atomically across files on POSIX.
  - *Mitigation:* `R.META.converter.formats` is checked before calling `R.convert()`, and checking for `NotImplemented`
    on the CLI is tracked under Future Improvements.

### Security Implications

- **Untrusted multi-file descriptors (CUE/GDI/CCD/M3U):** `verify_rom(..., submitted_path=...)` runs only *after*
  `_load_rom()` instantiates the ROM, and other tools (`rom_info`, `rom_convert`, `lr_crc`, `ra_hash`) do not call
  `verify_rom()`. While MCP `ra_hash` restricts `follow_playlists` to local `file_path` inputs, temp-dir isolation
  alone does not prevent crafted `../` or absolute paths inside optical descriptors unless each parser enforces
  relative confinement.
  - *Mitigation:* MCP `mcp.local-files` gating and staged temp directories limit exposure (see
    [doc/designs/mcp-base.md](mcp-base.md)); auditing and enforcing strict relative-path confinement across all
    multi-file descriptor parsers is tracked under Future Improvements.
- **Decompression bombs and resource exhaustion during hashing/detection:** Crafted compressed ROMs or optical images
  could cause unbounded memory or disk expansion.
  - *Mitigation:* `limits.max-expanded-size` (default `16 GiB`) and `limits.patch` bound expansion across ROM loaders.

### Scalability Limits

- **Multi-gigabyte optical disc hashing:** Computing multiple cryptographic hashes on large optical images is CPU- and
  I/O-intensive.
  - *Mitigation:* Single-pass streaming with read-ahead and `reserve_threads()`-bounded worker overlap minimizes I/O,
    `Hashes` caches results in memory and in the ROM disk cache ([doc/designs/disk-cache.md](disk-cache.md)), and
    callers can narrow `--hashes` or pass `--skip-hashes`.
- **$O(\text{files})$ report memory growth and uncapped inline MCP `rom_report`:** `ScanReport` buffers all results in
  memory for the full scan, and MCP `rom_report` runs single-process (`executor=None`) and returns the full serialized
  report inline with no size cap when `output_path` is omitted.
  - *Mitigation:* CLI `rom report` bounds in-flight worker batches (`max_pending = max(1, 4 * worker_processes)`), and
    MCP callers scanning large collections should pass `output_path` to write the report to disk.

## Future Improvements

- **Align CLI and MCP `rom report` schemas and options:** Reconcile the 12-column / 6-fixed-hash CLI schema with MCP's
  `serializable_info_with_hashes` rows and `hashes` parameter, and evaluate adding `--hashes` / `--raw-fallback` parity.
- **Fix multi-file `submitted_path` scoping in `verify_rom()`:** Pass the submission root directory (rather than the
  primary file path) so multi-file ROM secondary storage checks are not skipped in MCP `rom_verify`.
- **Harden `ScanReport`, `_VERIFY_RECORDED`, and CLI `convert`:** Guard `ScanReport.add()` against `st_ino == 0`,
  migrate `_VERIFY_RECORDED` to a `ContextVar`, check for `NotImplemented` in CLI `rom convert`, and audit multi-file
  descriptor parsers for strict relative-path confinement.

## Additional Resources

- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Developer guide: [doc/DEVELOPERS.md](../DEVELOPERS.md)
- Format documentation index: [doc/formats/README.md](../formats/README.md)
- Plugin API design: [doc/designs/plugin-api.md](plugin-api.md)
- Disk cache design: [doc/designs/disk-cache.md](disk-cache.md)
- Collection management design: [doc/designs/manage.md](manage.md)
- Automatic softpatching design: [doc/designs/autopatch.md](autopatch.md)
- Filesystem commands design: [doc/designs/fs-cmds.md](fs-cmds.md)
- CLI framework design: [doc/designs/cli-base.md](cli-base.md)
- MCP server design: [doc/designs/mcp-base.md](mcp-base.md)
- Configuration design: [doc/designs/config.md](config.md)

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This is a baseline design document for an existing implementation; no code changes are proposed here. Future changes
to files under `doc/` are covered by `REUSE.toml` (`CC-BY-SA-4.0`, `Copyright (c) 2026 Austin S. Hemmelgarn`).

### Existing Implementation Inventory

#### 1. Core ROM Model, Hashing, Verification, and Conversion

- **`packages/frit-core/frit/core/rom/base.py`**: Implements `ROM`, `ROMPart`, `ROMFile`, `ROMFSFile`, `ROMFSDir`,
  `ROMFSImage`, `ROMView`, `ROMViewRole`, `ViewDerivation`, `ROMMedia`, `ROMTuning`, `FileSizeConstraint`, and
  `CompoundROMFormat`.
- **`packages/frit-core/frit/core/rom/flat.py`**: Implements `FlatROM`, `HeaderROM`, and `convert_strip_header()`.
- **`packages/frit-core/frit/core/rom/trim.py`**: Implements `TrimRules`, `Padding`, `PaddedPart`, and `padded_crc32()`.
- **`packages/frit-core/frit/core/rom/cartridge/`**: Implements `Footer`, `read_footer()`, `RomWeaverROM`, and
  `RomWeaverFlatROM` for ROMs that Rom Weaver trimmed.
- **`packages/frit-core/frit/core/rom/header/`**: Implements declarative `BaseHeader`, `FixedHeader`,
  `VariableHeader`, typed fields (`fields.py`, `data.py`), and `HeaderValidationError`.
- **`packages/frit-core/frit/core/rom/optical/` and `magnetic/`**: Implement `OpticalROM`, `OpticalMedia`, optical disc
  loaders/converters, `MagneticROM`, `MagneticMedia`, and floppy/tape image parsers.
- **`packages/frit-core/frit/core/rom/fs/`, `helpers/`, `heuristics/`, and `systems/`**: Implement embedded ROM
  filesystem parsers (excluding `access.py` in [doc/designs/fs-cmds.md](fs-cmds.md)), executable/media/playlist helpers
  (`PlaylistROM`), CPU heuristics (`mos6502`), and shared system helpers.
- **`packages/frit-core/frit/core/rom/hash.py`**: Implements `FullHash`, `DeferredHash`, 19 standard/optional digests,
  RetroAchievements/Libretro hash classes, `HASH_SELECTORS`, `DEFAULT_HASHES`, `apply_hash_selection()`,
  `select_hashes()`, `set_verify_recorded_hashes()`, `ContainerHash`, and `Hashes`.
- **`packages/frit-core/frit/core/rom/convert.py`**: Implements `ROMConverter` and `convert_byte_order()`.
- **`packages/frit-core/frit/core/verify.py`** *(shared with `container.md`)*: Implements `Check`, `Verification`,
  `verify_rom()`, and `failed_rom_verification()`.
- **`packages/frit-core/frit/core/formats/__init__.py` and `fallback/raw.py`**: Register built-in platform and fallback
  (`unknown-raw`) ROM plugins lazily into `FORMAT_REGISTRY`.

#### 2. Frontend Common Orchestration

- **`packages/frit-frontend-common/frit/frontend/_common/rom_info.py`**: Renders cached and live ROM info dicts with
  selected hashes (consuming `rom_cache.py` from [doc/designs/disk-cache.md](disk-cache.md)).
- **`packages/frit-frontend-common/frit/frontend/_common/scan.py`** *(shared with [doc/designs/manage.md](manage.md))*:
  Implements `ScanOptions`, `SCAN_BATCH_SIZE` (`8`), `ScanReport`, `run_scan()`, `scan_batch()`, `load_rom()`,
  `raw_fallback_exclusions()`, and multi-file secondary-path deduplication.
- **`packages/frit-frontend-common/frit/frontend/_common/selection.py`**: Implements `rom_name()` and format selection
  helpers.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/rom/__init__.py`, `format.py`, `info.py`, `convert.py`, `report.py`,
  `util.py`, plus `ra/__init__.py` and `lr/__init__.py`**: Implement `frit rom format list|info|detect`,
  `frit rom info`, `frit rom verify`, `frit rom convert`, `frit rom report`, `frit ra hash`, and `frit lr crc`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` and `report.py`**: Implement `rom_format_list`,
  `rom_format_info`, `rom_format_detect`, `rom_info`, `rom_verify`, `rom_convert`, `lr_crc`, `ra_hash`, and
  `rom_report`.

#### 4. Documentation and Test Suite Coverage

- **`doc/user/cli/README.md`, `doc/user/mcp/README.md`, `doc/formats/README.md`**: User and format reference
  documentation.
- **`tests/core/rom/test_base.py`, `test_flat.py`, `test_hash.py`, `test_convert.py`, and `tests/core/test_verify.py`**:
  Test core ROM abstractions, `FlatROM`/`HeaderROM`, hash selection and parallel computation, `ROMConverter`, and
  `verify_rom()`.
- **`tests/core/rom/header/`, `fs/`, `optical/`, `magnetic/`, `helpers/`, `heuristics/`, `systems/`**: Test header
  parsing/validation, embedded filesystems, optical/magnetic loaders and converters, and system helpers.
- **`tests/frontend/_common/test_rom_info.py`, `test_scan.py`, `test_selection.py`**: Test cached ROM report rendering,
  directory/archive scanning, multi-file deduplication, and format selection helpers.
- **`tests/frontend/cli/rom/test_format.py`, `test_info.py`, `test_convert.py`, `test_report.py`, `test_util.py`**:
  Test CLI ROM format, info, verify, convert, and report commands.
- **`tests/frontend/mcp/test_tools.py`, `test_workflows.py`, `test_lr.py`, `test_ra.py`, and
  `tools/test_report.py`**: Test MCP ROM tools, `lr_crc`, `ra_hash`, and `rom_report`.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` must run last):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting ROM infrastructure, commands, or tools, run the targeted test suite alongside static
analysis:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/rom/ \
  tests/core/test_verify.py \
  tests/frontend/_common/test_rom_info.py \
  tests/frontend/_common/test_scan.py \
  tests/frontend/_common/test_selection.py \
  tests/frontend/cli/rom/ \
  tests/frontend/mcp/test_tools.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/test_lr.py \
  tests/frontend/mcp/test_ra.py \
  tests/frontend/mcp/tools/test_report.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
