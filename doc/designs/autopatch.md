# FRIT Automatic Softpatching

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's automatic softpatching subsystem across its core library and configuration layers:
sidecar patch discovery and application in `frit.core.file.patch`, integration with file opening, ROM loading, and
caching (`frit.core.file`, `frit.core.rom.flat`, `frit.frontend._common`), and the `cli.autopatch` configuration key.
It also covers the user-facing surfaces: the CLI `patch auto` commands and `--autopatch/--no-autopatch` option, plus
the MCP `patch_auto_list`, `patch_auto_apply`, and directory-tool `autopatch` parameters.

Automatic softpatching lets users inspect, hash, verify, match, convert, and report on patched ROMs without mutating
the underlying ROM images on disk. It follows RetroArch's sidecar naming conventions and extends them to FRIT's
additional readable patch formats, compressed files, and archive members.

Individual patch format codecs, explicit patch creation/conversion, and the patch plugin API are covered in
`doc/designs/patch.md` (planned) and [doc/designs/plugin-api.md](plugin-api.md). Persistent ROM disk caching and
collection management are covered in [doc/designs/disk-cache.md](disk-cache.md) and [doc/designs/manage.md](manage.md).

## Glossary

- **ArchivePath:** CLI path syntax (`archive.ext/member/path`) that addresses a member file inside a supported archive
  as if it were a filesystem path.
- **Autopatch Slot:** One of 10 sequential application stages (slot 0 unnumbered, slots 1 through 9 numbered) in which
  FRIT searches for sidecar patches matching a ROM's base name.
- **Base Path:** The directory and filename stem derived from a target virtual filesystem `Node` (`FileBase`,
  `CompressedFile`, or `ArchiveMemberBase`) from which candidate softpatch filenames are constructed.
- **Compound Patch Format:** A `CompoundFormat` entry in `PATCH_REGISTRY` that groups multiple concrete patch format
  classes under one format ID; individual member formats may be excluded independently.
- **DAT (Datafile):** A ROM catalog/database file (such as No-Intro, Redump, or Libretro DATs) used to identify and
  match ROMs by checksum and metadata.
- **Explicit Patch:** A patch supplied directly by the caller (via `open_file(..., patches=...)`, CLI `--patch`, or
  MCP `patch_*` / `patches` parameters), as distinguished from a sidecar file discovered automatically.
- **FlatROM:** Base class for single-file ROM formats (as opposed to multi-file disc sheets or bundles) whose format
  metadata declares `supports_softpatching`.
- **Node:** Virtual filesystem abstraction in `frit.core.file.node` representing a regular file (`FileBase`), a
  single-file compressed stream (`CompressedFile`), a directory (`DirectoryBase`), an archive container (`Archive`),
  or a file inside an archive (`ArchiveMemberBase`).
- **Path Dependency:** A `(Path, fingerprint)` pair (capturing existence, size, and modification metadata) recorded
  via `record_path_dependency()` within a `track_path_dependencies()` scope so in-memory and on-disk caches detect
  creation, modification, or removal of sidecar patches.
- **PatchLimits:** Resource-bound configuration (`DEFAULT_LIMITS` in core, `limits.patch` in `frit-config`) capping
  patch file size, operation counts, and output expansion when loading and applying patches.
- **Sidecar Patch:** A patch file stored alongside a ROM (or alongside the archive containing a ROM) whose filename
  matches the ROM's base name plus a supported patch extension and optional slot digit.
- **Softpatching:** Applying one or more patches into a memory-backed temporary stream (`SpooledCompressedTempFile`,
  which spills to a compressed temporary file when large) when reading a ROM, leaving the original ROM on disk
  unmodified.

## The Problem

Retro gaming collections commonly store fan translations, bug fixes, and ROM hacks as sidecar patch files next to
clean ROM images rather than keeping duplicated pre-patched ROMs. Emulators such as RetroArch automatically discover
and apply these sidecar patches at load time using a convention of matching base filenames, ordered patch extensions,
and numbered slots (`1` through `9`) for chained patches.

Without matching automatic softpatching support in FRIT:

1. **Inspection and matching diverge from emulator behavior:** Hashing, DAT matching, RetroAchievements (`ra`)
   lookups, Libretro (`lr`) lookups, and filesystem inspection would operate on the unpatched ROM unless users
   manually passed `--patch` flags in emulator order.
2. **Compressed and archived ROMs require container-aware naming:** Users frequently store ROMs inside compressed
   files (`game.nes.gz`) or archives (`collection.zip/game.nes`) with sidecar patches placed beside the container.
   Single-extension stem logic breaks on double extensions, archive member paths, and Windows drive-letter edge cases.
