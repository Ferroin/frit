# FRIT Patch Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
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
- **Detection-Only Format (`PatchFormat`):** Base class (`META.read = False`) for patch formats that FRIT can identify
  during format detection (such as `pmsr`) but cannot parse or apply; constructing one raises `UnreadablePatch`.
- **Generate Flag (`GenerateFlag`):** A typed creation/conversion flag (`bool` or `int`) declared on
  `CreatablePatch.META.generate_flags` and validated via `check_flags()`.
- **Patch (`Patch`):** Abstract base class (`META.read = True`) for readable patch formats. Copies patch bytes into
  owned spooled storage, validates structure, verifies source files, applies patches, and presents a read-only
  file-like view over an attached source.
- **Patch Limits (`PatchLimits`):** Resource-budget dataclass (`DEFAULT_LIMITS` in core, `limits.patch` in
  `frit-config`) capping patch size (`1 GiB`), decoded payload (`1 GiB`), output size (`8 GiB`), ROM normalization
  input (`64 MiB`), record count (`1,000,000`), and metadata field size (`1 MiB`).
- **Payload (`Payload`):** Immutable reference to a byte slice in a `Patch`'s spooled storage, compared by size and
  SHA-256 digest and streamed in 64 KiB chunks.
- **Snapshot (`_Snapshot`):** Internal descriptor of a `Patch`'s stored copy used by `with_source()` to construct a
  new `Patch` attached to a source stream without re-reading the original file on disk.

## The Problem

ROM hacks, fan translations, and bug fixes are distributed in numerous binary patch formats (`IPS`, `BPS`, `UPS`,
`VCDIFF`/`xdelta3`, `xdelta1`, `BSDiff`, `PPF`, `RUP`/`NINJA`, `APS`, and detection-only formats like `PMSR`).
Handling patches across softpatching, hardpatching, creation, and conversion requires solving four problems:

1. **Decoupled patch lifetime and source views:** Callers need to inspect patch metadata without a source file, attach
   the same parsed patch to a source stream (`with_source()`), verify source compatibility (`verify()`), and read or
   apply patched output without keeping the original patch file descriptor open.
2. **Defense against malicious or malformed patches:** Untrusted patch files can claim multi-gigabyte outputs, millions
   of RLE/delta records, or huge compressed payloads, requiring strict, configurable resource budgets (`PatchLimits`).
3. **Format-agnostic patch conversion:** Converting a patch from format A to format B (using the original ROM) should
   work automatically for any readable source format and any creatable target format without $O(N^2)$ pairwise
   converters.
4. **Consistent CLI and MCP UX with progress reporting:** Large patch applications and creations (such as optical disc
   VCDIFF patches) need accurate progress reporting, atomic output creation, and parity across CLI flags and MCP tool
   parameters.

## Goals

- **Three-tier patch hierarchy:** Separate detection-only (`PatchFormat`), readable/applicable (`Patch`), and creatable
  (`CreatablePatch`) formats with consistent metadata (`supports_reading`, `supports_creation`, `generate_flags`).
- **Owned storage and bounded resources:** Copy patch bytes into owned `SpooledCompressedTempFile` storage on load and
  enforce all 6 `PatchLimits` budgets.
- **File-like patched views and generic conversion:** Let any `Patch` attached to a source act as a read-only binary
  stream so `CreatablePatch.convert()` converts from any readable format by default.
- **10 lazy built-in patch plugins:** Provide detection, reading, and/or creation across `aps`, `bps`, `bsdiff`, `ips`,
  `pmsr`, `ppf`, `rup`, `ups`, `vcdiff`, and `xdelta1` via `PATCH_REGISTRY`.
- **Safe CLI and MCP patch workflows:** Expose format queries, inspection, verification, application, creation, and
  conversion without overwriting existing outputs and with progress reporting on the CLI.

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
  `0` on CLI success or `ExitStatus.PATCH_FAILED` on mismatch; returning `{'result': true|false}` in MCP).

### CUJ 2: Applying a Patch to Produce a Hardpatched File (CLI and MCP)

