# Design Document: Automatic Softpatching

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

## Overview

This document describes FRIT's automatic softpatching subsystem: sidecar patch discovery and application in `frit.core.file.patch`, integration with
file opening, ROM loading, and caching (`frit.core.file`, `frit.core.rom.flat`, `frit.frontend._common`), the `cli.autopatch` configuration key, the
`patch auto` CLI commands and `--autopatch/--no-autopatch` option, and the `patch_auto_list`, `patch_auto_apply`, and directory-tool `autopatch` MCP
surfaces.

Automatic softpatching allows users to inspect, hash, verify, match, convert, and report on patched ROMs without mutating the underlying ROM images on
disk, following RetroArch's sidecar naming conventions and extending them to FRIT's additional patch formats, compressed files, and archive members.

Individual patch format implementations, explicit patch creation/conversion, and the `Patch` plugin API are covered in `doc/designs/patch.md` (planned)
and `doc/designs/plugin-api.md`. Persistent ROM disk caching and collection management are covered in `doc/designs/disk-cache.md` and
`doc/designs/manage.md`.

## Glossary

- **Autopatch Slot:** One of 10 sequential application stages (slot 0 unnumbered, slots 1 through 9 numbered) in which FRIT searches for sidecar
  patches matching a ROM's base name.
- **Base Path:** The directory and filename stem derived from a target node (`FileBase`, `CompressedFile`, or `ArchiveMemberBase`) from which
  candidate softpatch filenames are constructed.
- **Compound Patch Format:** A `CompoundFormat` entry in `PATCH_REGISTRY` that groups multiple concrete patch format classes under one format ID;
  individual member formats may be excluded independently.
- **Explicit Patch:** A patch supplied directly by the caller (via `open_file(..., patches=...)`, CLI `--patch`, or MCP `patch_*` parameters), as
  distinguished from a sidecar file discovered automatically.
- **Path Dependency:** A `(Path, fingerprint)` pair recorded during file opening or patch discovery via `track_path_dependencies()` so in-memory and
  on-disk caches detect creation, modification, or removal of sidecar patches.
- **Sidecar Patch:** A patch file stored alongside a ROM (or alongside the archive containing a ROM) whose filename matches the ROM's base name plus
  a supported patch extension and optional slot digit.
- **Softpatching:** Applying one or more patches in memory (or to a temporary spooled stream) when reading a ROM, leaving the original ROM file on
  disk unmodified.

## The Problem

Retro gaming collections commonly store fan translations, bug fixes, and ROM hacks as sidecar patch files next to clean ROM images rather than
keeping duplicated pre-patched ROMs. Emulators such as RetroArch automatically discover and apply these sidecar patches at load time using a
convention of matching base filenames, ordered patch extensions, and numbered slots (`1` through `9`) for chained patches.

Without matching automatic softpatching support in FRIT:

1. **Inspection and matching diverge from emulator behavior:** Hashing, DAT matching, RetroAchievements lookups, Libretro lookups, and filesystem
   inspection would operate on the unpatched ROM unless users manually passed `--patch` flags in the exact emulator order.
2. **Compressed and archived ROMs require special handling:** Users frequently store ROMs inside compressed files (`game.nes.gz`) or archives
   (`collection.zip/game.nes`) with sidecar patches placed beside the container. Naive filename stem logic breaks on double extensions, archive
   member paths, and Windows drive-letter edge cases.
3. **Cache invalidation is error-prone:** Caching opened files or ROM hashes must detect not only changes to applied patches, but also the appearance
   of a new sidecar patch or the removal of an existing one, without falsely invalidating content hashes when unrelated probed paths do not exist.
4. **Hardpatching workflows lack a bridge:** Users who want to materialize the exact patched image that automatic softpatching produces—or preview
   which sidecars would be selected—need dedicated CLI commands and MCP tools that reuse the exact same discovery and fallback logic.

## Goals

