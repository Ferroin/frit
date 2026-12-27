# `frit manage`: auxiliary file handling

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-27

--------------------------------------------------------------------------------

## Overview

This document extends [manage.md](manage.md) to implement auxiliary file handling in `frit manage` (`Ferroin/frit#45`).
It supersedes the non-goal in [manage.md](manage.md) that excluded files outside a game, such as sidecar patches and
overlays, from being copied.

Auxiliary files are files that belong alongside a ROM without being part of the ROM data itself, such as DOSBox Pure
`.dosc` configuration overlays and sidecar softpatch files (`.ips`, `.bps`, `.ups`, and numbered slots `.ips1`–`.ips9`).
FRIT's core library already exposes these paths through `ROM.auxiliary_paths`, but `frit manage` currently ignores them.

This design adds role classification for auxiliary files in `frit.core.rom`, fixes `DOSZ.auxiliary_paths` so it no
longer drops softpatches, and extends `frit manage` across `frit.frontend._common`, `frit.frontend.cli`, and
`frit.frontend.mcp` to copy eligible auxiliary files alongside organized ROMs and single-game containers.

## The Problem

When a user organizes a collection with `frit manage`, any companion file that is not a DAT item or a ROM secondary file
is left behind in `SOURCE` and reported as unmatched or unrecognized:

- **Lost configuration overlays:** A DOSBox Pure `.dosz` package paired with a `.dosc` overlay loses its overlay when
  organized against a DAT, because the DAT only lists the `.dosz` file.
- **Lost unapplied softpatches:** A user organizing unpatched ROMs with `--no-autopatch` cannot keep sidecar softpatches
  paired with the copied ROMs, especially when DAT matching renames the ROM file.
- **No role distinction in `frit.core.rom`:** `ROM.auxiliary_paths` returns only bare `Path` values. A caller cannot
  tell
  an applied softpatch (which must not be copied beside an already-patched output ROM, or emulators will apply it twice)
  from an unapplied softpatch or a non-patch sidecar like `.dosc` without fragile filename heuristics or hardcoded
  frontend extension lists.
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
2. **Fix `DOSZ.auxiliary_paths`.** `DOSZ` preserves inherited softpatch auxiliaries alongside its `.dosc` overlay.
3. **Opt-in copy control without hardcoded defaults.** `frit manage` (CLI `--auxiliary-files`, MCP `auxiliary_files`)
   defaults to copying non-patch auxiliary roles, always skips applied softpatches, and supports a
   `--match-hashes`-style
   selector with `+`/`-` modifiers and the keywords `none`, `all`, `patch`, and `autopatch` (slot 0 plus numbered slots
   1–9, both honoring `--exclude-patch-formats`).
4. **Unified regular-file precedence.** Any file that matches a DAT entry (even if unselected: incomplete or filtered),
   or in `--dat none` mode matches any format other than `unknown-raw`, is treated as a regular file instead of an
   auxiliary file. Unselected ROMs' auxiliaries keep their regular skip reasons.
5. **Predictable naming, extraction, and containment.** Stem-matching auxiliary files are renamed to match the output
   ROM
   or container; relative subdirectories under the ROM's directory are preserved; archive-member auxiliaries are
   extracted; and auxiliaries outside `SOURCE` or in parent directories relative to the ROM are skipped with warnings.
6. **Container, subfolder, and conversion integration.** Single-game containers place auxiliaries beside the archive
   while
   preserving `--copy-containers`. A new `--dir-game-subdir multi-aux` mode counts eligible auxiliaries toward creating
   a
   game subfolder for both loose games and packed containers. Converted ROMs skip their auxiliaries with a warning.
7. **Regular-over-auxiliary priority and isolated failures.** Regular game outputs always win path clashes over
   auxiliaries. Auxiliary clashes and write failures affect only the auxiliary file (never skipping or rolling back the
   game), while identical-byte auxiliary clashes write once with a warning. Auxiliary write errors still count toward
   `PARTIAL_FAILURE` (exit code 15).
8. **Clear accounting and MCP visibility.** `ManageSummary` tracks `auxiliary_written`, `auxiliary_replaced`,
   `auxiliary_present`, `auxiliary_not_attempted`, and `auxiliary_skipped` separately from `files_*`, treats existing
   auxiliaries under `--overwrite` identically to regular loose files, and surfaces auxiliary warnings in MCP
   `ManageSummary.data`.

## Non-Goals

- Moving, hard-linking, or symlinking ROMs or auxiliary files (copy-only, matching [manage.md](manage.md)).
- Packing auxiliary files inside output containers (no multi-game container output exists in `manage` today; the
  architecture leaves room to route auxiliaries inside if multi-game containers are added later).
- Discovering arbitrary files beside a ROM (such as save files, `.txt`, or cover art) that are not reported by the ROM
  format's auxiliary interface.
- Adding a `frit.config` section for `manage` options.
- Eliminating `get_autopatches()` `stat()` overhead under `--no-autopatch` (documented as a known limitation).
- Copying unapplied softpatch candidates in the same or later slots that `FlatROM` does not expose.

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
    is
    extracted from `pack.zip` and written beside it as `TARGET/<DAT>/Doom (1993)/Doom (1993).dosc`.
  - If `pack.zip` instead held only `doom.dosz` with `doom.dosc` beside it on disk, `--copy-containers` still copies
    `pack.zip` directly and copies `doom.dosc` beside it.

### CUJ 4: DAT-matched or format-recognized files stay regular files

- **Given:** A DAT lists both `game.dosz` and `game.dosc` in a game entry (or `game.dosc` is in an incomplete DAT
  entry).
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
  - Game A and Game B are both written cleanly; only the clashing auxiliary of Game B (or the auxiliary of the converted
    ROM) is skipped with a warning and counted in `auxiliary_skipped`.
  - If an auxiliary fails to write due to an I/O error, the ROM remains written and is not rolled back, the error is
    recorded in `errors`, and the CLI exits with `PARTIAL_FAILURE` (15).
  - Through MCP, `job_status` includes both the `auxiliary_*` counts and the auxiliary warnings in `ManageSummary.data`.

## Technical Plan (Architecture)

The work spans five parts across `frit.core`, `frit.frontend._common`, `frit.frontend.cli`, and `frit.frontend.mcp`:

