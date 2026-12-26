# FRIT Patch Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's binary patch infrastructure (`frit.core.file.patch.base`, `exceptions.py`, `util.py`,
`load_patch()`, and the 10 built-in patch format plugins in `frit.core.file.patch`), along with the CLI commands
(`frit patch format`, `info`, `check`, `apply`, `create`, `convert`) and MCP tools (`patch_format_*`, `patch_info`,
`patch_check`, `patch_apply`, `patch_create`, `patch_convert`).

Automatic softpatching discovery, slot chaining, and `patch auto` / `patch_auto_*` surfaces are covered in
[doc/designs/autopatch.md](autopatch.md). Plugin loading and `PATCH_REGISTRY` are covered in
[doc/designs/plugin-api.md](plugin-api.md). Shared CLI/MCP/config frameworks and container/ROM integration are covered
in [doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md), [doc/designs/config.md](config.md),
[doc/designs/container.md](container.md), and [doc/designs/rom.md](rom.md). Per-format patch specifications live under
`doc/formats/patch/`.

## Glossary

- **Creatable Patch (`CreatablePatch`):** Subclass of `Patch` (`META.create = True`) implementing `generate()` and
  `convert()` with declarative, typed `GenerateFlag` options (`bool` or `int`).
- **Detection-Only Format (`PatchFormat`):** Base class (`META.read = False`) for patch formats that FRIT identifies
  during format detection (such as `pmsr`) but cannot parse or apply; constructing one raises `UnreadablePatch`.
- **Generate Flag (`GenerateFlag`):** A typed creation/conversion flag (`bool` or `int`) declared on
  `CreatablePatch.META.generate_flags` and validated via `check_flags()`.
- **Hardpatching / Softpatching:** Hardpatching writes a new patched file to disk (`patch apply`); softpatching
  applies patches transiently in memory/spooled storage when reading a ROM without modifying the original file.
- **Patch (`Patch`):** Abstract base class (`META.read = True`) for readable patch formats. Copies patch bytes into
  owned `SpooledCompressedTempFile` storage (see [doc/designs/container.md](container.md)), validates structure,
  verifies source files, applies patches, and presents a read-only file-like (`ROFileBase`) view over an attached
  source.
- **Patch Limits (`PatchLimits`):** Resource-budget dataclass (`DEFAULT_LIMITS` in core, `limits.patch` in
  [doc/designs/config.md](config.md)) capping patch size (`1 GiB`), decoded payload (`1 GiB`), output size (`8 GiB`),
  ROM normalization input (`64 MiB`, used by `rup` for header/byte-order normalization), record count (`1,000,000`),
  and metadata field size (`1 MiB`).
- **Payload (`Payload`):** Immutable reference to a byte slice in a `Patch`'s spooled storage, eagerly hashed with
  SHA-256 on load for content equality and streamed in 64 KiB chunks without retaining full byte buffers in RAM.

## The Problem

ROM hacks, fan translations, and bug fixes are distributed in numerous binary patch formats (`IPS`, `BPS`, `UPS`,
`VCDIFF`/`xdelta3`, `xdelta1`, `BSDiff`, `PPF`, `RUP`/`NINJA`, `APS`, and detection-only formats like `PMSR`).
Handling patches across softpatching, hardpatching, creation, and conversion requires solving four problems:

1. **Decoupled patch lifetime and source views:** Callers need to inspect patch metadata without a source file, attach
   the same parsed patch to a source stream (`with_source()`), verify source compatibility (`verify()`), and read or
   apply patched output without keeping the original patch file descriptor open.
2. **Defense against malicious or malformed patches:** Untrusted patch files can claim unbounded output sizes, millions
   of RLE/delta records, or oversized compressed payloads, requiring configurable resource budgets (`PatchLimits`).
3. **Format-agnostic patch conversion:** Converting a patch from format A to format B (using the original ROM) should
   work for any readable source format and any creatable target format without O(N²) pairwise converters.
4. **Consistent CLI and MCP UX with progress reporting:** Large patch applications and creations (such as optical disc
   VCDIFF patches) need output-byte and target-offset progress reporting, non-overwriting output publication, and
   parity across CLI flags and MCP tool parameters.

## Goals

- **Three-tier patch hierarchy:** Separate detection-only (`PatchFormat`), readable/applicable (`Patch`), and creatable
  (`CreatablePatch`) formats with consistent metadata (`supports_reading`, `supports_creation`, `generate_flags`).