- **Given:** A source file `game.sfc` and a compatible patch `fix.bps`.
- **When:** The user runs `frit patch apply game.sfc fix.bps patched.sfc` or an MCP client calls `patch_apply`.
- **Then:** FRIT verifies source compatibility, applies the patch while displaying output-byte progress on a terminal
  stderr (CLI), writes `patched.sfc` atomically without overwriting existing files (or returns Base64 up to
  `mcp.max-cat-size` / writes `output_path` in MCP), and exits with `ExitStatus.INVALID_SOURCE` or `PATCH_FAILED` on
  CLI errors.

### CUJ 3: Creating a Patch with Format Flags (CLI and MCP)

- **Given:** An original file `orig.bin`, a modified file `mod.bin`, and a creatable format such as `bps`, `ips`, or
  `xdelta3` (alias for `vcdiff`).
- **When:** The user runs `frit patch create xdelta3 orig.bin mod.bin out/` or an MCP client calls `patch_create`.
- **Then:** Choosing the `xdelta3` alias automatically defaults the `vcdiff` format's `xdelta3` boolean flag to
  `true` unless overridden; FRIT generates the patch (reporting target-offset progress on CLI), and writes it to
  `out/orig.vcdiff` (using `orig` stem + preferred extension when `PATCHFILE` is a directory on CLI) without
  overwriting existing files.

### CUJ 4: Converting a Patch Between Formats (CLI and MCP)

- **Given:** An original file `orig.bin` and an existing readable patch `fix.ips`.
- **When:** The user runs `frit patch convert bps orig.bin fix.ips fix.bps` or an MCP client calls `patch_convert`.
- **Then:** FRIT attaches `orig.bin` to `fix.ips` via `with_source()`, materializes the patched view first (with a
  progress bar on CLI) if `requires_application` is true, invokes `BPSPatch.convert()`, and writes `fix.bps`
  atomically.

## Technical Plan (Architecture)