- **RetroArch-compatible discovery with FRIT format coverage:** Match RetroArch's slot numbering (unnumbered slot 0, then slots 1–9) and initial
  extension precedence (`.ips`, `.bps`, `.ups`, `.xdelta`), followed by FRIT's additional readable patch extensions.
- **Container-aware base naming:** Resolve sidecar patches consistently for regular files, compressed files, and archive members while rejecting
  directories and whole archives.
- **Resilient slot fallback:** When multiple candidate extensions exist in the same slot, try them in precedence order and fall back on load or
  application failure; stop the chain at the first slot where no candidate applies.
- **Non-destructive execution and resource safety:** Never modify the source ROM or patch files; enforce `PatchLimits` and spool intermediate outputs
  through `SpooledCompressedTempFile`.
- **Accurate cache invalidation:** Record path dependencies for every probed candidate so both `open_file()`'s LRU cache and the persistent ROM disk
  cache stay coherent when sidecars are added, modified, or removed.
- **Consistent CLI and MCP controls:** Expose `patch auto list`/`apply` and `--autopatch/--no-autopatch` (defaulting to `cli.autopatch`) on the CLI,
  and `patch_auto_list`, `patch_auto_apply`, and `autopatch` parameters on local directory-scanning MCP tools.

## Non-Goals

- **Implementing individual patch format codecs:** Patch parsing, verification, application, and creation belong to `frit.core.file.patch.*` and
  `doc/designs/patch.md`.
- **Sidecar discovery for remote/Base64 single-file MCP calls:** Single-file MCP tools intentionally set `autopatch=False` because Base64 submissions
  have no local sidecar directory and single-file local calls must remain deterministic unless a directory workflow or `patch_auto_*` tool is used.
- **Softpatching ROM databases or multi-file non-softpatchable formats:** `FileDatabase` explicitly rejects `autopatch=True`, and ROM formats whose
  metadata sets `supports_softpatching = False` do not apply automatic softpatches during detection.
- **Recursive or user-configured sidecar search directories:** Discovery looks only in the parent directory of the file or its enclosing archive.

## Open Questions

None. This document captures the existing, accepted implementation of automatic softpatching across `frit-core`, `frit-config`,
`frit-frontend-common`, `frit-frontend-cli`, and `frit-frontend-mcp`.

## Critical User Journeys

### CUJ 1: Inspecting or Matching a ROM with Sidecar Patches (CLI)

- **Given:** A ROM file `game.nes` with sidecar patches `game.ips` and `game.bps1` in the same directory, and default `cli.autopatch = true`.
- **When:** The user runs `frit rom info game.nes` or `frit dat match game.nes`.
- **Then:** FRIT discovers `game.ips` (slot 0) and `game.bps1` (slot 1), applies them in order to a spooled stream, and reports metadata/hashes or
  DAT matches for the patched ROM. Passing `--no-autopatch` inspects or matches the unpatched `game.nes` instead.

### CUJ 2: Previewing and Materializing Automatic Softpatches (CLI)

- **Given:** A compressed ROM `game.sfc.gz` with a sidecar `game.bps` beside it.
- **When:** The user runs `frit patch auto list game.sfc.gz`, followed by `frit patch auto apply game.sfc.gz patched.sfc`.
- **Then:** `patch auto list` prints the path to `game.bps`; `patch auto apply` applies `game.bps` to the decompressed input and writes the patched
  bytes to the new file `patched.sfc` with no stdout output. If no sidecars exist, `patch auto apply` exits with status `9` (`NO_PATCHES`); if
  sidecars exist but none apply, it exits with status `8` (`PATCH_FAILED`).

### CUJ 3: Fallback Within a Slot When a Higher-Precedence Candidate Fails

- **Given:** A ROM `game.bin` alongside both `game.ips` (invalid or inapplicable) and `game.bps` (valid for `game.bin`).
- **When:** FRIT opens `game.bin` with `autopatch=True` or runs `frit patch auto apply`.
- **Then:** FRIT attempts `game.ips` first, logs a warning when loading or application fails, falls back to `game.bps` in slot 0, and succeeds. If
  slot 1 has no applicable candidates, chaining stops after slot 0 even if slot 2 files exist.