- **Owned storage and bounded loading:** Copy patch bytes into owned `SpooledCompressedTempFile` storage on load and
  enforce all 6 `PatchLimits` budgets during loading, parsing, and application.
- **File-like patched views and generic conversion:** Let any `Patch` attached to a source act as a read-only binary
  stream so `CreatablePatch.convert()` converts from any readable format by default.
- **10 lazy built-in patch plugins:** Provide detection, reading, and/or creation across `aps`, `bps`, `bsdiff`, `ips`,
  `pmsr`, `ppf`, `rup`, `ups`, `vcdiff`, and `xdelta1` via `PATCH_REGISTRY`.
- **Non-overwriting CLI and MCP patch workflows:** Expose format queries, inspection, verification, application,
  creation, and conversion without overwriting existing outputs and with progress reporting on the CLI.

## Non-Goals

- **Automatic softpatching discovery and `patch auto` commands/tools:** Covered by
  [doc/designs/autopatch.md](autopatch.md).
- **Per-format wire specifications:** Detailed binary layouts live under `doc/formats/patch/`.
- **Plugin discovery and loading mechanics:** Covered by [doc/designs/plugin-api.md](plugin-api.md).
- **In-place CLI hardpatching:** CLI `patch apply` always writes to a new `OUTPUTFILE` (although `Patch.apply()` in
  the core library supports in-place updates on a writable stream).

## Open Questions

None. This document captures the existing implementation of FRIT's patch infrastructure, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Detecting, Inspecting, and Checking a Patch (CLI and MCP)

- **Given:** A patch file `fix.bps` (possibly inside an archive on the CLI) and a candidate source ROM `game.sfc`.
- **When:** The user runs `frit patch format detect fix.bps`, `frit patch info fix.bps`, and
  `frit patch check game.sfc fix.bps` (or calls `patch_format_detect`, `patch_info`, `patch_check` in MCP).
- **Then:** `format detect` identifies `bps`, `info` emits patch metadata (including `patched_file_size` and
  format-specific records/checksums), and `check` validates `game.sfc` against embedded source constraints (exiting
  `0` on CLI success or `ExitStatus.PATCH_FAILED` on mismatch; returning `{"result": true|false}` in MCP).

### CUJ 2: Applying a Patch to Produce a Hardpatched File (CLI and MCP)

- **Given:** A source file `game.sfc` and a compatible patch `fix.bps`.
- **When:** The user runs `frit patch apply game.sfc fix.bps patched.sfc` or an MCP client calls `patch_apply`.
- **Then:** FRIT verifies source compatibility, applies the patch while displaying output-byte progress on a terminal
  stderr (CLI), writes `patched.sfc` via `new_output()` without overwriting existing files (or returns Base64 up to
  `mcp.max-cat-size` / writes `output_path` in MCP), and exits with `ExitStatus.INVALID_SOURCE` or `PATCH_FAILED` on
  CLI errors.

### CUJ 3: Creating a Patch with Format Flags (CLI and MCP)

- **Given:** An original file `orig.bin`, a modified file `mod.bin`, and a creatable format such as `bps`, `ips`, or
  `xdelta3` (alias for `vcdiff`).
- **When:** The user runs `frit patch create xdelta3 orig.bin mod.bin out/` or an MCP client calls `patch_create`.
- **Then:** Choosing the `xdelta3` alias defaults the `vcdiff` format's `xdelta3` boolean flag to `true` unless
  overridden; FRIT generates the patch (reporting target-offset progress on CLI) and writes it via `new_output()` to
  `out/orig.vcdiff` (using `orig` stem + preferred extension when `PATCHFILE` is a directory on CLI) without
  overwriting existing files.

### CUJ 4: Converting a Patch Between Formats (CLI and MCP)

- **Given:** An original file `orig.bin` and an existing readable patch `fix.ips`.
- **When:** The user runs `frit patch convert bps orig.bin fix.ips fix.bps` or an MCP client calls `patch_convert`.
- **Then:** FRIT attaches `orig.bin` to `fix.ips` via `with_source()`, runs `BPSPatch.convert()`, and writes `fix.bps`
  via `new_output()` without overwriting existing files. On the CLI, if the source patch requires full application
  before reading (`requires_application`), `convert` calls `populate()` ahead of time to display an application
  progress bar before the generation bar; MCP relies on lazy materialization during `convert()`.

