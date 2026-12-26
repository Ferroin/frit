# FRIT ROM Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's core ROM representation, format detection, hashing, verification, conversion, and
directory-scanning infrastructure, along with the user-facing CLI commands (`frit rom format`, `frit rom info`,
`frit rom verify`, `frit rom convert`, `frit rom report`, `frit ra hash`, and `frit lr crc`) and MCP tools
(`rom_format_*`, `rom_info`, `rom_verify`, `rom_convert`, `rom_report`, `ra_hash`, and `lr_crc`).

Related subsystems are documented separately: plugin loading and `FORMAT_REGISTRY` in
[doc/designs/plugin-api.md](plugin-api.md), persistent ROM disk caching in [doc/designs/disk-cache.md](disk-cache.md),
collection management in [doc/designs/manage.md](manage.md), automatic softpatching in
[doc/designs/autopatch.md](autopatch.md), ROM filesystem browsing and mounting in [doc/designs/fs-cmds.md](fs-cmds.md),
and shared CLI/MCP/config frameworks in [doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md),
and [doc/designs/config.md](config.md). Per-platform ROM format details live under `doc/formats/`.

## Glossary

- **Compound ROM Format (`CompoundROMFormat`):** A registry entry grouping multiple related `ROM` subclasses under one
  format ID so detection can select the matching variant while callers reference a single logical ID.
- **Deferred Hash (`DeferredHash`):** A ROM hash computed once from the loaded `ROM` object after streamed `FullHash`
  digests finish (for example RetroAchievements hashes or Libretro disc serials).
- **Full Hash (`FullHash`):** A streaming digest updated sequentially with data blocks, supporting parallel execution
  across multiple algorithms on worker threads.
- **Last-Resort (`raw-fallback`) Format:** The generic `raw` fallback ROM format used when unrecognized files would
  otherwise fail detection, controlled by `raw-fallback` configuration and `--raw-fallback/--no-raw-fallback`.
- **ROM Part (`ROMPart`):** A named binary stream or embedded filesystem exposed by a `ROM` mapping (such as `raw`,
  `patched`, `data`, `track01`, or a `ROMFSImage`).
- **ROM View (`ROMView`):** A normalized data slice of a `ROM` classified as `STORED` (exact on-disk bytes) or
  `DERIVED` (with `ViewDerivation` flags: `PATCHED`, `HEADER_REMOVED`, `EXTRACTED`, `DECOMPRESSED`), used by DAT
  matching and hash caching.
- **Verification (`Verification`):** A structured report (`format`, `passed`, `checks`) of container integrity, ROM
  structure, file-size constraints, and header/format-specific validation checks where each check's `passed` field is
  `true`, `false`, or `null` (indeterminate/unperformed).

## The Problem

Retro gaming software spans hundreds of hardware platforms and storage media—single-file cartridge dumps with or
without copier headers, multi-track optical disc sheets (CUE/BIN, GDI, CHD, RVZ), magnetic floppy/tape images, and
directory/archive bundles. Users, curators, and automation tools need a single consistent interface to:

1. **Identify and inspect heterogeneous ROMs:** Autodetect formats across regular files, compressed streams, archive
   members, and multi-file sets without false positives, while still handling unrecognized files via `raw` fallback
   when requested.
2. **Compute flexible, fast digests:** Support both standard cryptographic/non-cryptographic checksums (with optional
   `blake3`/`xxhash` accelerators) and emulator-specific identifiers (`retroachievements_hash`, `libretro_crc`) without
   re-reading large images for each algorithm.
3. **Verify structural and storage integrity:** Validate enclosing containers, file-size constraints, and embedded
   headers/checksums consistently across CLI and MCP without aborting on the first failed check.
4. **Convert between compatible formats:** Convert byte orders, strip headers, or transcode optical images (such as
   CUE/BIN to CHD or GC/Wii to RVZ) safely without overwriting existing outputs.
5. **Scale inspection across whole collections:** Recursively scan directories and archives in parallel, deduplicate
   multi-file ROM secondary files (such as BIN tracks referenced by a CUE sheet), and emit structured reports.

## Goals

- **Uniform ROM abstraction:** Represent cartridge, optical, magnetic, and bundle ROMs behind a single `ROM` mapping
  interface exposing named parts, normalized `ROMView`s, metadata, path roles (`primary_path`, `secondary_paths`,
  `auxiliary_paths`), and lazy `Hashes`.