| Part | Content | Where |
|---|---|---|
| A | Auxiliary role classification, `DOSZ` fix, public patch/autopatch extension helpers | `frit.core.rom`, `frit.core.formats.dosbox`, `frit.core.file.patch` |
| B | `--auxiliary-files` selector parsing and filtering | `frit.frontend._common.auxiliary` |
| C | Independent auxiliary fingerprinting, regular-file precedence, containment and conversion filtering | `frit.frontend._common.selection` |
| D | `multi-aux` layout, stem renaming, two-pass planning, isolated writing, and `ManageSummary` accounting | `frit.frontend._common.output_path`, `plan.py`, `write.py` |
| E | CLI and MCP options, summary output, MCP warning visibility, and documentation | `frit.frontend._common.manage`, `frit.frontend.cli`, `frit.frontend.mcp`, `doc/` |

```text
 SOURCE ──► scan (claims: secondary_paths only)
               │
               ▼
        selection._load()
        ├─ ROM + match views (track_path_dependencies)
        └─ ROM.auxiliary_files (independent S_ISREG + path_fingerprint)
               │
               ▼
        selection (DAT or detection)
        ├─ regular_paths: DAT-matched (with DATs) OR non-unknown-raw (without DATs)
        ├─ exclude regular_paths & APPLIED_PATCH from auxiliaries
        └─ attach eligible auxiliaries to SelectedGame.auxiliary_files
               │
               ▼
        plan (two-pass)
        ├─ Pass 1: plan all regular game outputs (refused games revert auxiliaries to regular skips)
        └─ Pass 2: plan eligible auxiliaries against committed paths/folders
                   (regular files always win; aux clashes/UnsafePath skip only the aux;
                    identical-byte clashes deduplicate with warning)
               │
               ▼
        write (per game)
        ├─ 1. write game.outputs (with set_aside_outputs rollback)
        └─ 2. if game.outputs succeeded: write game.auxiliary_outputs independently
               │
               ▼
        ManageSummary: files_* + auxiliary_* + auxiliary_warnings + errors
```

### Part A: Core Auxiliary Classification & Patch Helpers (`frit.core`)

#### A1. `AuxiliaryRole` and `AuxiliaryFile`

Add a small, frozen descriptor model in `frit.core.rom.base` (re-exported from `frit.core.rom`):

- `AuxiliaryRole(StrEnum)`:
  - `APPLIED_PATCH = 'applied-patch'`: a softpatch that was applied to the loaded ROM data.
  - `UNAPPLIED_PATCH = 'unapplied-patch'`: a sidecar softpatch discovered for the ROM that was not applied.
  - `OTHER = 'other'`: a non-patch auxiliary file (such as a DOSBox Pure `.dosc` overlay or a third-party plugin
    sidecar).
- `AuxiliaryFile` (`@dataclass(frozen=True, slots=True, kw_only=True)`):
  - `path: Path`
  - `role: AuxiliaryRole`

On `ROM`:

- Add `auxiliary_files` property returning `tuple[AuxiliaryFile, ...]`, defaulting to `()`.
- Update default `ROM.auxiliary_paths` to return `tuple(dict.fromkeys(item.path for item in self.auxiliary_files))`.
- **Backward compatibility for third-party plugins:** A third-party plugin that only overrides `auxiliary_paths` (and
  not `auxiliary_files`) continues to work: callers that read `auxiliary_files` (or a helper on `ROM` such as
  `resolved_auxiliary_files`) include any path present in `auxiliary_paths` that is missing from `auxiliary_files` with
  `AuxiliaryRole.OTHER`. Built-in formats override `auxiliary_files` instead of `auxiliary_paths`.

#### A2. `FlatROM` and `DOSZ`

- **`FlatROM.auxiliary_files`** (`packages/frit-core/frit/core/rom/flat.py`):
  - When `autopatch=True`, emits `AuxiliaryFile(path=p.path, role=AuxiliaryRole.APPLIED_PATCH)` for each patch in
    `self.__foi.autopatches`.
  - When `autopatch=False` and `self.META.supports_softpatching`, lazily calls `get_autopatches(...)` and emits
    `AuxiliaryFile(path=p, role=AuxiliaryRole.UNAPPLIED_PATCH)`.
  - Combines `super().auxiliary_files` with the autopatch entries, excluding `primary_path` and `secondary_paths`,
    deduplicated by path in order.
  - Removes the redundant `FlatROM.auxiliary_paths` override (inherited from `ROM.auxiliary_paths`).
- **`DOSZ.auxiliary_files` bug fix** (`packages/frit-core/frit/core/formats/dosbox/pure.py`):
  - Replaces `DOSZ.auxiliary_paths` with `DOSZ.auxiliary_files`, returning `(*super().auxiliary_files,
    *(AuxiliaryFile(path=p, role=AuxiliaryRole.OTHER) for p in self._overlay_paths))` deduplicated by path. This fixes the
    bug where `DOSZ` dropped inherited `FlatROM` softpatches.

#### A3. Public Patch & Autopatch Extension Helpers

Add two public functions in `packages/frit-core/frit/core/file/patch/__init__.py`:

- `patch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]`: returns all lowercase extensions
  registered across readable formats in `PATCH_REGISTRY`, excluding formats matched by `skip_formats`.
- `autopatch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]`: returns all lowercase extensions
  evaluated by `autopatch_candidates()` — both slot 0 (e.g., `.ips`, `.bps`) and numbered slots 1–9 (e.g.,
  `.ips1`–`.ips9`, `.bps1`–`.bps9`) — excluding formats matched by `skip_formats`.

### Part B: Auxiliary Filter Parsing (`frit.frontend._common.auxiliary`)

A new module `frit.frontend._common.auxiliary` parses `--auxiliary-files` / `auxiliary_files`, mirroring
`match_hashes.py`:

- **`AuxiliaryFilter`** (`@dataclass(frozen=True, slots=True, kw_only=True)`):
  - `include_non_patch: bool = True` (default behavior: match `AuxiliaryRole.OTHER`)
  - `include_all: bool = False` (set by `all`)
  - `include_extensions: frozenset[str] = frozenset()`
  - `exclude_extensions: frozenset[str] = frozenset()`
  - `is_none: bool` property (true when nothing can match, allowing `_load()` to skip auxiliary discovery).
  - `matches(item: AuxiliaryFile) -> bool`:
    1. If `item.role is AuxiliaryRole.APPLIED_PATCH`: always returns `False`.
    2. Compute lowercase suffix of `item.path.name` (`Path(item.path.name).suffix.lower()`).
    3. If suffix is in `exclude_extensions`: returns `False`.
    4. If `include_all`: returns `True`.
    5. If `include_non_patch` and `item.role is AuxiliaryRole.OTHER`: returns `True`.
    6. Returns `suffix in include_extensions`.