## Technical Plan (Architecture)

The patch subsystem is structured into three layers: the core `PatchFormat`/`Patch`/`CreatablePatch` hierarchy and
`PatchLimits` in `frit.core.file.patch.base`, the 10 lazy built-in format plugins in `frit.core.file.patch`, and
parallel CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit patch`)                |    | MCP (`patch_*`)                    |
| format, info, check, apply,       |    | patch_format_*, info, check,       |
| create, convert (+ autopatch.md)  |    | apply, create, convert (+ autopatch|
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.patch (load_patch, PATCH_REGISTRY, 10 plugins)  |
      +-------------------------------+--------------------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.patch.base & util.py                            |
      | - PatchFormat -> Patch (ROFileBase) -> CreatablePatch          |
      | - PatchLimits (6 budgets), Payload, Reader, RecordOverlay      |
      | - SpooledCompressedTempFile storage, observe_generation()      |
      +----------------------------------------------------------------+
```

### Patch Class Hierarchy, Storage, and Patched-Read Models

- **Three-tier hierarchy (`frit.core.file.patch.base`):**
  - `PatchFormat`: detection-only base (`META.read = False`, `META.create = False`). Its default matching checks
    declared extensions case-insensitively, including numbered softpatch slot extensions (`.ext1`–`.ext9`, see
    [doc/designs/autopatch.md](autopatch.md)), returning `FormatMatch.NO_MATCH` when `ignore_extensions=True`.
    Attempting to instantiate one raises `UnreadablePatch`.
  - `Patch(PatchFormat, ObjectInfo, ROFileBase)`: readable base (`META.read = True`) inheriting FRIT's serializable
    metadata mixin (`ObjectInfo`) and read-only binary stream base (`ROFileBase`). On construction from a `Path` or
    `FileObjectInfo` (an opened file wrapper from `frit.core.file.open_file()`), it copies patch bytes into owned
    `SpooledCompressedTempFile` storage while enforcing `max_patch_size`, then parses the patch and runs optional
    source attachment checks. It closes any path it opened itself and restores a `FileObjectInfo` stream's position
    after copying. Subclasses implement content-based `__eq__` and `__hash__` independent of any attached source.
  - `CreatablePatch(Patch)`: adds `META.create = True`, declarative `GenerateFlag` validation (`check_flags()`),
    abstract `generate(source, target, flags) -> bytes`, and `convert(patch, flags) -> bytes`.
- **Source attachment, verification, and application:**
  - `with_source(source)` constructs a fresh `Patch` attached to `source` from an internal snapshot of the owned
    storage using the same `PatchLimits`, without re-reading the original file on disk (though it copies the snapshot
    into new spooled storage and re-parses it).
  - `verify(file=None)` validates `file` (or the attached `source` when `file is None`, returning `False` if detached)
    against embedded size/checksum constraints. `read()`, `populate()`, and `CreatablePatch.convert()` enforce source
    verification once via `_check_source()` (caching only a passing result); `seek()` does not call `_check_source()`,
    and `apply()` delegates source verification to each format's implementation.
  - `apply(source, target=None)` performs two-stream application when `target` is given, or in-place application
    (defaulting to a `SpooledCompressedTempFile` followed by bounded copy and truncation) when `target is None`.
- **Two patched-read models:** When a `Patch` attached to a source is read as a stream (`ROFileBase`), formats use one
  of two strategies:
  - **Random-access overlay (`RecordOverlay` / `PatchReadBuffer` in `patch/util.py`):** Offset-record formats (`aps`,
    `ips`, `ppf`, `rup`, `ups`) serve reads directly by overlaying patch records onto the source stream without
    materializing the full patched file (`requires_application` is `False`).
  - **Lazy full-application spooling:** Sequential or delta formats (`bps`, `bsdiff`, `vcdiff`, `xdelta1`) use the
    default `Patch` read path, which materializes the full patched output into an internal `SpooledCompressedTempFile`
    on first `read()`. `requires_application` reports `True` until materialized, allowing callers to call
    `populate(wrap=...)` (passing a stream wrapper factory) to observe application progress ahead of time.
- **Generic patch conversion:** `CreatablePatch.convert()` defaults to calling `cls.generate(patch.source, patch,
  flags)`, treating the attached `Patch` as the target stream, while subclasses may override it for direct conversion.