- **Declarative format building blocks:** Provide reusable base classes (`FlatROM`, `HeaderROM`, `OpticalROM`,
  `MagneticROM`), declarative header parsing/validation (`frit.core.rom.header`), embedded filesystem parsers
  (`frit.core.rom.fs`), and executable/media helpers (`frit.core.rom.helpers`).
- **Configurable, parallel hashing:** Compute selected `FullHash` algorithms in a single streaming pass with
  read-ahead and worker-thread overlap, plus `DeferredHash` identifiers, driven by `select_hashes()` and
  `apply_hash_selection()`.
- **Structured verification and safe conversion:** Provide non-destructive `verify_rom()` reporting and declarative
  `ROMConverter` format conversions across both CLI and MCP.
- **Parallel collection reporting:** Scan directories and archives across worker processes with multi-file
  deduplication, optional ROM disk caching, and CSV/YAML/JSON report output.

## Non-Goals

- **Documenting individual platform format specs:** Per-console header layouts and quirks live in `doc/formats/` and
  `frit.core.formats.*`.
- **Plugin discovery and lifecycle:** Covered by [doc/designs/plugin-api.md](plugin-api.md).
- **Persistent disk-cache storage schema:** Covered by [doc/designs/disk-cache.md](disk-cache.md).
- **Automatic softpatching and ROM filesystem commands:** Covered by [doc/designs/autopatch.md](autopatch.md) and
  [doc/designs/fs-cmds.md](fs-cmds.md).
- **DAT matching and external database lookups:** Covered by `doc/designs/dat.md` and `doc/designs/db.md` (planned).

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
  `null`) and exiting with `ExitStatus.BAD_ROM` on the CLI if any check fails.

### CUJ 3: Converting a ROM Between Formats (CLI and MCP)

- **Given:** A source ROM in a format supported by the target format's `ROMConverter` (for example a byte-swapped N64
  ROM converted to `n64-z64`, or a CUE/BIN disc converted to CHD).
- **When:** The user runs `frit rom convert game.v64 n64-z64 out/` or an MCP client calls `rom_convert`.
- **Then:** FRIT validates converter compatibility, writes the converted output atomically (deriving the filename from
  `output_stem` + preferred extension when `OUTPUTFILE` is a directory on the CLI, or returning Base64 / multi-file
  `files` mappings / writing to `output_path` in MCP), and prints nothing to stdout on CLI success.

### CUJ 4: Generating a Collection ROM Report (CLI and MCP)

- **Given:** A local directory tree containing mixed single-file ROMs, archives, and multi-file disc sets.
- **When:** The user runs `frit rom report /roms report.csv` or an MCP client calls `rom_report`.
- **Then:** FRIT scans the tree in batches across worker processes, deduplicates secondary files of multi-file ROMs,
  computes hashes (reusing the ROM disk cache when configured), writes the CSV/YAML/JSON report without overwriting an
  existing target file, and returns counts of matched/reported, ignored, and errored files.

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
      | frit.frontend._common (rom_info, scan, rom_cache, selection)   |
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
  embedded filesystems. Each subclass declares `_ROMMeta` (`platform`, `media`, `ra_hash`, `lr_crc`,
  `supports_softpatching`, `converter`, `multi_file`, `multi_image`, `tuning`) and registers into `FORMAT_REGISTRY`
  (either directly or grouped in a `CompoundROMFormat`). Every `ROM` exposes:
  - **Path classification:** `primary_path` (main file/directory), `secondary_paths` (additional files belonging to a
    multi-file ROM, such as BIN tracks), and `auxiliary_paths` (related non-ROM files such as sidecar patches).
  - **Normalized views (`ROMView`):** `STORED` views present exact stored bytes; `DERIVED` views record `ViewDerivation`
    flags (`PATCHED`, `HEADER_REMOVED`, `EXTRACTED`, `DECOMPRESSED`).
  - **Media enumerations:** `ROMMedia` (`UNKNOWN`, `CARTRIDGE`, `DIGITAL_FILE`, `DIGITAL_DIR`, `DIGITAL_ARCHIVE`,
    `FIRMWARE`), `OpticalMedia`, and `MagneticMedia`.
