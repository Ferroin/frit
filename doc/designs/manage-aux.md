# `frit manage`: auxiliary file handling

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-27

--------------------------------------------------------------------------------

## Overview

This document extends [manage.md](manage.md) to implement auxiliary file handling in `frit manage` (`Ferroin/frit#45`).
It supersedes the non-goal in [manage.md](manage.md) that excluded files outside a game, such as sidecar patches and
overlays, from being copied.

Auxiliary files are files that belong alongside a ROM without being part of the ROM data itself, such as DOSBox Pure
`.dosc` configuration overlays and sidecar softpatch files (`.ips`, `.bps`, `.ups`, and numbered slots `.ips1`–`.ips9`).
FRIT's core library already exposes these paths through `ROM.auxiliary_paths`, but `frit manage` currently ignores them.

This design adds role classification for auxiliary files in `frit.core.rom`, fixes `DOSZ` so it no longer drops
inherited softpatches, and extends `frit manage` across `frit.frontend._common`, `frit.frontend.cli`, and
`frit.frontend.mcp` to copy eligible auxiliary files alongside organized ROMs and single-game containers.

## The Problem

When a user organizes a collection with `frit manage`, any auxiliary file that is not a DAT item or a ROM secondary file
is left behind in `SOURCE` and reported as unmatched or unrecognized:

- **Lost configuration overlays:** A DOSBox Pure `.dosz` package paired with a `.dosc` overlay loses its overlay when
  organized against a DAT, because the DAT only lists the `.dosz` file.
- **Lost unapplied softpatches:** A user organizing unpatched ROMs with `--no-autopatch` cannot keep sidecar softpatches
  paired with the copied ROMs, especially when DAT matching renames the ROM file.
- **No role distinction in `frit.core.rom`:** `ROM.auxiliary_paths` returns only bare `Path` values. A caller cannot
  distinguish an applied softpatch (which must not be copied beside an already-patched output ROM, or emulators that
  load sidecar patches could apply it twice) from an unapplied softpatch or a non-patch sidecar like `.dosc` without
  filename heuristics or hardcoded frontend extension lists.
- **`DOSZ.auxiliary_paths` drops softpatches:** `DOSZ` inherits from `FlatROM` (`supports_softpatching=True`) but
  overrides `auxiliary_paths` without combining `super().auxiliary_paths`, silently hiding any softpatches beside a
  `.dosz` file.
- **Failure and clash isolation:** In `frit manage`, a path clash or write error on a regular game file skips or rolls
  back the entire game. Auxiliary files are secondary to the ROM itself: a clash, unsafe name, or I/O error on an
  auxiliary file must not prevent the ROM from being organized or roll back a game that succeeded.

## Goals

1. **Role-based auxiliary classification in `frit.core.rom`.** ROM formats classify their auxiliary files by role
   (applied softpatch, unapplied softpatch, or non-patch auxiliary) while keeping `ROM.auxiliary_paths` backward
   compatible. Third-party ROM plugins work without modifying frontend code.
2. **Fix `DOSZ` auxiliary reporting.** `DOSZ` preserves inherited softpatch auxiliaries alongside its `.dosc` overlay.
3. **Role-based defaults with granular filter control.** `frit manage` (CLI `--auxiliary-files`, MCP `auxiliary_files`)
   defaults to copying non-patch auxiliaries, always skips applied softpatches, and supports a `--match-hashes`-style
   selector with `+`/`-` modifiers and the keywords `none`, `all`, `patch`, and `autopatch` (slot 0 plus numbered slots
   1–9), with both `patch` and `autopatch` honoring `--exclude-patch-formats`.