3. **Cache invalidation is error-prone:** Caching opened files or ROM hashes must detect not only changes to applied
   patches, but also the appearance of a new sidecar patch or the removal of an existing one, without falsely
   invalidating content hashes when unrelated probed paths do not exist.
4. **Hardpatching workflows need a bridge:** Users who want to materialize the patched image that automatic
   softpatching produces—or list the highest-precedence sidecar files per slot—need dedicated CLI commands and MCP
   tools sharing the core discovery and application logic.

## Goals

- **RetroArch-compatible discovery with FRIT format coverage:** Match RetroArch's slot numbering (unnumbered slot 0,
  then slots 1–9) and initial extension precedence (`.ips`, `.bps`, `.ups`, `.xdelta`), followed by FRIT's additional
  readable patch extensions.
- **Container-aware base naming:** Resolve sidecar patches consistently for regular files, compressed files, and
  archive members while excluding directories and whole archives.
- **Ordered slot fallback:** When multiple candidate extensions exist in the same slot, try them in precedence order
  and fall back on load or application failure; stop the chain at the first slot where no candidate applies.
- **Non-destructive execution and resource bounds:** Never modify source ROMs or sidecar patch files; enforce
  `PatchLimits` and spool intermediate outputs through `SpooledCompressedTempFile`.
- **Coherent cache invalidation:** Record path dependencies for every probed candidate so both the in-memory file
  cache and the persistent ROM disk cache detect sidecar additions, edits, and removals.
- **Consistent CLI and MCP controls:** Expose `patch auto list`/`apply` and `--autopatch/--no-autopatch` (defaulting
  to `cli.autopatch`) on the CLI, and `patch_auto_list`, `patch_auto_apply`, and `autopatch` parameters on local
  directory-scanning MCP tools.

## Non-Goals

- **Implementing individual patch format codecs:** Patch parsing, verification, application, and creation belong to
  `frit.core.file.patch.*` and `doc/designs/patch.md`.
- **Dynamic sidecar-extension registration by third-party plugins:** Automatic softpatching uses a static
  extension-to-format-ID table. Third-party `PluginKind.PATCH` plugins (see [doc/designs/plugin-api.md](plugin-api.md))
  can supply or override format IDs already in that table, but cannot register new sidecar extensions.
- **Sidecar discovery for single-file MCP calls:** Single-file MCP tools always set `autopatch=False` so they operate
  strictly on the explicit input (Base64 bytes or a single local file) without implicit local directory probing.
- **Softpatching ROM databases or non-flat / non-softpatchable ROMs:** ROM databases (`FileDatabase`) reject
  `autopatch=True`, and ROM-layer automatic softpatching applies only to single-file `FlatROM` formats whose metadata
  sets `supports_softpatching = True` (not multi-file disc sheets or bundles).
- **Recursive or user-configured sidecar search directories:** Discovery looks only in the parent directory of the
  file or its enclosing archive.

## Open Questions

None. This document captures the existing implementation of automatic softpatching across `frit-core`, `frit-config`,
`frit-frontend-common`, `frit-frontend-cli`, and `frit-frontend-mcp`.

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting or Matching a ROM with Sidecar Patches (CLI)

- **Given:** A ROM file `game.nes` with sidecar patches `game.ips` and `game.bps1` in the same directory, and default
  `cli.autopatch = true`.
- **When:** The user runs `frit rom info game.nes` or `frit dat match game.nes`.
- **Then:** FRIT discovers `game.ips` (slot 0) and `game.bps1` (slot 1), applies them in order to a spooled stream,
  and reports metadata/hashes or DAT matches for the patched ROM. Passing `--no-autopatch` inspects or matches the
  unpatched `game.nes` instead.

### CUJ 2: Previewing and Materializing Automatic Softpatches (CLI)

- **Given:** A ROM `game.sfc` (or archive member `collection.zip/game.sfc`) with a sidecar `game.bps` in the same
  directory as the file (or archive).
- **When:** The user runs `frit patch auto list game.sfc`, followed by `frit patch auto apply game.sfc patched.sfc`.
- **Then:** `patch auto list` prints the path to `game.bps` (the highest-precedence candidate per slot) in application
  order. `patch auto apply` applies `game.bps` to the input and writes the patched bytes to the new file `patched.sfc`
  with no stdout output. If no sidecars exist, `patch auto apply` exits with status `9` (`NO_PATCHES`); if sidecars
  exist but none apply, it exits with status `8` (`PATCH_FAILED`).