The patch subsystem is structured into three layers: the core `PatchFormat`/`Patch`/`CreatablePatch` hierarchy and
`PatchLimits` in `frit.core.file.patch.base`, the 10 lazy built-in format plugins in `frit.core.file.patch`, and
parallel CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit patch`)                |    | MCP (`patch_*`)                    |
| format, info, check, apply,       |    | patch_format_*, info, check,       |
| create, convert (+ autopatch.md)  |    | apply, create, convert (+ auto)    |
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.patch (load_patch, REGISTRY, 10 lazy plugins)   |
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

### Patch Class Hierarchy, Storage, and Resource Limits

- **Three-tier hierarchy (`frit.core.file.patch.base`):**
  - `PatchFormat`: detection-only base (`META.read = False`, `META.create = False`). Its default `_match_format()`
    matches declared extensions case-insensitively, including numbered softpatch slot extensions (`.ext1`–`.ext9`),
    returning `NO_MATCH` when `ignore_extensions=True`. Attempting to instantiate one raises `UnreadablePatch`.
  - `Patch(PatchFormat, ObjectInfo, ROFileBase)`: readable base (`META.read = True`). On construction, it copies the
    patch stream into owned `SpooledCompressedTempFile` storage (protected by a per-storage `RLock` for `read_at()`)
    while checking `max_patch_size`, then calls `_parse()` and `_attach()`. It never retains or closes the caller's
    input stream and restores `FileObjectInfo.file` position after copying. Subclasses implement content-based `__eq__`
    and `__hash__` independent of the attached source.
  - `CreatablePatch(Patch)`: adds `META.create = True`, declarative `GenerateFlag` validation (`check_flags()`),
    abstract `generate(source, target, flags) -> bytes`, and `convert(patch, flags) -> bytes`.
- **Source attachment, verification, and application:**
  - `with_source(source)` creates a new `Patch` instance from a `_Snapshot` of the stored patch data with the same
    `PatchLimits`, avoiding re-reading the original file.
  - `verify(file=None)` validates a source stream against embedded size/checksum constraints. When reading through the
    file-like API (`read()`/`seek()`), `_check_source()` runs `verify()` once and caches only a passing result.
  - `apply(source, target=None)` delegates to `_apply(source, target)` for two-stream application or
    `_apply_in_place(source)` (defaulting to a `SpooledCompressedTempFile` + bounded copy/truncate) for in-place
    updates.
  - Default `Patch._read()` materializes patched output lazily into an internal `SpooledCompressedTempFile`. Callers
    can inspect `requires_application` and call `populate(wrap=...)` ahead of time to observe progress during patch
    conversion.
  - `CreatablePatch.convert()` defaults to calling `cls.generate(patch.source, patch, flags)`, treating the attached
    `Patch` as the target stream, while subclasses may override it for direct format-to-format conversion.
- **Resource budgets (`PatchLimits`):** Enforced via `check_limit()` (raising `InvalidPatch`) with `DEFAULT_LIMITS`:
  `max_patch_size` (`1 GiB`), `max_decoded_size` (`1 GiB`), `max_output_size` (`8 GiB`), `max_normalization_size`
  (`64 MiB`), `max_records` (`1,000,000`), and `max_metadata_size` (`1 MiB`). Each budget may be disabled with `None`
  and configured via `limits.patch` in [doc/designs/config.md](config.md).
- **Parser helpers:** `Payload` (immutable region compared by size + SHA-256 digest, streamed in 64 KiB chunks),
  `Reader` (bounded parser over snapshot storage), and `RecordOverlay` / `PatchReadBuffer` (`patch/util.py`).
- **Generation progress:** `observe_generation()`, `generation_observer()`, and `report_generated()` use a `ContextVar`
  callback reporting target offsets (observers track the furthest offset seen).

### Built-In Patch Plugins and `load_patch()`

`frit.core.file.patch` registers 10 lazy `PluginKind.PATCH` modules into `PATCH_REGISTRY` (see
[doc/designs/plugin-api.md](plugin-api.md)):

| Capability | Built-In Modules / Formats |
| --- | --- |
| Detection-only (`PatchFormat`) | `pmsr` (Paper Mario Star Rod `.mod`) |
| Read & apply (`Patch`) | `bsdiff`, `ppf` (`ppf-1`, `ppf-2`), `rup` (`ninja2`), `xdelta1` (`xdelta`) |
| Read, apply, & create (`CreatablePatch`) | `aps` (`aps-gba`, `aps-n64`), `bps`, `ips`, `ppf` (`ppf-3`), `ups`, `vcdiff` (`xdelta3`) |

`load_patch(path, cls, *, limits=DEFAULT_LIMITS)` resolves `CompoundFormat` entries (such as `ppf`) via
`select_format()` (translating `InvalidFormat` to `InvalidPatch`), rejects detection-only formats with
`UnreadablePatch`, and instantiates the concrete `Patch` with `limits`.

### CLI and MCP Surfaces

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit patch format list` | `patch_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit patch format info` | `patch_format_info` | Reports `supports_reading`, `supports_creation`, `generate_flags` |
| Detect format | `frit patch format detect` | `patch_format_detect` | Both support all-matches & ignore-extensions; CLI adds `--quiet` |
| Inspect patch | `frit patch info` | `patch_info` | Emits `serializable_info`; CLI prompts on format ties |
| Check source | `frit patch check` | `patch_check` | CLI exits `SUCCESS`/`PATCH_FAILED`; MCP returns `{'result': bool}` |
| Apply patch | `frit patch apply` | `patch_apply` | CLI uses `open_raw_input()` + `CountingOutput` progress + `new_output()` |
| Create patch | `frit patch create` | `patch_create` | Format `--flag`/`flags`; alias-matching bool flag defaults to `true` |
| Convert patch | `frit patch convert` | `patch_convert` | Attaches source via `with_source()`; CLI adds two-stage progress bars |

- **Alias-driven flag defaults:** In both CLI `parse_generate_flags()` and MCP `generate_flags()`, selecting a format
  alias matching one of its declared boolean flags (such as `xdelta3` for `vcdiff`) defaults that flag to `True` unless
  set explicitly.
- **Directory output naming (CLI only):** When `PATCHFILE` in `patch create` or `OUTPUTFILE` in `patch convert` is an
  existing directory, CLI derives the filename from the input ROM stem (for `create`, matching automatic softpatching
  conventions) or source patch stem (for `convert`) plus `REGISTRY.output_extension(cls)`.

## Alternatives Considered

### Alternative A: Reading Patch Files Lazily From Disk Instead of Copying Into Owned Storage

Keeping the original patch file descriptor open and parsing records on demand instead of copying patch bytes into
`Patch._storage` (`SpooledCompressedTempFile`).