4. **Unified regular-file precedence.** Any file that matches a DAT entry (even if unselected: incomplete or filtered),
   or in `--dat none` mode matches any format other than `unknown-raw` (FRIT's fallback format for unrecognized files),
   is treated as a regular file instead of an auxiliary file. Unselected ROMs' auxiliaries and filter-excluded
   auxiliaries keep their regular skip reasons.
5. **Predictable naming, extraction, and containment.** Stem-matching auxiliary files are renamed to match the output
   ROM or container; relative subdirectories under the ROM's directory are preserved; archive-member auxiliaries are
   extracted; and auxiliaries outside `SOURCE` or in parent directories relative to the ROM are skipped with warnings.
6. **Container, subfolder, and conversion integration.** Single-game containers place auxiliaries beside the archive
   while preserving `--copy-containers`. A new `--dir-game-subdir multi-aux` mode counts eligible auxiliaries toward
   creating a game subfolder for both loose games and packed containers. Converted ROMs skip their auxiliaries with a
   warning.
7. **Regular-over-auxiliary priority and isolated failures.** Regular game outputs (including dynamically discovered
   additional files of converted ROMs) always win path clashes over auxiliaries. Auxiliary clashes and write failures
   affect only the auxiliary file (never skipping or rolling back the game), while identical-byte auxiliary clashes
   write once with a warning. Auxiliary write errors still count toward `PARTIAL_FAILURE` (exit code 15).
8. **Clear accounting and MCP visibility.** `ManageSummary` tracks `auxiliary_written`, `auxiliary_replaced`,
   `auxiliary_present`, `auxiliary_not_attempted`, and `auxiliary_skipped` separately from `files_*`, treats existing
   auxiliaries under `--overwrite` identically to regular loose files, and surfaces auxiliary warnings in
   `ManageSummary.data`.

## Non-Goals

- Moving, hard-linking, or symlinking ROMs or auxiliary files (copy-only, matching [manage.md](manage.md)).
- Packing auxiliary files inside output containers (auxiliaries are always written beside containers, not inside them).
- Discovering arbitrary files beside a ROM (such as save files, `.txt`, or cover art) that are not reported by the ROM
  format's auxiliary interface.
- Adding a `frit.config` section for `manage` options.
- Eliminating `get_autopatches()` `stat()` overhead under `--no-autopatch` (documented as a known limitation).
- Copying unapplied softpatch candidates that `FlatROM` does not expose (alternate patch formats in an already-matched
  slot, or slots after an empty slot).

## Open Questions

None at present.

## Critical User Journeys (CUJs)

### CUJ 1: Organize a DOSBox Pure collection with `.dosc` overlays

- **Given:** A DAT listing `Doom (1993).dosz`, and `SOURCE` containing `doom.dosz` and `doom.dosc`.
- **When:** The user runs `frit manage SOURCE TARGET` (with default `--auxiliary-files`).
- **Then:**
  - `doom.dosz` is copied to `TARGET/<DAT>/Doom (1993).dosz`.
  - `doom.dosc` (classified as a non-patch auxiliary) is renamed to match the ROM stem and copied to
    `TARGET/<DAT>/Doom (1993).dosc`.
  - The summary reports `files_written: 1` and `auxiliary_written: 1`, and `doom.dosc` is not counted in `skipped`.

### CUJ 2: Organize unpatched ROMs with sidecar softpatches

- **Given:** A No-Intro DAT listing `Super Game (USA).nes`, and `SOURCE` containing `sg.nes`, `sg.ips`, and `sg.ips1`.
- **When:** The user runs `frit manage --no-autopatch --auxiliary-files +autopatch SOURCE TARGET`.
- **Then:**
  - `sg.nes` is copied unpatched to `TARGET/<DAT>/Super Game (USA).nes`.
  - `sg.ips` and `sg.ips1` are renamed preserving slot suffixes to `Super Game (USA).ips` and `Super Game (USA).ips1`
    beside the ROM.
  - When run with `--autopatch` (the default) and the DAT lists the patched ROM, `sg.ips` and `sg.ips1` are applied to
    the output ROM and are *not* copied alongside it.

### CUJ 3: Pack games into containers with `--dir-game-subdir multi-aux`

- **Given:** `SOURCE` contains `pack.zip` holding `doom.dosz` and `doom.dosc`, and a DAT lists `Doom (1993).dosz`.
- **When:** The user runs `frit manage --container zip --dir-game-subdir multi-aux SOURCE TARGET`.
- **Then:**
  - Because the game has an eligible auxiliary file and `multi-aux` is active, it gets a game folder
    `TARGET/<DAT>/Doom (1993)/`.
  - The archive is written to `TARGET/<DAT>/Doom (1993)/Doom (1993).zip` (without `doom.dosc` inside), and `doom.dosc`
    is extracted from `pack.zip` and written beside it as `TARGET/<DAT>/Doom (1993)/Doom (1993).dosc`.
  - If `pack.zip` instead held only `doom.dosz` with `doom.dosc` beside it on disk, `--copy-containers` still copies
    `pack.zip` directly and copies `doom.dosc` beside it.

### CUJ 4: DAT-matched or format-recognized files stay regular files

- **Given:** A DAT lists both `game.dosz` and `game.dosc` in a game entry (or `game.dosc` is in an incomplete DAT entry).
- **When:** The user runs `frit manage SOURCE TARGET`.
- **Then:**
  - `game.dosc` is handled as a regular DAT item (written with its DAT item name if complete, or counted under regular
    `skipped[incomplete]` if incomplete), never as an auxiliary file.
  - Under `frit manage --dat none SOURCE TARGET`, `game.dosc` matches the `dosbox-pure-dosc` format (not `unknown-raw`),
    so it is treated as a regular ROM rather than an auxiliary of `game.dosz`.

### CUJ 5: Isolated auxiliary clashes, conversions, and write errors

- **Given:** Game A and Game B both resolve an auxiliary file to the same target path with different bytes (or Game A's
  ROM is converted with `--convert`).
- **When:** The user runs `frit manage SOURCE TARGET`.
- **Then:**
  - Game A and Game B are both written; only the clashing auxiliary of Game B (or the auxiliary of the converted ROM) is
    skipped with a warning and counted in `auxiliary_skipped`.
  - If an auxiliary fails to write due to an I/O error, the ROM is not rolled back, the error is recorded in `errors`,
    and the CLI exits with `PARTIAL_FAILURE` (15).
  - Through MCP, `job_status` includes both the `auxiliary_*` counts and the auxiliary warnings in `ManageSummary.data`.

## Technical Plan (Architecture)

The work spans five parts across `frit.core`, `frit.frontend._common`, `frit.frontend.cli`, and `frit.frontend.mcp`:

| Part | Content | Where |
|---|---|---|
| A | Auxiliary role classification, `DOSZ` fix, public patch/autopatch extension helpers | `frit.core.rom`, `frit.core.formats.dosbox`, `frit.core.file.patch`, `frit.core.plugin` |
| B | `--auxiliary-files` selector parsing and filtering | `frit.frontend._common.auxiliary` |
| C | Independent auxiliary fingerprinting, regular-file precedence, containment and conversion filtering | `frit.frontend._common.selection` |
| D | `multi-aux` layout, stem renaming, two-pass planning, two-pass isolated writing, and `ManageSummary` accounting | `frit.frontend._common.output_path`, `frit.frontend._common.plan`, `frit.frontend._common.write` |
| E | CLI and MCP options, summary output, MCP warning visibility, and documentation | `frit.frontend._common.manage`, `frit.frontend.cli.manage`, `frit.frontend.mcp.tools.manage`, `doc/` |

```text
 SOURCE ──► scan (claims: secondary_paths only)
               │
               ▼
        selection._load()
        ├─ ROM + match views (dependency fingerprinting)
        └─ ROM.auxiliary_files (independent S_ISREG + path_fingerprint)
               │
               ▼
        selection (DAT or detection)
        ├─ regular_paths: DAT-matched (with DATs) OR non-unknown-raw (without DATs)
        ├─ exclude regular_paths, APPLIED_PATCH, & filter-excluded files from auxiliaries
        └─ attach eligible auxiliaries to SelectedGame.auxiliary_files
               │
               ▼
        plan (two-pass)
        ├─ Pass 1: plan all regular game outputs (refused games revert auxiliaries to regular skips)
        └─ Pass 2: plan eligible auxiliaries against committed paths/folders
                   (regular files always win; aux clashes/UnsafePath skip only the aux;
                    identical-byte Pass 2 aux clashes deduplicate with warning)
               │
               ▼
        write (two-pass in run_plan)
        ├─ Write Pass 1: write game.outputs for all games (rollback + conversion tracking)
        └─ Write Pass 2: write game.auxiliary_outputs for games that succeeded in Pass 1
               │
               ▼
        ManageSummary: files_* + auxiliary_* + auxiliary_warnings + errors
```

### Part A: Core Auxiliary Classification & Patch Helpers (`frit.core`)

#### A1. `AuxiliaryRole` and `AuxiliaryFile`

Add `AuxiliaryRole` and `AuxiliaryFile` in `frit.core.rom.base` (re-exported from `frit.core.rom`):

- `AuxiliaryRole(StrEnum)`:
  - `APPLIED_PATCH = 'applied-patch'`: a softpatch that was applied to the loaded ROM data.
  - `UNAPPLIED_PATCH = 'unapplied-patch'`: a sidecar softpatch discovered for the ROM that was not applied.
  - `OTHER = 'other'`: a non-patch auxiliary file (such as a DOSBox Pure `.dosc` overlay or a third-party plugin sidecar).
- `AuxiliaryFile`: frozen descriptor holding `path: Path` and `role: AuxiliaryRole`.

On `ROM`, keep two public properties backed by a protected subclass hook:

- Protected hook `ROM._auxiliary_files() -> tuple[AuxiliaryFile, ...]` returns `()` by default. Built-in and new
  third-party ROM formats override `_auxiliary_files()`.
- Public property `ROM.auxiliary_paths -> tuple[Path, ...]` returns
  `tuple(dict.fromkeys(item.path for item in self._auxiliary_files()))`. `ROM.info['paths']['auxiliary_paths']` stays
  unchanged.
- Public property `ROM.auxiliary_files -> tuple[AuxiliaryFile, ...]` returns `self._auxiliary_files()`. When a subclass
  overrides `auxiliary_paths` (`type(self).auxiliary_paths is not ROM.auxiliary_paths`), `ROM.auxiliary_files` also
  merges any extra paths returned by `self.auxiliary_paths` as `AuxiliaryRole.OTHER`. Deduplication compares normalized,
  case-folded path keys against all `_auxiliary_files()` entries (including `APPLIED_PATCH`) so an applied patch is
  never re-emitted as `OTHER`.
- Increment `PLUGIN_API_VERSION` minor to `(1, 3)` in `frit.core.plugin` per `doc/PLUGIN_DEVELOPMENT.md`.

#### A2. `FlatROM` and `DOSZ`

- **`FlatROM._auxiliary_files()`** (`frit.core.rom.flat`):
  - When `autopatch=True`, emits `AuxiliaryFile(path=p.path, role=AuxiliaryRole.APPLIED_PATCH)` for each applied
    autopatch.
  - When `autopatch=False` and `self.META.supports_softpatching`, lazily calls `get_autopatches(...)` (forwarding
    `skip_patch_formats` and caching the result per instance) and emits
    `AuxiliaryFile(path=p, role=AuxiliaryRole.UNAPPLIED_PATCH)`.
  - Combines `super()._auxiliary_files()` with the autopatch entries, excluding `primary_path` and `secondary_paths`,
    deduplicated by path in order.
  - Removes the redundant `FlatROM.auxiliary_paths` override (inherited from `ROM.auxiliary_paths`).
- **`DOSZ._auxiliary_files()` bug fix** (`frit.core.formats.dosbox.pure`):
  - Replaces `DOSZ.auxiliary_paths` with `DOSZ._auxiliary_files()`, returning `super()._auxiliary_files()` followed by
    `AuxiliaryFile(path=p, role=AuxiliaryRole.OTHER)` for each overlay path (deduplicated by path). This fixes the bug
    where `DOSZ` dropped inherited `FlatROM` softpatches.

#### A3. Public Patch & Autopatch Extension Helpers

Add two public functions in `frit.core.file.patch` (where a `CompoundFormat` is a registry entry grouping several patch
format variants that share a file extension):

- `patch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]`: returns all lowercase extensions
  registered across readable formats in the patch registry, excluding formats matched by `skip_formats` and any
  `CompoundFormat` member formats matched by `skip_formats`.
- `autopatch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]`: returns all lowercase extensions
  evaluated by `autopatch_candidates()` — both slot 0 (e.g., `.ips`, `.bps`) and numbered slots 1–9 (e.g.,
  `.ips1`–`.ips9`, `.bps1`–`.bps9`) — excluding formats matched by `skip_formats` and any `CompoundFormat` whose
  readable members are all skipped.

### Part B: Auxiliary Filter Parsing (`frit.frontend._common.auxiliary`)

A new module `frit.frontend._common.auxiliary` parses `--auxiliary-files` / `auxiliary_files`, mirroring
`frit.frontend._common.match_hashes`:

- **`AuxiliaryFilter`**: immutable filter holding `include_non_patch` (default `True`), `include_all` (default `False`),
  `include_extensions`, `exclude_extensions`, an `is_none` property (true when nothing can match), and
  `matches(item: AuxiliaryFile) -> bool`:
  - `AuxiliaryRole.APPLIED_PATCH` never matches.
  - Excluded extensions always reject; otherwise `include_all`, `include_non_patch` (for `AuxiliaryRole.OTHER`), or
    membership in `include_extensions` accepts the item.
- **Token grammar (`parse_auxiliary_files(tokens, *, skip_patch_formats=())`):**
  - Accepts `None` (default: `include_non_patch=True`) or a non-empty sequence of tokens (an explicit empty sequence or
    empty token is a usage error).
  - `none`: returns an empty filter (`include_non_patch=False, include_all=False`). Combining `none` with any other
    token is a usage error.
  - Bare tokens (without `+` or `-`) replace the default (`include_non_patch=False`). Any `+`/`-` tokens modify the
    current state left to right (starting from the default `include_non_patch=True` if no bare token preceded them). A
    bare token after a `+`/`-` token is a usage error.
  - Keywords:
    - `all` (and `+all`): sets `include_all=True` and clears `exclude_extensions`. `-all` is a usage error (use `none`).
    - `patch`: expands to `patch_extensions(skip_formats=skip_patch_formats)` (supports `+patch` / `-patch`).
    - `autopatch`: expands to `autopatch_extensions(skip_formats=skip_patch_formats)` (slot 0 + slots 1–9; supports
      `+autopatch` / `-autopatch`).
  - Modifier updates: `+token` adds its extensions to `include_extensions` and removes them from `exclude_extensions`;
    `-token` adds its extensions to `exclude_extensions` and removes them from `include_extensions` (so `-patch,+.ips`
    excludes all patch extensions except `.ips`).
  - Extension tokens: any other token is normalized by lowercasing and prepending `.` if missing (e.g., `dosc` ->
    `.dosc`, `.IPS1` -> `.ips1`). Tokens containing path separators (`/`, `\`) are usage errors.

### Part C: Scanning, Selection & Precedence (`frit.frontend._common.selection`)

In `frit.frontend._common.selection`, each selected game has a `GameKind`: `ITEMS` (assembled from individual DAT
items), `IMAGE` (a disc image or multi-file ROM copied whole for a DAT entry), `ROM` (a single recognized ROM without a
DAT), or `SET` (a whole directory or archive set without a DAT).

- **Scanner unchanged:** `frit.frontend._common.scan` continues to claim only `rom.secondary_paths`, never auxiliary
  paths, so auxiliary files remain visible to DAT matching and format detection. `aux_filter` is passed through
  `select_with_dats()`, `select_by_detection()`, and internal selection helpers without modifying `ScanOptions`.
- **ROM cache compatibility:** `CachedROM.load()` already instantiates the `ROM` object on cache hits (reusing only
  cached format selection and hashes), so auxiliary discovery works on cache hits with no ROM cache schema changes.
- **Independent fingerprinting during ROM loading:**
  - When `not aux_filter.is_none`, inspect `rom.auxiliary_files` *after* exiting the ROM's dependency-tracking block
    (`track_path_dependencies()`), so auxiliary files never pollute the ROM's own fingerprints.
  - Skip `AuxiliaryRole.APPLIED_PATCH` immediately (applied patches are already recorded in `SourceRef.patches` and
    excluded from `plan.skipped` by existing patch tracking).
  - For each remaining auxiliary path:
    - If it resolves to a member inside an archive, require it to be an `ArchiveMemberFile` (skipping directory or
      symlink archive members with a warning), and record `contained=True`, its uncompressed `size`, and the parent
      archive's `path_fingerprint()`.
    - Otherwise, call `stat()` (catching `OSError` such as broken symlinks into a warning), verify `S_ISREG(st.st_mode)`
      (skipping non-regular files such as directories or FIFOs with a warning, dropped if the ROM is later unselected or
      refused), and record `contained=False`, `size`, and its own `path_fingerprint()`.
  - Record the owning ROM's source stem (`rom_name(rom)`, the ROM's primary filename with its format and container
    compression extensions stripped) and **anchor directory**:
    - Loose ROM: `rom.primary_path.parent`.
    - Archive-member ROM with an on-disk auxiliary: `archive.path.parent` (matching softpatch discovery beside archives).
    - Archive-member ROM with an archive-member auxiliary: the member's parent directory inside the archive.
    - Whole-set ROM (`rom.whole_set`, a directory or archive holding all files of a set): the set root directory (or
      archive parent for on-disk auxiliaries).
  - Compute `matches_rom_stem` by stripping a single suffix (including numbered slot digits such as `.ips1`) from
    `aux.path.name` and comparing the remaining stem case-insensitively against the ROM's source stem.
  - All auxiliary metadata attached to scanned ROM records consists of plain picklable types for worker processes.
- **Tied formats:** Include the sorted tuple of `(aux.path, aux.role)` in tied-format equivalence checks so formats that
  disagree on auxiliary files are not treated as interchangeable without resolving the tie.
- **Unified regular-file precedence:**
  - **DAT mode (`select_with_dats`):** `regular_paths` is the set of paths from every scanned ROM that matched at least
    one DAT entry (`bool(rom.records or rom.filtered)`), regardless of whether that entry is complete, filtered, or
    selected.
  - **Detection mode (`select_by_detection`, `--dat none`):** `regular_paths` is the set of paths from every scanned ROM
    whose detected format ID is not `unknown-raw`. (Because `DOSC` is a recognized format, `.dosc` files are
    automatically treated as regular files in `--dat none` mode.)
  - Any auxiliary whose path is in `regular_paths` is ignored as an auxiliary file and follows regular selection and
    skip accounting.
- **Winning-source binding, filtering, containment, and conversion checks:**
  - Unselected ROMs do not attach auxiliaries; their auxiliary paths stay in regular `skipped`.
  - Auxiliaries are attached only from each `SelectedFile`'s winning source after duplicate-source resolution
    ([manage.md](manage.md), C3), discarding auxiliaries of losing duplicate sources.
  - For each selected ROM's remaining non-applied auxiliaries:
    - If `aux_filter.matches(aux)` is `False`: leave the path in regular `skipped` (matching `--auxiliary-files none`
      and preserving the `is_none` fast path; not counted in `auxiliary_skipped`).
    - If the owning ROM is converted (`file.convert is not None`): record a warning and add the path to the game's
      `auxiliary_skipped_paths`.
    - If containment fails — for on-disk auxiliaries, outside `SOURCE` or not under the ROM's anchor directory via
      `directory_contains()` (which resolves symlinks via `resolve()` and `os.path.samestat()`); for archive-member
      auxiliaries, outside the anchor member directory within the same archive — record a warning and add the path to
      the game's `auxiliary_skipped_paths`.
    - Otherwise, construct a `SelectedAuxiliary` and attach it to `SelectedGame.auxiliary_files`:
      - `source`: `SourceRef` with `part=None, rom_path=None` (raw file or archive-member bytes read directly without
        ROM cache lookup)
      - `size`: file size in bytes
      - `rel_dir`: `PurePosixPath` relative to the ROM's anchor directory
      - `source_name`, `matches_rom_stem`, `extension`: naming metadata
      - `owner_file_index: int | None`: winning `SelectedFile` index for `GameKind.ITEMS` (first matching item if one
        ROM supplies several), or `None` for `IMAGE`, `ROM`, and `SET`.
  - Keep auxiliary paths in `SelectionResult.skipped` until `plan.py` Pass 2 removes planned and `auxiliary_skipped`
    paths of accepted games, so games refused in Pass 1 preserve their auxiliaries' original `SkipReason` values.
  - Because `SelectedGame.files` is unchanged, `Packer.find_copy()` and `--copy-containers` continue to recognize
    unchanged source containers directly.

### Part D: Output Paths, Two-Pass Planning & Isolated Writing (`frit.frontend._common`)

#### D1. Layout and Stem Renaming (`frit.frontend._common.output_path`)

- Add `GameSubdir.MULTI_AUX = 'multi-aux'`.
- **Game subfolder rules:**
  - Loose games (`_has_folder`): `MULTI_AUX` creates `<game>/` when a game has more than one total file counting
    eligible auxiliaries (using distinct item names for `ITEMS`, and total file count for other kinds), in addition to
    existing `SET` and MAME disk rules ([manage.md](manage.md), C4). `MULTIPLE` continues to check only regular files.
  - Packed containers (`archive_paths`): under `MULTI_AUX`, if `len(game.auxiliary_files) > 0`, both the archive
    (`<game>/<game>.<ext>`) and its auxiliaries (`<game>/<aux>`) are placed inside `<game>/` (MAME disks stay at
    `<game>/<disk>.chd`, matching `ALWAYS`, not double-nested). Under `MULTIPLE`/`NEVER`, auxiliaries sit beside
    `<game>.<ext>` in the archive's folder (matching MAME disk placement in [manage.md](manage.md), E2).
  - Note: because Pass 1 decides subfolder layout from eligible auxiliaries before Pass 2 clash checks, a game under
    `multi-aux` whose auxiliaries all clash in Pass 2 still keeps its `<game>/` folder (an accepted trade-off of
    two-pass planning).
- **Per-auxiliary output path (`auxiliary_path(game, aux, rules, file_paths, *, archive_path=None) -> PurePosixPath`):**
  - Target folder:
    - Packed game (`archive_path` provided): `file_paths[aux.owner_file_index].parent` if the owning file is a MAME
      disk, otherwise `archive_path.parent`.
    - Loose `GameKind.ITEMS`: `file_paths[aux.owner_file_index].parent`.
    - Loose `GameKind.IMAGE`, `GameKind.ROM`, `GameKind.SET`: the game's common output folder (the common parent of
      `file_paths`, so multi-directory sets like `<game>/content/...` and `<game>/code/...` anchor at `<game>/` rather
      than `<game>/content/`).
    - Append `aux.rel_dir` if non-empty.
  - Target filename:
    - If `aux.matches_rom_stem` is `False`: `aux.source_name`.
    - If `aux.matches_rom_stem` is `True`: `<output_stem><aux.extension>` (preserving numbered slot digits), where
      `<output_stem>` is:
      - `archive_path.stem` for single-ROM packed games (`archive_path is not None and len(game.files) == 1`);
      - `file_paths[aux.owner_file_index].stem` for `GameKind.ITEMS` (including multi-ROM packed games, preventing two
        ROMs' auxiliaries from colliding on `<game>.<ext>`);
      - `PurePosixPath(game.name).name` for loose `GameKind.IMAGE`, `GameKind.ROM`, and `GameKind.SET`.
  - Sanitize `aux.rel_dir` and the filename against `TargetRules`, and validate `rules.name_limit`, `rules.path_limit`,
    and temporary-file headroom via a shared `_check_path_limits()` helper extracted from `_target_path()`. Because
    `auxiliary_path()` is singular, Pass 2 catches `UnsafePath` per auxiliary without aborting the game's other
    auxiliaries.
- Extend `name_characters()` to include `aux.source_name` and `aux.rel_dir` parts so `probe_target()` tests non-ASCII
  characters in auxiliary paths.

#### D2. Two-Pass Planning (`frit.frontend._common.plan`)

- **Pass 1 (Regular game outputs):** Runs the existing planning loop unchanged, retaining per-copy
  `(archive_path, file_paths)` locally for Pass 2 (having `_packed_outputs()` return `(archive_path, file_paths)` merged
  by `game.files` index). If a game is refused (`CLASH` or `UnsafePath`), its auxiliary paths and selection-stage
  `auxiliary_skipped_paths` are *not* planned and remain under their regular `SkipReason` in `plan.skipped`.
- **Pass 2 (Auxiliary outputs):** Iterates over each accepted `PlannedGame` (and each `--dir-template` copy) and plans
  each `SelectedAuxiliary` individually into `Plan.auxiliary_outputs: tuple[PlannedOutput, ...]` and
  `PlannedGame.auxiliary_outputs: tuple[int, ...] = ()`:
  - `UnsafePath`: record warning, increment `auxiliary_skipped`, continue to next auxiliary.
  - File/folder collision checks: check both the auxiliary's path against committed Pass 1/Pass 2 folders and files, and
    the auxiliary's `rel_dir` parent folders against committed Pass 1/Pass 2 files; record accepted parent folders in
    the folder table so later Pass 2 auxiliaries cannot place a file at a folder path.
  - Collision with any Pass 1 regular file or folder: regular file always wins; record warning, increment
    `auxiliary_skipped`, continue to next auxiliary.
  - Collision with an earlier Pass 2 auxiliary:
    - Different bytes: record warning, increment `auxiliary_skipped`, continue to next auxiliary.
    - Identical bytes: reuse the existing `Plan.auxiliary_outputs` index (written once) and record a warning naming the
      shared path and games.
    - Equality check: short-circuit as identical when `(source.path, source.fingerprints)` match; otherwise compare
      sizes first and hash with `hash_source()` (`rom_path=None`, verifying `source.fingerprints`) only when two
      distinct sources have equal sizes. If `hash_source()` raises an I/O error, record a `ScanFailure` in `plan.errors`
      and treat the collision as a different-byte clash (warning and `auxiliary_skipped`) without aborting the run.
  - For each accepted game (counted once per accepted game, not multiplied per `--dir-template` copy), add its
    selection-stage `auxiliary_skipped_paths` (including `--convert`, containment, and non-regular skips) to
    `Plan.auxiliary_skipped`, and merge accepted-game selection warnings with Pass 2 warnings into
    `Plan.auxiliary_warnings: tuple[str, ...] = ()` (without calling `warn()` inside `make_plan()` so warnings are never
    emitted twice).
  - Remove planned and accepted-game `auxiliary_skipped` paths from `plan.skipped` so every source file is accounted for
    once.

#### D3. Two-Pass Isolated Writing & Summary Accounting (`frit.frontend._common.write`)

- **Two-pass write loop (`run_plan`):**
  1. **Write Pass 1 (Regular outputs):** Write `game.outputs` for every planned game using existing rollback logic
     (`set_aside_outputs()`), recording which games succeeded and fully populating the set of dynamically published
     conversion additional file paths before any auxiliary is written.
  2. **Write Pass 2 (Auxiliary outputs):** For each game whose Pass 1 `game.outputs` succeeded (while the run has not
     stopped), write each pending index in `game.auxiliary_outputs` independently *outside* `set_aside_outputs()`:
     - Use a dedicated loose-file auxiliary write helper that reflinks directly from `SOURCE` for on-disk files,
       extracts per copy for archive-member auxiliaries (`contained=True`), and reuses `--overwrite`, `--space-check`,
       fingerprint verification, and MCP worker/cancellation execution.
     - Before writing an auxiliary, check whether its normalized path key is in the completed set of dynamically
       published conversion additional file paths. If present, skip without byte comparison or overwrite (regardless of
       `--overwrite`), mark the auxiliary state `SKIPPED`, emit a warning once via `WriteObserver.warn()`, append it to
       `ManageSummary.auxiliary_warnings`, and increment `auxiliary_skipped`.
     - Track auxiliary write state in `aux_states` (with `_State.SKIPPED` added); because auxiliaries have no rollback,
       checking `aux_states[pos] is _State.PENDING` prevents double-writing and double-advancing.
     - On an auxiliary error:
       - If `DISK_FULL`, `CANCELLED`, or `WORKER_LOST`: halt the run; remaining pending regular outputs count toward
         `files_not_attempted` and remaining pending auxiliary outputs count toward `auxiliary_not_attempted`.
       - Otherwise: record the error in `errors` (triggering CLI exit code `PARTIAL_FAILURE`), do **not** roll back
         `game.outputs`, and continue to the next auxiliary / next game.
  3. Compute `auxiliary_not_attempted` from remaining `PENDING` entries in `aux_states` at the end of `run_plan()`
     (matching `files_not_attempted`), so a deduplicated auxiliary shared by Game A and Game B is still written by Game
     B if Game A's Pass 1 failed.
- **Progress, warnings, and `games_written`:**
  - `frontend.writing(total)` receives `len(plan.outputs) + len(plan.auxiliary_outputs)`. `run_plan()` tracks the last
    referencing game per auxiliary output so the observer advances for every auxiliary (written, skipped, failed, or
    unattempted after Pass 1 failures).
  - Add `WriteObserver.warn(self, message: str, /) -> None` (default no-op) so write-time auxiliary warnings route
    cleanly to `frontend.warn()`.
  - `games_written` checks only `game.outputs` (unchanged).
- **`ManageSummary`:**
  - Add fields: `auxiliary_written: int = 0`, `auxiliary_replaced: int = 0`, `auxiliary_present: int = 0`,
    `auxiliary_not_attempted: int = 0`, `auxiliary_skipped: int = 0`, and `auxiliary_warnings: tuple[str, ...] = ()`.
  - Update `ManageSummary.unwritten()` to initialize all six fields (`0` / `()`).
  - `ManageSummary.data` exposes all six keys (`auxiliary_warnings` as `list[str]`) so both CLI output and MCP
    `job_status` include them.

### Part E: CLI & MCP Frontends and Documentation

- **Shared runner (`frit.frontend._common.manage`):**
  - Add `auxiliary_files: tuple[str, ...] | None = None` to `ManageOptions` (`None` = default non-patch auxiliaries;
    explicit empty sequence raises `ManageUsageError`).
  - Validate `auxiliary_files` inside `check_options()` via `parse_auxiliary_files(...,
    skip_patch_formats=options.exclude_patch_formats)` so both CLI and MCP fail synchronously before scanning or
    starting a background job.
  - Emit `plan.auxiliary_warnings` once via `frontend.warn()`.
- **CLI (`frit.frontend.cli.manage`):**
  - Add single comma-separated `--auxiliary-files` option (`default=None`, `metavar='[+|-]EXT|GROUP[,...]'`, matching
    `match_hashes_option()` while preserving empty tokens for `check_options()` validation; help text notes
    `--auxiliary-files=-.ext` for leading `-`).
  - `--dir-game-subdir` automatically includes `multi-aux` from `GameSubdir`.
  - `cli/manage.py` passes `summary.data` directly to `emit_output()`, which renders all new `auxiliary_*` keys
    (including `auxiliary_warnings`) across human, JSON, YAML, and shell output formats without a custom table renderer.
- **MCP (`frit.frontend.mcp.tools.manage`):**
  - Add `auxiliary_files: list[str] | None = None` parameter (forwarded as `None if auxiliary_files is None else
    tuple(auxiliary_files)`) and update `dir_game_subdir` `Literal` to `Literal['never', 'multiple', 'multi-aux',
    'always']`.
  - Update both the `manage` and `job_status` MCP tool docstrings to document `auxiliary_files`, `multi-aux`,
    `auxiliary_*` counters, and `auxiliary_warnings`.
- **Documentation (`doc/`):**
  - Update `doc/user/cli/manage.md`, `doc/user/mcp/README.md`, and `doc/PLUGIN_DEVELOPMENT.md` in the same commits as
    the corresponding code changes, per `AGENTS.md`.

## Alternatives Considered

### Alternative A: Hardcoded `.dosc` default in `frit.frontend._common` with an `AGENTS.md` rule

- **Description:** Keep `ROM.auxiliary_paths` as bare `Path` values, hardcode `DEFAULT_AUXILIARY_EXTENSIONS =
  frozenset({'.dosc'})` in `frit.frontend._common`, infer applied softpatches from `SourceRef.patches`, and rely on an
  `AGENTS.md` rule instructing authors of new ROM formats to update the frontend default list.
- **Pros:** No changes to the `frit.core.rom` public API.
- **Cons:** Couples `frit.core` ROM formats to a frontend constant, relies on manual discipline to keep defaults in
  sync, and leaves third-party ROM plugins unable to participate in default auxiliary copying.
- **Reason for Rejection:** Moving role classification into `frit.core.rom` removes cross-package coupling and supports
  third-party plugins automatically.

### Alternative B: Simple boolean `--[no-]auxiliary-files` toggle

- **Description:** Copy all non-applied auxiliary files by default (or opt in with a single boolean flag) without
  per-extension or `patch`/`autopatch` filtering.
- **Pros:** Smaller CLI and MCP surface area, no filter parser to maintain, and no leading-`-` argument edge cases.
- **Cons:** Cannot copy non-patch overlays (such as `.dosc`) by default while keeping unapplied softpatches opt-in, and
  cannot selectively opt into `patch`, `autopatch`, or individual extensions.
- **Reason for Rejection:** Users need granular control over `patch`, `autopatch`, and extension selection while
  defaulting to non-patch auxiliaries.

### Alternative C: Special-case suppression of `DOSC` under `--dat none`

- **Description:** In `select_by_detection()`, suppress any standalone `DOSC` ROM whose path appears in a selected
  `DOSZ`'s `auxiliary_paths` so `Game.dosc` is copied only as an auxiliary of `Game.dosz`.
- **Pros:** Keeps `Game.dosc` paired with `Game.dosz` under `--dat none` even when `--dir-game-subdir multi-aux` or
  `--container` is used.
- **Cons:** Introduces a format-specific exception in detection mode that disagrees with DAT mode, where matching a
  catalog entry always promotes a file to a regular file.
- **Reason for Rejection:** Treating any format match other than `unknown-raw` under `--dat none` as equivalent to a DAT
  match keeps DAT and detection precedence consistent with one rule.

### Alternative D: Claiming auxiliary paths in `scan.py`

- **Description:** Add `rom.auxiliary_paths` to `ScanResult.claims` alongside `rom.secondary_paths` so the scanner skips
  them as standalone files.
- **Pros:** Prevents auxiliary files from ever being scanned or counted as unmatched/unrecognized.
- **Cons:** Breaks DAT-match precedence: a file that is both an auxiliary of one ROM and an item listed in a DAT would
  never be hashed or matched against the DAT.
- **Reason for Rejection:** DAT-matched files must be treated as regular files even when unselected.

### Alternative E: Single-pass planning (auxiliaries planned inline with each game)

- **Description:** Plan each game's auxiliary files inside `_Planner.add()` right after its regular files.
- **Pros:** One pass over selected games instead of two.
- **Cons:** An earlier game's auxiliary file can claim a path needed by a later game's regular ROM file, causing the
  later game to be skipped as a clash.
- **Reason for Rejection:** Regular game files must always take precedence over auxiliary files.

### Alternative F: Keeping 3-value `GameSubdir` (`never | multiple | always`)

- **Description:** Omit `multi-aux` from `--dir-game-subdir` so auxiliary files never trigger a game subfolder on their
  own.
- **Pros:** Preserves exact parity with igir's 3-value `--dir-game-subdir` option.
- **Cons:** Users organizing collections with non-stem-matching auxiliaries or wanting games with overlays/patches
  grouped in their own subfolders (including packed containers) have no option between `multiple` and `always`.
- **Reason for Rejection:** `multi-aux` is needed to group games that have eligible auxiliary files, including packed
  containers.

### Alternative G: Appending this design to [manage.md](manage.md)

- **Description:** Add auxiliary file handling as a new section in [manage.md](manage.md).
- **Pros:** Keeps all `manage` design details in one file.
- **Cons:** [manage.md](manage.md) is already 2,346 lines, marked `Status: Accepted` with all 16 PRs merged, and lists
  auxiliary files under Non-Goals.
- **Reason for Rejection:** A standalone design document (`doc/designs/manage-aux.md`) preserves the accepted baseline
  in [manage.md](manage.md) and follows the one-design-per-feature convention in `AGENTS.md`.

## Risks & Mitigations

| Risk | How it is handled |
|---|---|
| `get_autopatches()` issues multiple `stat()` calls per ROM (one per candidate patch format/slot) under `--no-autopatch`, including with the default `--auxiliary-files` filter | Documented as a known limitation. `FlatROM` caches `get_autopatches()` per instance, and auxiliary discovery is skipped when `--auxiliary-files none` is set. |
| Reading `rom.auxiliary_files` inside `track_path_dependencies()` pollutes ROM fingerprints | Auxiliary files are collected and fingerprinted independently *outside* `track_path_dependencies()`, so a modified auxiliary never fails the ROM copy. |
| Symlink escapes or path traversal in auxiliary paths (outside `SOURCE`, parent directories, or target path limits) | On-disk containment uses `directory_contains()` (resolving symlinks via `resolve()` and `os.path.samestat()`; symlinked subdirectories pointing outside `SOURCE` are intentionally skipped with a warning). Archive-member auxiliaries check `is_relative_to()` within the same archive. Target paths are sanitized and checked with `_check_path_limits()`. |
| Third-party ROM plugins only override `ROM.auxiliary_paths`, not `ROM._auxiliary_files()` | When `type(self).auxiliary_paths is not ROM.auxiliary_paths`, `ROM.auxiliary_files` merges extra paths from `auxiliary_paths` (deduplicated by normalized/case-folded path keys against all `_auxiliary_files()` entries including `APPLIED_PATCH`) as `AuxiliaryRole.OTHER`. |
| Non-regular auxiliary paths (directories, FIFOs, broken symlinks, or non-file archive members) fail on open | On-disk auxiliaries catch `stat()` `OSError` and validate `S_ISREG`; archive auxiliaries require `ArchiveMemberFile`. Non-regular paths are skipped with a warning. |
| Auxiliary files could cause a game to be skipped or rolled back, or clash with a converted ROM's additional files | Two-pass planning and two-pass writing (`run_plan()` Pass 1 regular outputs, Pass 2 auxiliary outputs) guarantee regular files and dynamically discovered conversion files always win; auxiliary outputs run outside `set_aside_outputs()`. |
| Synchronous `hash_source()` in Pass 2 when two distinct equal-size auxiliaries clash | Short-circuited on `(source.path, source.fingerprints)` and equal size; fingerprints are re-verified and I/O errors are caught as `ScanFailure`, skipping only the colliding auxiliary. |
| MCP `job_status` payload size when many auxiliary warnings are emitted (for example, `--convert` across a large collection) | `ManageSummary.data` includes `auxiliary_warnings` (consistent with `clashes` and `errors`); documented as a known scalability characteristic. |
| Leading `-` in CLI `--auxiliary-files` (such as `--auxiliary-files -.dosc`) collides with Click flag parsing | Help text and `doc/user/cli/manage.md` document `--auxiliary-files=-.dosc` and comma-separated modifier syntax, matching `--match-hashes`. |
| Existing JSON/YAML and MCP consumers see new keys in `ManageSummary.data` | Existing `files_*`, `games_written`, `skipped`, `clashes`, and `errors` keys retain their exact semantics; `auxiliary_*` fields are additive. |

## Detailed Implementation Plan

The implementation is grouped into three logical commits/PRs so core API changes, shared `_common` engine changes, and
CLI/MCP exposure (with user documentation) each land independently with unit and integration tests. Add the
`GPL-3.0-or-later` license header to all new Python files and update copyright years in modified files per `AGENTS.md`.

### PR 1: `feat(core): classify ROM auxiliary files by role and expose patch extension helpers`

#### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Type / Scope:** Core ROM base class and public auxiliary descriptors.
- **Proposed Changes:**
  - Define `AuxiliaryRole(StrEnum)` (`APPLIED_PATCH = 'applied-patch'`, `UNAPPLIED_PATCH = 'unapplied-patch'`,
    `OTHER = 'other'`) and frozen, slotted, keyword-only dataclass `AuxiliaryFile` with fields `path: Path` and
    `role: AuxiliaryRole`.
  - Add protected method `ROM._auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]` returning `()` by default.
  - Update default `ROM.auxiliary_paths` to return
    `tuple(dict.fromkeys(item.path for item in self._auxiliary_files()))`, keeping `ROM.info['paths']['auxiliary_paths']`
    unchanged.
  - Add `@property def auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]` returning `self._auxiliary_files()`,
    and when `type(self).auxiliary_paths is not ROM.auxiliary_paths`, appending extra paths from `self.auxiliary_paths`
    as `AuxiliaryRole.OTHER` (deduplicated via normalized/case-folded path keys against all `_auxiliary_files()` entries
    including `APPLIED_PATCH`).
  - Update docstrings for `ROM.auxiliary_paths`, `ROM.auxiliary_files`, and `ROM._auxiliary_files()`.
- **Why:** Implements Part A1 with two public properties while preserving third-party plugin compatibility.

#### 2. `packages/frit-core/frit/core/rom/__init__.py` (Modify)

- **Type / Scope:** Public module re-exports.
- **Proposed Changes:** Create `__all__ = ('AuxiliaryFile', 'AuxiliaryRole')` re-exporting both types from
  `frit.core.rom.base` (the file currently contains only a module docstring).
- **Why:** Makes the new auxiliary descriptor types directly importable from `frit.core.rom`.

#### 3. `packages/frit-core/frit/core/plugin.py` (Modify)

- **Type / Scope:** Plugin API version.
- **Proposed Changes:** Increment `PLUGIN_API_VERSION` from `(1, 2)` to `(1, 3)`.
- **Why:** `doc/PLUGIN_DEVELOPMENT.md` specifies incrementing the minor plugin API version for backward-compatible
  additions to the plugin interface.

#### 4. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** `FlatROM` auxiliary file reporting.
- **Proposed Changes:**
  - Replace `FlatROM.auxiliary_paths` with `FlatROM._auxiliary_files()` implementing Part A2 (emitting `APPLIED_PATCH`
    for applied autopatches when `self.__autopatch` is `True`, or lazily calling `get_autopatches(...)` with
    `self.__skip_patch_formats` cached in `self.__detected_autopatches` and emitting `UNAPPLIED_PATCH` when
    `self.__autopatch` is `False` and `self.META.supports_softpatching`, combined with `super()._auxiliary_files()`
    minus `self.primary_path` and `self.secondary_paths`).
- **Why:** Classifies applied versus unapplied softpatches at the source while inheriting `ROM.auxiliary_paths`.

#### 5. `packages/frit-core/frit/core/formats/dosbox/pure.py` (Modify)

- **Type / Scope:** `DOSZ` format bug fix and auxiliary role classification.
- **Proposed Changes:**
  - Replace `DOSZ.auxiliary_paths` with `DOSZ._auxiliary_files()`, combining `super()._auxiliary_files()` with
    `AuxiliaryFile(path=p, role=AuxiliaryRole.OTHER)` for each path in `self._overlay_paths` (deduplicated by path).
- **Why:** Fixes the bug where `DOSZ` dropped inherited `FlatROM` softpatches and classifies `.dosc` overlays as
  `AuxiliaryRole.OTHER`.

#### 6. `packages/frit-core/frit/core/file/patch/__init__.py` (Modify)

- **Type / Scope:** Public patch and autopatch extension helpers.
- **Proposed Changes:**
  - Add `patch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]` returning lowercase extensions from
    readable formats in `REGISTRY` (for `CompoundFormat`, checking `member.META.read and not _is_skipped(member,
    skip_formats)` over `patch_type.formats`).
  - Add `autopatch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]` returning lowercase extensions
    for all slots evaluated by `autopatch_candidates()` (slot 0 plus numbered slots 1–9), excluding formats matched by
    `skip_formats` and any `CompoundFormat` whose readable members are all skipped.
  - Export both in `__all__`.
- **Why:** Implements Part A3 without exposing private patch constants to frontends.

#### 7. `doc/PLUGIN_DEVELOPMENT.md` (Modify)

- **Type / Scope:** Plugin developer documentation.
- **Proposed Changes:** Document `ROM._auxiliary_files()`, `ROM.auxiliary_files`, `AuxiliaryFile`, `AuxiliaryRole`, and
  `PLUGIN_API_VERSION` `(1, 3)`, noting that `auxiliary_paths` remains supported for backward compatibility.
- **Why:** Required by `AGENTS.md` when changing the plugin API.

#### 8. `tests/core/rom/test_base.py`, `tests/core/formats/dosbox/test_pure.py`, `tests/core/file/patch/test___init__.py` (Modify)

- **Type / Scope:** Core unit tests.
- **Proposed Changes:**
  - `test_base.py`: test `AuxiliaryFile`/`AuxiliaryRole`, `FlatROM.auxiliary_files` under `autopatch=True` and
    `autopatch=False` (`skip_patch_formats` forwarding and caching), `ROM.auxiliary_paths` delegation, single-call
    behavior on subclasses, and `ROM.auxiliary_files` fallback for plugins overriding `auxiliary_paths` (including
    case-normalized deduplication against `APPLIED_PATCH`).
  - `test_pure.py`: test that `DOSZ.auxiliary_files` includes both `.dosc` (`OTHER`) and inherited softpatches
    (`APPLIED_PATCH` / `UNAPPLIED_PATCH`).
  - `test___init__.py`: test `patch_extensions()` and `autopatch_extensions()` (slot 0, slots 1–9, `skip_formats`, and
    `CompoundFormat` member exclusions).
- **Why:** Verifies all Part A contracts before frontend integration.

### PR 2: `feat(frontend): support auxiliary file selection, planning, and writing in manage`

#### 9. `packages/frit-frontend-common/frit/frontend/_common/auxiliary.py` (Create)

- **Type / Scope:** Shared auxiliary filter parser and matcher.
- **Proposed Changes:**
  - Implement frozen, slotted, keyword-only `AuxiliaryFilter` and `parse_auxiliary_files(tokens: Sequence[str] | None,
    *, skip_patch_formats: Collection[str] = ()) -> AuxiliaryFilter` per Part B.
  - Export `('AuxiliaryFilter', 'parse_auxiliary_files')` in `__all__`.
- **Why:** Isolates filter grammar and matching logic, mirroring `match_hashes.py`.

#### 10. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** Scan-time auxiliary discovery, fingerprinting, and selection precedence.
- **Proposed Changes:**
  - Define frozen, slotted, keyword-only `_FoundAuxiliary` (fields: `path: Path`, `role: AuxiliaryRole`, `size: int`,
    `contained: bool`, `fingerprints: tuple[PathDependency, ...]`, `anchor_dir: Path`, `source_name: str`,
    `matches_rom_stem: bool`, `extension: str`) and `SelectedAuxiliary` (fields: `source: SourceRef`, `size: int`,
    `rel_dir: PurePosixPath`, `source_name: str`, `matches_rom_stem: bool`, `extension: str`,
    `owner_file_index: int | None`). Export `SelectedAuxiliary` in `__all__`.
  - Add `auxiliaries: tuple[_FoundAuxiliary, ...] = ()` and `auxiliary_warnings: tuple[str, ...] = ()` to `_LoadedROM`
    and `_FoundROM` (forwarded by `_describe()`).
  - Add `auxiliary_files: tuple[SelectedAuxiliary, ...] = ()`, `auxiliary_skipped_paths: tuple[Path, ...] = ()`, and
    `auxiliary_warnings: tuple[str, ...] = ()` to `SelectedGame`.
  - Add `aux_filter: AuxiliaryFilter = AuxiliaryFilter()` parameter to `select_with_dats()`, `select_by_detection()`,
    and internal helpers (`_detect_batch`, `_match_batch`, `_detect_path`, `_scan`, `_load`), leaving `scan.py`
    unchanged. Pass `aux_filter`, `regular_paths`, and `root` into `_Selector`.
  - Implement Part C in `_load()` and `_Selector`: skip `rom.auxiliary_files` when `aux_filter.is_none`; read
    `rom.auxiliary_files` outside `track_path_dependencies()`; catch `stat()` `OSError` and reject non-`S_ISREG` /
    non-`ArchiveMemberFile` entries into `_LoadedROM.auxiliary_warnings`; include `(aux.path, aux.role)` in
    `_equivalence()`; enforce regular-file precedence; bind auxiliaries only to each `SelectedFile`'s winning source
    after duplicate resolution ([manage.md](manage.md), C3); leave filter-excluded auxiliaries in regular `skipped`;
    check on-disk containment with `directory_contains()` and archive-member containment with
    `PurePosixPath(member).is_relative_to(anchor_member_dir)` in the same archive; record `--convert` and containment
    skips in `SelectedGame.auxiliary_skipped_paths`; and keep auxiliary paths in `SelectionResult.skipped` for `plan.py`
    Pass 2 removal.
- **Why:** Implements Part C without modifying `scan.py`, polluting ROM fingerprints, or losing `SkipReason` on refusal.

#### 11. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Modify)

- **Type / Scope:** Path layout, `multi-aux` subfolder rules, and auxiliary stem renaming.
- **Proposed Changes:**
  - Add `GameSubdir.MULTI_AUX = 'multi-aux'` and update `_has_folder()` and `archive_paths()` per Part D1.
  - Extract `_check_path_limits(path, rules, temporary, *, fixed=False)` from `_target_path()` (enforcing
    `rules.name_limit`, `rules.path_limit`, and `_TEMPORARY_NAME`) and call it from both `_target_path()` and
    `auxiliary_path()`.
  - Add singular `auxiliary_path(game, aux, rules, file_paths, *, archive_path: PurePosixPath | None = None) ->
    PurePosixPath` (exported in `__all__`) implementing Part D1's folder, `<output_stem>` (including single-ROM packed
    `len(game.files) == 1`, packed MAME disk, `ITEMS`, and loose `IMAGE`/`ROM`/`SET`), and `_check_path_limits()` rules.
  - Update `name_characters()` to include `aux.source_name` and `aux.rel_dir` components.
- **Why:** Implements Part D1 with consistent parameter ordering, `path_limit` enforcement, and non-ASCII character
  probing for auxiliary names and relative directories.

#### 12. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Modify)

- **Type / Scope:** Two-pass planning and auxiliary clash/deduplication rules.
- **Proposed Changes:**
  - Add `auxiliary_outputs: tuple[int, ...] = ()` to `PlannedGame`, and add
    `auxiliary_outputs: tuple[PlannedOutput, ...] = ()`, `auxiliary_skipped: int = 0`, and
    `auxiliary_warnings: tuple[str, ...] = ()` to `Plan`.
  - Update `_packed_outputs()` to also return `(archive_path, file_paths)` merged by `game.files` index so Pass 1
    retains per-copy `(archive_path, file_paths)` locally for Pass 2.
  - Implement Pass 2 per Part D2: call `auxiliary_path()` per auxiliary catching `UnsafePath`; perform file/folder
    collision checks including `rel_dir` parent folders; treat all Pass 1 collisions as "regular file wins, auxiliary
    skipped with warning"; deduplicate identical-byte Pass 2 auxiliary clashes (short-circuiting on `(source.path,
    source.fingerprints)`, re-verifying fingerprints during `hash_source()`, catching I/O errors as `ScanFailure`);
    increment `Plan.auxiliary_skipped` once per accepted game for its selection-stage `auxiliary_skipped_paths` (and
    non-regular skips) plus Pass 2 per-copy skips; merge accepted-game selection warnings and Pass 2 warnings into
    `Plan.auxiliary_warnings` (without calling `warn()`); and remove planned and accepted-game `auxiliary_skipped` paths
    from `plan.skipped`.
- **Why:** Implements Part D2 so regular game files always win clashes without speculative `auxiliary_copies` state.

#### 13. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Type / Scope:** Two-pass isolated auxiliary writing and `ManageSummary` accounting.
- **Proposed Changes:**
  - Add `_State.SKIPPED` and `WriteObserver.warn(self, message: str, /) -> None` (default no-op).
  - Extend `ManageSummary`, `ManageSummary.unwritten()`, and `ManageSummary.data` with `auxiliary_written`,
    `auxiliary_replaced`, `auxiliary_present`, `auxiliary_not_attempted`, `auxiliary_skipped`, and `auxiliary_warnings`.
  - Add `aux_states` (`list[_State]`) and a dedicated loose-file auxiliary write helper to `_Writer` (reflinking from
    `SOURCE` for on-disk files, extracting per copy for archive members, reusing `--overwrite`, `--space-check`,
    fingerprint checks, and worker/cancellation paths).
  - Split `run_plan()` into Write Pass 1 (all regular `game.outputs`, tracking succeeded games and completing
    `self.__taken`) and Write Pass 2 (`game.auxiliary_outputs` for games whose Pass 1 succeeded):
    - Before writing an auxiliary, check `path_key(output.path) in self.__taken`; if present, skip without byte
      comparison or overwrite, set `aux_states[pos] = _State.SKIPPED`, emit a warning once via `observer.warn()`, append
      to `writer.auxiliary_warnings`, and increment `writer.auxiliary_skipped`.
    - Track `aux_last` and advance `observer.advance()` for every auxiliary (written, skipped, failed, or unattempted
      after Pass 1 failures).
    - Compute `auxiliary_not_attempted` from remaining `PENDING` entries in `aux_states` at the end of `run_plan()`,
      `auxiliary_skipped = plan.auxiliary_skipped + writer.auxiliary_skipped`, and
      `auxiliary_warnings = (*plan.auxiliary_warnings, *writer.auxiliary_warnings)`.
- **Why:** Implements Part D3 with unconditional regular-output precedence over auxiliaries and isolated write failures.

#### 14. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Type / Scope:** Orchestration entry point.
- **Proposed Changes:**
  - Add `auxiliary_files: tuple[str, ...] | None = None` to `ManageOptions`.
  - Parse and validate `auxiliary_files` inside `check_options()` via `parse_auxiliary_files(...,
    skip_patch_formats=options.exclude_patch_formats)` (converting `ValueError` to `ManageUsageError`).
  - Pass `aux_filter` through selection and planning, emit `plan.auxiliary_warnings` once via `frontend.warn()`, pass
    `len(plan.outputs) + len(plan.auxiliary_outputs)` to `frontend.writing(total)`, and forward `WriteObserver.warn()`
    to `frontend.warn()`.
- **Why:** Connects Parts B, C, and D in the shared frontend runner with synchronous option validation.

#### 15. `tests/frontend/_common/test_auxiliary.py` (Create)

- **Type / Scope:** Unit tests for `frit.frontend._common.auxiliary`.
- **Proposed Changes:** Test default non-patch matching, `none`/`all`/`+all`/`patch`/`autopatch`, left-to-right `+`/`-`
  modifiers (`-patch,+.ips`), case and leading-dot normalization, `--exclude-patch-formats`, `APPLIED_PATCH` exclusion,
  and invalid token errors (empty sequence/token, `-all`, bare after modifier, `none` with other tokens).
- **Why:** Verifies all Part B filter grammar and matching rules.

#### 16. `tests/frontend/_common/test_selection.py`, `test_output_path.py`, `test_plan.py`, `test_write.py`, `test_manage.py` (Modify)

- **Type / Scope:** Unit and integration tests for `frit.frontend._common`.
- **Proposed Changes:**
  - `tests/frontend/_common/test_selection.py`: test DAT-matched regular precedence (including incomplete/filtered
    entries), `--dat none` non-`unknown-raw` regular precedence (`DOSC`), unselected ROM and filter-excluded regular
    skip reasons, winning-source binding, archive-member auxiliaries (including non-file rejection and archive
    containment), outside-`SOURCE` and parent-directory warnings, `stat()` `OSError` warnings, `--convert` skip
    warnings, independent fingerprinting, and tied-format equivalence.
  - `tests/frontend/_common/test_output_path.py`: test `GameSubdir.MULTI_AUX` (loose, `--container`, and packed MAME
    disks), stem-matching renaming (`.ips1` slot digits, compressed ROMs, loose `ROM`/`SET`/`IMAGE`, multi-ROM
    containers), multi-directory `SET`/`IMAGE` common folder anchoring, relative subdirectory preservation,
    `path_limit` and `_TEMPORARY_NAME` enforcement via `_check_path_limits()`, and `name_characters()`.
  - `tests/frontend/_common/test_plan.py`: test Pass 1 over Pass 2 clash priority (all Pass 1 collisions skip the
    auxiliary), file/folder clashes, refused game auxiliary reversion (preserving original `SkipReason`),
    selection-stage `auxiliary_skipped_paths` counting, different-byte and identical-byte Pass 2 auxiliary clashes,
    `hash_source()` I/O error handling, and `UnsafePath` isolation.
  - `tests/frontend/_common/test_write.py`: test two-pass writing (including Game A auxiliary vs. later Game B
    converted ROM additional file in `__taken`), `_State.SKIPPED` and `aux_last` progress advancement, isolated
    auxiliary write failure (no rollback, `games_written` unaffected, error recorded), shared auxiliary when Game A
    fails Pass 1 and Game B succeeds, `DISK_FULL` stop, `--overwrite` (`never`/`always`/`mismatch`/`invalid`) on
    existing auxiliaries, archive-member extraction, reflinks from `SOURCE`, `WriteObserver.warn()`, and `ManageSummary`
    `auxiliary_*` / `unwritten()` fields.
  - `tests/frontend/_common/test_manage.py`: end-to-end orchestration tests covering CUJs 1–5 and synchronous
    `check_options()` validation.
- **Why:** Verifies all Part C–D invariants and edge cases with synthetic test data.

### PR 3: `feat(frontend): expose auxiliary file options and summary fields in CLI and MCP manage`

#### 17. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Modify)

- **Type / Scope:** CLI command options and help text.
- **Proposed Changes:**
  - Add single comma-separated `--auxiliary-files` Click option (`default=None`, `metavar='[+|-]EXT|GROUP[,...]'`,
    splitting with `tuple(item.strip() for item in value.split(','))` so empty tokens are preserved for
    `check_options()` validation), wiring it into `ManageOptions.auxiliary_files`.
  - Update `--dir-game-subdir` help text to document `multi-aux` (choices already derive from `GameSubdir`).
  - Forward `WriteObserver.warn()` to `frontend.warn()`. No custom summary table code is needed:
    `emit_output(summary.data)` renders all new `auxiliary_*` keys (including `auxiliary_warnings`) across human, JSON,
    YAML, and shell output formats.
- **Why:** Exposes the feature on the CLI with consistent flags, summary output, and exit code `PARTIAL_FAILURE` (15) on
  auxiliary write errors.

#### 18. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Modify)

- **Type / Scope:** MCP `manage` and `job_status` tools.
- **Proposed Changes:**
  - Add `auxiliary_files: list[str] | None = None` argument to `manage`, forwarded to `ManageOptions` as
    `None if auxiliary_files is None else tuple(auxiliary_files)` (so an explicit `[]` triggers `ToolError`).
  - Update `dir_game_subdir` type annotation to `Literal['never', 'multiple', 'multi-aux', 'always']`.
  - Update both the `manage` and `job_status` MCP tool docstrings to document `auxiliary_files`, `multi-aux`,
    `auxiliary_*` counters, and `auxiliary_warnings`.
- **Why:** Keeps CLI and MCP options in sync as required by [manage.md](manage.md) and `AGENTS.md`.

#### 19. `doc/user/cli/manage.md` and `doc/user/mcp/README.md` (Modify)

- **Type / Scope:** User-facing CLI and MCP documentation.
- **Proposed Changes:**
  - `doc/user/cli/manage.md`: document `--auxiliary-files` (default non-patch auxiliaries, `none`/`all`/`patch`/
    `autopatch`, `+`/`-` syntax and `--auxiliary-files=-.ext`), `--dir-game-subdir multi-aux` (loose and packed
    containers), stem-renaming, relative subdirectories, archive-member extraction, outside-`SOURCE`/parent-directory
    and `--convert` warnings, isolated clashes/errors, `auxiliary_*` summary fields, and the per-ROM `stat()` overhead
    under `--no-autopatch`.
  - `doc/user/mcp/README.md`: document `auxiliary_files`, `multi-aux`, and `auxiliary_warnings` in `job_status`, linking
    to `doc/user/cli/manage.md` for full rules.
- **Why:** Required by `AGENTS.md` in the same commit as user-facing CLI/MCP changes.

#### 20. `tests/frontend/cli/test_manage.py` and `tests/frontend/mcp/tools/test_manage.py` (Modify)

- **Type / Scope:** End-to-end CLI and MCP tests.
- **Proposed Changes:**
  - `tests/frontend/cli/test_manage.py`: test `--auxiliary-files` CLI parsing (including `--auxiliary-files=-.ext`,
    `""` empty-token rejection, `none`, `all`, `patch`, `autopatch`, invalid usage exit code), `--dir-game-subdir
    multi-aux` with loose and `--container` output, `PARTIAL_FAILURE` (15) on auxiliary write error, and
    JSON/YAML/human summary fields.
  - `tests/frontend/mcp/tools/test_manage.py`: test `auxiliary_files` and `dir_game_subdir='multi-aux'` tool calls,
    synchronous `ToolError` on invalid or empty `[]` `auxiliary_files`, and `job_status` returning `auxiliary_*` counts
    and `auxiliary_warnings`.
- **Why:** Verifies CLI and MCP parity and serialized output schemas.

### Verification Plan

- **Unit & Integration Tests:** Run `uv run --no-group pex-bootstrap pytest --cov` across all affected suites
  (`tests/core/rom/`, `tests/core/formats/dosbox/`, `tests/core/file/patch/`, `tests/frontend/_common/`,
  `tests/frontend/cli/test_manage.py`, `tests/frontend/mcp/tools/test_manage.py`) and the full test suite, confirming
  all tests pass with no coverage regression.
- **Static Analysis, Linting & Licensing:**
  - `uv run --no-group pex-bootstrap ruff check .`
  - `uv run --no-group pex-bootstrap mypy packages tests`
  - `uv run --no-group pex-bootstrap reuse lint`
  - `uv lock --check`
- **Cross-Platform Verification:** Push the branch to `win-test` and run pytest on Windows (with `--basetemp` under
  `D:\ai-workspace\frit\tmp`) to verify Windows path rules, `S_ISREG`/symlink containment, and
  `open_shared()`/`replace_file()` behavior for auxiliary files.
