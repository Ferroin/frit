# Derived Libretro ROM Identifier (`libretro_derived_id`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-29

--------------------------------------------------------------------------------

## Overview

FRIT computes a `libretro_crc` identifier (`lr_crc`) for each ROM to match what RetroArch's database scanner produces for that file. Because
RetroArch's scanner selects its hashing method strictly from the file extension rather than the ROM's contents, formats whose extensions are not in
RetroArch's special-case table—such as UltraISO `.isz` optical images, GameCube `.gcz` and `.gcm` images, and Lutro `.love` archives—fall back to a
whole-file CRC32 instead of the platform's serial or track-based identifier.

This design introduces a companion identifier, `libretro_derived_id`, representing what RetroArch's scanner would compute if the ROM's contained data
were stored in a scanner-recognized format for that platform. It lets users and automated tools check whether a ROM would be recognized by libretro
without converting or renaming the file, and enables database matching to fall back to (or, for derived-first formats, prioritize)
`libretro_derived_id` at a lower confidence tier (`MatchKind.DERIVED_IDENTIFIER`).

## The Problem

RetroArch's database scanner dispatches by file extension alone. Many libretro cores load compressed or alternate-extension formats that RetroArch's
scanner does not recognize as serial- or track-hashed disc formats:

- 14 optical `.isz` formats (GameCube, Wii, PlayStation 1, PlayStation 2, PSP, Mega CD, Saturn, 3DO, MIL-CD, BD-Video, DVD-Video, SACD, UMD-Video,
  and generic optical discs) fall back to whole-file CRC32 in RetroArch instead of extracting the disc serial or track CRC.
- GameCube `.gcz` and `.gcm` images fall back to whole-file CRC32 instead of extracting the GameCube disc serial (`DL-DOL-XXXX-YYY|serial`).
- Lutro `.love` archives fall back to whole-file CRC32 instead of the `.lutro` sentinel (`00000000|crc`).

Because `libretro_crc` intentionally reproduces RetroArch's exact scanner behavior, fixing those formats to match RetroArch means their
`libretro_crc` will be a whole-file CRC32 that does not match serial-keyed RetroArch Database (RDB) entries. Users who store games in `.isz`, `.gcz`,
`.gcm`, or `.love` currently have no way in FRIT to verify whether the contained ROM data would be recognized by libretro's databases without first
decompressing, converting, or renaming the files on disk.

The proposed solution adds a `libretro_derived_id` hash entry to `ROM.hashes` (with a backwards-compatible ROM class parameter defaulting to
`lr_crc`), introduces `MatchKind.DERIVED_IDENTIFIER` below `MatchKind.IDENTIFIER` as the new default minimum match strength, adds a ROM property
controlling whether the derived ID is checked before or after `libretro_crc` during database matching, and exposes `libretro_derived_id` across
FRIT's CLI and MCP interfaces.

## Goals

- Provide a `libretro_derived_id` entry in `ROM.hashes`, `HASH_SELECTORS`, `DEFAULT_HASHES`, and the ROM disk cache representing what RetroArch's
  scanner would compute for the contained ROM data in a scanner-recognized format.
- Preserve backwards compatibility for all existing ROM format subclasses and direct `Hashes()` callers by making `libretro_derived_id` optional and
  defaulting it to `lr_crc`, with zero duplicate hash computation for non-divergent formats (formats whose `libretro_derived_id` equals
  `libretro_crc`).
- Cover the divergent formats (formats whose `libretro_derived_id` can differ from `libretro_crc`) identified in the libretro format audit: the 14
  `.isz` formats, GameCube `.gcz` and `.gcm`, and Lutro `.love`.
- Introduce `MatchKind.DERIVED_IDENTIFIER` below `MatchKind.IDENTIFIER` as the new default `minimum` match strength (`DEFAULT_MIN_MATCH`), matching
  `libretro_derived_id` against `libretro_crc` database indexes when it differs from `libretro_crc`.
- Allow ROM formats to declare whether `libretro_derived_id` is checked before or after `libretro_crc` during libretro database matching, avoiding
  multi-gigabyte raw-file CRC32 reads on expensive disc formats that libretro's databases do not index by CRC.
- Expose `libretro_derived_id` consistently across CLI and MCP surfaces:
  - Hide `libretro_derived_id` in human-readable `frit rom info` output when it equals `libretro_crc` and was not explicitly requested, while always
    including it in JSON, YAML, shell, MCP, and report outputs.
  - Add a `libretro_derived_id` column after `libretro_id` in CLI `frit rom report` and `frit lr report`, include it in `rom.hashes` for MCP
    `rom_report`, and add `libretro_derived_id` to MCP `lr_report` (using its existing sorted CSV column order).
  - Add a `--derived` option to `frit lr crc` and a `derived` parameter to MCP `lr_crc` that returns `libretro_derived_id` instead of `libretro_crc`.
- Invalidate pre-existing cached ROM disk cache records on upgrade via `_REPORT_COMPATIBILITY` without requiring manual cache clearing.

## Non-Goals