### CUJ 3: Fallback Within a Slot When a Higher-Precedence Candidate Fails

- **Given:** A ROM `game.bin` alongside both `game.ips` (corrupt or inapplicable) and `game.bps` (valid for
  `game.bin`).
- **When:** FRIT opens `game.bin` with `autopatch=True` or runs `frit patch auto apply`.
- **Then:** FRIT attempts `game.ips` first, logs a warning when loading or application fails, falls back to `game.bps`
  in slot 0, and succeeds. If slot 1 has no applicable candidates, chaining stops after slot 0 even if slot 2 files
  exist.

### CUJ 4: Directory Reporting and Collection Management (CLI and MCP)

- **Given:** A local ROM directory containing ROMs and sidecar patches, and an MCP server with `mcp.local-files`
  enabled (surfaced as `features.local_files`).
- **When:** An MCP client calls `rom_report`, `dat_report`, `lr_report`, `ra_report`, or `manage` with default
  `autopatch=True` (or explicitly `autopatch=False`), or calls `patch_auto_list` / `patch_auto_apply` on a local file.
- **Then:** Directory tools evaluate each ROM in its patched (or unpatched) state independently of `cli.autopatch`,
  and directory scanners / `manage` recognize sidecar patches via `FlatROM.auxiliary_paths` so they are not treated as
  standalone unrecognized files. Single-file MCP tools (`rom_info`, `dat_match`, etc.) do not auto-discover sidecars.

## Technical Plan (Architecture)

Automatic softpatching sits between virtual filesystem node resolution and ROM parsing. Frontends opt in via
`autopatch=True` (or invoke the discovery and application APIs directly), while `frit.core.file` coordinates
autopatching, explicit patching, and dependency tracking.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (--autopatch / patch auto)    |    | MCP (patch_auto_* / dir tools)     |
+-----------------+-----------------+    +------------------+-----------------+
                  |                                         |
                  +--------------------+--------------------+
                                       |
                                       v
           +-------------------------------------------------------+
           | frit.core.file.open_file(path, autopatch, patches)    |
           +-----------+-----------------------+-------------------+
                       |                       |
      (autopatch=True) |                       | (explicit patches)
                       v                       v
         +--------------------------+   +---------------------------+
         | frit.core.file.patch     |   | Explicit patch loop       |
         | - autopatch_candidates() |   | (applied on top of        |
         | - apply_autopatches()    |   |  autopatched stream)      |
         | - get_autopatches()      |   +-------------+-------------+
         | - autopatch_names()      |                 |
         +-------------+------------+                 |
                       |                              |
                       +--------------+---------------+
                                      |
                                      v
           +-------------------------------------------------------+
           | SpooledCompressedTempFile -> FileObjectInfo           |
           | (file, patches, autopatches, unpatched_file)          |
           +--------------------------+----------------------------+
                                      |
                                      v
           +-------------------------------------------------------+
           | In-memory file cache & persistent ROM disk cache      |
           | (track_path_dependencies + autopatch_names filtering) |
           +-------------------------------------------------------+