### CUJ 4: Directory Reporting and Collection Management (CLI and MCP)

- **Given:** A local ROM directory containing ROMs and sidecar patches, and an MCP server with `features.local_files` enabled.
- **When:** An MCP client calls `rom_report`, `dat_report`, `lr_report`, `ra_report`, or `manage` with default `autopatch=True` (or explicitly
  `autopatch=False`), or calls `patch_auto_list` / `patch_auto_apply` on a local file.
- **Then:** Directory tools evaluate each ROM in its patched (or unpatched) state independently of `cli.autopatch`, and `manage` tracks sidecar
  patches via `FlatROM.auxiliary_paths` even when `autopatch=False`. Single-file MCP tools (`rom_info`, `dat_match`, etc.) do not auto-discover
  sidecars.

## Technical Plan (Architecture)

```text
  CLI (--autopatch / patch auto)        MCP (patch_auto_* / directory tools)
                |                                        |
                +-------------------+--------------------+
                                    |
                                    v
              frit.core.file.open_file(path, autopatch=..., patches=...)
                |                   |                    |
                | (autopatch=True)  | (explicit patches) | (track_path_dependencies)
                v                   v                    v
      frit.core.file.patch   Explicit patch loop    _OPEN_FILE_CACHE &
      - autopatch_candidates   (applied on top      rom_cache invalidation
      - apply_autopatches       of autopatches)     (via autopatch_names)
      - get_autopatches
                |
                v
      SpooledCompressedTempFile  -->  FileObjectInfo(file, autopatches, patches)
```

### Base Path Derivation and Slot Naming

Automatic softpatching derives a base path from the resolved `Node` for a target file:

| Target Node Type | Base Directory | Base Name Derivation |
| --- | --- | --- |
| `Archive` or `DirectoryBase` | None | Softpatching disabled (returns no candidates) |
| `ArchiveMemberBase` | Parent directory of the archive | Member filename with its last extension stripped |
| `CompressedFile` | Parent directory of the compressed file | Uncompressed stem (`path.stem`) with its last extension stripped |
| Regular file (`FileBase`) | Parent directory of the file | Filename with its last extension stripped |

Extension stripping removes only the final dot-delimited suffix when the dot is not at index 0, preserving dotfiles such as `.hidden`. The derived
base path is joined with a leading `./` segment so that on Windows an archive member name beginning with a letter and colon (for example `C:foo.rom`)
is not interpreted as a drive-qualified path.

Ten slots are probed in order: slot 0 uses `<base><extension>`, and slots 1 through 9 use `<base><extension><slot>` (for example `game.ips`,
`game.ips1`, ..., `game.ips9`).

### Extension Precedence and Format Filtering

Within each slot, candidate extensions are checked in a fixed precedence order. The first four entries match RetroArch (`tasks/task_patch.c`),
followed by FRIT's additional readable patch extensions:

| Order | Extension | Implied Format ID | Notes |
| --- | --- | --- | --- |
| 1 | `.ips` | `ips` | RetroArch order |
| 2 | `.bps` | `bps` | RetroArch order |
| 3 | `.ups` | `ups` | RetroArch order |
| 4 | `.xdelta` | `vcdiff` | RetroArch order (Xdelta3 / VCDIFF tried before Xdelta 1.x) |
| 5 | `.xdelta3` | `vcdiff` | VCDIFF alias extension |
| 6 | `.vcd` | `vcdiff` | VCDIFF alias extension |
| 7 | `.vcdiff` | `vcdiff` | VCDIFF alias extension |
| 8 | `.bsdiff` | `bsdiff` | BSDiff |
| 9 | `.bdf` | `bsdiff` | BSDiff alias extension |
| 10 | `.rup` | `rup` | Ninja / RUP |
| 11 | `.ppf` | `ppf` | PlayStation Patch Format (compound format) |
| 12 | `.xdelta` | `xdelta1` | Fallback for legacy Xdelta 1.x files sharing `.xdelta` |

