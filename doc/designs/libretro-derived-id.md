# Derived Libretro ROM Identifier (`libretro_derived_id`)

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-29

--------------------------------------------------------------------------------

## Overview

FRIT computes a `libretro_crc` identifier (`lr_crc`) for each ROM to match what RetroArch's database scanner produces for that file. Because
RetroArch's scanner selects its hashing method strictly from the file extension rather than the ROM's contents, formats whose extensions are not in
RetroArch's special-case table—such as UltraISO `.isz` optical images, GameCube and Wii `.gcz` and `.gcm` images, and Lutro `.love` archives—fall
back to a whole-file CRC32 instead of the platform's serial or track-based identifier.

This design introduces a companion identifier, `libretro_derived_id`, representing what RetroArch's scanner would compute if the ROM's contained data
were stored in a scanner-recognized format for that platform. It lets users and automated tools check whether a ROM would be recognized by libretro
without converting or renaming the file, and enables database matching to fall back to (or, for derived-first formats, prioritize)
`libretro_derived_id` at a lower confidence tier (`MatchKind.DERIVED_IDENTIFIER`).

## The Problem

RetroArch's database scanner dispatches by file extension alone. Many libretro cores load compressed or alternate-extension formats that RetroArch's
scanner does not recognize as serial- or track-hashed disc formats:

- 15 optical `.isz` formats (GameCube, Wii, PlayStation 1, PlayStation 2, PSP, Mega CD, Saturn, 3DO, MIL-CD, FM Towns, BD-Video, DVD-Video, SACD,
  UMD-Video, and generic optical discs) fall back to whole-file CRC32 in RetroArch instead of extracting the disc serial or track CRC.
- GameCube and Wii `.gcz` images (including NKit GCZ), and bare GameCube and Wii disc images with any extension other than `.iso` (such as `.gcm`),
  fall back to whole-file CRC32 instead of extracting the disc serial (`DL-DOL-XXXX-YYY|serial` for GameCube, `<disc ID>|serial` for Wii).
- GameCube `.tgc` and Wii `.nfs` images fall back to the CRC32 of the scanned file in the same way.
- Lutro `.love` archives fall back to whole-file CRC32 instead of the `.lutro` sentinel (`00000000|crc`).