- **Resource budgets (`PatchLimits`):** `DEFAULT_LIMITS` sets `max_patch_size` (`1 GiB`), `max_decoded_size`
  (`1 GiB`), `max_output_size` (`8 GiB`), `max_normalization_size` (`64 MiB`), `max_records` (`1,000,000`), and
  `max_metadata_size` (`1 MiB`). Negative values raise `ValueError`; any budget may be disabled with `None` and
  configured via `limits.patch` in [doc/designs/config.md](config.md). Five budgets are enforced via `check_limit()`
  (raising `InvalidPatch`); `max_normalization_size` is checked directly by `rup` to skip ROM normalization on
  oversized sources (failing with `InvalidSource` if raw bytes do not match).
- **Generation progress:** Callers install a `ContextVar` callback with `observe_generation()`, and generators emit
  target offsets via `report_generated()` (or fetch the callback once via `generation_observer()`). Observers track
  the maximum offset seen.

### Built-In Patch Plugins, `load_patch()`, and Exception Contract

`frit.core.file.patch` registers 10 lazy `PluginKind.PATCH` modules into `PATCH_REGISTRY` (see
[doc/designs/plugin-api.md](plugin-api.md)):

| Capability | Built-In Modules, Sub-Formats, and Aliases |
| --- | --- |
| Detection-only (`PatchFormat`) | `pmsr` (Paper Mario Star Rod `.mod`) |
| Read & apply (`Patch`) | `bsdiff`, `ppf` (compound members `ppf-1`, `ppf-2`), `rup` (alias `ninja2`), `xdelta1` (alias `xdelta`) |
| Read, apply, & create (`CreatablePatch`) | `aps` (`aps-gba`, `aps-n64`), `bps`, `ips`, `ppf` (`ppf-3` only; compound `ppf` has `create=False`), `ups`, `vcdiff` (alias `xdelta3`) |

`load_patch(path, cls, *, limits=DEFAULT_LIMITS)` resolves `CompoundFormat` entries (such as `ppf`) via
`select_format()` (converting `InvalidFormat` to `InvalidPatch`), rejects detection-only formats with
`UnreadablePatch`, and instantiates the concrete `Patch` with `limits`.

**Domain exception taxonomy (`exceptions.py`):** All patch errors subclass `PatchError`: `InvalidPatch` (malformed
file or exceeded `PatchLimits`), `UnreadablePatch` (detection-only format loaded), `InvalidSource` (source fails
size/checksum constraints), `InvalidTarget` (target cannot be encoded in the chosen format), and `ApplyFailed`
(application or post-apply output verification failed).

### CLI and MCP Surfaces