- **Pros:** Lower initial load time and memory for large patches.
- **Cons:** Couples `Patch` lifetime to caller/archive streams, risks mid-read mutation if the file changes on disk,
  and complicates `with_source()` cloning from compressed/archive-member patches.
- **Reason for Rejection:** Copying into owned spooled storage up front enforces `max_patch_size` once, decouples
  patch instances from external file handles, and makes `with_source()` self-contained.

### Alternative B: Pairwise Format-to-Format Patch Converters

Implementing explicit converters for each `(source_format, target_format)` pair instead of using `Patch`'s file-like
view over an attached source as input to `CreatablePatch.generate()`.

- **Pros:** Could preserve format-specific metadata or avoid applying the source patch in full.
- **Cons:** Requires $O(N^2)$ converter implementations as patch formats grow.
- **Reason for Rejection:** Treating an attached `Patch` as the target stream gives universal conversion across all
  readable-to-creatable pairs while still allowing subclasses to override `convert()` where optimizations apply.

### Alternative C: Omitting Detection-Only Formats From `PATCH_REGISTRY`

Only registering formats that FRIT can parse and apply instead of defining `PatchFormat` (`META.read = False`).

- **Pros:** Every registered patch format would be guaranteed loadable.
- **Cons:** Users inspecting unknown files (such as `.mod` Star Rod patches) would get "unrecognized format" instead of
  a clear identification that the format is known but detection-only.
- **Reason for Rejection:** `PatchFormat` enables accurate detection and metadata reporting while cleanly rejecting
  load/apply attempts via `UnreadablePatch`.

## Non-Functional Requirements

- **Non-destructive reads and checks:** `patch format`, `patch info`, and `patch check` MUST NOT modify input files or
  patch files.
- **Non-overwriting CLI/MCP outputs:** `patch apply`, `patch create`, and `patch convert` (CLI and MCP) MUST NOT
  overwrite existing output files.
- **Enforced patch resource limits:** Loading and parsing any `Patch` MUST enforce `PatchLimits.max_patch_size` on
  owned storage copy, and format implementations MUST enforce the remaining applicable `PatchLimits` budgets.
- **Detached patch storage:** Constructing a `Patch` from a `Path` or `FileObjectInfo` MUST NOT leave the input path
  open or alter the read position of a `FileObjectInfo` stream after construction.
- **Detection-only isolation:** Attempting to load a `PatchFormat` with `META.read = False` MUST raise
  `UnreadablePatch` (and exit with `ExitStatus.INVALID_FORMAT` on the CLI).

## Risks & Mitigations

### Failure Modes and Concurrency

- **Container input limitation in CLI `patch apply`/`check`/`create`/`convert`:** These commands open `INPUTFILE` (and
  `OUTPUTFILE` in `create`) via `open_raw_input()`, which unpacks archive members but passes standalone compressed
  files on disk as raw bytes without decompressing (same behavior as `patch auto apply` in
  [doc/designs/autopatch.md](autopatch.md)).
  - *Mitigation:* Decompress standalone compressed files before running CLI hardpatching commands, or use softpatching
    (`rom convert` / `open_file(patches=...)`) for container-aware patching.
- **In-memory return of generated patch bytes:** `CreatablePatch.generate()` and `convert()` return a single `bytes`
  object rather than writing to a stream, so creating very large patches (hundreds of megabytes) holds the full output
  in RAM before writing.
  - *Mitigation:* Patch outputs are typically much smaller than ROM images; streaming generation is tracked under
    Future Improvements.
- **Attached source mutation after verification:** `Patch._check_source()` caches successful `verify()` results for the
  lifetime of the `Patch` instance; mutating an attached source stream afterward violates this assumption.
  - *Mitigation:* Documented as a contract requirement on `Patch`, and frontends open sources read-only.
- **CLI vs. MCP multi-format tie handling:** CLI `get_patch()` prompts interactively when multiple patch formats tie
  (failing in non-interactive shells without `--format`), whereas MCP raises `ToolError`.
  - *Mitigation:* Callers can pass `--format` / `--source-format` / `format` or `--exclude-patch-formats`.

### Security Implications