Before probing the filesystem, FRIT filters this table against `PATCH_REGISTRY`: formats that are unregistered (for example from disabled plugins),
detection-only (`META.read` is false), or excluded via `skip_formats` (by ID or alias) are omitted. For each existing candidate file, discovery also:

1. Records a path dependency via `record_path_dependency()` before checking `is_file()`, so both existing and absent candidate paths are tracked.
2. Excludes the target file itself (`os.path.samefile()`), preventing a patch file from softpatching itself when inspected directly.
3. For `CompoundFormat` patch types (such as `ppf`), checks whether any excluded member format matches the file and skips the candidate if so.

Discovery stops at the first slot that has no existing candidates.

### Chained Application, Fallback, and Resource Management

`apply_autopatches()` iterates over the discovered slot groups (or runs discovery under `patch_stage('checking')` when pre-computed candidates are not
supplied) and applies patches under `patch_stage('patching')`:

- Within each slot, candidates are tried in precedence order. Each candidate is loaded with the configured `PatchLimits` and applied to the current
  stream into a fresh target stream created by `new_target` (typically `SpooledCompressedTempFile`).
- If loading or applying raises `PatchError`, `OSError`, or `ValueError`, FRIT logs a warning, closes the failed target stream (and loaded patch if
  applicable), and moves to the next candidate in the same slot.
- On the first successful candidate in a slot, the previous intermediate stream (if not the original source) is closed, the new output becomes the
  current stream, and processing advances to the next slot.
- If no candidate in a slot succeeds, chaining terminates immediately and returns the patches applied so far and the current stream.

### Integration with File Opening, ROMs, DATs, and Caching

- **`frit.core.file.open_file()`:** Defaults to `autopatch=False`. When `autopatch=True`, automatic softpatches run first and any explicit `patches`
  are applied sequentially on top of the autopatched output. Explicit patch files given by path are opened with `autopatch=False`. The returned
  `FileObjectInfo` exposes `autopatches` separately from `patches`, alongside `unpatched_file` and `unpatched_size`.
- **In-memory cache (`_OPEN_FILE_CACHE`):** Cache keys include `autopatch`, `skip_patch_formats`, `skip_container_formats`, `patch_limits`, and
  `get_max_expanded_size()`. Because every probed sidecar path is recorded via `track_path_dependencies()`, creating, editing, or deleting a sidecar
  invalidates cached file entries once the change-check interval (default 10 ms) elapses.
- **Persistent ROM disk cache (`frit.frontend._common.rom_cache`):** `LoadSettings.autopatch` participates in selection and variant cache keys. When
  recording content dependencies, `rom_cache` calls `autopatch_names()` to strip out probed-but-unused sidecar paths (applied patches are already
  encoded in the content key) while preserving them in selection and report dependencies.
- **ROM classes (`frit.core.rom.flat`):** Format detection (`FlatROM.file_match()`) enables autopatching only when both the caller requests it and
  `cls.META.supports_softpatching` is true. `FlatROM.auxiliary_paths` exposes applied autopatches when opened with `autopatch=True`, or discovered
  `get_autopatches()` paths when opened with `autopatch=False` on softpatchable formats, so `manage` can keep sidecar patches paired with their ROMs.
- **ROM databases (`frit.core.dat.base`):** `FileDatabase.__init__()` raises `TypeError('ROM databases cannot be patched')` if `autopatch=True` or
  `patches` is supplied.

### CLI and MCP Surfaces

- **CLI configuration and option:** `cli.autopatch` (`CliConfig.autopatch`, default `True`) governs the default for `autopatch_option()`
  (`--autopatch/--no-autopatch`), attached to `rom info`, `rom convert`, `rom report`, `rom fs`, `dat match`, `dat report`, `lr lookup`, `lr report`,
  `ra lookup`, `ra report`, and `manage`. `rom report` emits an `autopatched` boolean column derived from `isinstance(rom, FlatROM) and bool(rom.patches)`.
