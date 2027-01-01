# Unify Headered ROM Matching and Handling

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2027-01-01

--------------------------------------------------------------------------------

## Overview

FRIT supports ROM formats that wrap raw ROM data in a copier or emulator header
(such as SNES SMC/SWC, NES iNES/NES 2.0, Atari 7800 A78, and Atari Lynx LNX).
When matching ROMs against DAT files that only list unheadered dumps, FRIT
currently behaves inconsistently: most DAT-matching commands match headered
ROMs through their `HEADER_REMOVED` view, `manage` rejects those matches with
`SkipReason.HEADER`, and no interface provides a way to opt out of
header-stripped matching.

This design unifies headered-to-unheadered ROM matching across `frit.core.dat`,
`frit.frontend._common`, `frit.frontend.cli`, and `frit.frontend.mcp`
([Ferroin/frit#180](https://github.com/Ferroin/frit/issues/180)). Headered ROMs
will match unheadered DAT entries by default only as a collection-wide fallback
when no intact data match exists, exact unheadered copies will always take
precedence over headered copies, all DAT-matching interfaces will expose a
dedicated match-time opt-out, and `manage` will replace its `SkipReason.HEADER`
rejection with a ternary write-behavior option (`always`, `never`, `safe`;
default `safe`).

## The Problem

1. **Inconsistent behavior across commands:** Commands such as `dat match`,
   `dat report`, `dat fixdat`, `lr lookup`, and `lr report` (the Libretro
   database lookup/report commands) match headered ROMs against unheadered DAT
   entries, whereas `manage` refuses them with `SkipReason.HEADER`. A user can
   see a ROM reported as present in `dat fixdat` or `dat report`, then watch
   `manage` skip the same file.
2. **Eager header-stripped matching causes unnecessary work and ambiguous
   matches:** Because `HEADER_REMOVED` views are currently included directly in
   `MatchSubject.views`, FRIT hashes header-stripped views even when a headered
   ROM already matches an intact headered DAT entry, and can match both a
   headered DAT and an unheadered DAT in the same pass.
3. **No opt-out for exact matching:** Users who want strict matching against
   stored bytes cannot disable header-stripped matching without affecting
   unrelated matching behavior.
4. **No safe write policy for headered ROMs in `manage`:** Stripping a
   redundant copier header (such as SNES SMC) produces a valid unheadered ROM
   that matches the DAT, whereas stripping an emulator header that carries
   required hardware metadata (such as NES iNES/NES 2.0, Atari 7800 A78, or
   Atari Lynx LNX) produces a file that emulators cannot boot without an
   external header database. `manage` needs a way to strip redundant headers by
   default while keeping required hardware-metadata headers intact.

## Goals

- Make headered-to-unheadered matching the default across `frit.core.dat`,
  `frit.frontend._common`, `frit.frontend.cli`, and `frit.frontend.mcp`.
- Match headered ROMs against unheadered DAT entries only as a fallback when
  no intact data match (`EXACT` or `PARTIAL`) exists across the full
  `DatabaseCollection`, pre-filtered per DAT by whether the unheadered size
  exists in that DAT (bypassed for DATs with sizeless non-disk ROM items).
- Ensure an exact unheadered copy always wins over a headered copy of the same
  ROM whenever both are present.
- Expose a dedicated match-time opt-out across all DAT-matching interfaces,
  independent of trimmed ROM detection and other derived views.
- Replace `SkipReason.HEADER` rejection in `manage` with a ternary
  write-behavior option (`always`, `never`, `safe`; default `safe`), writing
  headered files as-is whenever stripping is not performed.
- Model whether a ROM format's header carries required hardware metadata in
  `frit.core.rom` with a fail-safe default (`header_required = True`) so
  frontends do not hardcode format IDs.
- Report header-stripped and header-kept file counts in `ManageSummary` and
  headered-only counts in `DatResult` (mirroring trimmed ROM counters).

## Non-Goals

- Adding a match-time opt-out for trimmed ROM detection, autopatching, disc
  extraction, or other `ViewDerivation` kinds.
- Adding `frit.config` configuration keys for `match_headered` or
  `strip_headers` (mirroring `--untrim/--no-untrim`, these are per-invocation
  CLI/MCP options).
- Synthesizing or adding headers to unheadered ROMs (for example, generating
  an iNES header for a headerless NES ROM).
- Changing how `dat generate` emits headered vs. canonical DAT entries.

## Critical User Journeys (CUJs)

### CUJ 1: Organizing a mixed collection with `manage` under default settings (`safe`)

- **Given:** A source directory containing a headered SNES `.smc` ROM
  (redundant copier header), a headered NES `.nes` ROM (iNES header with
  required mapper metadata), and an unheadered DAT collection.
- **When:** The user runs `frit manage` with default options
  (`match_headered=True`, `strip_headers=safe`).
- **Then:** Both ROMs match their unheadered DAT entries. The SNES ROM has its
  copier header stripped and is written as unheadered bytes matching the DAT.
  The NES ROM keeps its iNES header and is written as-is. `ManageSummary`
  reports 1 header-stripped file and 1 header-kept file.

### CUJ 2: Collection with both headered and headerless DATs

- **Given:** A `DatabaseCollection` containing both a headered DAT (e.g.,
  No-Intro NES Headered) and a headerless DAT (e.g., No-Intro NES Headerless),
  and a headered NES ROM that matches an entry in the headered DAT.
- **When:** The user runs any DAT-matching command (`dat match`, `dat report`,
  `dat fixdat`, `lr lookup`, `lr report`, or `manage`).
- **Then:** The ROM matches the headered DAT intact (`EXACT`), and
  collection-wide fallback suppresses `HEADER_REMOVED` matching against the
  headerless DAT.

### CUJ 3: Both unheadered and headered copies present in the same scan

- **Given:** A source directory containing both an exact unheadered copy and a
  headered copy of the same ROM, matched against an unheadered DAT.
- **When:** The user runs `manage` or `dat fixdat`.
- **Then:** The exact unheadered copy wins and is selected; the headered copy
  is treated as a duplicate.

### CUJ 4: Opting out of headered matching

- **Given:** A headered ROM and an unheadered DAT.
- **When:** The user runs `dat match`, `dat report`, `dat fixdat`, `lr lookup`,
  `lr report`, or `manage` with the match-time opt-out enabled.
- **Then:** The headered ROM does not match the unheadered DAT entry (and is
  reported as unmatched in `manage` / missing in `fixdat`), while trimmed ROM
  detection and other derived-view matching continue to function normally.

## Technical Plan (Architecture)

### 1. Header Classification (`frit.core.rom`)

`_ROMMeta` (inherited by `_FlatROMMeta` and `_HeaderROMMeta`) will declare
`header_required: bool = True` (fail-safe default: unknown or third-party plugin
formats emitting `ViewDerivation.HEADER_REMOVED` are preserved intact under
`strip_headers=safe` unless they explicitly opt in as redundant). `ROMView` will
also carry `header_required: bool = True`, populated from `self.META.header_required`
in `FlatROM._headerless_view()` and custom `HEADER_REMOVED` view constructors,
so `selection.py` reads the property directly from the matched view without
hardcoding format IDs.

- **Redundant copier headers (`header_required = False`, stripped under
  `safe`):** SNES (`snes.py`), Satellaview (`satellaview.py`), Sufami Turbo
  (`sufami_turbo.py`), PC Engine (`pce.py`), Nintendo DS (`ds.py`), Atari ST
  (`st.py`), Famicom Disk System (`fds.py`), and Game Boy copier-headered ROMs
  (`gameboy.py`).
- **Required hardware-metadata headers (`header_required = True`, default,
  kept under `safe`):** NES (`nes.py`), Atari 7800 (`a7800.py`), Atari Lynx
  (`lynx.py`), Atari 5200 (`a5200.py`), Atari 8-bit (`a8bit.py`), Elektor TVGC
  (`tvgc.py`), IBM PCjr (`pcjr.py` — note: `PCjrCartridge` keeps its existing
  `canonical_extension='.bin'` for `dat generate --form canonical`, while
  `header_required=True` prevents `manage --strip-headers safe` from stripping
  the `JRCHeader` load segment), and Amstrad GX4000 (`gx4000.py`, `GX4000CPR`).

### 2. Collection-Wide Fallback Matching with Per-DAT Size Pre-Filtering (`frit.core.dat`)

In `frit.core.dat.match`, `MatchKind` is ordered from weakest to strongest:
`NAME < DERIVED_IDENTIFIER < IDENTIFIER < PARTIAL < DERIVED < EXACT`. Today,
`MatchSubject.views` includes `ViewDerivation.HEADER_REMOVED` views eagerly
alongside `STORED` views. This design splits them on `MatchSubject`:

```text
MatchSubject(rom, hashes, match_headered=True)
  ├── primary views: all rom.match_views WITHOUT ViewDerivation.HEADER_REMOVED
  └── headerless views: rom.match_views WITH ViewDerivation.HEADER_REMOVED
      (empty when match_headered=False)

DatabaseCollection.__match(subjects, minimum):
  1. Primary pass (all databases): match primary views (intact STORED / non-header-removed views)
  2. Identifier fallback pass (all databases): existing _match_fallback()
  3. Header-stripped fallback pass (when minimum <= MatchKind.DERIVED):
       - Collection-wide filter: keep only subjects with headerless views AND
         NO match >= MatchKind.PARTIAL in ANY database
       - Per-DAT pre-filter: for each database, match only subjects whose
         headerless view size exists in that database's size index (bypassed
         if the database contains any sizeless non-disk ROM item)
       - Merge resulting DERIVED matches into found[i][position]
  4. Trimmed-ROM fallback pass: existing __match_untrimmed()
```

Key properties of this pipeline:

- **Zero wasted hashing:** Header-stripped views are never hashed when
  `match_headered=False`, when the ROM already matched intact in any DAT, or
  when no DAT contains an entry of the unheadered size.
- **Single orchestration point:** Mirroring `doc/designs/trim-detection.md`,
  fallback orchestration lives strictly in `DatabaseCollection.__match()` (not
  duplicated in `ROMDatabase.match_subject()`).
- **Opt-out isolation:** `match_headered: bool = True` on `MatchSubject`
  controls only step 3. Trimmed ROM detection (step 4), autopatching, and disc
  extraction remain unaffected.

### 3. Precedence, Selection, and Ternary Write Behavior (`frit.frontend._common`)

In `frit.core.rom`, a ROM exposes named byte streams called *parts* (`raw` for
stored bytes, `patched` for softpatched bytes with header, and `data` for
headerless bytes — which in `HeaderROM` already reflects applied patches when
softpatched). In `selection.py`, `SelectedFile.digests` holds the expected
hashes of the bytes to be written; when `digests` is empty, `--overwrite mismatch`
(which overwrites an existing target file if its size or hash differs) falls
back to comparing file size and actual bytes rather than assuming the DAT's
unheadered hashes.

- **Selection (`selection.py`):**
  - Add `ViewDerivation.HEADER_REMOVED` to `ACCEPTED_DERIVATIONS`, and
    remove private `SkipReason.HEADER` (now unreachable). Keep public
    `UnusedReason.HEADER` in `frit.core.dat.assembly` so external callers of
    `GameAssembler` that omit `HEADER_REMOVED` from `accepted_derivations`
    are not broken.
  - Add `HeaderStripMode(StrEnum)` (`ALWAYS = 'always'`, `NEVER = 'never'`,
    `SAFE = 'safe'`) and `HeaderResult(StrEnum)` (`STRIPPED = 'stripped'`,
    `KEPT = 'kept'`), mirroring `TrimResult`.
  - Rank candidate sources *before* deciding output bytes: `STORED` (without
    `HEADER_REMOVED`) strictly beats `HEADER_REMOVED`, so an exact
    unheadered copy always wins over a headered copy regardless of
    `strip_headers`.
- **`manage` Write-Behavior Matrix:**

| Mode / Header | `header_result` | Selected Part | `size` & `digests` | `--container` whole-archive copy | `--convert` input | Output filename |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `always`, or `safe` + `header_required=False` | `STRIPPED` | `data` (headerless; already includes patches if `PATCHED`) | DAT `size` & `digests` | Disqualified (must extract & strip header) | Stripped `data` stream | DAT item name |
| `never`, or `safe` + `header_required=True` | `KEPT` | `None` / `raw` (or `patched` if `PATCHED`) | Headered `size`, empty `digests` (mirroring `TrimResult.KEPT`) | Allowed if archive member is unpatched | Stored/patched headered stream | DAT item name (caveat: extension follows DAT) |

- **Planning, Writing, and Summaries (`plan.py`, `write.py`, `fixdat.py`, `assembly.py`):**
  - Propagate `header_result: HeaderResult | None = None` on `SelectedFile`,
    `PlannedOutput`, and `PlannedConversion`.
  - Kept headered files (`part=None`) can use `Reflink` / copy as-is;
    stripped files (`part='data'`) stream the headerless bytes.
  - Add `files_header_stripped: int = 0` and `files_header_kept: int = 0` to
    `ManageSummary` (mirroring `files_untrimmed` and `files_kept_trimmed`).
  - Add `headered_only: tuple[int, ...] = ()` to `EntryCoverage` in
    `assembly.py` and `files_headered: int = 0` to `DatResult` in
    `fixdat.py` (mirroring `trimmed_only` and `files_trimmed`).
- **Cache safety:** `ROMDiskCache` and `preload_written_roms` key cached
  hashes per view/part, so disabling `match_headered` never returns
  `HEADER_REMOVED` matches, and writing a kept headered file preloads its
  actual stored hashes.

### 4. Frontend Interfaces (`CLI & MCP`)

- **Match-time opt-out (`--match-headered/--no-match-headered`, default
  `True`; MCP `match_headered: bool = True`):** Exposed on every DAT-matching
  command and tool:
  - CLI: `dat match`, `dat report`, `dat fixdat`, `manage`, `lr lookup`,
    `lr report`.
  - MCP: `dat_match`, `dat_report`, `dat_fixdat`, `manage`, `lookup`,
    `report` (and `_worker.py` handlers).
- **Write-time option (`--strip-headers {always,never,safe}`, default `safe`;
  MCP `strip_headers: Literal['always', 'never', 'safe'] = 'safe'`):** Exposed
  on `manage` (CLI and MCP) and `ManageOptions` (`_common`).

## Alternatives Considered

### Alternative A: Single `manage`-only option without a match-time opt-out

- **Pros:** Smaller API surface; mirrors how trimmed ROMs currently only
  expose `--untrim/--no-untrim` on `manage`.
- **Cons:** Leaves `dat match`, `dat report`, `dat fixdat`, `lr lookup`,
  `lr report`, and `frit.core.dat` with no way to require exact intact
  matches.
- **Reason for Rejection:** Issue #180 requires a way to opt out of
  headered-to-unheadered matching across all DAT-matching interfaces, not only
  `manage`.

### Alternative B: Skip headered files in `manage` when `safe` or `never` does not strip the header

- **Pros:** Every file written by `manage` strictly matches the DAT entry's
  byte size and hash.
- **Cons:** Prevents users from organizing headered NES, Atari 7800, or Atari
  Lynx collections against headerless No-Intro DATs without stripping required
  hardware metadata and breaking emulator bootability.
- **Reason for Rejection:** When a headered file is not stripped, `manage`
  should write it as-is (mirroring `--no-untrim` for trimmed ROMs) so users
  can still organize headered collections against headerless DATs.

### Alternative C: Tie headered matching to a generic "exact stored bytes only" switch

- **Pros:** Single boolean flag controlling all `DERIVED` views
  (`HEADER_REMOVED`, `PADDING_RESTORED`, `PATCHED`, `EXTRACTED`).
- **Cons:** Prevents users from disabling header-stripped matching while
  keeping trimmed ROM detection, autopatching, or disc extraction enabled.
- **Reason for Rejection:** Disabling headered matching must be its own
  override, independent of trimmed ROM detection and other derived views.

### Alternative D: Per-database fallback suppression (mirroring `__match_untrimmed`)

- **Pros:** Reuses the exact per-database loop structure of
  `DatabaseCollection.__match_untrimmed()`.
- **Cons:** Most release groups distribute separate DATs for headered and
  headerless ROMs. With per-database suppression, a headered ROM that already
  matched the headered DAT intact would still fall back and match the
  headerless DAT.
- **Reason for Rejection:** Fallback suppression must apply across the full
  `DatabaseCollection` so an intact match in a headered DAT suppresses
  header-stripped fallback against headerless DATs.

## Risks & Mitigations

- **Misclassifying a required header as redundant under `safe`:** Mitigated by
  inverting the default to `header_required = True` (fail-safe) so only
  explicitly audited copier-header formats are stripped under `safe`. Note
  that FDS 16-byte fwNES headers are classified as redundant because disk
  count is derivable from `size / 65500` and No-Intro FDS DATs are headerless;
  users targeting emulators that require the fwNES header can pass
  `--strip-headers never`.
- **Extension mismatch when keeping a headered ROM against a headerless DAT:**
  When `HeaderResult.KEPT` writes a headered ROM under a headerless DAT item
  name (e.g., Atari Lynx `.lnx` written as `.lyx`), some frontends may rely on
  the extension. Document this behavior clearly in `doc/user/cli/manage.md`
  and `doc/user/mcp/README.md`.
- **Multi-file `PARTIAL` match suppressing a single-file unheadered match:**
  Because collection-wide fallback suppresses `HEADER_REMOVED` when any DAT
  produces `>= MatchKind.PARTIAL`, an intact partial match in a multi-file DAT
  suppresses unheadered fallback in another DAT. This is consistent with
  `trim-detection.md` and avoids splitting a single ROM across two DATs.
- **Sizeless DAT entries:** Bypassing the per-DAT size pre-filter whenever a
  database contains any sizeless non-disk ROM item prevents silent misses.

## Non-Functional Requirements

- **Performance:** Separating `HEADER_REMOVED` views from primary
  `MatchSubject.views` and pre-filtering fallback per DAT by unheadered size
  avoids computing header-stripped hashes whenever an intact match succeeds,
  when `match_headered=False`, or when no DAT contains an entry of the
  unheadered size.
- **Backward Compatibility & Cache Safety:** Default behavior
  (`match_headered=True`, `strip_headers=safe`) preserves headered matching in
  read-only commands while making `manage` accept headered ROMs safely.
  `UnusedReason.HEADER` is retained in public `frit.core.dat.assembly`.
  `ROMDiskCache` and `preload_written_roms` keep per-view hashes separate so
  disabling `match_headered` or writing a kept headered file does not corrupt
  cached hashes.
- **Thread Safety & Concurrency:** `MatchSubject` lazy headerless view hashing
  must be synchronized with the same per-subject lock used for primary view
  hashing to remain safe under concurrent matching and free-threaded Python
  builds.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Target Files to Create/Modify

#### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Type / Scope:** Core ROM view and metadata definitions.
- **Proposed Changes:** Add `header_required: bool = True` to `_ROMMeta` and
  `ROMView`. Update docstrings to specify the fail-safe default invariant.

#### 2. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** `FlatROM` (`_FlatROMMeta`) and `HeaderROM` (`_HeaderROMMeta`).
- **Proposed Changes:** Accept `header_required: bool = True` on `_FlatROMMeta`
  (inherited by `_HeaderROMMeta`) and pass `header_required=self.META.header_required`
  into the `ROMView` returned by `FlatROM._headerless_view()`.

#### 3. Redundant-copier-header ROM format modules in `packages/frit-core/frit/core/formats/` (Modify)

- **Type / Scope:** Format declarations for formats whose headers are redundant
  copier metadata (all other formats inherit the fail-safe `header_required=True`).
- **Proposed Changes:** Set `header_required=False` on the `HeaderROM` /
  `FlatROM` subclasses in:
  - `packages/frit-core/frit/core/formats/nintendo/snes.py`
  - `packages/frit-core/frit/core/formats/nintendo/satellaview.py`
  - `packages/frit-core/frit/core/formats/bandai/sufami_turbo.py`
  - `packages/frit-core/frit/core/formats/nec/pce.py`
  - `packages/frit-core/frit/core/formats/nintendo/ds.py`
  - `packages/frit-core/frit/core/formats/atari/st.py`
  - `packages/frit-core/frit/core/formats/nintendo/fds.py` (pass
    `header_required=False` on the FDS `HEADER_REMOVED` `ROMView`)
  - `packages/frit-core/frit/core/formats/nintendo/gameboy.py`
  - Required-metadata formats (`nes.py`, `a7800.py`, `lynx.py`, `a5200.py`,
    `a8bit.py`, `tvgc.py`, `pcjr.py`, `gx4000.py` `GX4000CPR`) inherit
    `header_required=True` automatically.

#### 4. `packages/frit-core/frit/core/dat/match.py` (Modify)

- **Type / Scope:** `MatchSubject` and view preparation.
- **Proposed Changes:** Add `match_headered: bool = True` to
  `MatchSubject.__init__()`. Split `rom.match_views` into primary views
  (excluding `ViewDerivation.HEADER_REMOVED`) and `headerless_views` (only
  `HEADER_REMOVED` views, empty when `match_headered=False`). Provide a
  `with_headerless()` helper (sharing the subject's lock and `rom.hashes`) for
  fallback matching.

#### 5. `packages/frit-core/frit/core/dat/base.py` and `packages/frit-core/frit/core/dat/formats/frit_cache.py` (Modify)

- **Type / Scope:** `ROMDatabase` and `FritCacheDatabase` matching.
- **Proposed Changes:** Add `_match_headerless(subjects)` (mirroring
  `_match_untrimmed()`), pre-filtering per DAT so only subjects whose
  headerless view size exists in that database's size index are hashed and
  matched, bypassing the size pre-filter if the database contains any sizeless
  non-disk ROM item.

#### 6. `packages/frit-core/frit/core/dat/collection.py` (Modify)

- **Type / Scope:** `DatabaseCollection` multi-DAT matching orchestration.
- **Proposed Changes:** Add `__match_headerless(subjects, minimum, found)` in
  `DatabaseCollection.__match()` after `_match_fallback()` and before
  `__match_untrimmed()`. Filter collection-wide to subjects that have
  `headerless_views` and have no match `>= MatchKind.PARTIAL` in *any*
  database in the collection, then dispatch per-DAT to
  `database._match_headerless()` and merge results.

#### 7. `packages/frit-core/frit/core/dat/assembly.py` (Modify)

- **Type / Scope:** `EntryCoverage` and `GameAssembler`.
- **Proposed Changes:** Add `headered_only: tuple[int, ...] = ()` on
  `EntryCoverage` (mirroring `trimmed_only`) for items only satisfied by
  `ViewDerivation.HEADER_REMOVED`. Retain `UnusedReason.HEADER` for public API
  compatibility.

#### 8. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** Game selection, source ranking, and skip reasons.
- **Proposed Changes:**
  - Add `ViewDerivation.HEADER_REMOVED` to `ACCEPTED_DERIVATIONS` and remove
    private `SkipReason.HEADER`.
  - Add `HeaderStripMode(StrEnum)` (`ALWAYS`, `NEVER`, `SAFE`),
    `HeaderResult(StrEnum)` (`STRIPPED`, `KEPT`), and
    `header_result: HeaderResult | None = None` on `SelectedFile`.
  - Add `match_headered: bool = True` to `collect_records()` /
    `select_with_dats()` (forwarded to `MatchSubject`) and
    `strip_headers: HeaderStripMode = HeaderStripMode.SAFE` to
    `select_with_dats()`.
  - Rank `STORED` (non-`HEADER_REMOVED`) sources strictly above
    `HEADER_REMOVED` sources before choosing output bytes.
  - Apply the write-behavior matrix (disqualifying whole-archive copy when
    `HeaderResult.STRIPPED`, setting `part='data'` with DAT `size`/`digests`
    when stripping, or `part=None`/`'patched'` with headered `size` and
    empty `digests` when keeping).

#### 9. `packages/frit-frontend-common/frit/frontend/_common/plan.py`, `write.py`, `manage.py`, and `fixdat.py` (Modify)

- **Type / Scope:** Planning, writing, management options/summaries, and fixdat
  generation.
- **Proposed Changes:**
  - `plan.py`: Propagate `header_result: HeaderResult | None = None` on
    `PlannedOutput` and `PlannedConversion`.
  - `write.py`: Add `files_header_stripped: int = 0` and
    `files_header_kept: int = 0` to `ManageSummary` and populate them from
    `header_result`. Ensure kept headered files can reflink/copy as-is while
    stripped files stream the headerless `data` part, and
    `preload_written_roms` records actual written hashes.
  - `manage.py`: Add `match_headered: bool = True` and
    `strip_headers: HeaderStripMode = HeaderStripMode.SAFE` to
    `ManageOptions`.
  - `fixdat.py`: Add `match_headered: bool = True` to `FixdatOptions` and
    `files_headered: int = 0` to `DatResult`.

#### 10. CLI commands in `packages/frit-frontend-cli/frit/frontend/cli/` (Modify)

- **Type / Scope:** Click command options, help text, and summary output.
- **Proposed Changes:**
  - Add `--match-headered/--no-match-headered` (default `True`) to
    `dat/match.py`, `dat/report.py`, `dat/fixdat.py`, `manage.py`,
    `lr/lookup.py`, and `lr/report.py`.
  - Add `--strip-headers` (`click.Choice(['always', 'never', 'safe'])`,
    default `'safe'`) to `manage.py`.
  - Display `files_header_stripped` / `files_header_kept` in `manage.py`
    summary output and `files_headered` in `dat/fixdat.py` output.

#### 11. MCP tools in `packages/frit-frontend-mcp/frit/frontend/mcp/` (Modify)

- **Type / Scope:** MCP tool schemas, docstrings, and worker handlers.
- **Proposed Changes:**
  - Add `match_headered: bool = True` to `tools/dat.py`, `tools/report.py`,
    `tools/fixdat.py`, `tools/manage.py`, `tools/lookup.py`, and `_worker.py`.
  - Add `strip_headers: Literal['always', 'never', 'safe'] = 'safe'` to
    `tools/manage.py` and `_worker.py`.
  - Expose `files_header_stripped`, `files_header_kept`, and
    `files_headered` verbatim in tool return payloads and update in-band
    tool docstrings.

#### 12. User Documentation (Modify)

- **Type / Scope:** CLI and MCP user docs.
- **Proposed Changes:** Update `doc/user/cli/manage.md`,
  `doc/user/cli/dat-fixdat.md`, `doc/user/cli/README.md`, and
  `doc/user/mcp/README.md` to document `--match-headered/--no-match-headered`,
  `--strip-headers`, `match_headered`, `strip_headers`, the kept-header
  extension caveat, and the new summary counters.

#### 13. Test Suite (Modify / Add)

- **Type / Scope:** Unit and integration tests across `tests/core/`,
  `tests/frontend/_common/`, `tests/frontend/cli/`, and `tests/frontend/mcp/`.
- **Proposed Changes:**
  - Core tests (`tests/core/dat/`, `tests/core/formats/`): `header_required`
    fail-safe default and per-format classification;
    `MatchSubject(match_headered=False)`; collection-wide fallback
    suppression with mixed headered+headerless DATs; per-DAT size
    pre-filtering and sizeless-DAT bypass; `EntryCoverage.headered_only`;
    `UnusedReason.HEADER` retention.
  - `_common` tests (`tests/frontend/_common/`): unheadered copy winning
    over headered copy; `HeaderStripMode` (`always`, `never`, `safe`) on
    redundant and required-metadata headers; `PATCHED | HEADER_REMOVED`,
    `--convert`, `--container`, `--overwrite mismatch`, and reflink
    behavior; `files_header_stripped`, `files_header_kept`, `files_headered`
    counters.
  - CLI & MCP tests (`tests/frontend/cli/`, `tests/frontend/mcp/`): option
    parsing, defaults, opt-out propagation, and summary output across all
    affected commands and tools.

### Verification Plan

- **Unit & Integration Tests:** `uv run --no-group pex-bootstrap pytest`
  (covering `tests/core/`, `tests/frontend/_common/`, `tests/frontend/cli/`,
  `tests/frontend/mcp/`), plus Windows verification on the remote `win-test`
  SSH host.
- **Static Analysis & Linting:** `uv run --no-group pex-bootstrap ruff check .`,
  `uv run --no-group pex-bootstrap mypy`,
  `uv run --no-group pex-bootstrap reuse lint`, and `uv lock --check`.
- **Test Coverage Requirement:** 100% coverage goal for all modified modules
  (report any module below 90%).

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

Drafted with EGM.