```

### Base Path Derivation and Slot Naming

Automatic softpatching derives a base path from the resolved `Node` for a target file:

| Target Node Type | Base Directory | Base Name Derivation |
| --- | --- | --- |
| `Archive` or `DirectoryBase` | None | Softpatching disabled (returns no candidates) |
| `ArchiveMemberBase` | Parent directory of the archive | Member filename with its last extension stripped |
| `CompressedFile` | Parent directory of the compressed file | Inner filename (`path.stem`, compression suffix removed) with its last extension stripped |
| Regular file (`FileBase`) | Parent directory of the file | Filename with its last extension stripped |

Extension stripping removes only the final dot-delimited suffix when the dot is not at index 0, preserving dotfiles
such as `.hidden`. The derived base path is joined with a leading `./` segment so that on Windows an archive member
name beginning with a letter and colon (for example `C:foo.rom`) is not interpreted as a drive-qualified path.

Ten slots are probed in order: slot 0 uses `<base><extension>`, and slots 1 through 9 use
`<base><extension><slot>` (for example `game.ips`, `game.ips1`, ..., `game.ips9`).

Notable cross-platform and naming edge cases in the current implementation:

- **Case sensitivity:** Candidate extensions are probed in lowercase only; `game.IPS` is discovered on case-insensitive
  filesystems (Windows/macOS) but not on case-sensitive filesystems (Linux).
- **Compressed files inside archives:** `ArchiveMemberBase` matches before `CompressedFile`, so
  `archive.zip/game.nes.gz` strips only `.gz` (probing `game.nes.ips`), unlike standalone `game.nes.gz` (`game.ips`).
- **Extensionless names containing dots:** A name such as `Dr. Mario` strips `. Mario`, probing `Dr.ips`.

### Extension Precedence, Format Filtering, and Discovery APIs

Unlike explicit patching (which autodetects a patch's format from file content), automatic softpatching is
**extension-driven** via a static precedence table. Within each slot, candidate extensions are paired with an implied
format ID in fixed order. The first four entries match RetroArch (`tasks/task_patch.c`), followed by FRIT's additional
readable patch extensions:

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

Before probing the filesystem, FRIT filters this table against `PATCH_REGISTRY`: formats that are unregistered (for
example from disabled plugins), detection-only (format metadata `read` is false), or excluded via `skip_formats` (by
ID or alias) are omitted. For each candidate path, discovery also:

1. Records a path dependency via `record_path_dependency()` before checking file existence, so both existing and
   absent candidate paths are tracked. (Because `.xdelta` appears twice—for `vcdiff` and `xdelta1`—each slot performs
   12 existence checks across 11 distinct paths.)
2. Excludes the target file itself, preventing a patch file from softpatching itself when inspected directly.
3. For `CompoundFormat` patch types (such as `ppf`), checks whether any excluded member format matches the file and
   skips the candidate if so.

Discovery stops at the first slot with no existing candidates. Four public APIs in `frit.core.file.patch` expose this
pipeline:

- **`autopatch_candidates()`:** Returns a nested tuple of slots, where each slot contains `(Path, patch_type)` pairs
  for existing candidates in precedence order.
- **`get_autopatches()`:** Returns only the highest-precedence `Path` per discovered slot (`slot[0][0]`) without
  loading or applying patches. It previews preferred files rather than simulating slot fallback.
- **`autopatch_names()`:** Returns the `frozenset[Path]` of all theoretical sidecar paths across all 10 slots
  (regardless of existence), used by caches to distinguish probed-but-unused sidecar paths from actual content inputs.
- **`apply_autopatches()`:** Executes chained slot application with fallback using pre-computed candidates or by
  calling `autopatch_candidates()`.

### Chained Application, Fallback, and Resource Management

`apply_autopatches()` runs discovery (when candidates are not supplied) under the `'checking'` progress stage and
application under the `'patching'` progress stage (observable via `observe_patching()` / `patch_stage()`):

- Within each slot, candidates are tried in precedence order using the implied format from the `(Path, patch_type)`
  pair (not content auto-detection). This allows a `.xdelta` file that fails VCDIFF loading to fall back to `xdelta1`
  within the same slot.
- Each candidate is loaded under the active `PatchLimits` and applied to the current stream into a fresh target stream
  (typically `SpooledCompressedTempFile`).
- If loading or applying fails due to a patch, I/O, or validation error, FRIT logs a warning, closes the failed target
  stream (and loaded patch if opened), and tries the next candidate in the same slot.
- On the first successful candidate in a slot, the previous intermediate stream (if not the original source) is closed,
  the new output becomes the current stream, and processing advances to the next slot.
- If no candidate in a slot succeeds, chaining terminates immediately and returns the patches applied so far and the
  current stream.

### Integration with File Opening, ROMs, DATs, and Caching

- **File opening (`frit.core.file.open_file()`):** Defaults to `autopatch=False`. When `autopatch=True`, automatic
  softpatches run first and any explicit `patches` are applied sequentially on top of the autopatched output. Explicit
  patch files given by path are opened with `autopatch=False`. The returned `FileObjectInfo` exposes `patches` (all
  applied patches in order: autopatches followed by explicit patches) and `autopatches` (the automatically applied
  prefix subset), alongside `unpatched_file`.
- **In-memory file cache:** Cache keys include `autopatch`, `skip_patch_formats`, `skip_container_formats`, and
  `patch_limits`. Because every probed sidecar path is recorded via `track_path_dependencies()`, creating, editing, or
  deleting a sidecar invalidates cached entries on revalidation.
- **Persistent ROM disk cache ([doc/designs/disk-cache.md](disk-cache.md)):** `LoadSettings.autopatch` participates in
  selection and variant cache keys. When recording content dependencies, the cache calls `autopatch_names()` to omit
  probed-but-unused sidecar paths (applied patches are already encoded in the content key) while retaining them in
  selection and report dependencies.
- **ROM classes (`frit.core.rom.flat`):** Automatic softpatching at the ROM layer applies to single-file `FlatROM`
  formats. Format detection (`FlatROM._match_format()`) enables autopatching only when both the caller requests it and
  `cls.META.supports_softpatching` is true. (Note: direct `FlatROM.__init__()` forwards `autopatch` directly to
  `open_file()` without checking `supports_softpatching`.) `FlatROM.auxiliary_paths` exposes applied autopatch paths
  when opened with `autopatch=True`, or `get_autopatches()` paths when opened with `autopatch=False` on softpatchable
  formats. This allows directory scanners and `manage` (see [doc/designs/manage.md](manage.md)) to recognize sidecar
  patches as auxiliary files of a ROM rather than standalone unrecognized files; note that lazily invoking
  `get_autopatches()` when `autopatch=False` also records path dependencies in any enclosing tracking scope.
- **ROM databases (`frit.core.dat.base`):** `FileDatabase` rejects `autopatch=True` or `patches` with `TypeError`.

### CLI and MCP Surfaces

- **CLI configuration and option:** `cli.autopatch` (default `True`) governs the default for `--autopatch/--no-autopatch`
  across 14 CLI commands: `rom info`, `rom verify`, `rom convert`, `rom report`, `rom fs`, `dat match`, `dat report`,
  `lr lookup`, `lr crc`, `lr report`, `ra lookup`, `ra hash`, `ra report`, and `manage`. `rom report` emits an
  `autopatched` boolean column derived from whether a `FlatROM` has applied patches (because `rom report` accepts no
  explicit `--patch` option, any applied patches are automatic softpatches).
- **CLI `patch auto` group:** Provides two subcommands accepting `ArchivePath` inputs, `--exclude-patch-formats`, and
  `--exclude-container-formats`:
  - `patch auto list INPUTFILE` prints the preferred (`get_autopatches()`) sidecar paths per slot in application order
    (using the standard CLI output formatter, returning an empty list with exit status `0` when none are found).
  - `patch auto apply INPUTFILE OUTPUTFILE` discovers candidates, reads the raw input, enforces `limits.patch`, writes
    the patched result to a new `OUTPUTFILE` with no stdout output on success, and exits with `ExitStatus.NO_PATCHES`
    (`9`) if no candidates exist or `ExitStatus.PATCH_FAILED` (`8`) if candidates exist but none apply.
- **MCP tools:** `patch_auto_list` and `patch_auto_apply` are local-only tools requiring `mcp.local-files` (surfaced
  as `features.local_files`). `patch_auto_list` returns the preferred sidecar path list; `patch_auto_apply` applies
  discovered patches to a local file using configured patch limits, writes to a new server-local `output_path`, and
  raises `ToolError` if no patches apply. Directory-scanning tools (`rom_report`, `dat_report`, `lr_report`,
  `ra_report`, `manage`) accept an `autopatch: bool = True` parameter independent of `cli.autopatch`. Single-file MCP
  tools always pass `autopatch=False`.

## Alternatives Considered

### Alternative A: Content-Probing Arbitrary Sidecar Files Instead of a Static Extension Table

Probing all sibling files sharing the ROM's base name with `PATCH_REGISTRY.detect_format()` instead of looking up a
fixed extension-to-format table.

- **Pros:** Third-party patch plugins could participate in automatic softpatching without modifying core code, and
  arbitrary extensions would be recognized.
- **Cons:** Requires listing and opening unrelated sibling files (such as save states, cover art, or `.nfo` files) on
  every ROM open, breaks RetroArch's explicit extension precedence order, and complicates `.xdelta` dual-format
  (`vcdiff` vs. `xdelta1`) resolution.
- **Reason for Rejection:** A static extension table avoids directory scans and unnecessary file opens while matching
  RetroArch's precedence rules.

### Alternative B: Hard-Failing on the First Invalid Sidecar Instead of Slot Fallback

Aborting automatic softpatching immediately when the highest-precedence candidate in a slot fails to load or apply.

- **Pros:** Simpler control flow and immediate error visibility when a sidecar file is corrupt.
- **Cons:** Breaks `.xdelta` dual-format resolution (where a legacy Xdelta 1.x file fails VCDIFF loading before
  succeeding as `xdelta1`) and fails on directories holding an inapplicable sidecar alongside a valid lower-precedence
  candidate.
- **Reason for Rejection:** Ordered slot fallback is required for `.xdelta` disambiguation and fallback on
  inapplicable candidates while still logging warnings.

### Alternative C: Enabling Automatic Softpatching by Default in Core APIs and Single-File MCP Tools

Defaulting `open_file()` and single-file MCP ROM loaders to `autopatch=True`.

- **Pros:** Fewer explicit `autopatch=True` arguments in frontend callers.
- **Cons:** Library callers opening arbitrary files (patch files, DAT files, or Base64-decoded MCP temp files) would
  incur unexpected filesystem probes or sidecar application.
- **Reason for Rejection:** Defaulting core and single-file MCP loaders to `autopatch=False` keeps library and
  remote-submission behavior explicit, while local ROM workflows opt in.

## Non-Functional Requirements

- **Non-destructive I/O:** Automatic softpatching MUST NOT modify input ROM files or sidecar patch files on disk.
- **Per-patch resource bounds:** Every sidecar patch loaded during automatic softpatching MUST enforce the active
  `PatchLimits`, and intermediate patched streams MUST be closed as soon as the next slot supersedes them or on
  handled application failure.
- **Cache coherence:** Adding, modifying, or removing a sidecar patch MUST invalidate cached file views (upon
  revalidation) and ROM disk cache selection/report entries.
- **Cross-platform path safety:** Derived sidecar paths SHOULD remain inside the target file's or archive's parent
  directory on both POSIX and Windows filesystems (see the `..`-stem edge case under Security Implications).
- **Progress observability:** Discovery and application stages MUST emit `'checking'` and `'patching'` events through
  `patch_stage()` so progress observers receive stage transitions during discovery and application.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Partial chain application on later-slot failure:** If slot 0 succeeds and slot 1 has only corrupt candidates,
  `apply_autopatches()` returns the slot-0 patched stream and logs warnings rather than aborting.
  - *Mitigation:* Warnings log each failing candidate path and error; `patch auto apply` fails with
    `ExitStatus.PATCH_FAILED` (or `ToolError` in MCP) if zero patches apply.
- **Container input limitations in `patch auto apply` / `patch_auto_apply`:** Neither CLI `patch auto apply` nor MCP
  `patch_auto_apply` currently decompresses standalone `CompressedFile` inputs before patching (CLI `open_raw_input()`
  opens on-disk files directly and only unpacks archive members, without forwarding `--exclude-container-formats`; MCP
  `patch_auto_apply` opens only regular local files).
  - *Mitigation:* Decompress standalone compressed ROMs before invoking `patch auto apply` / `patch_auto_apply` (or
    use `rom convert` / `open_file(autopatch=True)` for container-aware patching); full container parity is tracked
    under Future Improvements.
- **`FileSource` cache-key coherence on sidecar mutation:** The `FileSource` tuple stored on opened file views omits
  the applied `autopatches` fingerprints and `patch_limits`, so downstream callers keying solely on `FileSource` can
  see an unchanged key after a sidecar is added, edited, or removed while the underlying ROM file is untouched.
  - *Mitigation:* In-memory file caching invalidates via recorded path dependencies, and `rom_cache` keys content
    entries by applied patch fingerprints; incorporating applied autopatch identities into `FileSource` is tracked
    under Future Improvements.
- **TOCTOU window between dependency recording and patch loading:** `record_path_dependency()` snapshots a candidate's
  fingerprint before `load_patch()` reads the file, so a concurrent write between discovery and load can pair an older
  fingerprint with newer patch contents.
  - *Mitigation:* Sidecar files are normally static during inspection; re-opening after a subsequent modification
    revalidates the fingerprint.
- **Resource leak on unexpected `BaseException` during chaining:** An uncaught `BaseException` (such as
  `KeyboardInterrupt` or `MemoryError`) inside candidate application unwinds without explicitly closing in-flight
  temporary streams or previously opened patches.
  - *Mitigation:* Normal patch/I/O/value failures close streams explicitly, and Python finalizers reclaim remaining
    handles on unwind; wrapping the loop in a `try`/`finally` cleanup is tracked under Future Improvements.

### Security Implications

- **Malicious or oversized sidecar patches:** A crafted sidecar patch placed next to a ROM could trigger excessive
  memory allocation or output expansion.
  - *Mitigation:* Every sidecar patch is loaded with `PatchLimits` (`limits.patch` in frontends, `DEFAULT_LIMITS` in
    core), and outputs spool through `SpooledCompressedTempFile`.
- **Parent-directory escape via `..`-prefixed names:** Prefixing `./` prevents Windows drive-letter resolution on
  archive member names, but a filename or archive member whose stripped stem is `.` (such as `..rom` or `..gz`)
  normalizes `directory / './.'` to `directory`, causing `with_name()` to resolve in `directory.parent` (or raise
  `ValueError` at `/`).
  - *Mitigation:* Adding a guard in base-path derivation to reject `.`, `..`, and empty stems is tracked under Future
    Improvements.
- **Symlink following during sidecar discovery:** Existence checks and patch loading follow symlinks without
  restriction, so a symlinked sidecar in a shared or untrusted directory can cause FRIT to read files outside the ROM
  directory.
  - *Mitigation:* Automatic softpatching assumes trusted local ROM directories; remote MCP clients cannot trigger
    sidecar discovery unless the operator enables `mcp.local-files`.
- **Unauthorized local filesystem probing via MCP:** Discovering sidecar patches requires reading local directories.
  - *Mitigation:* `patch_auto_list`, `patch_auto_apply`, and all directory-scanning MCP tools are gated behind
    `mcp.local-files`, and single-file MCP tools enforce `autopatch=False`.

### Scalability Limits

- **Filesystem `stat()` and disk-cache row amplification:** Each ROM opened with `autopatch=True` probes 12 entries
  (11 distinct paths) in slot 0 and up to 120 probes across 10 slots. In `rom_cache`, every probed non-existent
  sidecar path is persisted in `selection_dependencies` and `report_dependencies` and checked on every cache lookup.
  - *Mitigation:* Discovery stops at the first empty slot (typically slot 0 for unpatched ROMs or slot 1 for
    single-patched ROMs), and `autopatch_names()` keeps unused sidecar probes out of content-hash dependencies.
- **Non-cumulative `PatchLimits` and cache memory retention:** `PatchLimits` applies per patch rather than
  cumulatively across a 10-slot chain. Peak execution holds two spooled streams plus up to 10 loaded `Patch` objects,
  and the in-memory file cache retains owned `Patch` objects until cache eviction (multiplied by `concurrency.workers`
  processes).
  - *Mitigation:* Intermediate streams use `SpooledCompressedTempFile` and close immediately once superseded, and the
    in-memory file cache is bounded by LRU eviction.

## Future Improvements

- **Container parity for `patch auto apply` and `patch_auto_apply`:** Open inputs through container-aware stream
  resolution (honoring `--exclude-container-formats`) so both CLI and MCP support standalone `CompressedFile` and
  archive-member inputs consistently.
- **Base-path stem validation:** Reject `.`, `..`, and empty stripped stems in base-path derivation to eliminate the
  `..`-prefixed parent-directory escape and root `ValueError`.
- **`FileSource` autopatch identity and unwind cleanup:** Include applied autopatch identities and `patch_limits` in
  `FileSource`, and guard candidate-application loops against `BaseException` handle leaks.
- **Structured fallback reporting:** Report per-slot fallback warnings in structured output for `patch auto list` /
  `patch auto apply` (and optionally offer a verified preview mode) when a higher-precedence candidate cannot be
  applied.

## Additional Resources

- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Configuration guide: [doc/user/CONFIG.md](../user/CONFIG.md)
- Plugin API design: [doc/designs/plugin-api.md](plugin-api.md)
- Disk cache design: [doc/designs/disk-cache.md](disk-cache.md)
- Collection management design: [doc/designs/manage.md](manage.md)
- CLI framework design: [doc/designs/cli-base.md](cli-base.md)
- MCP server design: [doc/designs/mcp-base.md](mcp-base.md)
- Configuration design: [doc/designs/config.md](config.md)

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This is a baseline design document for an existing implementation; no code changes are proposed here. Future changes
to files under `doc/` are covered by `REUSE.toml` (`CC-BY-SA-4.0`, `Copyright (c) 2026 Austin S. Hemmelgarn`).

### Existing Implementation Inventory

#### 1. Core Discovery, Application, and File Integration

- **`packages/frit-core/frit/core/file/patch/__init__.py`**: Implements `_AUTOPATCH_FORMATS`, `_AUTOPATCH_SLOTS`,
  `_strip_extension()`, `_autopatch_base()`, `autopatch_candidates()`, `autopatch_names()`, `get_autopatches()`,
  `apply_autopatches()`, `_apply_autopatch_candidates()`, `observe_patching()`, and `patch_stage()`.
- **`packages/frit-core/frit/core/file/__init__.py`**: Integrates `autopatch` into `open_file()` and `_open_file()`,
  exposes `FileObjectInfo.autopatches` and `FileObjectInfo.patches`, and invalidates `_OPEN_FILE_CACHE` via
  `track_path_dependencies()`.
- **`packages/frit-core/frit/core/rom/flat.py`**: Gates detection-time autopatching in `FlatROM._match_format()` on
  `cls.META.supports_softpatching` and surfaces applied or detected sidecars in `FlatROM.auxiliary_paths`.
- **`packages/frit-core/frit/core/dat/base.py`**: Rejects `autopatch=True` and `patches` on `FileDatabase` instances
  with `TypeError('ROM databases cannot be patched')`.

#### 2. Configuration and Frontend Common

- **`packages/frit-config/frit/config/model.py`**: Defines `CliConfig.autopatch` (default `True`).
- **`packages/frit-frontend-common/frit/frontend/_common/rom_cache.py`**: Includes `autopatch` in `LoadSettings`
  selection/variant keys and filters unused sidecar probes from content dependencies using `autopatch_names()`.
- **`packages/frit-frontend-common/frit/frontend/_common/scan.py` and `manage.py`**: Thread `autopatch` through
  directory scanning and collection management workers.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/patch/auto.py`**: Implements `AUTO_CMD` (`patch auto list` and
  `patch auto apply`), using `ArchivePath`, `open_raw_input()`, `new_output()`, `config.limits.patch.to_patch_limits()`,
  `ExitStatus.NO_PATCHES` (`9`), and `ExitStatus.PATCH_FAILED` (`8`).