Because `libretro_crc` intentionally reproduces RetroArch's exact scanner behavior, fixing those formats to match RetroArch means their
`libretro_crc` will be a whole-file CRC32 that does not match serial-keyed RetroArch Database (RDB) entries. Users who store games in `.isz`, `.gcz`,
`.gcm`, `.tgc`, `.nfs`, or `.love` otherwise have no way in FRIT to verify whether the contained ROM data would be recognized by libretro's databases
without first decompressing, converting, or renaming the files on disk.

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
- Cover the divergent formats (formats whose `libretro_derived_id` can differ from `libretro_crc`) identified in the libretro format audit: the 15
  `.isz` formats, GameCube and Wii `.gcz` (including NKit GCZ), GameCube and Wii bare images such as `.gcm`, GameCube `.tgc`, Wii `.nfs`, and
  Lutro `.love`.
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
- Adding derived IDs for every format that RetroArch identifies by the CRC32 of the scanned file (the remaining ones are listed under
  [Future Improvements](#future-improvements), and can opt in later through the same ROM class interface).
- Rebuilding the raw sectors of a whole disc to match databases made from raw dumps (see [Alternative
  J](#alternative-j-rebuild-the-raw-sectors-of-isz-images-to-match-raw-dumps)).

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
  - Formats of compressed or wrapped disc images that the scanner does not read inherit `UnscannedImageMixin` (`frit.core.rom.optical.base`), which
    returns `True`. The mixin must come before the disc class in the bases of a format.
  - `GameCubeISO` and `WiiISO`, which handle bare images with any extension, return `True` unless the name of the image ends with `.iso`. They use
    `is_iso_name()` from `frit.core.rom.optical.retroarch`, the same check that decides whether `libretro_crc` is the serial or a whole-file CRC32.
    This avoids reading 1.4–8.5 GB on `.gcm`, `.img`, and similar files while preserving direct `IDENTIFIER` matching on `.iso`.
- **Plugin API:** The two additions raise `PLUGIN_API_VERSION` from `1.4` to `1.5`.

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
  - When `libretro_derived_id` is `None` or the same class as `lr_crc`, `Hashes` stores both under one key, aliasing `'libretro_derived_id'` to
    `'libretro_crc'`: `DeferredHash` (on-demand metadata/stream hash) and `FullHash` (streaming whole-file hash) execute at most once.
  - `Hashes.info` evaluates hash selection independently for `'libretro_crc'` and `'libretro_derived_id'` (if `'libretro_derived_id'` is selected
    while `'libretro_crc'` is unselected, `'libretro_derived_id'` computes and returns its value while `'libretro_crc'` reports `'Skipped'`).
  - `Hashes.known()` emits `'libretro_derived_id'` alongside `'libretro_crc'` even when aliased (~35 bytes per cached ROM in the `WITHOUT ROWID`
    `hash` table). This preserves `frit.frontend._common.rom_info`'s zero-ROM-load cache fast path without leaking format-aliasing knowledge into
    `frit-frontend-common`.
- **ROM disk cache compatibility:** Increment `_REPORT_COMPATIBILITY` from `5` to `6` in `frit.frontend._common.rom_environment` per
  [AGENTS.md](../../AGENTS.md). Because `_REPORT_COMPATIBILITY` is hashed into both `selection_signature` and `content_signature`, all pre-existing
  ROM disk cache records (selections, hashes, and `rom_info` metadata) refresh automatically on upgrade with no SQLite schema change.

### 3. Divergent Format Declarations (`frit.core.formats.*`)

These declarations depend on the prerequisite `lr_crc` bug fixes under [Issue #191](https://github.com/Ferroin/frit/issues/191) (including
[Issue #211](https://github.com/Ferroin/frit/issues/211) for `WiiISZ`), so that `lr_crc` reflects RetroArch's whole-file CRC32 on these extensions.
All of them except Lutro are derived-first.

| Formats | `libretro_derived_id` | Derived-first |
| :--- | :--- | :--- |
| PS1, PS2, PSP, 3DO, FM Towns, BD-Video, DVD-Video, SACD, UMD-Video, and generic ISZ | `LibRetroSerial` | Yes |
| Mega CD ISZ | `LibRetroMegaCDSerial` | Yes |
| Saturn ISZ | `LibRetroSaturnSerial` | Yes |
| MIL-CD ISZ | `LibRetroDreamcastSerial` | Yes |
| GameCube ISZ, GCZ, NKit GCZ, and TGC | `LibRetroGameCubeSerial` | Yes |
| GameCube bare images (`GameCubeISO`) | `LibRetroGameCubeSerial` | Unless named `.iso` |
| Wii ISZ, GCZ, NKit GCZ, and NFS | `LibRetroWiiSerial` | Yes |
| Wii bare images (`WiiISO`) | `LibRetroWiiSerial` | Unless named `.iso` |
| Lutro `.love` (`Lutro`) | `LutroPackageLibRetroID` | No |

- **Wii:** `LibRetroWiiSerial` decodes only the first 0x440 bytes of the disc for bare, GCZ, NKit GCZ, and NFS images. This is all that RetroArch
  decodes of CISO images, and holds everything that it uses to identify a Wii disc.
- **TGC:** The derived ID is the serial of the GameCube disc held in the file.
- **Lutro:** `LutroPackageLibRetroID` is always `00000000|crc`, the ID of any file with the `.lutro` extension. The existing `lr_crc` class cannot be
  reused, because it selects the ID by the extension of the file.
- **MIL-CD:** `LibRetroDreamcastSerial` is used because `LibRetroSerial` does not give the ID that other MIL-CD formats have.
- **CD serials in ISZ images:** RetroArch finds the serials of PS1, Mega CD, Saturn, and Dreamcast discs only in full 2352-byte sectors, while ISZ
  images usually hold only the 2048 bytes of user data. ISZ loaders set `DiscSource.compressed`, for which
  `frit.core.rom.optical.retroarch.disc_serial()` scans the first 600,000 bytes as stored, and then again with the sync pattern and sector headers
  added. Error correction data is left out, since RetroArch only looks for text.
- **ISZ images without a serial (such as 3DO and FM Towns):** The derived ID is the CRC32 of the track as stored. If this is 2048-byte data, it does
  not match databases made from raw 2352-byte dumps.
- *(Non-divergent; unchanged)* **M3U playlists (`M3UPlaylist` / `PlaylistROM`):** Keep default `libretro_derived_id=None` (aliased to
  `LibRetroPlaylistCRC`).

### 4. Database Matching Engine (`frit.core.dat.*`)

```text
DatabaseCollection (multi-DB run, minimum <= DERIVED_IDENTIFIER)
  |
  +-- Pass 1 (run-wide primary pass, subjects from without_fallback()):
  |     - Derived-first subjects (.isz, .gcz, .gcm, etc.): probe the
  |       libretro ID index with libretro_derived_id across all databases
  |       (skip lr_crc)
  |     - Default-order subjects (.love, etc.): probe the libretro ID index
  |       with libretro_crc across all databases
  |
  +-- Pass 2 (run-wide secondary fallback, _match_fallback()):
        Only for subjects with ZERO primary-identifier hits across Pass 1:
        - Probe only databases that record libretro IDs with secondary ID
          (libretro_crc for derived-first; libretro_derived_id for default)
        - A database with a hit matches the subject in full again, and the
          result replaces that of the same database from Pass 1

Single-database ROMDatabase.match_subject() (ordinary subject):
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
  (`{'libretro_derived_id': 'libretro_crc'}`) from `frit.core.dat.match`, and look the derived ID up under the same recorded names as
  `libretro_crc` (`RECORDED_IDENTIFIERS`: `libretro_crc` and the RDB serial), while keeping `'libretro_derived_id'` in `IDENTIFIERS` so
  `MatchSubject.identifier()` applies `INVALID_IDENTIFIERS` filtering (which normalizes `''`, `'Not Supported'`, and `'Requires Encryption Key'` to
  `None`). This keeps `ROMDatabase`, `_MatchIndex`, and `frit-dat-cache-v1` format-agnostic with no DAT cache schema bump.
- **Precedence-ordered `MatchKind` resolution per entry:**
  1. Data match from view hashes (hashes computed over stored or derived byte views of the ROM's files): `EXACT`, `DERIVED`, or `PARTIAL`.
  2. Direct identifier or `serial` match: `IDENTIFIER`.
  3. Derived identifier match: `DERIVED_IDENTIFIER`.
  4. Name match: `NAME`.
  - Whole-ROM identifier matches create an `ItemMatch` with `view=None` (indicating a whole-ROM identifier match rather than a file-view byte hash)
    and record `'libretro_derived_id'` in `ItemMatch.matched` and `DatabaseMatch.identifiers` so callers know which identifier matched.
- **Identifier order (`MatchSubject.identifier_order()`):** For each direct identifier, this gives the identifiers to look for in its place, in
  order. It includes the derived one only if `minimum <= DERIVED_IDENTIFIER` and the format declares a distinct class, and puts it first if
  `ROM.libretro_derived_id_first` is `True`. Each identifier is only computed if the ones before it are not found.
- **Run-scoped two-pass fallback (`DatabaseCollection` + `ROMDatabase`):**
  - Whether a subject falls back is state of the `MatchSubject`, not a parameter of the matching methods (see
    [Alternative I](#alternative-i-pass-an-identifier_fallback-parameter-to-the-matching-methods)). `MatchSubject.without_fallback()` returns a copy
    that shares everything computed with the original, but whose `identifier_order()` gives only the first identifier. Direct single-database callers
    use ordinary subjects, which fall back immediately on zero primary hits in that database.
  - `DatabaseCollection.match_subject_filtered()` and `match_subjects_filtered()` coordinate fallback across the run as a whole:
    - **Pass 1:** Match all databases in the collection using `without_fallback()` subjects, probing only each subject's primary identifier
      (`libretro_derived_id` for derived-first subjects when `minimum <= DERIVED_IDENTIFIER`, `libretro_crc` for default-order subjects).
    - **Pass 2:** For subjects that received zero primary-identifier hits across all databases in Pass 1 (including derived-first subjects where
      `libretro_derived_id` is `None`), call `ROMDatabase._match_fallback()` with the original subjects. It returns `None` for databases that do not
      record libretro IDs (such as Redump, No-Intro, or MAME DATs, for which the secondary identifier is not computed) or that have no secondary hit.
      Otherwise, it returns all matches of the subject in that database, which replace those from Pass 1. As this is an ordinary match of the
      database, stronger matches are never downgraded.
  - The entry filter of a collection is applied after matching. A primary identifier found only in an entry that the filter rejects still counts as
    found.
- **Batched `DATCache` prefetching (`frit.core.dat.formats.frit_cache`):**
  - `_MatchIndex.hash_keys()` gives the view hashes and primary identifiers, and `_MatchIndex.fallback_keys()` gives the secondary identifiers of
    subjects without a primary hit. Both take `minimum`.
  - `_SQLiteIndex.prefetch()` looks up view hashes and primary identifiers first, and then calls `prefetch_fallback()` for the secondary identifiers
    of only the subjects whose *primary-identifier* lookup returned zero hits, including those without a derived ID. For `without_fallback()`
    subjects there are none, so only the first stage runs.
  - `DATCache._match_fallback()` prefetches the secondary identifiers in a single batch, and matches the subjects that have a hit using the same open
    index, so nothing is looked up twice.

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
  - Expensive disc formats use `libretro_derived_id_first=True`, avoiding multi-gigabyte raw-file CRC32 scans during libretro database matching
    whenever the derived ID matches. Reading a serial takes at most the first 600,000 bytes of the disc. ISZ images without a serial are still read
    completely for the CRC32 of their track.
  - Batched `DATCache.match_subjects()` preserves batched SQLite queries via two-stage prefetching without degrading to per-ROM queries.
- **Concurrency & Thread Safety:**
  - All aliased reads and writes in `Hashes` occur under `Hashes`'s re-entrant lock, preserving free-threaded Python safety per
    [AGENTS.md](../../AGENTS.md).
  - `MatchSubject.identifier()` continues to cache identifier values under its lock.
- **Rollout, Migration & Rollback:**
  - Matching method signatures are unchanged, so existing plugins with their own `ROMDatabase` subclasses keep working.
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
  - *Serials in 2048-byte ISZ images:* Adding the sector framing relies on RetroArch only looking for text in the scanned data. If its scanner
    changes, `disc_serial()` has to be updated with it.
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

### Alternative I: Pass an `identifier_fallback` Parameter to the Matching Methods

- **Pros:** Makes the two passes of a `DatabaseCollection` explicit in the signatures of `match_subject()` and `match_subjects()`.
- **Cons:** DAT format plugins can override these methods, and would fail with a `TypeError` when a collection passes a parameter that they do not
  know.
- **Reason for Rejection:** Keeping the state in the `MatchSubject` (`without_fallback()`) has the same effect with unchanged signatures.

### Alternative J: Rebuild the Raw Sectors of ISZ Images to Match Raw Dumps

- **Pros:** The CRC32 of discs without a serial, such as 3DO, could match databases made from raw 2352-byte dumps.
- **Cons:** Needs error correction data to be computed for every sector of the disc, which takes about 2 minutes per 600 MB.
- **Reason for Rejection:** The cost is out of proportion for an identifier that is computed by default. Only the start of the disc is framed, to
  find serials.

--------------------------------------------------------------------------------

## Additional Resources

- [Issue #190](https://github.com/Ferroin/frit/issues/190): Add ROM property for 'actual' `lr_crc` value for the contained data.
- [Issue #191](https://github.com/Ferroin/frit/issues/191): `lr_crc` inconsistencies with the libretro scanner code (prerequisite tracking issue).
- [Issue #211](https://github.com/Ferroin/frit/issues/211): `LibRetroWiiSerial` reads `rom['raw']` instead of `rom['data']` for `WiiISZ`.
- [rom.md](rom.md): ROM loading, hashing, and report architecture.
- [dat.md](dat.md): DAT parsing and ROM database matching architecture.
- [disk-cache.md](disk-cache.md): ROM disk cache and `_REPORT_COMPATIBILITY` invalidation design.

## Future Improvements

- **Additional formats:** These formats are still identified only by the CRC32 of the scanned file. They can declare `libretro_derived_id` (and
  override `libretro_derived_id_first` when appropriate) with no further changes to core hashing, caching, or matching:
  - Discs with a descriptor that RetroArch does not read: CCD, CDI, MDS, NRG, and TOC. This needs a decision on which track identifies the disc.
  - Compressed or wrapped images: PSP and PS2 CSO and ZSO, PS1 CBN and ECM, PS2 BDV2, and Xbox CCI.
  - Bare images of platforms other than GameCube and Wii that do not have the `.iso` extension, such as `.bin` and `.img`.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

The work is partitioned into four incremental phases. Each phase leaves the repository buildable and passes its targeted test checkpoint before the
next phase begins. Phase 4 also covers the formats that were added after the initial audit. It is explicitly gated on the prerequisite `lr_crc` bug
fixes under [Issue #191](https://github.com/Ferroin/frit/issues/191) (including [Issue #211](https://github.com/Ferroin/frit/issues/211)) landing
first.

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
  - Raise `PLUGIN_API_VERSION` in `packages/frit-core/frit/core/plugin.py` from `(1, 4)` to `(1, 5)`.

##### 2. `packages/frit-core/frit/core/rom/hash.py` (Modify)

- **Type / Scope:** Hash registry and `Hashes` container
- **Proposed Changes:**
  - Export `IDENTIFIER_HASHES: Final = frozenset({'retroachievements_hash', 'libretro_crc', 'libretro_derived_id'})`.
  - Add `'libretro_derived_id': 'libretro_derived_id'` to `HASH_SELECTORS` and append `'libretro_derived_id'` to `DEFAULT_HASHES`.
  - Update `Hashes.__init__` signature to `(self: Self, rom: ROM, ra_hash: type[ROMHash], lr_crc: type[ROMHash],
    libretro_derived_id: type[ROMHash] | None = None)` and store `self.__aliased_derived = libretro_derived_id is None or libretro_derived_id is
    lr_crc`.
  - Update `Hashes.__getitem__` `@overload` to include `'libretro_derived_id'` in the `Literal[...]` returning `str`.
  - Implement computation aliasing under `self.__lock`, with a private helper that maps `'libretro_derived_id'` to the key `'libretro_crc'` when
    `self.__aliased_derived` is `True`:
    - `__getitem__()`, `preload()`, and the selection in `__compute_full()` map their keys with it.
    - `__compute_full()` skips registering a duplicate `FullHash` for `'libretro_derived_id'` when aliased.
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
  - Add `MatchSubject.identifier_order(name, minimum)` and `MatchSubject.without_fallback()`, as described in the Technical Plan.
  - Add `MatchSubject.prefer_derived_identifier(name)` (checking `self.__rom.libretro_derived_id_first` for `'libretro_derived_id'`) and
    `MatchSubject.has_distinct_derived_identifier(name)` (checking `META.libretro_derived_id is not None and META.libretro_derived_id is not
    META.lr_crc`).

##### 5. `packages/frit-core/frit/core/dat/base.py` (Modify)

- **Type / Scope:** Generic `ROMDatabase` and `_MatchIndex` matching
- **Proposed Changes:**
  - Update `ROMDatabase.match_subject()` and `match_subjects()` default `minimum` to `DEFAULT_MIN_MATCH`, and add the internal method
    `_match_fallback()` for `DatabaseCollection` Pass 2.
  - Replace `_MatchIndex.hash_keys()`'s unconditional `IDENTIFIERS` loop with `minimum`-aware `hash_keys()`, `fallback_keys()`, and `identified()`,
    and update `_MatchIndex.candidates(subject, minimum)` to short-circuit on primary-identifier hits without computing the secondary one.
  - Update `ROMDatabase._match_entries()` to use `_MatchIndex.identified()` and `DERIVED_IDENTIFIERS`, resolve `MatchKind` by highest precedence
    without downgrading (`EXACT > DERIVED > PARTIAL > IDENTIFIER > DERIVED_IDENTIFIER > NAME`), record `'libretro_derived_id'` in `ItemMatch.matched`
    and `DatabaseMatch.identifiers`, and emit a `DEBUG` log for each ROM found by a derived identifier, saying whether it was looked for first.

##### 6. `packages/frit-core/frit/core/dat/formats/frit_cache.py` (Modify)

- **Type / Scope:** SQLite-backed `DATCache` and `_SQLiteIndex`
- **Proposed Changes:**
  - Update `DATCache.match_subject()` and `match_subjects()` default `minimum` to `DEFAULT_MIN_MATCH`, and override `_match_fallback()` to look up
    only the secondary identifier keys in a batch, and match the subjects with a hit using the same open index.
  - Update `_SQLiteIndex.prefetch(subjects, minimum)` to look up view hashes and primary identifiers, and then the secondary identifiers with
    `prefetch_fallback()` for subjects with zero *primary-identifier* hits.
  - Keep `_match_summary()` and `frit-dat-cache-v1` schema unchanged.

##### 7. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Type / Scope:** `DatabaseCollection` matcher defaults and run-scoped two-pass fallback
- **Proposed Changes:**
  - Update `match_subject()`, `match_subjects()`, `match_subject_filtered()`, and `match_subjects_filtered()` default `minimum` to
    `DEFAULT_MIN_MATCH`.
  - In `match_subject_filtered()` and `match_subjects_filtered()`, run Pass 1 across all databases with subjects from `without_fallback()`, track
    which subjects received a primary-identifier hit across the collection, and run Pass 2 (`_match_fallback()`) only for the other subjects. Its
    results replace those of the same database from Pass 1.
- **Phase 2 Checkpoint:** Run `tests/core/dat/test_match.py`, `tests/core/dat/test_base.py`, `tests/core/dat/test_collection.py`, and
  `tests/core/dat/formats/test_frit_cache.py`.
- `packages/frit-core/frit/core/dat/formats/ra_json.py` and `packages/frit-core/frit/core/dat/retroachievements/database.py` also change their
  default `minimum` to `DEFAULT_MIN_MATCH`.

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
  - Update `database_match()` default `min_match` from `'IDENTIFIER'` to `'DERIVED_IDENTIFIER'`.

##### 16. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` (Modify)

- **Type / Scope:** MCP `rom_info` and `lr_crc` tools
- **Proposed Changes:**
  - Add `derived: bool = False` parameter to `lr_crc()`, forwarding it to `_worker.lr_crc()`, and update MCP tool descriptions.
  - Update `rom_info()` tool docstring for `hashes` to list `libretro_derived_id`.

##### 17. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/dat.py`, `packages/frit-frontend-mcp/frit/frontend/mcp/tools/report.py` (Modify)

- **Type / Scope:** MCP `dat_match`, `dat_report`, and `lr_report` tools
- **Proposed Changes:**
  - Update `dat_match()` and `dat_report()` default `min_match` to `'DERIVED_IDENTIFIER'` and document `DERIVED_IDENTIFIER` in their tool docstrings.
  - In `lr_report()`, add `'libretro_derived_id': subject.identifier('libretro_derived_id')` to the row dictionary (preserving existing sorted CSV
    column order) and update its tool docstring.

##### 18. `doc/DEVELOPERS.md`, `doc/PLUGIN_DEVELOPMENT.md`, `doc/user/CONFIG.md`, `doc/user/cli/README.md`, `doc/user/mcp/README.md` (Modify)

- **Type / Scope:** Developer and user documentation
- **Proposed Changes:**
  - `doc/DEVELOPERS.md`: Document `DEFAULT_MIN_MATCH` and how to leave out `DERIVED_IDENTIFIER` matches.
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

#### Phase 4: Divergent Format Declarations (Gated on Issue #191 / #211 Prerequisites)

##### 19. 15 Divergent `.isz` Optical Format Modules (Modify)

- **Type / Scope:** ROM format declarations (each class sets `libretro_derived_id` as mapped below and inherits `UnscannedImageMixin`;
  see also item 20 for additional `gamecube.py` and `wii.py` changes):

| File | Class | `libretro_derived_id` |
| :--- | :--- | :--- |
| `packages/frit-core/frit/core/formats/fallback/disc.py` | `GenericISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/fujitsu/fmtowns.py` | `FMTownsISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/bd.py` | `BDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/dvd.py` | `DVDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/sacd.py` | `SACDISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/media/umd.py` | `UMDVideoISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/nintendo/gamecube.py` | `GameCubeISZ` | `LibRetroGameCubeSerial` |
| `packages/frit-core/frit/core/formats/nintendo/wii.py` | `WiiISZ` | `LibRetroWiiSerial` (requires [Issue #211](https://github.com/Ferroin/frit/issues/211)) |
| `packages/frit-core/frit/core/formats/sega/dreamcast.py` | `MILCDISZ` | `LibRetroDreamcastSerial` |
| `packages/frit-core/frit/core/formats/sega/mcd.py` | `MegaCDISZ` | `LibRetroMegaCDSerial` |
| `packages/frit-core/frit/core/formats/sega/saturn.py` | `SaturnISZ` | `LibRetroSaturnSerial` |
| `packages/frit-core/frit/core/formats/sony/ps1.py` | `PlayStationISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/sony/ps2.py` | `PlayStation2ISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/sony/psp.py` | `PSPISZ` | `LibRetroSerial` |
| `packages/frit-core/frit/core/formats/threedo/threedo.py` | `ThreeDOISZ` | `LibRetroSerial` |

- **Supporting Changes in `packages/frit-core/frit/core/rom/optical/`:**
  - `base.py`: Add `UnscannedImageMixin`, and `DiscSource.compressed` (default `False`).
  - `isz.py`: Set `compressed=True` on the loaded `DiscSource`.
  - `retroarch.py`: Return the serial and track of compressed images from `disc_serial()` and `disc_crc_data()`, adding the sector framing described
    in the Technical Plan if no serial is found in the data as stored. Add `is_iso_name()`, and use it in `LibRetroBareImage`.

##### 20. `packages/frit-core/frit/core/formats/nintendo/gamecube.py`, `packages/frit-core/frit/core/formats/nintendo/wii.py` (Modify)

- **Type / Scope:** GameCube and Wii format declarations (see also item 19 for `GameCubeISZ` and `WiiISZ`)
- **Proposed Changes:**
  - On `GameCubeGCZ`, `GameCubeNKitGCZ`, and `GameCubeTGC`, set `libretro_derived_id=LibRetroGameCubeSerial` and inherit `UnscannedImageMixin`.
  - On `WiiGCZ`, `WiiNKitGCZ`, and `WiiNFS`, set `libretro_derived_id=LibRetroWiiSerial` and inherit `UnscannedImageMixin`.
  - On `GameCubeISO` and `WiiISO` (which handle bare images with any extension), set the same class for their platform and override
    `libretro_derived_id_first` to return `not is_iso_name(...)` for the name of the image.
  - Update `LibRetroWiiSerial` to read the start of the decoded disc for bare, GCZ, NKit GCZ, and NFS images.

##### 21. `packages/frit-core/frit/core/formats/lutro/lutro.py` (Modify)

- **Type / Scope:** Lutro `.love` / `.lutro` format declaration
- **Proposed Changes:**
  - Add `LutroPackageLibRetroID`, which is always `00000000|crc`, and set `libretro_derived_id=LutroPackageLibRetroID` on `Lutro` (keeping default
    `libretro_derived_id_first=False`).

##### 22. Test Suite Updates (Modify)

- **Core ROM & Cache:**
  - `tests/core/rom/test_base.py`: Test `_ROMMeta.libretro_derived_id` default `None` and `ROM.libretro_derived_id_first` default `False`.
  - `tests/core/rom/test_hash.py`: Test `IDENTIFIER_HASHES`, `HASH_SELECTORS`, `DEFAULT_HASHES`, `Hashes()` backwards compatibility, computation
    aliasing (`update()` called once on non-divergent formats, `known()` emits `'libretro_derived_id'`, `preload()` normalizes aliased entries,
    `__compute_full()` selection handling, independent selection in `Hashes.info`), and thread-safe concurrent access.
  - `tests/core/rom/test_cache.py`: Test `libretro_derived_id` persistence and playlist `min_hash_size` exemption.
  - Format tests under `tests/core/formats/` (specifically `tests/core/formats/nintendo/test_gamecube.py`, `tests/core/formats/nintendo/test_wii.py`,
    `tests/core/formats/lutro/test_lutro.py`, and representative `.isz` format test modules such as `tests/core/formats/sony/test_ps1.py`,
    `tests/core/formats/sony/test_ps2.py`, `tests/core/formats/sega/test_saturn.py`), and `tests/core/formats/nintendo/test_tgc_nkit.py`: Verify
    distinct `libretro_crc` vs `libretro_derived_id` values and `libretro_derived_id_first` behavior.
- **Core DAT Matching & Cache:**
  - `tests/core/dat/test_match.py`: Test `MatchKind` ordering, `DEFAULT_MIN_MATCH`, `DERIVED_IDENTIFIERS`, and `MatchSubject` helpers.
  - `tests/core/dat/test_base.py` & `tests/core/dat/test_collection.py`: Test single-DB and run-scoped two-pass `DatabaseCollection` matching
    (confirming a derived-first ROM matched in database 2 never computes `libretro_crc` when database 1 misses; confirming unmatched derived-first
    ROMs fall back to `libretro_crc` in Pass 2 only on `'libretro_crc'`-indexed databases; confirming Pass 2 keeps the matches
    found by data without downgrading `EXACT`/`DERIVED`/`PARTIAL`/`IDENTIFIER`; confirming `minimum=MatchKind.IDENTIFIER` filtering and
    `'libretro_derived_id'` provenance).
  - The same tests also run against `DATCache` instances, covering batched two-stage prefetching (including a derived ID of `None` as a primary miss)
    and that a fallback hit opens the index only once and repeats no lookup.
  - `tests/core/dat/formats/test_libretro_rdb.py`: Test matching derived IDs against the serials of an RDB.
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
  excluded during development) in the `libretro-derived-id` worktree, and verify all new/changed tests pass inside the standard command sandbox (so
  no tests require the `sandbox_unsafe` pytest mark).
- **Test Coverage Requirement:** Target 100% statement and branch coverage on all modified modules (reporting any module below 90% per
  [AGENTS.md](../../AGENTS.md)).
- **Static Analysis, Linting & Compliance:** Run all Prek (the repository's pre-commit hook runner) checks (`ruff check`, `mypy`, `reuse lint`,
  `typos`, `uv lock --check`) and update copyright year headers on all modified files.
- **Cross-Platform Verification:** Push `libretro-derived-id` to `win-test` (the remote Windows test host) and run the test suite on Windows per
  [AGENTS.md](../../AGENTS.md), combining Linux and Windows coverage data before finalizing.

--------------------------------------------------------------------------------

Drafted with EGM.