- **Format base classes and reusable parsers:**
  - **`FlatROM` and `HeaderROM` (`frit.core.rom.flat`):** Single-file ROMs backed by `open_file()`, supporting
    `FileSizeConstraint`, softpatching, and declarative headers (`FixedHeader`, `VariableHeader` in
    `frit.core.rom.header`) with typed fields and validators.
  - **`OpticalROM` (`frit.core.rom.optical`):** Disc images supporting CUE/BIN, GDI, CCD, CDI, MDS, NRG, TOC, CHD,
    ISO, RVZ/WIA/GCZ, ISZ, ECM, NKit, subchannels, playlists (M3U), and sector user-data/concatenated views.
  - **`MagneticROM` (`frit.core.rom.magnetic`):** Floppy disk images (D88, DSK, TD0, MFM, MBR) and tape images (CSW,
    TZX, VOC).
  - **Embedded filesystems, helpers, and heuristics:** `frit.core.rom.fs` provides read-only filesystem parsers (ISO
    9660, UDF, FAT, CP/M, XDVDFS, OperaFS, CD-i, Nitro, CTR, N88); `frit.core.rom.helpers` provides executable (ELF,
    COFF, DOL, Hunk, MZ, PEF), RIFF, SFO, sound, playlist, and ZIP-package parsers; `frit.core.rom.heuristics` provides
    CPU heuristics (`mos6502`).
- **Built-in format plugins (`frit.core.formats`):** Exposes one lazy `FormatPlugin` per manufacturer/platform module
  (plus specialized plugin subclasses for CHD, DS, NeoSD, PSP, GameCube/RVZ, and Wii), including fallback formats
  (`raw`, `disc`, `coff`, `csw`, `d88`, etc.). The `raw` format acts as a last-resort fallback controlled by
  `raw-fallback` configuration and `--raw-fallback/--no-raw-fallback`.

### ROM Hashing Subsystem

`frit.core.rom.hash` separates digest algorithms into two classes:

- **`FullHash` (19 standard digests):** `crc32`, 12 `hashlib` algorithms (`md5`, `sha1`, `sha224`, `sha256`, `sha384`,
  `sha512`, `sha3_224`, `sha3_256`, `sha3_384`, `sha3_512`, `blake2b`, `blake2s`) plus `blake2b_256`, `shake_128`
  (256-bit), `shake_256` (512-bit), and 3 optional-dependency digests (`blake3`, `xxh3_64`, `xxh3_128`). Multiple
  `FullHash` instances run in a single streaming pass with read-ahead and optional thread-pool overlap across worker
  threads.
- **`DeferredHash` (2 platform selectors):** `ra_hash` (reported as `retroachievements_hash`, with helpers such as
  `RAFullMD5`, `RAHeaderlessMD5`, `RATextMD5`, `RANotSupported`, `RARequiresEncryptionKey`) and `lr_crc` (reported as
  `libretro_crc`, e.g., `LibRetroCRC`, `LibRetroSerial`, `LibRetroDescriptorCRC`).

Hash selection is governed by `DEFAULT_HASHES` (`crc32`, `md5`, `sha1`, `sha256`, `ra_hash`, `lr_crc`), `default`,
`all`, and ordered `+name`/`-name` adjustments (`apply_hash_selection()`, `parse_hash_selection()`, `select_hashes()`).
Unselected standard digests are omitted from `Hashes`, while unselected `ra_hash` and `lr_crc` report `'Skipped'`.
Container checksums (`ContainerHash`) are always reported, and recorded-hash verification can be toggled via
`set_verify_recorded_hashes()`.

### Verification and Format Conversion

- **Verification (`frit.core.verify`):** `verify_rom()` inspects enclosing containers (skipping unsubmitted external
  storage when `submitted_path` is set in MCP), checks ROM structure, validates `FlatROM` file-size constraints against
  `META.file_size`, runs every declarative header field validator, and runs format-specific optical/ROM checks.
  `failed_rom_verification()` converts header parsing failures (`BadHeader` / `HeaderValidationError`) into structured
  failed `Verification` reports instead of raw tracebacks.
- **Conversion (`frit.core.rom.convert`):** Target formats declare a `ROMConverter` mapping supported source format IDs
  to conversion functions (`convert_byte_order()`, `convert_strip_header()`, optical CHD/RVZ converters, etc.).
  `META.info` dynamically computes `convertible_to` and `convertible_from` sets from `FORMAT_REGISTRY`. Converters
  write atomically via `new_output()`.