- Fixing the existing `lr_crc` discrepancies on `.isz`, `.gcz`, `.gcm`, and `.love` (including
  [Issue #211](https://github.com/Ferroin/frit/issues/211), where `LibRetroWiiSerial` reads `rom['raw']` instead of `rom['data']` for `WiiISZ`),
  which are tracked as prerequisite bug fixes under [Issue #191](https://github.com/Ferroin/frit/issues/191) and must land before the divergent
  format declarations in Phase 4.
- Indexing `<serial>|serial` alongside `<crc>|crc` in `frit.core.dat.formats.libretro_rdb` (tracked as a separate prerequisite task completed before
  this design is implemented).
- Renaming existing `lr_crc`, `libretro_crc`, or `libretro_id` identifiers, selectors, commands, or columns.
- Adding a `match_kind` column to `frit lr report`.
- Filtering or special-casing Lutro's `00000000|crc` sentinel during derived-identifier matching (the false-positive risk is accepted as a
  consequence of libretro's own design).
- Auditing or adding derived IDs for formats outside the initial audit set (additional formats can opt in later through the same ROM class
  interface).

## Open Questions

None. All architectural, matching, caching, and CLI/MCP contract questions are resolved in the Technical Plan below.

## Critical User Journeys (CUJs)

### CUJ 1: Verifying a Compressed Disc Image Without Converting It

- **Given:** A user has a GameCube `.gcz`, GameCube `.gcm`, or PlayStation 2 `.isz` disc image whose `libretro_crc` is the whole-file CRC32 of the
  stored file and whose `libretro_derived_id` is the disc serial (`<serial>|serial`), plus a parsed libretro RDB containing that serial.
- **When:** The user runs `frit lr lookup game.gcz` (or `frit dat match`, or MCP `lr_lookup`).
- **Then:** FRIT checks `libretro_derived_id` first (because `.gcz`, `.gcm`, and `.isz` opt into derived-first matching), matches the RDB entry
  without hashing gigabytes of disc bytes, and returns a `DatabaseMatch` with `kind='DERIVED_IDENTIFIER'` and
  `identifiers={'libretro_derived_id'}`.

### CUJ 2: Filtering Out Derived Matches for Strict RetroArch Scanner Parity

- **Given:** A user wants to verify which files in a collection RetroArch's scanner will recognize without conversion or renaming.
- **When:** The user runs `frit dat match --min-match IDENTIFIER` (or calls `ROMDatabase.match_subject(subject, minimum=MatchKind.IDENTIFIER)`).
- **Then:** Entries that match only via `libretro_derived_id` (`MatchKind.DERIVED_IDENTIFIER`) are excluded, while direct `libretro_crc`,
  `retroachievements_hash`, `serial`, and data-hash matches are returned.

### CUJ 3: Inspecting a ROM with `frit rom info`

- **Given:** A user inspects both a non-divergent ROM (e.g., `.nes`, where `libretro_derived_id == libretro_crc`) and a divergent ROM (e.g., `.gcz`).
- **When:** The user runs `frit rom info` in human-readable mode with default hashes, and then with `-o json` or `--hashes libretro_derived_id`.
- **Then:**
  - In human-readable mode with default hashes, `libretro_derived_id` is omitted for `.nes` (identical and not explicitly requested) and shown for
    `.gcz` (differs from `libretro_crc`).
  - In `-o json`, `-o yaml`, `-o shell`, MCP `rom_info`, or when `libretro_derived_id` is explicitly requested via `--hashes`, `libretro_derived_id`
    is included for both ROMs.

### CUJ 4: Querying the Derived ID Directly via `frit lr crc` / MCP `lr_crc`

- **Given:** A user or automation script wants the derived libretro identifier for a ROM file.
- **When:** The user runs `frit lr crc --derived game.isz` or calls MCP `lr_crc(file_path=..., derived=True)`.
- **Then:** FRIT returns `rom.hashes['libretro_derived_id']` (the disc serial for `game.isz`, or the same value as `libretro_crc` for non-divergent
  formats) instead of `rom.hashes['libretro_crc']`.

### CUJ 5: Auditing a Library with `frit rom report` and `frit lr report`

- **Given:** A directory containing a mix of standard and compressed/alternate-extension ROMs.
- **When:** The user runs `frit rom report`, `frit lr report`, MCP `rom_report`, or MCP `lr_report`.
- **Then:**
  - CLI `frit rom report` and `frit lr report` include a `libretro_derived_id` column immediately after `libretro_id`, with accurate matched-ROM
    summary counts.
  - MCP `rom_report` includes `libretro_derived_id` inside `rom.hashes`.
  - MCP `lr_report` includes `libretro_derived_id` in each row (in its sorted CSV column position) and matches divergent ROMs via
    `DERIVED_IDENTIFIER`.

## Technical Plan (Architecture)

### 1. ROM Metadata and Derived-First Matching Hook (`frit.core.rom.base`)

- **`_ROMMeta` and `ROM.__init_subclass__`:** Add a single optional field `libretro_derived_id: type[DeferredHash | FullHash] | None = None` to
  `_ROMMeta` and `ROM.__init_subclass__`.
  - Following the same pattern as existing optional `_ROMMeta` fields (such as `tuning`), intermediate ROM base classes (`FlatROM`, `HeaderROM`,
    `OpticalROM`, `MagneticROM`) already forward `**kwargs` and need no signature changes.
  - `MetaBase.__init_subclass__` constructs a fresh `_ROMMeta` per concrete subclass without inheriting parent metadata fields, so every concrete
    subclass defaults to `libretro_derived_id=None` (aliased to its own `lr_crc`) unless it explicitly passes `libretro_derived_id`.
- **`ROM.libretro_derived_id_first` instance property:** Expose a `libretro_derived_id_first` property on `ROM` returning `False` by default,
  consistent with existing matching hooks on `ROM` (`match_views`, `match_unreproducible`, `canonical_data`).
  - Subclasses for expensive compressed formats (`.isz`, `.gcz`) override this property to return `True`.
  - Dual-extension classes (`GameCubeISO`, which handles both `.iso` and `.gcm`) override it to inspect the inner ROM filename suffix (returning
    `True` for `.gcm` and `False` for `.iso`), avoiding 1.4 GB raw-file CRC32 scans on `.gcm` while preserving direct `IDENTIFIER` matching on
    `.iso`.

### 2. Hash Registry, Computation Aliasing, and Disk Caching (`frit.core.rom.hash`, `frit.core.rom.cache`)

```text
+-----------------------+       +-------------------------------------------+
| _ROMMeta              |       | Hashes                                    |
|  lr_crc               |------>| 'libretro_crc' = lr_crc                   |
|  libretro_derived_id  |       |                                           |
|   - None or is lr_crc |------>| aliased to 'libretro_crc' (1x compute)    |
|   - distinct class    |------>| 'libretro_derived_id' = distinct class    |
+-----------------------+       +-------------------------------------------+
                                                     |
                                                     v
                                  +------------------------------------+
                                  | ROMDiskCache (SQLite)              |
                                  | - Shared IDENTIFIER_HASHES         |
                                  | - Stores 'libretro_derived_id' row |
                                  | - _REPORT_COMPATIBILITY = 6        |
                                  +------------------------------------+
```

- **Canonical identifier constant:** Export `IDENTIFIER_HASHES` (`retroachievements_hash`, `libretro_crc`, `libretro_derived_id`) from
  `frit.core.rom.hash`. Both `frit.core.rom.cache` and `frit.frontend._common.rom_info` import `IDENTIFIER_HASHES` instead of maintaining separate
  hardcoded identifier sets.
  - In `frit.core.rom.cache`, `min_hash_size` skips caching hashes for very small files, except that playlist ROMs still persist identifier hashes
    listed in `IDENTIFIER_HASHES`; sharing the constant keeps `libretro_derived_id` covered by the same rule.
  - In `frit.frontend._common.rom_info`, sharing `IDENTIFIER_HASHES` ensures `libretro_derived_id` is rendered as a whole-ROM identifier rather than
    looked up as a per-component digest.
- **Hash selection:** Add `'libretro_derived_id'` to `HASH_SELECTORS` and `DEFAULT_HASHES`.
- **Backwards-compatible `Hashes` and computation aliasing:**
  - `Hashes.__init__` accepts an optional `libretro_derived_id` hash class (defaulting to `None`).
  - When `libretro_derived_id` is `None` or the same class as `lr_crc`, `Hashes` aliases `'libretro_derived_id'` to `'libretro_crc'` during
    computation: `DeferredHash` (on-demand metadata/stream hash) and `FullHash` (streaming whole-file hash) execute at most once.
  - `Hashes.info` evaluates hash selection independently for `'libretro_crc'` and `'libretro_derived_id'` (if `'libretro_derived_id'` is selected
    while `'libretro_crc'` is unselected, `'libretro_derived_id'` computes and returns its value while `'libretro_crc'` reports `'Skipped'`).
  - `Hashes.known()` emits `'libretro_derived_id'` alongside `'libretro_crc'` even when aliased (~35 bytes per cached ROM in the `WITHOUT ROWID`
    `hash` table). This preserves `frit.frontend._common.rom_info`'s zero-ROM-load cache fast path without leaking format-aliasing knowledge into
    `frit-frontend-common`.
- **ROM disk cache compatibility:** Increment `_REPORT_COMPATIBILITY` from `5` to `6` in `frit.frontend._common.rom_environment` per
  [AGENTS.md](../../AGENTS.md). Because `_REPORT_COMPATIBILITY` is hashed into both `selection_signature` and `content_signature`, all pre-existing
  ROM disk cache records (selections, hashes, and `rom_info` metadata) refresh automatically on upgrade with no SQLite schema change.

### 3. Initial Divergent Format Declarations (`frit.core.formats.*`)

These declarations are gated on the prerequisite `lr_crc` bug fixes under [Issue #191](https://github.com/Ferroin/frit/issues/191) (including
[Issue #211](https://github.com/Ferroin/frit/issues/211) for `WiiISZ`) landing first so `lr_crc` reflects RetroArch's whole-file CRC32 on these
extensions:

- **14 `.isz` optical formats:** GameCube (`GameCubeISZ`), Wii (`WiiISZ`), PS1 (`PlayStationISZ`), PS2 (`PlayStation2ISZ`), PSP (`PSPISZ`),
  Mega CD (`MegaCDISZ`), Saturn (`SaturnISZ`), 3DO (`ThreeDOISZ`), MIL-CD (`MILCDISZ`), BD-Video (`BDVideoISZ`), DVD-Video (`DVDVideoISZ`),
  SACD (`SACDISZ`), UMD-Video (`UMDVideoISZ`), and generic disc (`GenericISZ`). Each declares its platform's serial hash class as
  `libretro_derived_id` and overrides `libretro_derived_id_first` to return `True`.
- **GameCube `.gcz` (`GameCubeGCZ`):** Declares `libretro_derived_id=LibRetroGameCubeSerial` and overrides `libretro_derived_id_first` to return
  `True`.
- **GameCube `.gcm` (`GameCubeISO`):** Declares `libretro_derived_id=LibRetroGameCubeSerial` and overrides `libretro_derived_id_first` to return
  `True` when the inner filename ends with `.gcm` and `False` otherwise.
- **Lutro `.love` (`Lutro`):** Declares `libretro_derived_id=LutroLibRetroID` (`00000000|crc`) with default `libretro_derived_id_first=False`.
- *(Non-divergent; unchanged)* **M3U playlists (`M3UPlaylist` / `PlaylistROM`):** Keep default `libretro_derived_id=None` (aliased to
  `LibRetroPlaylistCRC`).

### 4. Database Matching Engine (`frit.core.dat.*`)

```text
DatabaseCollection (multi-DB run, minimum <= DERIVED_IDENTIFIER)
  |
  +-- Pass 1 (run-wide primary pass, identifier_fallback=False):
  |     - Derived-first subjects (.isz, .gcz, .gcm): probe 'libretro_crc'
  |       index with libretro_derived_id across all databases (skip lr_crc)
  |     - Default-order subjects (.love, etc.): probe 'libretro_crc' index
  |       with libretro_crc across all databases
  |
  +-- Pass 2 (run-wide secondary fallback):
        Only for subjects with ZERO primary-identifier hits across Pass 1:
        - Probe only databases indexing 'libretro_crc' with secondary ID
          (libretro_crc for derived-first; libretro_derived_id for default)
        - Merge hits into existing (database, entry_index) matches by
          precedence (EXACT > DERIVED > PARTIAL > IDENTIFIER >
          DERIVED_IDENTIFIER > NAME)

Single-database ROMDatabase.match_subject() (identifier_fallback=True):
  Runs primary identifier, then secondary fallback immediately on zero
  primary hits in that database.
```

- **`MatchKind` and `DEFAULT_MIN_MATCH` (`frit.core.dat.match`):**
  - Insert `DERIVED_IDENTIFIER` between `NAME` and `IDENTIFIER`:
    `NAME < DERIVED_IDENTIFIER < IDENTIFIER < PARTIAL < DERIVED < EXACT`.
  - Export `DEFAULT_MIN_MATCH = MatchKind.DERIVED_IDENTIFIER` and use it as the default `minimum` across `ROMMatcher`, `ROMDatabase`,
    `DatabaseCollection`, `DATCache`, CLI (`dat match`, `dat report`, `lr lookup`, `lr report`), and MCP (`dat_match`, `dat_report`, `lr_lookup`,
    `lr_report`, `_worker.database_match`). Note that CLI `lr lookup`, CLI `lr report`, MCP `lr_lookup`, and MCP `lr_report` inherit
    `DEFAULT_MIN_MATCH` from `DatabaseCollection` / `_worker.database_match` without needing separate option changes.
  - Confirmed unaffected callers: `frit.frontend._common.selection` (`manage` / `fixdat`) passes `minimum=MatchKind.PARTIAL`, and
    `frit.frontend._common.generate` passes `minimum=MatchKind.DERIVED`.
- **Declarative derived-identifier registry:** Export `DIRECT_IDENTIFIERS` (`retroachievements_hash`, `libretro_crc`) and `DERIVED_IDENTIFIERS`
  (`{'libretro_derived_id': 'libretro_crc'}`) from `frit.core.dat.match` while keeping `'libretro_derived_id'` in `IDENTIFIERS` so
  `MatchSubject.identifier()` applies `INVALID_IDENTIFIERS` filtering (which normalizes `''`, `'Not Supported'`, and `'Requires Encryption Key'` to
  `None`). This keeps `ROMDatabase`, `_MatchIndex`, and `frit-dat-cache-v1` format-agnostic with no DAT cache schema bump.
- **Precedence-ordered `MatchKind` resolution per entry:**
  1. Data match from view hashes (hashes computed over stored or derived byte views of the ROM's files): `EXACT`, `DERIVED`, or `PARTIAL`.
  2. Direct identifier or `serial` match: `IDENTIFIER`.
  3. Derived identifier match: `DERIVED_IDENTIFIER`.
  4. Name match: `NAME`.
  - Whole-ROM identifier matches create an `ItemMatch` with `view=None` (indicating a whole-ROM identifier match rather than a file-view byte hash)
    and record `'libretro_derived_id'` in `ItemMatch.matched` and `DatabaseMatch.identifiers` so callers know which identifier matched.
- **Run-scoped two-pass fallback (`DatabaseCollection` + `ROMDatabase`):**
  - Add an internal keyword parameter `identifier_fallback: bool = True` to `ROMDatabase.match_subject()`, `ROMDatabase.match_subjects()`, and
    `DATCache`'s overrides. Direct single-database callers keep default `identifier_fallback=True` (falling back immediately on zero primary hits in
    that database).
  - `DatabaseCollection.match_subject_filtered()` and `match_subjects_filtered()` coordinate fallback across the run as a whole:
    - **Pass 1:** Match all databases in the collection with `identifier_fallback=False`, probing only each subject's primary identifier
      (`libretro_derived_id` for derived-first subjects when `minimum <= DERIVED_IDENTIFIER`, `libretro_crc` for default-order subjects).
    - **Pass 2:** For subjects that received zero primary-identifier hits across all databases in Pass 1 (including derived-first subjects where
      `libretro_derived_id` is `None`), run a secondary-identifier-only pass over only the databases whose `recorded_hashes` include
      `'libretro_crc'` (skipping non-libretro DATs such as Redump, No-Intro, or MAME). Merge any new hits into existing `(database, entry_index)`
      matches by precedence without downgrading stronger matches.
- **Batched `DATCache` prefetching (`frit.core.dat.formats.frit_cache`):**
  - Replace `_MatchIndex.hash_keys()`'s unconditional `IDENTIFIERS` loop with `minimum`-aware primary and secondary identifier key helpers.
  - When `identifier_fallback=True`, `_SQLiteIndex.prefetch()` runs two stages (Stage 1: view hashes + primary identifiers; Stage 2: secondary
    identifiers only for subjects whose Stage 1 *primary-identifier* lookup returned zero hits, including `derived is None`). When
    `identifier_fallback=False` (Pass 1 of `DatabaseCollection`), `_SQLiteIndex.prefetch()` runs Stage 1 only; Pass 2 prefetches secondary
    identifiers in a single batch for the unmatched subset.

### 5. CLI and MCP Frontends

- **CLI `frit rom info` (`frit.frontend.cli.rom.info`):**
  - Detect whether `libretro_derived_id` was explicitly requested by evaluating comma-split, trimmed, lowercased tokens from `--hashes` in order
    (matching `parse_hash_selection()`'s precedence: `libretro_derived_id`, `+libretro_derived_id`, or `all` sets explicit to `True`; `default`,
    `-libretro_derived_id`, or a non-prefixed replacement list without `libretro_derived_id` resets explicit to `False`).
  - When `OutputFormat.HUMAN` is active and `libretro_derived_id` was not explicitly requested, recursively omit `'libretro_derived_id'` from any
    `hashes` mapping where `hashes.get('libretro_derived_id') == hashes.get('libretro_crc')`.
    - Identical computed IDs or both `'Skipped'` (e.g., `--hashes crc32`) are omitted in human output.
    - `--hashes -lr_crc` (leaving `libretro_crc: Skipped` while `libretro_derived_id` is computed) and `--hashes -libretro_derived_id` leave unequal
      values and are shown in human output.
  - `OutputFormat.JSON`, `OutputFormat.JSON_TERSE`, `OutputFormat.YAML`, and `OutputFormat.SHELL` always emit `libretro_derived_id`.
  - Suppression lives strictly in `frit.frontend.cli.rom.info` (never in `frit.core` or `frit.frontend._common`) so cached reports shared with MCP
    and machine formats are never altered.
- **CLI `frit lr crc` & MCP `lr_crc`:** CLI adds `--derived` (`derived: bool = False`) and MCP adds `derived: bool = False`, returning
  `rom.hashes['libretro_derived_id']` instead of `rom.hashes['libretro_crc']`.
- **CLI `frit rom report` & `frit lr report`:** Insert `'libretro_derived_id'` immediately after `'libretro_id'` in `COLUMNS` for both commands.
- **MCP `rom_report` & `lr_report`:** `rom_report` automatically includes `libretro_derived_id` inside `rom.hashes` via `DEFAULT_HASHES`;
  `lr_report` adds `'libretro_derived_id'` to each row dict, placed in its existing sorted CSV column position.
- **CLI `frit dat match` / `frit dat report` & MCP `dat_match` / `dat_report`:** Default `--min-match` / `min_match` to `DERIVED_IDENTIFIER`.

## Non-Functional Requirements

- **Performance & I/O:**
  - Non-divergent formats perform zero extra hash computation and add one ~35-byte row per cached ROM to `ROMDiskCache`.
  - Expensive disc formats (`.isz`, `.gcz`, `.gcm`) use `libretro_derived_id_first=True`, avoiding multi-gigabyte raw-file CRC32 scans during
    libretro database matching whenever the fixed-offset disc header serial matches.
  - Batched `DATCache.match_subjects()` preserves batched SQLite queries via two-stage prefetching without degrading to per-ROM queries.
- **Concurrency & Thread Safety:**
  - All aliased reads and writes in `Hashes` occur under `Hashes`'s re-entrant lock, preserving free-threaded Python safety per
    [AGENTS.md](../../AGENTS.md).
  - `MatchSubject.identifier()` continues to cache identifier values under its lock.
- **Rollout, Migration & Rollback:**
  - Ship together with the prerequisite `lr_crc` fixes ([Issue #191](https://github.com/Ferroin/frit/issues/191)) and RDB `<serial>|serial` indexing
    in the same release to avoid an intermediate regression window.
  - Incrementing `_REPORT_COMPATIBILITY` (`5 -> 6`) invalidates all pre-existing ROM disk cache records (selections, hashes, and `rom_info`
    metadata) for a one-time rebuild on upgrade without changing the SQLite schema; downgrading does not corrupt the cache (revision 5 refreshes its
    own entries).
  - `frit-dat-cache-v1` remains backwards compatible with no format bump.
  - Users with explicit `hashes` lists in `frit.toml` will see `libretro_derived_id: Skipped` until they add it; downgrading after adding it to
    `frit.toml` requires removing it from the config file.
  - Inserting `DERIVED_IDENTIFIER` into `MatchKind` shifts integer values of `IDENTIFIER`–`EXACT` by +1; internal code and serialized outputs use
    `.name` strings and are unaffected.

## Risks & Mitigations

- **Failure Modes:**
  - *Derived-first vs. `--min-match IDENTIFIER` on custom DATs:* If a custom DAT indexes both a disc serial and a raw `.gcz`/`.isz` CRC32, default
    matching (`--min-match DERIVED_IDENTIFIER`) returns the `DERIVED_IDENTIFIER` serial match and skips `libretro_crc`, whereas
    `--min-match IDENTIFIER` queries `libretro_crc` and returns `IDENTIFIER`. Mitigation: document this precedence behavior clearly in CLI/MCP help
    and docs.
  - *Corrupt or truncated disc headers:* If an `.isz`, `.gcz`, or `.gcm` header is corrupt or lacks a serial, `libretro_derived_id` returns an
    invalid identifier normalized to `None`; derived-first matching treats `None` as a miss and falls back to `libretro_crc` (including in Stage 2
    batch prefetching).
- **Security Implications:**
  - Extracting `libretro_derived_id` reads headers or decompressed initial sectors from untrusted `.isz`, `.gcz`, `.gcm`, and `.love` files.
    Mitigation: extraction reuses FRIT's existing optical/ZIP loaders, which already enforce size and decompression bounds
    (`limits.max-expanded-size`).
  - Lutro's `00000000|crc` sentinel can produce false-positive `DERIVED_IDENTIFIER` matches against any DAT that records `00000000|crc` as a
    placeholder. This is an accepted risk matching libretro's own Lutro handling.
- **Scalability Limits:**
  - Unmatched `.isz`, `.gcz`, and `.gcm` discs (zero derived-identifier hits across all RDBs in Pass 1) still fall back to computing
    `libretro_crc` in Pass 2 and re-querying `'libretro_crc'`-indexed SQLite caches (mitigated by `_IDLE_INDEXES`).
  - `frit lr report`, `frit rom report`, and MCP `lr_report` unconditionally emit both `libretro_id` (`libretro_crc`) and `libretro_derived_id`, so
    running full reports over large `.isz`/`.gcz`/`.gcm` libraries still computes raw-file CRC32s to populate `libretro_id`.
  - Bumping `_REPORT_COMPATIBILITY` triggers a one-time rebuild of existing ROM disk caches on first run after upgrade.

## Alternatives Considered

### Alternative A: Reuse `MatchKind.DERIVED` for Derived-Identifier Matches

- **Pros:** Avoids adding a new `MatchKind` enum member and avoids shifting integer values of existing `MatchKind` members.
- **Cons:** `MatchKind.DERIVED` sits above `IDENTIFIER` and `PARTIAL` (`NAME < IDENTIFIER < PARTIAL < DERIVED < EXACT`) because it represents
  full-file data matching through derived views. Classifying a serial-only identifier match as `DERIVED` would rank it stronger than a direct
  `libretro_crc` match (`IDENTIFIER`) and stronger than a partial file-hash match (`PARTIAL`).
- **Reason for Rejection:** Reusing `MatchKind.DERIVED` inverts the match strength hierarchy.

### Alternative B: Keep `MatchKind` Unchanged and Distinguish Derived Matches Only via `DatabaseMatch.identifiers`

- **Pros:** No `MatchKind` `IntEnum` shift, no default `minimum` threshold changes across matchers and frontends, and callers that care can still
  inspect `DatabaseMatch.identifiers` for `'libretro_derived_id'`.
- **Cons:** Callers cannot rank derived identifier matches below direct `IDENTIFIER` matches or filter them out with `--min-match IDENTIFIER` /
  `minimum=MatchKind.IDENTIFIER`.
- **Reason for Rejection:** An explicit `MatchKind.DERIVED_IDENTIFIER` tier below `IDENTIFIER` is required so callers can rank and filter derived
  identifier matches directly without inspecting per-match identifier sets.

### Alternative C: Keep `MatchKind.IDENTIFIER` as the Default `minimum` Match Threshold

- **Pros:** Preserves exact default behavior for existing `frit lr lookup`, `frit lr report`, and `frit dat match` invocations without requiring
  `--min-match IDENTIFIER` for strict RetroArch scanner parity.
- **Cons:** Derived-identifier matches would be hidden by default across all lookup, match, and report commands, defeating the primary workflow of
  automatically recognizing `.isz`, `.gcz`, and `.gcm` ROMs in libretro databases.
- **Reason for Rejection:** Enabling `MatchKind.DERIVED_IDENTIFIER` by default (`DEFAULT_MIN_MATCH`) makes compressed and alternate-extension ROMs
  match out of the box while keeping strict RetroArch parity one flag away (`--min-match IDENTIFIER`).

### Alternative D: Keep `libretro_derived_id` Out of `DEFAULT_HASHES` or Default It to `None`

- **Pros:** Eliminates any `Hashes` / report / cache presence for non-divergent formats, without needing computation aliasing or CLI human-output
  suppression.
- **Cons:** Breaks the uniform contract where every ROM exposes `libretro_derived_id` in machine-readable reports and default `rom info` JSON/YAML
  output, forcing callers to special-case `None` or opt in explicitly.
- **Reason for Rejection:** Including `libretro_derived_id` in `DEFAULT_HASHES` preserves uniform machine output and report schemas, while
  computation aliasing in `Hashes` removes duplicate hashing and CLI human-output suppression avoids terminal clutter.

### Alternative E: Restrict Derived Matching Strictly to RDB Files Containing Serials

- **Pros:** Limits fallback lookups to serial-keyed RDBs, avoiding fallback probes on purely CRC-keyed databases.
- **Cons:** Excludes non-serial derived IDs (such as data-track CRCs on serial-less discs or Lutro's `00000000|crc`) and couples generic matching
  logic to RDB serial inspection.
- **Reason for Rejection:** Checking `libretro_derived_id` whenever it differs from `libretro_crc` handles both serial and non-serial derived IDs
  uniformly without coupling matching to RDB-specific structure.

### Alternative F: Track `|crc` vs. `|serial` Key Presence in `_MatchIndex` to Avoid Compressed-Disc I/O

- **Pros:** Automatically skips computing full-file `|crc` values on any serial-only RDB without requiring per-format configuration on ROM classes.
- **Cons:** Adds libretro-specific value-suffix parsing (`|crc` vs. `|serial`) into generic `_MatchIndex` and `frit-dat-cache-v1` header metadata,
  requiring a DAT cache schema bump and still failing to avoid raw-file CRC32 reads on mixed RDBs that contain even a single `|crc` entry.
- **Reason for Rejection:** A `ROM.libretro_derived_id_first` property is simpler, keeps `_MatchIndex` and `frit-dat-cache-v1` format-agnostic, and
  targets formats known to be expensive to hash and not indexed by CRC in libretro's databases.

### Alternative G: Exclude Lutro's `00000000|crc` Sentinel from Derived Matching

- **Pros:** Prevents `.love` files from producing false-positive `DERIVED_IDENTIFIER` matches against custom DATs that record `00000000|crc`.
- **Cons:** Diverges from RetroArch's own Lutro handling and introduces format-specific sentinel special-casing into generic identifier matching.
- **Reason for Rejection:** Preserving strict parity with libretro's Lutro handling without format-specific exceptions in the generic matcher
  outweighs the low-probability false-positive risk on custom DATs.

### Alternative H: Add a `match_kind` Column to `frit lr report` or Override Alphabetical CSV Ordering in MCP `lr_report`

- **Pros:** Lets `frit lr report` CSV readers distinguish `DERIVED_IDENTIFIER` from `IDENTIFIER` without running `frit lr lookup`, and keeps MCP
  `lr_report` CSV column order identical to CLI `frit lr report`.
- **Cons:** Expands `frit lr report`'s schema beyond the requested change and breaks MCP `scan_report()`'s uniform alphabetical CSV column ordering.
- **Reason for Rejection:** Keeping `frit lr report` minimal (users can run `frit lr lookup` for full match metadata) and preserving MCP
  `scan_report()`'s alphabetical CSV ordering avoids unnecessary schema churn.

--------------------------------------------------------------------------------

## Additional Resources

- [Issue #190](https://github.com/Ferroin/frit/issues/190): Add ROM property for 'actual' `lr_crc` value for the contained data.
- [Issue #191](https://github.com/Ferroin/frit/issues/191): `lr_crc` inconsistencies with the libretro scanner code (prerequisite tracking issue).
- [Issue #211](https://github.com/Ferroin/frit/issues/211): `LibRetroWiiSerial` reads `rom['raw']` instead of `rom['data']` for `WiiISZ`.
- [rom.md](rom.md): ROM loading, hashing, and report architecture.
- [dat.md](dat.md): DAT parsing and ROM database matching architecture.
- [disk-cache.md](disk-cache.md): ROM disk cache and `_REPORT_COMPATIBILITY` invalidation design.

## Future Improvements

- **Additional compressed or wrapper formats:** Future formats whose extensions RetroArch's scanner does not recognize (for example, additional
  compressed optical or cartridge formats) can declare `libretro_derived_id` (and override `libretro_derived_id_first` when appropriate) with no
  further changes to core hashing, caching, or matching.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is partitioned into four incremental phases. Each phase leaves the repository buildable and passes its targeted test checkpoint before the
next phase begins. Phase 4 is explicitly gated on the prerequisite `lr_crc` bug fixes under [Issue #191](https://github.com/Ferroin/frit/issues/191)
(including [Issue #211](https://github.com/Ferroin/frit/issues/211)) landing first.

### Target Files to Modify

#### Phase 1: Core ROM Metadata, Hashing, and Disk Caching

##### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Type / Scope:** Core ROM metadata and base class
- **Proposed Changes:**
  - Add `libretro_derived_id: type[DeferredHash | FullHash] | None = None` to `_ROMMeta` and `ROM.__init_subclass__`. Following `MetaBase`'s
    non-inheriting design (and matching `tuning`), concrete subclasses default to `None` unless passed explicitly, and intermediate ROM base classes
    (`FlatROM`, `HeaderROM`, `OpticalROM`, `MagneticROM`) forward `**kwargs` unchanged.
  - Add an instance property `libretro_derived_id_first(self: Self) -> bool` on `ROM` returning `False` by default.
  - Pass `libretro_derived_id=self.META.libretro_derived_id` when constructing `Hashes` in `ROM.hashes`.

##### 2. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Type / Scope:** Hash registry and `Hashes` container
- **Proposed Changes:**
  - Export `IDENTIFIER_HASHES: Final = frozenset({'retroachievements_hash', 'libretro_crc', 'libretro_derived_id'})`.
  - Add `'libretro_derived_id': 'libretro_derived_id'` to `HASH_SELECTORS` and append `'libretro_derived_id'` to `DEFAULT_HASHES`.
  - Update `Hashes.__init__` signature to `(self: Self, rom: ROM, ra_hash: type[ROMHash], lr_crc: type[ROMHash],
    libretro_derived_id: type[ROMHash] | None = None)` and store `self.__aliased_derived = libretro_derived_id is None or libretro_derived_id is
    lr_crc`.
  - Update `Hashes.__getitem__` `@overload` to include `'libretro_derived_id'` in the `Literal[...]` returning `str`.
  - Implement computation aliasing under `self.__lock`:
    - `__getitem__('libretro_derived_id')` delegates to `self['libretro_crc']` when `self.__aliased_derived` is `True`.
    - `__compute_full()` skips registering a duplicate `FullHash` for `'libretro_derived_id'` when aliased, and treats `'libretro_crc'` as selected
      whenever `'libretro_crc' in selected or (self.__aliased_derived and 'libretro_derived_id' in selected)`.
    - `preload()` normalizes an incoming `'libretro_derived_id'` entry into `'libretro_crc'` when aliased.
    - `known()` emits `'libretro_derived_id'` alongside `'libretro_crc'` (using `'libretro_crc'`'s value when aliased) so `ROMDiskCache` always has
      the row needed by `rom_info._render_section()`.
    - `Hashes.info` checks `selected` independently for `'libretro_crc'` and `'libretro_derived_id'`.

##### 3. `packages/frit-core/frit/core/rom/cache.py` (Modify)

- **Type / Scope:** Persistent SQLite ROM disk cache
- **Proposed Changes:**
  - Replace local `_IDENTIFIERS` with `IDENTIFIER_HASHES` imported from `frit.core.rom.hash` so playlist ROMs below `min_hash_size` persist
    `libretro_derived_id` consistently with `libretro_crc`.
- **Phase 1 Checkpoint:** Run `tests/core/rom/test_base.py`, `tests/core/rom/test_hash.py`, and `tests/core/rom/test_cache.py`.

#### Phase 2: Database Matching Engine and `DATCache`

##### 4. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Type / Scope:** Match kinds, identifier registries, and `MatchSubject`
- **Proposed Changes:**
  - Insert `DERIVED_IDENTIFIER = auto()` in `MatchKind` between `NAME` and `IDENTIFIER`, and update docstrings to contrast `DERIVED_IDENTIFIER`
    with both `IDENTIFIER` and `DERIVED`.
  - Export `DEFAULT_MIN_MATCH: Final = MatchKind.DERIVED_IDENTIFIER` and use it as the default `minimum` on `ROMMatcher.match()` and
    `ROMMatcher.match_subject()`.
  - Update `IDENTIFIERS` to include `'libretro_derived_id'`; export `DIRECT_IDENTIFIERS: Final = ('retroachievements_hash', 'libretro_crc')` and
    `DERIVED_IDENTIFIERS: Final = frozendict({'libretro_derived_id': 'libretro_crc'})`.
  - Add `MatchSubject.prefer_derived_identifier(name)` (checking `self.__rom.libretro_derived_id_first` for `'libretro_derived_id'`) and
    `MatchSubject.has_distinct_derived_identifier(name)` (checking `META.libretro_derived_id is not None and META.libretro_derived_id is not
    META.lr_crc`).

##### 5. `packages/frit-core/frit/core/dat/base.py` (Modify)

- **Type / Scope:** Generic `ROMDatabase` and `_MatchIndex` matching
- **Proposed Changes:**
  - Update `ROMDatabase.match_subject()` and `match_subjects()` default `minimum` to `DEFAULT_MIN_MATCH`, and add internal
    `identifier_fallback: bool = True` plus a secondary-identifier-only helper (`_match_secondary_identifiers()`) for `DatabaseCollection` Pass 2.
  - Replace `_MatchIndex.hash_keys()`'s unconditional `IDENTIFIERS` loop with `minimum`-aware primary and secondary identifier key helpers, and
    update `_MatchIndex.candidates(subject, minimum)` to honor `identifier_fallback` and short-circuit on derived-first hits without computing
    `libretro_crc`.
  - Update `ROMDatabase._match_entries()` to use `DIRECT_IDENTIFIERS` and `DERIVED_IDENTIFIERS`, track `derived_identified` separately from
    `identified`, resolve `MatchKind` by highest precedence without downgrading (`EXACT > DERIVED > PARTIAL > IDENTIFIER > DERIVED_IDENTIFIER >
    NAME`), record `'libretro_derived_id'` in `ItemMatch.matched` and `DatabaseMatch.identifiers`, and emit `DEBUG` logs for derived-first and
    fallback paths.

##### 6. `packages/frit-core/frit/core/dat/formats/frit_cache.py` (Modify)

- **Type / Scope:** SQLite-backed `DATCache` and `_SQLiteIndex`
- **Proposed Changes:**
  - Update `DATCache.match_subject()` and `match_subjects()` default `minimum` to `DEFAULT_MIN_MATCH`, forward `identifier_fallback: bool = True`,
    and implement `_match_secondary_identifiers()` using batched SQLite prefetch over only the secondary identifier keys.
  - Update `_SQLiteIndex.prefetch(subjects, minimum, *, identifier_fallback=True)` to run Stage 1 (view hashes + primary identifiers) always, and
    Stage 2 (secondary identifiers for subjects with zero Stage 1 *primary-identifier* hits, including `derived is None`) only when
    `identifier_fallback` is `True`.
  - Keep `_match_summary()` and `frit-dat-cache-v1` schema unchanged.

##### 7. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Type / Scope:** `DatabaseCollection` matcher defaults and run-scoped two-pass fallback
- **Proposed Changes:**
  - Update `match_subject()`, `match_subjects()`, `match_subject_filtered()`, and `match_subjects_filtered()` default `minimum` to
    `DEFAULT_MIN_MATCH`.
  - In `match_subject_filtered()` and `match_subjects_filtered()`, run Pass 1 across all databases with `identifier_fallback=False`, track which
    subjects received a primary-identifier hit across the collection, and run Pass 2 (`_match_secondary_identifiers()`) only for unmatched subjects
    against databases whose `recorded_hashes` contain `'libretro_crc'`, merging any new hits into existing `(database, entry_index)` matches by
    precedence.
- **Phase 2 Checkpoint:** Run `tests/core/dat/test_match.py`, `tests/core/dat/test_base.py`, `tests/core/dat/test_collection.py`, and
  `tests/core/dat/formats/test_frit_cache.py`.

#### Phase 3: Configuration, Common Frontend, CLI, MCP, and Documentation

##### 8. `packages/frit-config/frit/config/model.py` (Modify)

- **Type / Scope:** Configuration schema descriptions
- **Proposed Changes:**
  - Update `Config.hashes` field description to list `libretro_derived_id` among the default hashes and identifier hashes reported as `'Skipped'`
    when unselected.

##### 9. `packages/frit-frontend-common/frit/frontend/_common/rom_info.py` (Modify)

- **Type / Scope:** Shared cached ROM report rendering
- **Proposed Changes:**
  - Replace local `_IDENTIFIERS` with `IDENTIFIER_HASHES` imported from `frit.core.rom.hash`.

##### 10. `packages/frit-frontend-common/frit/frontend/_common/rom_environment.py` (Modify)

- **Type / Scope:** ROM disk cache compatibility revision
- **Proposed Changes:**
  - Increment `_REPORT_COMPATIBILITY` from `5` to `6`.

##### 11. `packages/frit-frontend-cli/frit/frontend/cli/rom/info.py` (Modify)

- **Type / Scope:** `frit rom info` and `frit lr crc` commands
- **Proposed Changes:**
  - Update `--hashes` help text to include `libretro_derived_id` among identifiers reported as `'Skipped'` when unselected.
  - In `_parse_hashes()`, evaluate comma-split, trimmed, lowercased tokens in order (`libretro_derived_id`, `+libretro_derived_id`, or `all` sets
    `explicit = True`; `default`, `-libretro_derived_id`, or a non-prefixed replacement list without `libretro_derived_id` resets `explicit = False`)
    and record the boolean in `ctx.meta`.
  - In `info()`, when `get_output_format() is OutputFormat.HUMAN` and `explicit` is `False`, recursively omit `'libretro_derived_id'` from any
    `hashes` mapping where `hashes.get('libretro_derived_id') == hashes.get('libretro_crc')`.
  - Add `--derived` flag to `lrid()` (`frit lr crc`) to return `rom.hashes['libretro_derived_id']` instead of `rom.hashes['libretro_crc']`, and
    update its help text.

##### 12. `packages/frit-frontend-cli/frit/frontend/cli/rom/report.py` (Modify)

- **Type / Scope:** `frit rom report` command
- **Proposed Changes:**
  - Insert `'libretro_derived_id'` into `COLUMNS` immediately after `'libretro_id'` and include `hashes['libretro_derived_id']` in `_describe()`.

##### 13. `packages/frit-frontend-cli/frit/frontend/cli/lr/report.py` (Modify)

- **Type / Scope:** `frit lr report` command
- **Proposed Changes:**
  - Insert `'libretro_derived_id'` into `COLUMNS` immediately after `'libretro_id'` and emit `subject.identifier('libretro_derived_id')` in
    `_describe()`.
  - Replace the hardcoded `row[2] is not None` check with `COLUMNS.index('database')` (index 3) so matched-ROM summary counts remain accurate.

##### 14. `packages/frit-frontend-cli/frit/frontend/cli/dat/match.py`, `packages/frit-frontend-cli/frit/frontend/cli/dat/report.py` (Modify)

- **Type / Scope:** `frit dat match` and `frit dat report` commands
- **Proposed Changes:**
  - Change `--min-match` option and parameter defaults from `MatchKind.IDENTIFIER.name` to `DEFAULT_MIN_MATCH.name` (`'DERIVED_IDENTIFIER'`), and
    update help text.

##### 15. `packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` (Modify)

- **Type / Scope:** MCP worker functions
- **Proposed Changes:**
  - Add `derived: bool = False` to `lr_crc()`, selecting `'libretro_derived_id'` vs `'libretro_crc'` from `rom.hashes` (caching is handled
    transparently by `_local_rom`).
  - Update `database_match()` default `min_match` from `'IDENTIFIER'` to `DEFAULT_MIN_MATCH.name` (`'DERIVED_IDENTIFIER'`).

##### 16. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` (Modify)

- **Type / Scope:** MCP `rom_info` and `lr_crc` tools
- **Proposed Changes:**
  - Add `derived: bool = False` parameter to `lr_crc()`, forwarding it to `_worker.lr_crc()`, and update MCP tool descriptions.
  - Update `rom_info()` tool docstring for `hashes` to list `libretro_derived_id`.

##### 17. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`, `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` (Modify)

- **Type / Scope:** MCP `dat_match`, `dat_report`, and `lr_report` tools
- **Proposed Changes:**
  - Update `dat_match()` and `dat_report()` default `min_match` to `DEFAULT_MIN_MATCH.name` (`'DERIVED_IDENTIFIER'`) and document
    `DERIVED_IDENTIFIER` in their tool docstrings.
  - In `lr_report()`, add `'libretro_derived_id': subject.identifier('libretro_derived_id')` to the row dictionary (preserving existing sorted CSV
    column order) and update its tool docstring.

##### 18. `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/CONFIG.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md` (Modify)

- **Type / Scope:** Developer and user documentation
- **Proposed Changes:**
  - `doc/PLUGIN_DEVELOPMENT.md`: Document `libretro_derived_id` on `ROM` subclasses and the `ROM.libretro_derived_id_first` property.
  - `doc/user/CONFIG.md`: Add `libretro_derived_id` to the default `hashes` list and selector documentation, explaining its relation to `lr_crc`.
  - `doc/user/cli/README.md`: Document `libretro_derived_id` in `--hashes`, human-readable suppression in `frit rom info`, `frit lr crc --derived`,
    new report columns in `frit rom report` and `frit lr report`, and `DERIVED_IDENTIFIER` as the default `--min-match`.
  - `doc/user/mcp/README.md`: Document `lr_crc(derived=True)`, `libretro_derived_id` in `rom_info` / `rom_report` / `lr_report`, and
    `DERIVED_IDENTIFIER` default `min_match`.
- **Phase 3 Checkpoint:** Run `tests/frontend/_common/test_rom_info.py`, `tests/frontend/_common/test_rom_environment.py`,
  `tests/frontend/cli/rom/test_info.py`, `tests/frontend/cli/rom/test_report.py`, `tests/frontend/cli/lr/test_commands.py`,
  `tests/frontend/cli/dat/test_match.py`, `tests/frontend/cli/dat/test_report.py`, `tests/frontend/mcp/test_lr.py`,
  `tests/frontend/mcp/test__worker.py`, and `tests/frontend/mcp/tools/test_report.py`.

#### Phase 4: Initial Divergent Format Declarations (Gated on Issue #191 / #211 Prerequisites)

##### 19. 14 Divergent `.isz` Optical Format Modules (Modify)

- **Type / Scope:** ROM format declarations (each class sets `libretro_derived_id` as mapped below and overrides `libretro_derived_id_first` to
  return `True`; see also item 20 for additional `gamecube.py` changes):

| File | Class | `libretro_derived_id` |
| :--- | :--- | :--- |
| `packages/frit-core/frit/core/formats/fallback/disc.py` | `GenericISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/bd.py` | `BDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/dvd.py` | `DVDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/sacd.py` | `SACDISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/umd.py` | `UMDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/nintendo/gamecube.py` | `GameCubeISZ` | `LibRetroGameCubeSerial` |
| `packages/frit-core/frit/core/formats/nintendo/wii.py` | `WiiISZ` | `LibRetroWiiSerial` (requires [Issue #211](https://github.com/Ferroin/frit/issues/211)) |
| `packages/frit-core/frit/core/formats/sega/dreamcast.py` | `MILCDISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/sega/mcd.py` | `MegaCDISZ` | `LibRetroMegaCDSerial` |
| `packages/frit-core/frit/core/formats/sega/saturn.py` | `SaturnISZ` | `LibRetroSaturnSerial` |
| `packages/frit-core/frit/core/formats/sony/ps1.py` | `PlayStationISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/sony/ps2.py` | `PlayStation2ISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/sony/psp.py` | `PSPISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/threedo/threedo.py` | `ThreeDOISZ` | `LibRetroSerial` |

##### 20. `packages/frit-core/frit/core/formats/nintendo/gamecube.py` (Modify)

- **Type / Scope:** GameCube `.gcz` and `.gcm` format declarations (see also item 19 for `GameCubeISZ`)
- **Proposed Changes:**
  - On `GameCubeGCZ`, set `libretro_derived_id=LibRetroGameCubeSerial` and override `libretro_derived_id_first` to return `True`.
  - On `GameCubeISO` (which handles both `.iso` and `.gcm`), set `libretro_derived_id=LibRetroGameCubeSerial` and override
    `libretro_derived_id_first` to return `True` when the inner filename suffix is `.gcm` and `False` otherwise.

##### 21. `packages/frit-core/frit/core/formats/lutro/lutro.py` (Modify)

- **Type / Scope:** Lutro `.love` / `.lutro` format declaration
- **Proposed Changes:**
  - On `Lutro`, set `libretro_derived_id=LutroLibRetroID` (keeping default `libretro_derived_id_first=False`).

##### 22. Test Suite Updates (Modify)

- **Core ROM & Cache:**
  - `tests/core/rom/test_base.py`: Test `_ROMMeta.libretro_derived_id` default `None` and `ROM.libretro_derived_id_first` default `False`.
  - `tests/core/rom/test_hash.py`: Test `IDENTIFIER_HASHES`, `HASH_SELECTORS`, `DEFAULT_HASHES`, `Hashes()` backwards compatibility, computation
    aliasing (`update()` called once on non-divergent formats, `known()` emits `'libretro_derived_id'`, `preload()` normalizes aliased entries,
    `__compute_full()` selection handling, independent selection in `Hashes.info`), and thread-safe concurrent access.
  - `tests/core/rom/test_cache.py`: Test `libretro_derived_id` persistence and playlist `min_hash_size` exemption.
  - Format tests under `tests/core/formats/` (specifically `tests/core/formats/nintendo/test_gamecube.py`,
    `tests/core/formats/nintendo/test_wii.py`, `tests/core/formats/lutro/test_lutro.py`, and representative `.isz` format test modules such as
    `tests/core/formats/sony/test_ps1.py`, `tests/core/formats/sony/test_ps2.py`, `tests/core/formats/sega/test_saturn.py`): Verify distinct
    `libretro_crc` vs `libretro_derived_id` values and `libretro_derived_id_first` behavior.
- **Core DAT Matching & Cache:**
  - `tests/core/dat/test_match.py`: Test `MatchKind` ordering, `DEFAULT_MIN_MATCH`, `DERIVED_IDENTIFIERS`, and `MatchSubject` helpers.
  - `tests/core/dat/test_base.py` & `tests/core/dat/test_collection.py`: Test single-DB and run-scoped two-pass `DatabaseCollection` matching
    (confirming a derived-first ROM matched in database 2 never computes `libretro_crc` when database 1 misses; confirming unmatched derived-first
    ROMs fall back to `libretro_crc` in Pass 2 only on `'libretro_crc'`-indexed databases; confirming Pass 2 merges into existing `(database, index)`
    matches by precedence without downgrading `EXACT`/`DERIVED`/`PARTIAL`/`IDENTIFIER`; confirming `minimum=MatchKind.IDENTIFIER` filtering and
    `'libretro_derived_id'` provenance).
  - `tests/core/dat/formats/test_frit_cache.py`: Test single-subject and batched `match_subjects()` two-stage prefetching (including `derived is
    None` as a Stage 1 miss) and `frit-dat-cache-v1` backwards compatibility.
- **Frontend Common, CLI, and MCP:**
  - `tests/frontend/_common/test_rom_info.py` & `tests/frontend/_common/test_rom_environment.py`: Verify cached `rom_info()` hits SQLite without
    reloading non-divergent ROMs, verify `libretro_derived_id` renders as an identifier, and verify `_REPORT_COMPATIBILITY == 6` invalidates rev-5
    records.
  - `tests/frontend/cli/rom/test_info.py`: Test human-readable suppression matrix (including case-insensitive and negated `--hashes` tokens like
    `all,-libretro_derived_id`, both `'Skipped'`, `--hashes -lr_crc`, JSON/YAML/shell, nested `hashes`) and `frit lr crc --derived`.
  - `tests/frontend/cli/rom/test_report.py` & `tests/frontend/cli/lr/test_commands.py`: Verify `libretro_derived_id` column order after
    `libretro_id`, matched-ROM summary count accuracy in `frit lr report`, and `DERIVED_IDENTIFIER` matches in `frit lr lookup`.
  - `tests/frontend/cli/dat/test_match.py` & `tests/frontend/cli/dat/test_report.py`: Verify default `--min-match DERIVED_IDENTIFIER` and explicit
    `--min-match IDENTIFIER` filtering.
  - `tests/frontend/mcp/test_lr.py`, `tests/frontend/mcp/test__worker.py`, `tests/frontend/mcp/tools/test_report.py`: Verify MCP
    `lr_crc(derived=True)`, `lr_lookup`, `lr_report` sorted CSV column inclusion, `rom_report` nested `rom.hashes`, and `dat_match` / `dat_report`
    default `min_match`.
- **Phase 4 Checkpoint:** Run the full test suite and all repository checks below.

### Verification Plan

- **Unit & Integration Tests:** Run `uv run --no-group pex-bootstrap pytest --cov` (`pex-bootstrap` is the standalone packaging dependency group
  excluded during development) in the `actual_lr_crc` worktree, and verify all new/changed tests pass inside the standard command sandbox (so no
  tests require the `sandbox_unsafe` pytest mark).
- **Test Coverage Requirement:** Target 100% statement and branch coverage on all modified modules (reporting any module below 90% per
  [AGENTS.md](../../AGENTS.md)).
- **Static Analysis, Linting & Compliance:** Run all Prek (the repository's pre-commit hook runner) checks (`ruff check`, `mypy`, `reuse lint`,
  `typos`, `uv lock --check`) and update copyright year headers on all modified files.
- **Cross-Platform Verification:** Push `actual_lr_crc` to `win-test` (the remote Windows test host) and run the test suite on Windows per
  [AGENTS.md](../../AGENTS.md), combining Linux and Windows coverage data before finalizing.

--------------------------------------------------------------------------------

Drafted with EGM.