- **CLI `patch auto` group:** Provides `patch auto list INPUTFILE` and `patch auto apply INPUTFILE OUTPUTFILE`. Both accept `ArchivePath` inputs,
  `--exclude-patch-formats`, and `--exclude-container-formats`. `patch auto apply` reads raw input via `open_raw_input()`, enforces
  `config.limits.patch.to_patch_limits()`, writes to a new file via `new_output()`, prints nothing to stdout on success, and exits with
  `ExitStatus.NO_PATCHES` (9) or `ExitStatus.PATCH_FAILED` (8) on failure.
- **MCP tools:** `patch_auto_list` and `patch_auto_apply` are registered in `LOCAL_ONLY_TOOLS` (requiring `features.local_files`). `patch_auto_apply`
  opens the local input via `open_shared()`, applies discovered patches with `state.snapshot.patch_limits`, writes to a new server-local `output_path`,
  and raises `ToolError` if no patches apply. Directory-scanning tools (`rom_report`, `dat_report`, `lr_report`, `ra_report`, `manage`) accept an
  `autopatch: bool = True` parameter independent of `cli.autopatch`. Single-file MCP tools (`_worker._load_rom()`) always pass `autopatch=False`.

## Alternatives Considered

### Hard-Failing on the First Invalid Sidecar Instead of Slot Fallback

- **Pros:** Simpler control flow and immediate error visibility when a sidecar file is corrupt.
- **Cons:** Breaks `.xdelta` dual-format resolution (where a legacy Xdelta 1.x file fails VCDIFF loading before succeeding as `xdelta1`) and breaks
  directories that hold an inapplicable sidecar alongside a valid one of lower extension precedence.
- **Reason for Rejection:** Slot fallback is required for `.xdelta` disambiguation and resilient sidecar handling while still surfacing warnings in
  logs.

### Enabling Automatic Softpatching by Default in Core APIs and Single-File MCP Tools

- **Pros:** Fewer explicit `autopatch=True` arguments in frontend callers.
- **Cons:** Library callers opening arbitrary files (including patch files, DAT files, or Base64-decoded MCP temp files) would incur unexpected
  filesystem probes or sidecar application.
- **Reason for Rejection:** Defaulting `open_file()` and single-file MCP loaders to `autopatch=False` keeps library and remote-submission behavior
  explicit and deterministic, while frontends opt in where local ROM workflows expect it.

### Using `path.stem` Directly for Archive Members Without Leading `./`

- **Pros:** Slightly simpler base path construction.
- **Cons:** On Windows, an archive member whose name starts with `<drive>:` could be parsed by `Path` joining as an absolute drive-qualified path,
  escaping the archive's parent directory.
- **Reason for Rejection:** Prepending `./` to the stripped base name prevents drive-letter hijacking at zero runtime cost.

## Non-Functional Requirements

- **Non-destructive I/O:** Automatic softpatching must never modify input ROM files or sidecar patch files on disk.
- **Resource bounds:** All sidecar patches loaded during automatic softpatching must enforce the active `PatchLimits`, and intermediate patched
  streams must be closed as soon as the next slot supersedes them or on error.
- **Cache coherence:** Adding, modifying, or removing a sidecar patch must invalidate cached `open_file()` views (after the change-check interval) and
  ROM disk cache selection/report entries.
- **Cross-platform path safety:** Derived sidecar paths must remain inside the target file's or archive's parent directory on both POSIX and Windows
  filesystems.
- **Progress observability:** Discovery and application stages must emit `'checking'` and `'patching'` events through `patch_stage()` so CLI
  spinners and progress observers remain responsive.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Partial chain application on later-slot failure:** If slot 0 succeeds and slot 1 has only corrupt candidates, `apply_autopatches()` returns the
  slot-0 patched stream and logs warnings rather than aborting.
  - *Mitigation:* Warnings are logged with the failing candidate path and exception; `patch auto apply` fails with `ExitStatus.PATCH_FAILED` (or
    `ToolError` in MCP) if zero patches apply.