- **Token grammar (`parse_auxiliary_files(tokens, *, skip_patch_formats=())`):**
  - Accepts comma-separated tokens (CLI) or a sequence of strings (MCP).
  - `none`: returns an empty filter (`include_non_patch=False, include_all=False`). Combining `none` with any other
    token is a usage error.
  - Bare tokens (without `+` or `-`) replace the default (`include_non_patch=False`); `+`/`-` tokens modify the current
    state (starting from the default `include_non_patch=True` if no bare token preceded them), evaluated left to right.
  - Keywords:
    - `all`: sets `include_all=True` and clears `exclude_extensions` (with `-all`, raises usage error — use `none`).
    - `patch`: expands to `patch_extensions(skip_formats=skip_patch_formats)` (supports `+patch` / `-patch`).
    - `autopatch`: expands to `autopatch_extensions(skip_formats=skip_patch_formats)` (slot 0 + slots 1–9; supports
      `+autopatch` / `-autopatch`).
  - Extension tokens: any other token is normalized by lowercasing and prepending `.` if missing (e.g., `dosc` ->
    `.dosc`, `.IPS1` -> `.ips1`). Empty tokens or tokens containing path separators (`/`, `\`) are usage errors.

### Part C: Scanning, Selection & Precedence (`scan.py`, `selection.py`)

- **`scan.py`:** No change to `ScanResult.claims` (still `rom.secondary_paths` only). Auxiliary files remain visible to
  DAT matching and format detection.
- **Independent fingerprinting in `selection.py:_load()`:**
  - When `not aux_filter.is_none`, inspect `rom.auxiliary_files` (plus any extra `rom.auxiliary_paths` as
    `AuxiliaryRole.OTHER`) *after* exiting `with track_path_dependencies():`.
  - Skip `AuxiliaryRole.APPLIED_PATCH` immediately (already covered by `rom.patches` / `SourceRef.patches`).
  - For each remaining auxiliary path:
    - If it resolves to a member inside an archive (`ArchiveMemberBase` node), record `contained=True`, its uncompressed
      `size`, and the parent archive's `path_fingerprint()`.
    - Otherwise, verify `stat()` succeeds and `S_ISREG(st.st_mode)` (non-regular files such as directories or FIFOs are
      skipped with a warning), and record `contained=False`, `size`, and its own `path_fingerprint()`.
  - Record the owning ROM's **anchor directory** and **source stem**:
    - Loose ROM: anchor is `rom.primary_path.parent`; stem is `rom_name(rom)`.
    - Archive-member ROM with an on-disk auxiliary: anchor is `archive.path.parent` (matching `_autopatch_base()`); stem
      is `rom_name(rom)`.
    - Archive-member ROM with an archive-member auxiliary: anchor is the member's parent directory inside the archive;
      stem is `rom_name(rom)`.
    - Whole-set ROM (`rom.whole_set`): anchor is the set root directory (or archive parent for on-disk auxiliaries);
      stem is `rom_name(rom)`.
- **Tied formats (`_equivalence`):** Include the sorted tuple of `(aux.path, aux.role)` in `_equivalence()` so formats
  that disagree on auxiliary files are not treated as interchangeable without resolving the tie.
- **Unified regular-file precedence:**
  - **DAT mode (`select_with_dats`):** `regular_paths` is the set of paths from every scanned ROM that matched at least
    one DAT entry (`bool(rom.records or rom.filtered)`), regardless of whether that entry is complete, filtered, or
    selected.
  - **Detection mode (`select_by_detection`, `--dat none`):** `regular_paths` is the set of paths from every scanned ROM
    whose detected format ID is not `unknown-raw`. (Because `DOSC` is a recognized format, `.dosc` files are automatically
    treated as regular files in `--dat none` mode.)
  - Any auxiliary whose path is in `regular_paths` is ignored as an auxiliary file and follows regular selection/skip
    accounting.
- **Containment, filter, and conversion checks (for selected ROMs only):**
  - Unselected ROMs do not attach auxiliaries; their auxiliary paths stay in `reasons` under regular `SkipReason`
    values.
  - For each selected ROM's remaining non-applied auxiliaries:
    - If `aux_filter.matches(aux)` is `False`: mark path as handled (excluded from regular `skipped`) and record as
      `auxiliary_skipped` (no warning).
    - If the owning ROM is converted (`file.convert is not None`): emit warning, mark handled, record as
      `auxiliary_skipped`.
    - If on-disk and not inside `SOURCE` (`not directory_contains(source, aux.path)`) or not under the ROM's anchor
      directory (e.g. in a parent directory): emit warning, mark handled, record as `auxiliary_skipped`.
    - Otherwise, wrap as `SelectedAuxiliary` (holding `source: SourceRef` with `part=None, rom_path=None`, `size`,
      `rel_dir: PurePosixPath`, `source_name: str`, `matches_rom_stem: bool`, `extension: str`, `owner_file_index: int |
      None`) and attach to `SelectedGame.auxiliary_files: tuple[SelectedAuxiliary, ...] = ()`.
  - Because `SelectedGame.files` is unchanged, `Packer.find_copy()` and `--copy-containers` continue to recognize
    unchanged source containers directly.

### Part D: Output Paths, Two-Pass Planning & Isolated Writing (`output_path.py`, `plan.py`, `write.py`)

#### D1. Layout and Stem Renaming (`output_path.py`)

- Add `GameSubdir.MULTI_AUX = 'multi-aux'`.
- **Game subfolder rules:**
  - Loose games (`_has_folder`): `MULTI_AUX` creates `<game>/` when `len(game.files) + len(game.auxiliary_files) > 1`
    (in addition to existing `SET` and MAME disk rules). `MULTIPLE` continues to check only `len(game.files) > 1`.
  - Packed containers (`archive_paths`): under `MULTI_AUX`, if `len(game.auxiliary_files) > 0`, both the archive
    (`<game>/<game>.<ext>`) and its auxiliaries (`<game>/<aux>`) are placed inside `<game>/`. Under `MULTIPLE`/`NEVER`,
    auxiliaries sit beside `<game>.<ext>` in the archive's folder (matching MAME disk placement).
- **Auxiliary output paths (`auxiliary_paths()`):**
  - Target folder: the owning ROM's output folder (or the container's folder under `--container`), followed by
    `aux.rel_dir` if non-empty.
  - Target filename:
    - If `aux.matches_rom_stem` is `True`: `<output_stem><aux.extension>`, where `<output_stem>` is the output container
      stem (under `--container`), `PurePosixPath(game.name).name` (for `GameKind.IMAGE`), or the owning `SelectedFile`'s
      output stem (for `GameKind.ITEMS`), and `<aux.extension>` preserves numbered slot digits (e.g., `.ips1`).
    - Otherwise: `aux.source_name`.
  - Sanitize with `_components(..., fixed=False)` against `TargetRules`; if `UnsafePath` is raised, catch per auxiliary
    file in Pass 2.
- Extend `name_characters()` to include `aux.source_name` and `aux.rel_dir` parts so `probe_target()` tests non-ASCII
  characters in auxiliary paths.

#### D2. Two-Pass Planning (`plan.py`)

- **Pass 1 (Regular game outputs):** Runs the existing `_Planner.add()` loop unchanged. If a game is refused
  (`_GameClash` or `UnsafePath`), its auxiliary paths are *not* planned and revert to their regular `SkipReason` in
  `plan.skipped`.
- **Pass 2 (Auxiliary outputs):** Iterates over each planned `PlannedGame` (and each `--dir-template` copy) and plans
  each `SelectedAuxiliary` independently into `Plan.auxiliary_outputs: tuple[PlannedOutput, ...]` and
  `PlannedGame.auxiliary_outputs: tuple[int, ...] = ()`:
  - `UnsafePath`: emit warning, increment `auxiliary_skipped`, continue to next auxiliary.
  - Path collides with a committed Pass 1 folder, or a Pass 1 file / earlier Pass 2 auxiliary with *different* bytes:
    emit warning, increment `auxiliary_skipped`, continue to next auxiliary.
  - Path collides with an earlier Pass 2 auxiliary (or Pass 1 file) with *identical* bytes:
    - Check equality lazily: short-circuit as identical when `(source.path, source.fingerprints)` match; otherwise
      compare sizes first and hash with `hash_source()` (`rom_path=None`) only when two distinct sources have equal sizes.
    - Reuse the existing output index (written once) and emit a warning naming the shared path and games.
  - Populate `Plan.auxiliary_copies: frozendict[int, tuple[int, ...]]` for `--dir-template` copies so later copies
    reflink from the first written copy.
  - Store `Plan.auxiliary_skipped: int = 0` and `Plan.auxiliary_warnings: tuple[str, ...] = ()`.
  - Remove all planned and `auxiliary_skipped` paths from `plan.skipped` so every source file is accounted for once.

#### D3. Isolated Writing & Summary Accounting (`write.py`)

- **Writing (`_Writer.write_game`):**
  1. Write `game.outputs` using existing `set_aside_outputs()` rollback logic.
  2. If `game.outputs` succeeded and `self.stopped is None`, write each index in `game.auxiliary_outputs` one by one
     *outside* `set_aside_outputs()`, using the existing loose-file
     copy/reflink/`--overwrite`/`--space-check`/fingerprint-check path (`rom_path=None`).
  3. On an auxiliary error:
     - If `DISK_FULL`, `CANCELLED`, or `WORKER_LOST`: halt the run and mark remaining unattempted regular and auxiliary
       outputs as `not_attempted`.
     - Otherwise: record the error in `errors` (which causes CLI exit code `PARTIAL_FAILURE`), do **not** roll back
       `game.outputs`, and continue to the next auxiliary / next game.
  4. If `game.outputs` failed, skip `game.auxiliary_outputs` for that copy and count them in `auxiliary_not_attempted`.
  5. Converted ROM additional files (`__check_additional`) check only Pass 1 planned paths so an auxiliary path never
     aborts a converted ROM; if a conversion creates a file at a planned auxiliary path, the auxiliary write sees it via
     `--overwrite` or skips with a warning.
- **Progress and `games_written`:**
  - `frontend.writing(total)` receives `len(plan.outputs) + len(plan.auxiliary_outputs)`.
  - `games_written` checks only `game.outputs` (unchanged).
- **`ManageSummary`:**
  - Add fields: `auxiliary_written: int = 0`, `auxiliary_replaced: int = 0`, `auxiliary_present: int = 0`,
    `auxiliary_not_attempted: int = 0`, `auxiliary_skipped: int = 0`, and `auxiliary_warnings: tuple[str, ...] = ()`.
  - `ManageSummary.data` exposes all six keys (`auxiliary_warnings` as `list[str]`) so both CLI JSON/YAML output and MCP
    `job_status` include them.

### Part E: CLI & MCP Frontends (`manage.py`, `cli/manage.py`, `mcp/tools/manage.py`)

- **`ManageOptions`** (`frit.frontend._common.manage`): add `auxiliary_files: tuple[str, ...] = ()` (parsed and
  validated before scanning, raising `ManageUsageError` on invalid syntax or `none` combined with other tokens).
- **CLI (`frit.frontend.cli.manage`):**
  - Add `--auxiliary-files` option (comma-separated, `metavar='[+|-]EXT|GROUP[,...]'`, matching `--match-hashes`
    conventions; help text notes `--auxiliary-files=-.ext` syntax for leading `-`).
  - `--dir-game-subdir` automatically includes `multi-aux` from `GameSubdir`.
  - Print auxiliary warnings to stderr via `frontend.warn()` and render `auxiliary_*` counts in the summary
    table/JSON/YAML.
- **MCP (`frit.frontend.mcp.tools.manage`):**
  - Add `auxiliary_files: list[str] | None = None` parameter and update `dir_game_subdir` `Literal` to `Literal['never',
    'multiple', 'multi-aux', 'always']`.
  - Update in-band tool documentation for AI agents, explaining the default (non-patch auxiliary roles), keywords
    (`none`, `all`, `patch`, `autopatch`), `+`/`-` modifiers, and `auxiliary_warnings` in `job_status`.

## Alternatives Considered

### Alternative A: Hardcoded `.dosc` default in `frit.frontend._common` with an `AGENTS.md` rule

- **Description:** Keep `ROM.auxiliary_paths` as bare `Path` values, hardcode `DEFAULT_AUXILIARY_EXTENSIONS =
  frozenset({'.dosc'})` in `frit.frontend._common`, infer applied softpatches from `SourceRef.patches`, and rely on an
  `AGENTS.md` rule instructing authors of new ROM formats to update the frontend default list.
- **Pros:** No changes to the `frit.core.rom` public API.
- **Cons:** Couples `frit.core` ROM formats to a frontend constant, relies on manual discipline to keep defaults in
  sync, and leaves third-party ROM plugins unable to participate in default auxiliary copying.
- **Reason for Rejection:** Rejected by author: moving role classification into `frit.core.rom` removes cross-package
  coupling and supports third-party plugins automatically.

### Alternative B: Simple boolean `--[no-]auxiliary-files` toggle

- **Description:** Copy all non-applied auxiliary files by default (or opt in with a single boolean flag) without
  per-extension or `patch`/`autopatch` filtering.
- **Pros:** Smaller CLI and MCP surface area, no filter parser to maintain, and no leading-`-` argument edge cases.
- **Cons:** Cannot copy non-patch overlays (such as `.dosc`) by default while keeping unapplied softpatches opt-in, and
  cannot selectively opt into `patch`, `autopatch`, or individual extensions.
- **Reason for Rejection:** Rejected by author: users need granular control over patch, autopatch, and extension
  selection while defaulting to non-patch auxiliaries.

### Alternative C: Special-case suppression of `DOSC` under `--dat none`

- **Description:** In `select_by_detection()`, suppress any standalone `DOSC` ROM whose path appears in a selected
  `DOSZ`'s `auxiliary_paths` so `Game.dosc` is copied only as an auxiliary of `Game.dosz`.
- **Pros:** Keeps `Game.dosc` paired with `Game.dosz` under `--dat none` even when `--dir-game-subdir multi-aux` or
  `--container` is used.
- **Cons:** Introduces a format-specific exception in detection mode that disagrees with DAT mode, where matching a
  catalog entry always promotes a file to a regular file.
- **Reason for Rejection:** Rejected by author: treating any format match other than `unknown-raw` under `--dat none` as
  equivalent to a DAT match keeps DAT and detection precedence consistent with one rule.

### Alternative D: Claiming auxiliary paths in `scan.py`

- **Description:** Add `rom.auxiliary_paths` to `ScanResult.claims` alongside `rom.secondary_paths` so the scanner skips
  them as standalone files.
- **Pros:** Prevents auxiliary files from ever being scanned or counted as unmatched/unrecognized.
- **Cons:** Breaks DAT-match precedence: a file that is both an auxiliary of one ROM and an item listed in a DAT would
  never be hashed or matched against the DAT.
- **Reason for Rejection:** Rejected by author: DAT-matched files must be treated as regular files even when unselected.

### Alternative E: Single-pass planning (auxiliaries planned inline with each game)

- **Description:** Plan each game's auxiliary files inside `_Planner.add()` right after its regular files.
- **Pros:** One pass over selected games instead of two.
- **Cons:** An earlier game's auxiliary file can claim a path needed by a later game's regular ROM file, causing the
  later game to be skipped as a clash.
- **Reason for Rejection:** Rejected by author: regular game files must always take precedence over auxiliary files.

### Alternative F: Keeping 3-value `GameSubdir` (`never | multiple | always`)

- **Description:** Omit `multi-aux` from `--dir-game-subdir` so auxiliary files never trigger a game subfolder on their
  own.
- **Pros:** Preserves exact parity with igir's 3-value `--dir-game-subdir` option.
- **Cons:** Users organizing collections with non-stem-matching auxiliaries or wanting games with overlays/patches
  grouped in their own subfolders (including packed containers) have no option between `multiple` and `always`.
- **Reason for Rejection:** Rejected by author: `multi-aux` is needed to group games that have eligible auxiliary files,
  including packed containers.

### Alternative G: Appending this design to `doc/designs/manage.md`

- **Description:** Add auxiliary file handling as a new section in `doc/designs/manage.md`.
- **Pros:** Keeps all `manage` design details in one file.
- **Cons:** `doc/designs/manage.md` is already 2,346 lines, marked `Status: Accepted` with all 16 PRs merged, and lists
  auxiliary files under Non-Goals. Modifying it would contradict its frozen baseline and violate the
  one-design-per-feature convention in `AGENTS.md`.
- **Reason for Rejection:** Rejected by author: a standalone design document (`doc/designs/manage-aux.md`) referencing
  `manage.md` is cleaner.

## Risks & Mitigations

| Risk | How it is handled |
|---|---|
| `get_autopatches()` issues ~12 `stat()` calls per ROM under `--no-autopatch` | Documented as a known limitation. Auxiliary discovery is skipped entirely when `--auxiliary-files none` is set. |
| Reading `rom.auxiliary_files` inside `track_path_dependencies()` pollutes ROM fingerprints | Auxiliary files are collected and fingerprinted independently *outside* `track_path_dependencies()`, so a modified auxiliary never fails the ROM copy. |
| Archive-member softpatches sit beside the archive, not under `rom.primary_path.parent` | Containment and relative-path checks anchor on the archive's parent directory (`archive.path.parent`) for on-disk auxiliaries of archived ROMs. |
| Third-party ROM plugins only override `ROM.auxiliary_paths`, not `ROM.auxiliary_files` | Callers merge any extra paths from `auxiliary_paths` as `AuxiliaryRole.OTHER`, preserving backward compatibility without recursion. |
| Non-regular auxiliary paths (directories, FIFOs, broken symlinks) fail or block on open | On-disk auxiliaries are validated with `S_ISREG` during scan; non-regular paths are skipped with a warning. |
| Auxiliary files could cause a game to be skipped or rolled back | Two-pass planning gives regular files priority; auxiliary outputs are written outside `set_aside_outputs()` and never roll back `game.outputs` or affect `games_written`. |
| MCP clients cannot see stderr warnings from `frontend.warn()` | `ManageSummary.data` includes `auxiliary_warnings` alongside the `auxiliary_*` counts. |
| Leading `-` in CLI `--auxiliary-files` (such as `--auxiliary-files -.dosc`) collides with Click flag parsing | Help text and `doc/user/cli/manage.md` document `--auxiliary-files=-.dosc` and comma-separated modifier syntax, matching `--match-hashes`. |
| Existing JSON/YAML and MCP consumers see new keys in `ManageSummary.data` | Existing `files_*`, `games_written`, `skipped`, `clashes`, and `errors` keys retain their exact semantics; `auxiliary_*` fields are purely additive. |

## Detailed Implementation Plan

The implementation is grouped into three logical commits/PRs so core API changes, shared `_common` engine changes, and
CLI/MCP exposure (with user documentation) each land cleanly with full test coverage. All new Python files carry the
`GPL-3.0-or-later` license header, and modified files update their copyright years as required by `AGENTS.md`.

### PR 1: `feat(core): classify ROM auxiliary files by role and expose patch extension helpers`

#### 1. `packages/frit-core/frit/core/rom/base.py` (Modify)

- **Type / Scope:** Core ROM base class and public auxiliary descriptors.
- **Proposed Changes:**
  - Define `AuxiliaryRole(StrEnum)` with values `APPLIED_PATCH = 'applied-patch'`, `UNAPPLIED_PATCH =
    'unapplied-patch'`,
    and `OTHER = 'other'`.
  - Define frozen, slotted, keyword-only dataclass `AuxiliaryFile(path: Path, role: AuxiliaryRole)`.
  - Add `ROM.auxiliary_files -> tuple[AuxiliaryFile, ...]` returning `()` by default, and update default
    `ROM.auxiliary_paths` to return `tuple(dict.fromkeys(item.path for item in self.auxiliary_files))`.
  - Add a helper method or property (such as `ROM.resolved_auxiliary_files -> tuple[AuxiliaryFile, ...]`) that returns
    `self.auxiliary_files` followed by any additional paths returned by `self.auxiliary_paths` wrapped as
    `AuxiliaryRole.OTHER`, so third-party ROM plugins that only override `auxiliary_paths` remain backward compatible.
  - Update docstrings for `ROM.auxiliary_paths` and `ROM.auxiliary_files`.
- **Why:** Enables `frit manage` to distinguish applied softpatches, unapplied softpatches, and non-patch auxiliaries
  without frontend heuristics or hardcoded extension lists.

#### 2. `packages/frit-core/frit/core/rom/__init__.py` (Modify)

- **Type / Scope:** Public module re-exports.
- **Proposed Changes:** Export `AuxiliaryFile` and `AuxiliaryRole` in `__all__`.
- **Why:** Makes the new auxiliary descriptor types part of the public `frit.core.rom` API.

#### 3. `packages/frit-core/frit/core/rom/flat.py` (Modify)

- **Type / Scope:** `FlatROM` auxiliary file reporting.
- **Proposed Changes:**
  - Replace `FlatROM.auxiliary_paths` with `FlatROM.auxiliary_files`:
    - When `self.__autopatch` is `True`, emit `AuxiliaryFile(path=p.path, role=AuxiliaryRole.APPLIED_PATCH)` for each
      patch in `self.__foi.autopatches`.
    - When `self.__autopatch` is `False` and `self.META.supports_softpatching`, lazily call `get_autopatches(...)` and
      emit `AuxiliaryFile(path=p, role=AuxiliaryRole.UNAPPLIED_PATCH)`.
    - Combine with `super().auxiliary_files`, excluding `self.primary_path` and `self.secondary_paths`, deduplicated by
      path in order.
- **Why:** Classifies applied versus unapplied softpatches at the source while inheriting `ROM.auxiliary_paths`.

#### 4. `packages/frit-core/frit/core/formats/dosbox/pure.py` (Modify)

- **Type / Scope:** `DOSZ` format bug fix and auxiliary role classification.
- **Proposed Changes:**
  - Replace `DOSZ.auxiliary_paths` with `DOSZ.auxiliary_files`, combining `super().auxiliary_files` with
    `AuxiliaryFile(path=p, role=AuxiliaryRole.OTHER)` for each path in `self._overlay_paths` (deduplicated by path).
- **Why:** Fixes the bug where `DOSZ` shadowed `FlatROM.auxiliary_paths` and dropped softpatches beside `.dosz` files,
  and classifies `.dosc` overlays as `AuxiliaryRole.OTHER`.

#### 5. `packages/frit-core/frit/core/file/patch/__init__.py` (Modify)

- **Type / Scope:** Public patch and autopatch extension helpers.
- **Proposed Changes:**
  - Add `patch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]` returning lowercase extensions from
    readable formats in `PATCH_REGISTRY`, excluding formats matched by `skip_formats`.
  - Add `autopatch_extensions(*, skip_formats: Collection[str] = ()) -> frozenset[str]` returning lowercase extensions
    for all slots evaluated by `autopatch_candidates()` (slot 0 plus numbered slots 1–9), excluding formats matched by
    `skip_formats`.
  - Export both in `__all__`.
- **Why:** Lets `frit.frontend._common` expand `patch` and `autopatch` keywords without importing private symbols and
  while honoring `--exclude-patch-formats`.

#### 6. `doc/PLUGIN_DEVELOPMENT.md` (Modify)

- **Type / Scope:** Plugin developer documentation.
- **Proposed Changes:** Document `ROM.auxiliary_files`, `AuxiliaryFile`, and `AuxiliaryRole`, noting that plugins should
  override `auxiliary_files` (with `auxiliary_paths` retained for backward compatibility).
- **Why:** Required by `AGENTS.md` when changing the plugin API.

#### 7. `tests/core/rom/test_base.py`, `tests/core/formats/dosbox/test_pure.py`, `tests/core/file/patch/test___init__.py` (Modify)

- **Type / Scope:** Core unit tests.
- **Proposed Changes:**
  - `test_base.py`: test `AuxiliaryFile`/`AuxiliaryRole`, `FlatROM.auxiliary_files` under `autopatch=True` and
    `autopatch=False`, `ROM.auxiliary_paths` delegation, and `resolved_auxiliary_files` fallback for plugins that only
    override `auxiliary_paths`.
  - `test_pure.py`: test that `DOSZ.auxiliary_files` includes both `.dosc` (`OTHER`) and inherited softpatches
    (`APPLIED_PATCH` / `UNAPPLIED_PATCH`).
  - `test___init__.py`: test `patch_extensions()` and `autopatch_extensions()` (including slot 0, slots 1–9, and
    `skip_formats` exclusion).
- **Why:** Verifies all Part A contracts before frontend integration.

### PR 2: `feat(frontend): support auxiliary file selection, planning, and writing in manage`

#### 8. `packages/frit-frontend-common/frit/frontend/_common/auxiliary.py` (Create)

- **Type / Scope:** Shared auxiliary filter parser and matcher.
- **Proposed Changes:**
  - Implement frozen, slotted `AuxiliaryFilter` (`include_non_patch`, `include_all`, `include_extensions`,
    `exclude_extensions`, `is_none`, `matches(item: AuxiliaryFile) -> bool`).
  - Implement `parse_auxiliary_files(tokens: Sequence[str], *, skip_patch_formats: Collection[str] = ()) ->
    AuxiliaryFilter`
    supporting default non-patch roles, bare replacement tokens, `+`/`-` modifiers, `none`, `all`, `patch`, `autopatch`,
    case-insensitive extension normalization (optional leading `.`), and validation errors (`ValueError`) for invalid
    tokens, `-all`, or combining `none` with other tokens.
- **Why:** Isolates filter grammar and matching logic cleanly, mirroring `match_hashes.py`.

#### 9. `packages/frit-frontend-common/frit/frontend/_common/selection.py` (Modify)

- **Type / Scope:** Scan-time auxiliary discovery, fingerprinting, and selection precedence.
- **Proposed Changes:**
  - Add frozen, slotted `_FoundAuxiliary` and `SelectedAuxiliary` dataclasses, and add
    `auxiliary_files: tuple[SelectedAuxiliary, ...] = ()`, `auxiliary_skipped: int = 0`, and
    `auxiliary_warnings: tuple[str, ...] = ()` (or equivalent fields on `SelectionResult` and `SelectedGame`).
  - Pass `aux_filter: AuxiliaryFilter` into scan/selection options; skip `rom.resolved_auxiliary_files` in `_load()`
    when `aux_filter.is_none`.
  - In `_load()`, read `rom.resolved_auxiliary_files` *outside* `with track_path_dependencies():`, ignore
    `APPLIED_PATCH`, validate `S_ISREG` for on-disk paths (recording a warning for non-regular files), handle
    archive-member auxiliaries (`contained=True` with archive fingerprint), record independent `path_fingerprint()` per
    auxiliary, and compute the ROM's anchor directory and source stem (`rom_name(rom)`).
  - Include `(aux.path, aux.role)` in `_equivalence()` for tied formats.
  - Enforce unified regular-file precedence: exclude paths in `regular_paths` (any DAT-matched path in
    `select_with_dats()`; any non-`unknown-raw` path in `select_by_detection()`).
  - For selected ROMs only, apply `aux_filter`, `--convert` skip-with-warning, outside-`SOURCE` (`directory_contains`)
    and parent-directory skip-with-warning, and attach eligible `SelectedAuxiliary` entries to `SelectedGame`.
  - Keep unselected ROMs' auxiliaries in `reasons` under regular `SkipReason` values; exclude handled auxiliaries of
    selected ROMs from `reasons`.
- **Why:** Implements Part C without mutating `ScanResult.claims` or polluting ROM fingerprints.

#### 10. `packages/frit-frontend-common/frit/frontend/_common/output_path.py` (Modify)

- **Type / Scope:** Path layout, `multi-aux` subfolder rules, and auxiliary stem renaming.
- **Proposed Changes:**
  - Add `GameSubdir.MULTI_AUX = 'multi-aux'`.
  - Update `_has_folder()` and `archive_paths()` so `MULTI_AUX` creates `<game>/` when
    `len(game.files) + len(game.auxiliary_files) > 1` (loose) or `len(game.auxiliary_files) > 0` (packed container,
    putting both the archive and its auxiliaries inside `<game>/`).
  - Add `auxiliary_paths(game, layout, rules, *, packed: bool, folder: PurePosixPath | None)` computing each
    `SelectedAuxiliary`'s target `PurePosixPath` (preserving `rel_dir`, renaming stem-matching auxiliaries to match the
    output ROM/container stem while preserving slot digits, and sanitizing with `_components(..., fixed=False)`).
  - Update `name_characters()` to include `aux.source_name` and `aux.rel_dir` components.
- **Why:** Implements Part D1 while keeping `output_path.py` pure and non-ASCII target probing complete.

#### 11. `packages/frit-frontend-common/frit/frontend/_common/plan.py` (Modify)

- **Type / Scope:** Two-pass planning and auxiliary clash/deduplication rules.
- **Proposed Changes:**
  - Add `auxiliary_outputs: tuple[int, ...] = ()` to `PlannedGame`, and add
    `auxiliary_outputs: tuple[PlannedOutput, ...] = ()`, `auxiliary_copies: frozendict[int, tuple[int, ...]] =
    frozendict()`,
    `auxiliary_skipped: int = 0`, and `auxiliary_warnings: tuple[str, ...] = ()` to `Plan`.
  - Keep Pass 1 unchanged for regular game outputs; when a game is refused in Pass 1 (`CLASH` / `FIXED_NAME`), return
    its auxiliary paths to regular `plan.skipped`.
  - Add Pass 2 over planned games/copies to plan each `SelectedAuxiliary` individually:
    - On `UnsafePath` or clash with a Pass 1 folder/file or Pass 2 auxiliary with different bytes: warn, increment
      `auxiliary_skipped`, and skip only that auxiliary.
    - On clash with identical bytes (short-circuiting on `(source.path, source.fingerprints)`, lazy-hashing via
      `hash_source()` with `rom_path=None` only for distinct paths of equal size): reuse existing output and emit a
      warning.
    - Track `auxiliary_copies` across `--dir-template` copies for reflink reuse.
    - Remove planned and `auxiliary_skipped` paths from `plan.skipped`.
- **Why:** Implements Part D2 so regular game files always take precedence over auxiliaries.

#### 12. `packages/frit-frontend-common/frit/frontend/_common/write.py` (Modify)

- **Type / Scope:** Isolated auxiliary writing and `ManageSummary` accounting.
- **Proposed Changes:**
  - Extend `ManageSummary` and `ManageSummary.data` with `auxiliary_written`, `auxiliary_replaced`, `auxiliary_present`,
    `auxiliary_not_attempted`, `auxiliary_skipped`, and `auxiliary_warnings`.
  - Update `_Writer.write_game()` to write `game.auxiliary_outputs` independently *after* `game.outputs` succeeds and
    *outside* `set_aside_outputs()`, reusing the loose-file copy/reflink/`--overwrite`/`--space-check`/fingerprint path
    (and archive-member extraction when `source.contained` is `True`).
  - On auxiliary failure: halt on `DISK_FULL`/`CANCELLED`/`WORKER_LOST`; otherwise append to `errors` (triggering
    `PARTIAL_FAILURE`) without rolling back `game.outputs` or changing `games_written`.
  - If `game.outputs` fails, count `game.auxiliary_outputs` in `auxiliary_not_attempted`.
  - Keep `_Writer.__planned` scoped to Pass 1 paths so conversion additional files never fail on an auxiliary path.
- **Why:** Implements Part D3 with strict failure isolation and complete summary reporting.

#### 13. `packages/frit-frontend-common/frit/frontend/_common/manage.py` (Modify)

- **Type / Scope:** Orchestration entry point.
- **Proposed Changes:**
  - Add `auxiliary_files: tuple[str, ...] = ()` to `ManageOptions`.
  - Parse and validate `auxiliary_files` via `parse_auxiliary_files(...,
    skip_patch_formats=options.exclude_patch_formats)`
    before scanning (converting `ValueError` to `ManageUsageError`).
  - Pass `aux_filter` through selection and planning, emit `plan.auxiliary_warnings` via `frontend.warn()`, and pass
    `len(plan.outputs) + len(plan.auxiliary_outputs)` to `frontend.writing(total)`.
- **Why:** Connects Parts B, C, and D in the shared frontend runner.

#### 14. `tests/frontend/_common/` test modules (Create & Modify)

- **Type / Scope:** Unit and integration tests for `frit.frontend._common`.
- **Proposed Changes:**
  - `test_auxiliary.py`: test default non-patch matching, `none`/`all`/`patch`/`autopatch`, `+`/`-` modifiers, case and
    leading-dot normalization, `--exclude-patch-formats`, `APPLIED_PATCH` exclusion, and invalid token errors.
  - `test_selection.py`: test DAT-matched regular precedence (including incomplete/filtered entries), `--dat none`
    non-`unknown-raw` regular precedence (`DOSC`), unselected ROM regular skip reasons, archive-member auxiliaries,
    outside-`SOURCE`/parent-dir warnings, `--convert` skip warnings, independent fingerprinting, and tied-format
    equivalence.
  - `test_output_path.py`: test `GameSubdir.MULTI_AUX` (loose and `--container`), stem-matching renaming (including
    `.ips1` slot digits and compressed ROMs), relative subdirectory preservation, and `name_characters()`.
  - `test_plan.py`: test Pass 1 over Pass 2 clash priority, refused game auxiliary reversion, different-byte aux clash
    isolation, identical-byte aux deduplication with warning, `UnsafePath` isolation, and `--dir-template`
    `auxiliary_copies`.
  - `test_write.py`: test isolated auxiliary write failure (no rollback, `games_written` unaffected, error recorded),
    `DISK_FULL` stop, `--overwrite` (`never`/`always`/`mismatch`/`invalid`) on existing auxiliaries, archive-member
    extraction, reflinks, and all `ManageSummary` `auxiliary_*` fields.
  - `test_manage.py`: end-to-end orchestration tests covering CUJs 1–5.
- **Why:** Verifies all Part B–D invariants and edge cases with synthetic test data.

### PR 3: `feat(frontend): expose auxiliary file options and summary fields in CLI and MCP manage`

#### 15. `packages/frit-frontend-cli/frit/frontend/cli/manage.py` (Modify)

- **Type / Scope:** CLI command options, help text, and summary output.
- **Proposed Changes:**
  - Add `--auxiliary-files` Click option (`metavar='[+|-]EXT|GROUP[,...]'`, comma-separated parser matching
    `--match-hashes`), wiring it into `ManageOptions.auxiliary_files`.
  - Update `--dir-game-subdir` help text to document `multi-aux` (choices already derive from `GameSubdir`).
  - Render `auxiliary_written`, `auxiliary_replaced`, `auxiliary_present`, `auxiliary_not_attempted`, and
    `auxiliary_skipped` in the human-readable summary table (JSON/YAML use `ManageSummary.data`).
- **Why:** Exposes the feature on the CLI with consistent ergonomics and exit code `PARTIAL_FAILURE` (15) on aux errors.

#### 16. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/manage.py` (Modify)