### CLI and MCP Surfaces

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit rom format list` | `rom_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit rom format info` | `rom_format_info` | Includes `preferred_extension`, `convertible_to/from` |
| Detect format | `frit rom format detect` | `rom_format_detect` | `--all`, `--ignore-extensions`, `--quiet` (CLI) |
| Inspect ROM | `frit rom info` | `rom_info` | Hash selection, `--skip-hashes`, `raw-fallback`, cache |
| Verify ROM | `frit rom verify` | `rom_verify` | Supports explicit patches; `submitted_path` scoping in MCP |
| Convert ROM | `frit rom convert` | `rom_convert` | CLI accepts dir output; MCP supports multi-file Base64/local |
| RA / LR IDs | `frit ra hash`, `frit lr crc` | `ra_hash`, `lr_crc` | MCP `ra_hash` follows M3U playlists only for local `file_path` |
| Directory report | `frit rom report` | `rom_report` | CLI writes 12-column table; MCP writes full `serializable_info` |

- **Directory scanning (`frit.frontend._common.scan`):** Both CLI `rom report` and MCP `rom_report` scan directories
  and archives in batches (`SCAN_BATCH_SIZE`) across worker processes (`concurrency.workers`). Directories or
  multi-file archives that match as a single ROM are not descended into, and secondary files of multi-file ROMs are
  deduplicated. On the CLI, equal-priority format ties above `NO_MATCH` prompt interactively when running in a human
  terminal (and count as errors otherwise), whereas ties at `NO_MATCH` or below pick the lexically first format ID.

## Alternatives Considered

### Alternative A: Eagerly Loading All Built-In ROM Format Modules at Startup

Importing every platform module in `frit.core.formats` on package import instead of using lazy `FormatPlugin` entries.

- **Pros:** Simpler registry initialization without lazy plugin indirection.
- **Cons:** Pays the import cost of dozens of platform modules and optional native extensions even for commands like
  `frit version` or single-format lookups.
- **Reason for Rejection:** Lazy per-platform plugins keep CLI/MCP startup fast and allow users to disable unused
  platform plugins individually.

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
  (`passed: None`) checks from definite failures (`passed: False`).
- **Reason for Rejection:** Accumulating structured `Check` entries gives users and MCP clients a complete diagnostic
  picture in one pass.

## Non-Functional Requirements

- **Non-destructive inspection and verification:** Format detection, `rom info`, `rom verify`, `ra hash`, `lr crc`, and
  `rom report` MUST NOT modify input ROMs, containers, or sidecar files.
- **Atomic conversion outputs:** `rom convert` and `rom_convert` MUST NOT overwrite existing output files and MUST
  publish completed outputs atomically where supported by the host filesystem.
- **Lazy plugin loading:** Built-in ROM format modules in `frit.core.formats` MUST NOT be imported until `FORMAT_REGISTRY`
  is read.
- **Optional digest isolation:** Selecting an unavailable optional hash (`blake3`, `xxh3_64`, `xxh3_128`) MUST raise a
  validation error rather than silently omitting it.
- **MCP local-path scoping:** `rom_verify` MUST restrict storage checks to submitted paths when `submitted_path` is
  set, and `ra_hash` MUST follow M3U playlist entries only when given a server-local `file_path`.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Format detection ambiguity on headerless or multi-format files:** Headerless ROMs (e.g., raw cartridge dumps) may
  tie across multiple formats at `POSSIBLE_MATCH`.
  - *Mitigation:* Callers can specify `--format` / `format`, exclude formats via `--exclude-rom-formats` or
    configuration, or resolve ties interactively in CLI `rom report`; `raw` fallback is only used when no better
    format matches and `raw-fallback` is enabled.
- **Incomplete verification on unreadable headers:** A corrupt header that prevents instantiating a `ROM` prevents
  running subsequent format-specific checks.
  - *Mitigation:* `failed_rom_verification()` captures `BadHeader` / `HeaderValidationError` as a structured failed
    `Verification` report rather than crashing.
- **Worker-process errors during batch reporting:** Corrupt archives or I/O errors on one file could abort a full
  collection scan.
  - *Mitigation:* `scan_batch` isolates per-file errors into the report summary's error list while continuing the scan.

### Security Implications

- **Untrusted ROM headers, archives, and playlists:** Crafted multi-file descriptors (CUE sheets, M3U playlists) could
  reference arbitrary local paths outside a submitted MCP payload.
  - *Mitigation:* Single-file MCP submissions run in isolated temp directories, `verify_rom(..., submitted_path=...)`
    refuses to open external storage paths, and MCP `ra_hash` enables `follow_playlists` only for server-local
    `file_path` inputs (gated by `mcp.local-files`).
- **Decompression bombs and resource exhaustion during hashing/detection:** Crafted compressed ROMs or optical images
  could expand excessively.
  - *Mitigation:* Container and patch resource limits (`limits.container`, `limits.patch`) bound expansion across all
    ROM loaders.

### Scalability Limits

- **Multi-gigabyte optical disc hashing:** Computing multiple cryptographic hashes on large DVD/BD/CHD images is
  CPU- and I/O-intensive.
  - *Mitigation:* Single-pass streaming with read-ahead and thread-pool overlap minimizes I/O, `Hashes` caches results
    in memory and in the persistent ROM disk cache ([doc/designs/disk-cache.md](disk-cache.md)), and callers can narrow
    `--hashes` or pass `--skip-hashes`.
- **Large directory scans:** Scanning tens of thousands of files across archives can saturate I/O or memory if
  unbounded.
  - *Mitigation:* `run_scan` bounds in-flight batches to `max(1, 4 * concurrency.workers)` and processes files in
    fixed `SCAN_BATCH_SIZE` chunks.

## Future Improvements

- **Align CLI and MCP `rom report` schemas:** Document or unify the column/object schema differences between CLI
  `rom report` (12 fixed columns) and MCP `rom_report` (full `serializable_info_with_hashes` rows).
- **Broader format conversion coverage:** Expand `ROMConverter` implementations across additional headered and optical
  formats as platform plugins mature.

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
- **`packages/frit-core/frit/core/rom/header/`**: Implements declarative `BaseHeader`, `FixedHeader`,
  `VariableHeader`, typed fields (`fields.py`, `data.py`), and `HeaderValidationError`.
- **`packages/frit-core/frit/core/rom/optical/` and `magnetic/`**: Implement `OpticalROM`, `OpticalMedia`, disc image
  loaders/converters, `MagneticROM`, `MagneticMedia`, and floppy/tape image parsers.
- **`packages/frit-core/frit/core/rom/fs/`, `helpers/`, `heuristics/`, and `systems/`**: Implement embedded ROM
  filesystem parsers (excluding `access.py` in `fs-cmds.md`), executable/media helpers, CPU heuristics, and shared
  system helpers.
- **`packages/frit-core/frit/core/rom/hash.py`**: Implements `FullHash`, `DeferredHash`, standard and optional
  digests, RetroAchievements/Libretro hash helpers, `HASH_SELECTORS`, `DEFAULT_HASHES`, `apply_hash_selection()`,
  `select_hashes()`, and `Hashes`.
- **`packages/frit-core/frit/core/rom/convert.py`**: Implements `ROMConverter` and `convert_byte_order()`.
- **`packages/frit-core/frit/core/verify.py`**: Implements `Check`, `Verification`, `verify_rom()`, and
  `failed_rom_verification()`.
- **`packages/frit-core/frit/core/formats/__init__.py`**: Registers built-in platform and fallback ROM plugins lazily
  into `FORMAT_REGISTRY`.

#### 2. Frontend Common Orchestration

- **`packages/frit-frontend-common/frit/frontend/_common/rom_info.py`**: Renders cached and live ROM info dicts with
  selected hashes.
- **`packages/frit-frontend-common/frit/frontend/_common/scan.py`**: Implements `ScanOptions`, `SCAN_BATCH_SIZE`,
  `scan_batch()`, `load_rom()`, `raw_fallback_exclusions()`, and multi-file secondary-path deduplication.
- **`packages/frit-frontend-common/frit/frontend/_common/selection.py`**: Implements `rom_name()` and format selection
  helpers.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/rom/__init__.py`, `format.py`, `info.py`, `convert.py`, `report.py`,
  and `util.py`**: Implement `frit rom format list|info|detect`, `frit rom info`, `frit rom verify`, `frit rom convert`,
  `frit rom report`, `frit ra hash`, and `frit lr crc`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` and `report.py`**: Implement `rom_format_list`,
  `rom_format_info`, `rom_format_detect`, `rom_info`, `rom_verify`, `rom_convert`, `lr_crc`, `ra_hash`, and
  `rom_report`.

#### 4. Documentation and Test Suite Coverage

- **`doc/user/cli/README.md`, `doc/user/mcp/README.md`, `doc/formats/README.md`**: User and format reference
  documentation.
- **`tests/core/rom/test_base.py`, `test_flat.py`, `test_hash.py`, `test_convert.py`, `test_cache.py`**: Test core ROM
  abstractions, `FlatROM`/`HeaderROM`, hash selection and parallel computation, `ROMConverter`, and cache integration.
- **`tests/core/rom/header/`, `fs/`, `optical/`, `magnetic/`, `helpers/`, `heuristics/`, `systems/`**: Test header
  parsing/validation, embedded filesystems, optical/magnetic loaders and converters, and system helpers.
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
  tests/frontend/cli/rom/ \
  tests/frontend/mcp/test_tools.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_report.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