- **Stale cache window within the change-check interval:** Rapidly creating or modifying a sidecar patch within `open_file()`'s 10 ms change-check
  interval can briefly serve a cached unpatched view.
  - *Mitigation:* Callers requiring immediate revalidation can adjust `set_change_check_interval()`, and persistent disk cache lookups always compare
    recorded fingerprints on open.
- **CLI vs. MCP `patch_auto_apply` container parity:** CLI `patch auto apply` accepts `ArchivePath` via `open_raw_input()`, whereas MCP
  `patch_auto_apply` opens `file_path` directly with `open_shared()`, so MCP `patch_auto_apply` does not currently unpack archive-member or compressed
  inputs before applying patches.
  - *Mitigation:* Documented as a current behavioral difference and tracked under Future Improvements.

### Security Implications

- **Malicious or oversized sidecar patches:** A crafted sidecar patch placed next to a ROM could trigger excessive memory allocation or decompression
  expansion.
  - *Mitigation:* Every sidecar patch is loaded with `PatchLimits` (`config.limits.patch.to_patch_limits()` in frontends, `DEFAULT_LIMITS` in core),
    and outputs spool through `SpooledCompressedTempFile`.
- **Windows drive-letter path traversal from archive members:** Untrusted archive member names could mimic Windows drive prefixes.
  - *Mitigation:* `_autopatch_base()` prefixes the stripped base name with `./`, anchoring resolution to the archive's parent directory.
- **Unauthorized local filesystem probing via MCP:** Discovering sidecar patches requires reading local directories.
  - *Mitigation:* `patch_auto_list`, `patch_auto_apply`, and all directory-scanning MCP tools are gated behind `LOCAL_ONLY_TOOLS`
    (`features.local_files`), and single-file MCP tools enforce `autopatch=False`.

### Scalability Limits

- **Filesystem stat amplification per ROM:** Each ROM with `autopatch=True` probes up to 12 candidate paths in slot 0 (and 12 per additional occupied
  slot up to 120 total) via `is_file()` and `record_path_dependency()`.
  - *Mitigation:* Discovery stops immediately at the first empty slot (typically slot 0 for unpatched ROMs or slot 1 for single-patched ROMs), and
    `open_file()` / `rom_cache` cache results across repeated accesses.
- **Large chained patch outputs:** Multi-slot chains on large optical or cartridge images materialize intermediate streams.
  - *Mitigation:* Intermediate streams use `SpooledCompressedTempFile` and are closed immediately once the next slot finishes.

## Future Improvements

- Align MCP `patch_auto_apply` with CLI `patch auto apply` by supporting compressed files and `ArchivePath` member inputs via container-aware raw
  input opening.
- Consider reporting per-slot fallback warnings in structured output for `patch auto list` / `patch auto apply` when a higher-precedence candidate
  cannot be applied.

## Additional Resources

- Core autopatch discovery and application: `packages/frit-core/frit/core/file/patch/__init__.py`
- File opening and caching integration: `packages/frit-core/frit/core/file/__init__.py`
- FlatROM softpatching and auxiliary paths: `packages/frit-core/frit/core/rom/flat.py`
- CLI `patch auto` commands: `packages/frit-frontend-cli/frit/frontend/cli/patch/auto.py`
- CLI `--autopatch/--no-autopatch` option: `packages/frit-frontend-cli/frit/frontend/cli/util.py`
- MCP `patch_auto_list` and `patch_auto_apply`: `packages/frit-frontend-mcp/frit/frontend/mcp/tools/patch.py`
- Disk cache design: `doc/designs/disk-cache.md`
- Collection management design: `doc/designs/manage.md`

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Existing Implementation Inventory

- **`packages/frit-core/frit/core/file/patch/__init__.py`:** Implements `_AUTOPATCH_FORMATS`, `_AUTOPATCH_SLOTS`, `_autopatch_base()`,
  `autopatch_candidates()`, `autopatch_names()`, `get_autopatches()`, `apply_autopatches()`, `_apply_autopatch_candidates()`, `observe_patching()`,
  and `patch_stage()`.