- **Type / Scope:** MCP `manage` tool signature and in-band documentation.
- **Proposed Changes:**
  - Add `auxiliary_files: list[str] | None = None` argument to the `manage` MCP tool and pass it to `ManageOptions`.
  - Update `dir_game_subdir` type annotation to `Literal['never', 'multiple', 'multi-aux', 'always']`.
  - Update the in-band AI-oriented tool description to document `auxiliary_files`, `multi-aux`, `auxiliary_*` counters,
    and `auxiliary_warnings` in `job_status`.
- **Why:** Keeps CLI and MCP options in sync as required by `doc/designs/manage.md` and `AGENTS.md`.

#### 17. `doc/user/cli/manage.md` and `doc/user/mcp/README.md` (Modify)

- **Type / Scope:** User-facing CLI and MCP documentation.
- **Proposed Changes:**
  - `doc/user/cli/manage.md`: document `--auxiliary-files` (default non-patch roles, `none`/`all`/`patch`/`autopatch`,
    `+`/`-` syntax and `--auxiliary-files=-.ext`), `--dir-game-subdir multi-aux` (loose and packed containers),
    stem-renaming, relative subdirectories, archive-member extraction, outside-`SOURCE`/parent-dir and `--convert`
    warnings, isolated clashes/errors, `auxiliary_*` summary fields, and the `--no-autopatch` `stat()` limitation.
  - `doc/user/mcp/README.md`: document `auxiliary_files`, `multi-aux`, and `auxiliary_warnings` in `job_status`, linking
    to `doc/user/cli/manage.md` for full rules.