- **Malicious or oversized patch files:** Crafted patches could trigger huge output expansion, excessive record
  allocations, or huge metadata reads.
  - *Mitigation:* `PatchLimits` (`limits.patch` in frontends, `DEFAULT_LIMITS` in core) bounds patch size, decoded
    size, output size, normalization size, record count, and metadata field size.
- **Unbounded Base64 responses or unauthorized local writes in MCP:** `patch_apply`, `patch_create`, and
  `patch_convert` produce binary outputs.
  - *Mitigation:* Inline Base64 output is capped by `mcp.max-cat-size`, and server-local `file_path`/`output_path`
    access is gated by `mcp.local-files` (see [doc/designs/mcp-base.md](mcp-base.md)).

### Scalability Limits

- **Double buffering on `Patch._read()` for non-overlay formats:** Formats using the default `Patch._read()` apply the
  entire patch into an internal `SpooledCompressedTempFile` on first read (or `populate()`).
  - *Mitigation:* Overlay-capable formats implement random-access `_read()` via `RecordOverlay`, and
    `SpooledCompressedTempFile` compresses spilled data on disk.
- **64 KiB chunked storage copies and SHA-256 `Payload` digests:** Copying large patches into `_storage` and hashing
  `Payload` regions runs sequentially on load.
  - *Mitigation:* `max_patch_size` (`1 GiB` default) bounds load work, and `Payload` streams in 64 KiB chunks without
    materializing full byte buffers unless requested.

## Future Improvements

- **Streaming `CreatablePatch.generate()` / `convert()`:** Support writing generated patch bytes to an output stream
  rather than materializing a single `bytes` object in memory for very large delta patches.
- **Container-aware input opening for CLI patch commands:** Align `open_raw_input()` with container decompression so
  CLI `patch apply`/`check`/`create`/`convert` handle standalone compressed files consistently with archive members.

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
to files under `doc/` are covered by `REUSE.toml` (`CC-BY-SA-4.0`, `Copyright (c) 2026 Austin S. Hemmelgarn`).

### Existing Implementation Inventory

#### 1. Core Patch Base Classes, Limits, and Utilities

- **`packages/frit-core/frit/core/file/patch/base.py`**: Implements `PatchLimits`, `DEFAULT_LIMITS`, `check_limit()`,
  `observe_generation()`, `generation_observer()`, `report_generated()`, `Payload`, `Reader`, `GenerateFlag`,
  `_PatchMeta`, `_Snapshot`, `PatchFormat`, `Patch`, and `CreatablePatch`.
- **`packages/frit-core/frit/core/file/patch/exceptions.py`**: Implements `PatchError`, `InvalidPatch`,
  `UnreadablePatch`, `InvalidSource`, `InvalidTarget`, and `ApplyFailed`.
- **`packages/frit-core/frit/core/file/patch/util.py`**: Implements `OverlayRecord`, `RecordOverlay`, and
  `PatchReadBuffer`.
- **`packages/frit-core/frit/core/file/patch/__init__.py`**: Implements `load_patch()` and registers the 10 lazy
  `PluginKind.PATCH` plugins (`aps`, `bps`, `bsdiff`, `ips`, `pmsr`, `ppf`, `rup`, `ups`, `vcdiff`, `xdelta1`) into
  `PATCH_REGISTRY`. (Autopatching functions live here and are covered in [doc/designs/autopatch.md](autopatch.md).)

#### 2. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/patch/__init__.py`, `format.py`, `info.py`, `check.py`, `apply.py`,
  `create.py`, `util.py`**: Implement `frit patch format list|info|detect`, `info`, `check`, `apply`, `create`,
  `convert`, `get_patch()`, `get_creatable_patch()`, `parse_generate_flags()`, `CountingOutput`, and
  `write_progress()`. (`auto.py` is covered in [doc/designs/autopatch.md](autopatch.md).)
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/patch.py`** *(plus `_worker.py` and `_io.py` from
  [doc/designs/mcp-base.md](mcp-base.md))*: Implements `patch_format_list`, `patch_format_info`,
  `patch_format_detect`, `patch_info`, `patch_check`, `patch_apply`, `patch_create`, and `patch_convert`.

#### 3. Documentation and Test Suite Coverage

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

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` must run last):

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