- **`packages/frit-core/frit/core/file/__init__.py`:** Integrates `autopatch` into `open_file()` and `_open_file()`, tracks `FileObjectInfo.autopatches`,
  and invalidates `_OPEN_FILE_CACHE` via `track_path_dependencies()`.
- **`packages/frit-core/frit/core/rom/flat.py`:** Gates detection-time autopatching on `META.supports_softpatching` and surfaces applied or detected
  sidecars in `FlatROM.auxiliary_paths`.
- **`packages/frit-core/frit/core/dat/base.py`:** Rejects `autopatch=True` and `patches` on `FileDatabase` instances with `TypeError`.
- **`packages/frit-config/frit/config/model.py`:** Defines `CliConfig.autopatch` (default `True`) and `PatchLimitsConfig`.
- **`packages/frit-frontend-common/frit/frontend/_common/rom_cache.py`:** Includes `autopatch` in `LoadSettings` keys and filters unused sidecar
  probes from content dependencies using `autopatch_names()`.
- **`packages/frit-frontend-common/frit/frontend/_common/scan.py` and `manage.py`:** Thread `autopatch` through directory scanning and collection
  management workers.
- **`packages/frit-frontend-cli/frit/frontend/cli/patch/auto.py`:** Implements `AUTO_CMD` (`patch auto list` and `patch auto apply`).
- **`packages/frit-frontend-cli/frit/frontend/cli/util.py`:** Implements `autopatch_option()` (`--autopatch/--no-autopatch` defaulting to
  `config.cli.autopatch`), attached to `rom/info.py`, `rom/convert.py`, `rom/report.py`, `rom/fs.py`, `dat/match.py`, `dat/report.py`, `lr/lookup.py`,
  `lr/report.py`, `ra/lookup.py`, `ra/report.py`, and `manage.py`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/patch.py`, `report.py`, `manage.py`, `_dispatch.py`, `_worker.py`:** Implement
  `patch_auto_list` and `patch_auto_apply` (in `LOCAL_ONLY_TOOLS`), `autopatch` arguments on directory report/manage tools, and `autopatch=False` in
  single-file `_load_rom()`.

### Test Suite Coverage

- **`tests/core/file/patch/test___init__.py`:** Tests slot discovery, self-exclusion, directory/archive exclusion, format exclusion, extension
  precedence, `autopatch_names()` (including Windows drive-letter safety), chained application, slot fallback, IPS source rejection fallback, chain
  termination on failed slot, compressed/archive naming, unregistered and detection-only format filtering.
- **`tests/core/file/test___init__.py`:** Tests `open_file(..., autopatch=True)` integration, explicit-patch ordering, and cache invalidation when
  sidecar files change.
- **`tests/core/rom/test_flat.py`:** Tests `FlatROM` softpatching, `supports_softpatching` gating, and `auxiliary_paths` sidecar reporting.
- **`tests/frontend/_common/test_rom_cache.py`:** Tests ROM disk cache keying and dependency filtering for autopatched ROMs.
- **`tests/frontend/cli/patch/test_auto.py`:** Tests `patch auto list` and `patch auto apply` output, input preservation, new-output enforcement,
  `NO_PATCHES` and `PATCH_FAILED` exits, format/container exclusions, and patch limits.
- **`tests/frontend/mcp/test_workflows.py`, `tests/frontend/mcp/tools/test_coverage_gaps.py`, and `tests/frontend/mcp/tools/test_report.py`:** Test
  `patch_auto_list`, `patch_auto_apply` (including error when no patches apply), and `autopatch` handling in directory report tools.

### Verification Plan

Run the targeted autopatch test suite and documentation checks from the repository root (`reuse lint` must run last after all file changes):

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/file/patch/test___init__.py \
  tests/frontend/cli/patch/test_auto.py \
  tests/frontend/mcp/test_workflows.py
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