- **`packages/frit-frontend-cli/frit/frontend/cli/util.py`**: Implements `autopatch_option()`
  (`--autopatch/--no-autopatch` defaulting to `config.cli.autopatch`), attached across `rom/info.py` (`rom info`,
  `rom verify`, `lr crc`, `ra hash`), `rom/convert.py`, `rom/report.py`, `rom/fs.py`, `dat/match.py`, `dat/report.py`,
  `lr/lookup.py`, `lr/report.py`, `ra/lookup.py`, `ra/report.py`, and `manage.py`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/patch.py`, `report.py`, `manage.py`, `_dispatch.py`,
  `_worker.py`**: Implement `patch_auto_list` and `patch_auto_apply` (in `LOCAL_ONLY_TOOLS`), `autopatch` arguments on
  directory report/manage tools, and `autopatch=False` in single-file `_worker._load_rom()`.

#### 4. Documentation and Test Suite Coverage

- **`doc/user/cli/README.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/README.md`, `doc/user/CONFIG.md`**: Document
  user-facing autopatch flags, config defaults, and MCP `autopatch` parameters.
- **`tests/core/file/patch/test___init__.py`**: Tests slot discovery, self-exclusion, directory/archive exclusion,
  format exclusion, extension precedence, `autopatch_names()` (including Windows drive-letter safety), chained
  application, slot fallback, IPS source-size rejection fallback, chain termination on failed slot, compressed/archive
  naming, and unregistered/detection-only format filtering.
- **`tests/core/file/test___init__.py`**: Tests `open_file(..., autopatch=True)` cache invalidation when sidecars are
  added (`test_new_softpatch_reapplied`), `patch_limits` enforcement (`test_open_file_patch_limits`), and intermediate
  stream cleanup for chained explicit patches.
- **`tests/core/rom/test_flat.py`**: Tests `FlatROM` format matching with `autopatch=True` (`test_match_views_unpatched`)
  and explicit `patches=` handling.
- **`tests/frontend/_common/test_rom_cache.py`**: Tests ROM disk cache keying and dependency filtering for autopatched
  ROMs.
- **`tests/frontend/cli/patch/test_auto.py`**: Tests `patch auto list` and `patch auto apply` output, input
  preservation, new-output enforcement, `NO_PATCHES` and `PATCH_FAILED` exits, format/container exclusions, and patch
  limits.
- **`tests/frontend/mcp/test_workflows.py`, `tests/frontend/mcp/tools/test_coverage_gaps.py`, and
  `tests/frontend/mcp/tools/test_report.py`**: Test `patch_auto_list`, `patch_auto_apply` (including error when no
  patches apply), and `autopatch` handling in directory report tools.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` must run last):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting automatic softpatching, run the targeted autopatch test suite alongside standard
static analysis and full-suite checks:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/file/patch/test___init__.py \
  tests/core/file/test___init__.py \
  tests/core/rom/test_flat.py \
  tests/frontend/_common/test_rom_cache.py \
  tests/frontend/cli/patch/test_auto.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_coverage_gaps.py \
  tests/frontend/mcp/tools/test_report.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