CLI commands accept `ArchivePath` inputs (unpacking archive members) and `--exclude-patch-formats`, prompt
interactively on multi-format detection ties, and map errors to `ExitStatus` codes (`INVALID_FORMAT`,
`AUTODETECTION_FAILED`, `FAILED_TO_OPEN_FILE`, `BAD_PATCH`, `INVALID_SOURCE`, `PATCH_FAILED`; see
[doc/designs/cli-base.md](cli-base.md)). MCP tools operate on Base64 uploads or raw server-local files (no archive
member unpacking) and map errors to `ToolError` (see [doc/designs/mcp-base.md](mcp-base.md)); `patch_format_detect`
and `patch_info` run in the MCP worker pool, whereas `patch_check`, `patch_apply`, `patch_create`, and `patch_convert`
execute in-process.

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit patch format list` | `patch_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit patch format info` | `patch_format_info` | Reports `supports_reading`, `supports_creation`, `generate_flags` |
| Detect format | `frit patch format detect` | `patch_format_detect` | Filter by format/exclusions, all-matches, ignore-extensions; CLI adds `--quiet` |
| Inspect patch | `frit patch info` | `patch_info` | Emits `serializable_info`; CLI prompts on format ties |
| Check source | `frit patch check` | `patch_check` | CLI exits `SUCCESS`/`PATCH_FAILED`; MCP returns `{"result": bool}` |
| Apply patch | `frit patch apply` | `patch_apply` | CLI opens via `open_raw_input()`, shows output-byte progress, writes `new_output()` |
| Create patch | `frit patch create` | `patch_create` | Format `--flag`/`flags`; alias-matching bool flag defaults to `true` |
| Convert patch | `frit patch convert` | `patch_convert` | Attaches source via `with_source()`; CLI adds two-stage progress bars |

- **Alias-driven flag defaults:** In both CLI and MCP, selecting a format alias matching one of its declared boolean
  flags (such as `xdelta3` for `vcdiff`) defaults that flag to `true` unless set explicitly.
- **Directory output naming (CLI only):** When `PATCHFILE` in `patch create` or `OUTPUTFILE` in `patch convert` is an
  existing directory, CLI derives a sanitized filename via `output_stem()` from the input ROM stem (for `create`,
  matching automatic softpatching conventions) or source patch stem (for `convert`) plus `PATCH_REGISTRY.output_extension()`.

## Alternatives Considered

### Alternative A: Reading Patch Files Lazily From Disk Instead of Copying Into Owned Storage

Keeping the original patch file descriptor open and parsing records on demand instead of copying patch bytes into
`Patch`'s owned `SpooledCompressedTempFile` storage.

- **Pros:** Lower initial load time and memory for large patches.
- **Cons:** Couples `Patch` lifetime to caller/archive streams, risks mid-read mutation if the file changes on disk,
  and complicates `with_source()` cloning from compressed/archive-member patches.
- **Reason for Rejection:** Copying into owned spooled storage up front enforces `max_patch_size` once, decouples
  patch instances from external file handles, and makes `with_source()` self-contained.

### Alternative B: Pairwise Format-to-Format Patch Converters

Implementing explicit converters for each `(source_format, target_format)` pair instead of using `Patch`'s file-like
view over an attached source as input to `CreatablePatch.generate()`.

- **Pros:** Could preserve format-specific metadata or avoid applying the source patch in full.
- **Cons:** Requires O(N²) converter implementations as patch formats grow.
- **Reason for Rejection:** Treating an attached `Patch` as the target stream gives universal conversion across all
  readable-to-creatable pairs while still allowing subclasses to override `convert()` where optimizations apply.

### Alternative C: Omitting Detection-Only Formats From `PATCH_REGISTRY`

Only registering formats that FRIT can parse and apply instead of defining `PatchFormat` (`META.read = False`).

- **Pros:** Every registered patch format would be guaranteed loadable.
- **Cons:** Users inspecting unknown files (such as `.mod` Star Rod patches) would get "unrecognized format" instead of
  explicitly identifying that the format is known but detection-only.
- **Reason for Rejection:** `PatchFormat` enables detection and metadata reporting while rejecting load/apply attempts
  with `UnreadablePatch`.

## Non-Functional Requirements

- **Non-destructive reads and checks:** `patch format`, `patch info`, and `patch check` MUST NOT modify input files or
  patch files.
- **Non-overwriting CLI/MCP outputs:** `patch apply`, `patch create`, and `patch convert` (CLI and MCP) MUST NOT
  overwrite existing output files (CLI publishes via `new_output()`, MCP via `ToolOutputs.file()`).
- **Enforced patch resource limits:** Loading and parsing any `Patch` MUST enforce `PatchLimits.max_patch_size` when
  enabled (non-`None`), and format implementations MUST enforce the remaining applicable `PatchLimits` budgets when
  enabled.
- **Detached patch storage:** Constructing a `Patch` from a `Path` or `FileObjectInfo` MUST NOT leave an opened input
  path open or alter the read position of a `FileObjectInfo` stream after construction.
- **Detection-only isolation:** Attempting to load a `PatchFormat` with `META.read = False` MUST raise
  `UnreadablePatch` (exiting with `ExitStatus.INVALID_FORMAT` on CLI and raising `ToolError` in MCP).

## Risks & Mitigations

### Failure Modes and Concurrency

- **Non-thread-safe `Patch` I/O and unsynchronized `FileObjectInfo` ingestion:** Only `Patch._storage` reads/closes are
  locked; mutable file-like state (`_offset`, `_source_verified`, `_temp`) is unsynchronized, and `Patch.__init__`
  reads `FileObjectInfo.file` without acquiring `stream_lock()`.
  - *Mitigation:* Callers must not share one `Patch` instance across concurrent file-like reads; acquiring
    `stream_lock(patch.file)` during `FileObjectInfo` ingestion is tracked under Future Improvements.
- **Non-atomic default `_apply_in_place()`:** `Patch._apply_in_place()` writes to a temporary file and then overwrites
  `source` via `copy_file_data(..., truncate=True)`, so an I/O error or interruption mid-copy leaves `source`
  corrupted.
  - *Mitigation:* CLI `patch apply` and MCP `patch_apply` always write to a new output file rather than patching in
    place.
- **Container input limitation in CLI patch commands:** `patch apply`/`check`/`create`/`convert` open inputs via
  `open_raw_input()`, which unpacks archive members but passes standalone compressed files on disk as raw bytes
  without decompressing (same as `patch auto apply` in [doc/designs/autopatch.md](autopatch.md)).
  - *Mitigation:* Decompress standalone compressed files first, or use softpatching (`rom convert` in
    [doc/designs/rom.md](rom.md) or `open_file(patches=...)` in [doc/designs/autopatch.md](autopatch.md)).
- **CLI `patch create`/`convert` late output failure and `patch apply` error handling:** `patch create` and `convert`
  open `new_output()` only after generation completes (failing late if the destination exists), and `patch apply`
  catches only `InvalidSource`/`ApplyFailed` (letting `OSError` or `InvalidPatch` bubble out).
  - *Mitigation:* Validating destination availability before generation and aligning `patch apply` error handling with
    `_patch_errors()` are tracked under Future Improvements.
- **Attached source mutation after verification:** `Patch._check_source()` caches passing `verify()` results for the
  lifetime of the `Patch` instance; mutating an attached source afterward violates this contract.
  - *Mitigation:* Documented on `Patch`, and frontends open sources read-only.

### Security Implications

- **Malicious or oversized patch files:** Crafted patches could trigger unbounded output expansion, high-cardinality
  record allocations, or oversized metadata reads.
  - *Mitigation:* `PatchLimits` (`limits.patch` in frontends, `DEFAULT_LIMITS` in core) bounds patch loading, parsing,
    and application.
- **Unbounded memory in generation/conversion and `read_patch_data()`:** `CreatablePatch.generate()` and `convert()`
  return a single in-memory `bytes` object and do not accept `PatchLimits`, and `patch/util.py:read_patch_data()`
  reads an entire file into RAM without checking `max_patch_size`. In MCP, `patch_create` and `patch_convert` also run
  in-process.
  - *Mitigation:* Available host RAM must accommodate full generated patch sizes; MCP inline Base64 responses are
    capped by `mcp.max-cat-size`, and server-local `file_path`/`output_path` access is gated by `mcp.local-files` (see
    [doc/designs/mcp-base.md](mcp-base.md)). Streaming generation and bounded detection reads are tracked under Future
    Improvements.

### Scalability Limits

- **Double buffering on `Patch._read()` for non-overlay formats:** Non-overlay formats (`bps`, `bsdiff`, `vcdiff`,
  `xdelta1`) apply the entire patch into an internal `SpooledCompressedTempFile` on first read (or `populate()`).
  - *Mitigation:* Overlay formats (`aps`, `ips`, `ppf`, `rup`, `ups`) serve random-access reads directly via
    `RecordOverlay`, and `SpooledCompressedTempFile` compresses spilled data on disk.
- **`with_source()` copy/re-parse cost and decoded storage growth:** `with_source()` copies all patch bytes into a new
  `SpooledCompressedTempFile` and re-runs `_parse()` (including eager SHA-256 `Payload` hashing), which CLI `patch
  apply` also triggers when `patch.size is None` solely to read the target size. Formats like `bsdiff` append decoded
  streams into `self.storage`, allowing storage to reach `max_patch_size + max_decoded_size` (`2 GiB` default).
  - *Mitigation:* `PatchLimits` bounds load work per patch, and `Payload` streams in 64 KiB chunks without retaining
    full byte buffers in RAM.

## Future Improvements

- **Streaming `CreatablePatch.generate()` / `convert()` with `PatchLimits`:** Stream generated patch bytes to an
  output sink and enforce resource budgets during generation/conversion rather than returning an unbounded in-memory
  `bytes` object.
- **Container-aware input opening and CLI hardening:** Decompress standalone compressed files in `open_raw_input()`,
  validate output availability before generation in CLI `patch create`/`convert`, align `patch apply` error handling,
  and acquire `stream_lock()` when constructing `Patch` from a `FileObjectInfo`.
- **Bounded `read_patch_data()` detection helper:** Enforce `max_patch_size` and `stream_lock()` in
  `read_patch_data()` during format detection.

## Additional Resources

- Patch format documentation: `doc/formats/patch/` (see [doc/formats/README.md](../formats/README.md))
- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Automatic softpatching design: [doc/designs/autopatch.md](autopatch.md)
- Container infrastructure design: [doc/designs/container.md](container.md)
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

#### 1. Core Patch Base Classes, Limits, and Utilities

- **`packages/frit-core/frit/core/file/patch/base.py`**: Implements `PatchLimits`, `DEFAULT_LIMITS`, `check_limit()`,
  `GenerateProgress`, `observe_generation()`, `generation_observer()`, `report_generated()`, `read_at()`, `Payload`,
  `Reader`, `GenerateFlag`, `_PatchMeta`, `_Snapshot`, `PatchFormat`, `Patch`, and `CreatablePatch`.
- **`packages/frit-core/frit/core/file/patch/exceptions.py`**: Implements `PatchError`, `InvalidPatch`,
  `UnreadablePatch`, `InvalidSource`, `InvalidTarget`, and `ApplyFailed`.
- **`packages/frit-core/frit/core/file/patch/util.py`**: Implements `OverlayRecord`, `RecordOverlay`,
  `PatchReadBuffer`, `read_padded()`, `diff_runs()`, `range_overlap()`, `read_patch_data()`, `match_patch_crc()`,
  `combine_match()`, `patch_stream()`, `file_crc32()`, `read_at_most()`, `match_length()`, and block-size constants
  (`CRC32_BLOCK_SIZE`, `DIFF_BLOCK_SIZE`, `APPLY_BLOCK_SIZE`).
- **`packages/frit-core/frit/core/file/patch/__init__.py`**: Implements `load_patch()` and registers the 10 lazy
  `PluginKind.PATCH` plugins into `PATCH_REGISTRY`. (Autopatching functions live here and are covered in
  [doc/designs/autopatch.md](autopatch.md).)

#### 2. Built-In Patch Plugins

- **`packages/frit-core/frit/core/file/patch/aps.py`, `bps.py`, `bsdiff.py`, `ips.py`, `pmsr.py`, `ppf.py`, `rup.py`,
  `ups.py`, `vcdiff.py`, `xdelta1.py`**: Implement the 10 built-in patch format plugins registered in `PATCH_REGISTRY`.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/patch/__init__.py`, `format.py`, `info.py`, `check.py`, `apply.py`,
  `create.py`, `util.py`**: Implement `frit patch format list|info|detect`, `info`, `check`, `apply`, `create`,
  `convert`, `get_patch()`, `get_creatable_patch()`, `parse_generate_flags()`, `CountingOutput`, and
  `write_progress()`. (`auto.py` is covered in [doc/designs/autopatch.md](autopatch.md).)
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/patch.py`** *(plus `_worker.py` and `_io.py` from
  [doc/designs/mcp-base.md](mcp-base.md))*: Implements `patch_format_list`, `patch_format_info`,
  `patch_format_detect`, `patch_info`, `patch_check`, `patch_apply`, `patch_create`, and `patch_convert`.
  (`patch_auto_list` and `patch_auto_apply` also live here and are covered in [doc/designs/autopatch.md](autopatch.md).)

#### 4. Documentation and Test Suite Coverage

- **`doc/formats/patch/`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`**: Patch format and user documentation.
- **`tests/core/file/patch/`**: Tests `base.py` (`test_base.py`), `util.py` (`test_util.py`), `__init__.py`
  (`test___init__.py`), and all 10 built-in patch format plugins (`test_aps.py`, `test_bps.py`, `test_bsdiff.py`,
  `test_ips.py`, `test_pmsr.py`, `test_ppf.py`, `test_rup.py`, `test_rup_rom.py`, `test_ups.py`, `test_vcdiff.py`,
  `test_vcdiff_secondary.py`, `test_xdelta1.py`).
- **`tests/frontend/cli/patch/test_format.py`, `test_info.py`, `test_check.py`, `test_apply.py`, `test_create.py`,
  `test_util.py`**: Test CLI patch format, info, check, apply, create, convert, and utility helpers.
- **`tests/frontend/mcp/test_tools.py`, `test_workflows.py`, and `tools/test_coverage_gaps.py`**: Test MCP patch
  detection, inspection, checking, application, creation, and conversion tools.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` MUST run last so
all modified files are checked):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting patch infrastructure, commands, or tools, run the targeted test suite alongside
static analysis:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/file/patch/ \
  tests/frontend/cli/patch/ \
  tests/frontend/mcp/test_tools.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_coverage_gaps.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