- **Why:** Required by `AGENTS.md` in the same commit as user-facing CLI/MCP changes.

#### 18. `tests/frontend/cli/test_manage.py` and `tests/frontend/mcp/tools/test_manage.py` (Modify)

- **Type / Scope:** End-to-end CLI and MCP tests.
- **Proposed Changes:**
  - `cli/test_manage.py`: test `--auxiliary-files` CLI parsing (including `--auxiliary-files=-.ext`, `none`, `all`,
    `patch`, `autopatch`, invalid usage exit code), `--dir-game-subdir multi-aux` with loose and `--container` output,
    `PARTIAL_FAILURE` (15) on auxiliary write error, and JSON/YAML/table summary fields.
  - `mcp/tools/test_manage.py`: test `auxiliary_files` and `dir_game_subdir='multi-aux'` tool calls, `job_status`
    returning `auxiliary_*` counts and `auxiliary_warnings`, and invalid `auxiliary_files` error handling.
- **Why:** Verifies CLI and MCP parity and serialized output schemas.

### Verification Plan

- **Unit & Integration Tests:** Run `uv run --no-group pex-bootstrap pytest --cov` across all affected suites
  (`tests/core/rom/`, `tests/core/formats/dosbox/`, `tests/core/file/patch/`, `tests/frontend/_common/`,
  `tests/frontend/cli/test_manage.py`, `tests/frontend/mcp/tools/test_manage.py`) and the full test suite, confirming
  deterministic pass and no coverage regression.
- **Static Analysis, Linting & Licensing:**
  - `uv run --no-group pex-bootstrap ruff check .`
  - `uv run --no-group pex-bootstrap mypy packages tests`
  - `uv run --no-group pex-bootstrap reuse lint`
  - `uv lock --check`
- **Cross-Platform Verification:** Push the branch to `win-test` and run pytest on Windows (with `--basetemp` under
  `D:\ai-workspace\frit\tmp`) to verify Windows path rules, `S_ISREG`/symlink containment, and
  `open_shared()`/`replace_file()` behavior for auxiliary files.
