# FRIT Container Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's container infrastructure—virtual filesystem node resolution (`frit.core.file.node`),
expansion limits (`frit.core.file.expansion`), stream adapters, built-in archive and compressed-file plugins
(`frit.core.file.container`), container verification (`frit.core.verify.verify_container`), and the container CLI
commands (`frit container format`, `info`, `verify`, `create`, `convert`) and MCP tools (`container_format_*`,
`container_info`, `container_verify`, `container_create`, `container_convert`).

Container browsing, extraction, and host mounting (`ls`, `stat`, `cat`, `cp`, `mount`) are covered in
[doc/designs/fs-cmds.md](fs-cmds.md). Plugin registration and `CONTAINER_REGISTRY` loading are covered in
[doc/designs/plugin-api.md](plugin-api.md). Shared CLI/MCP/config frameworks, ROM-specific disc containers (such as CHD
and RVZ), and automatic softpatching are covered in [doc/designs/cli-base.md](cli-base.md),
[doc/designs/mcp-base.md](mcp-base.md), [doc/designs/config.md](config.md), [doc/designs/rom.md](rom.md), and
[doc/designs/autopatch.md](autopatch.md). Per-format container specifications live under `doc/formats/container/`.

## Glossary

- **Archive (`Archive`):** A multi-entry container format (such as ZIP, 7z, tar, RAR, LHA, ARJ, CAB, or XAR) whose
  members are addressed as virtual child paths beneath the archive path (`ArchiveMemberFile`,
  `ArchiveMemberDirectory`).
- **Compressed File (`CompressedFile`):** A single-stream compressed container format (such as gzip, bzip2, xz, or
  zstd) presenting one decompressed payload stream.
- **Container (`Container`):** Base class in `frit.core.file.node` for both `Archive` and `CompressedFile` formats
  registered in `CONTAINER_REGISTRY`.
- **Create Flag (`CreateFlag`):** A declarative, typed creation option (`bool`, `int`, or `str`) advertised in a
  writable container format's metadata (`META.create_flags`) and validated via `check_flags()`.
- **Expansion Limit (`limits.max-expanded-size`):** Process-wide byte cap (default `16 GiB`, `DEFAULT_MAX_EXPANDED_SIZE`)
  enforced by `LimitedExpansionReader` and `LimitedExpansionWriter` to prevent decompression bombs.
- **Node (`Node`):** Virtual filesystem abstraction in `frit.core.file.node` unifying host files (`File`), directories
  (`Directory`), containers (`Archive`, `CompressedFile`), and archive members (`ArchiveMemberFile`,
  `ArchiveMemberDirectory`).
- **SFX Archive (`SFXArchive`):** A self-extracting archive embedded after a PE, MZ, ELF, or Mach-O executable stub,
  accessed via `OffsetFile`.
- **TorrentZip:** Deterministic ZIP serialization format (implemented by `TorrentZipWriter`) producing reproducible
  byte-identical ZIP archives for ROM set distribution.

## The Problem

ROMs, patches, and DAT files are routinely distributed inside compressed files (`gzip`, `bzip2`, `xz`, `zstd`) or
archives (`zip`, `7z`, `tar`, `rar`, `lha`, `arj`, `cab`, `xar`), including self-extracting (SFX) and multi-volume
archives. Supporting containers transparently across FRIT requires solving four core problems:

1. **Transparent virtual path resolution:** Core ROM, patch, and DAT loaders should open regular files, compressed
   files, and archive members through a unified `Node` abstraction without duplicating container-detection logic.
2. **Protection against decompression bombs and corrupt streams:** Untrusted or damaged archives can expand far beyond
   their compressed size or fail mid-stream, requiring enforced expansion limits and structured verification.
3. **Random access over forward-only decoders:** Many ROM parsers seek freely across streams, whereas compression
   codecs (`gzip`, `bzip2`, `xz`, `zstd`, solid archives) are natively sequential or slow to seek.
4. **Safe, configurable container creation and conversion:** Users and MCP clients need to create and transcode
   containers (including deterministic TorrentZip and format-specific flags) without overwriting existing files or
   leaving partial outputs on error.

## Goals

- **Unified `Node` resolution and caching:** Resolve host files, directories, containers, and archive members through
  `get_node()`, with deterministic tie-breaking and fingerprint-validated caching.
- **Bounded decompression:** Enforce `limits.max-expanded-size` across decoders via `LimitedExpansionReader`,
  `LimitedExpansionWriter`, and `open_zip_entry()`.
- **Broad read coverage with targeted writable formats:** Provide 12 lazy built-in container plugins (`arj`, `bzip2`,
  `cab`, `gzip`, `lha`, `rar`, `seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`), including SFX and multi-volume support,
  with creation/conversion on `bzip2`, `gzip`, `xz`, `zstd`, `zip`, and `seven_zip`.
- **Structured container verification:** Verify container structure, archive metadata, and stored checksums (or full
  payload decompression) via `verify_container()` across CLI and MCP.
- **Atomic, non-overwriting creation and conversion:** Stage new containers in a temporary directory and publish only
  on success, exposing format-specific `CreateFlag` options and progress reporting.

## Non-Goals

- **Container browsing, extraction, and mounting (`ls`, `stat`, `cat`, `cp`, `mount`):** Covered by
  [doc/designs/fs-cmds.md](fs-cmds.md).
- **ROM-specific disc containers (CHD, RVZ, ISZ, ECM):** Modeled as `OpticalROM` formats in
  [doc/designs/rom.md](rom.md), not `CONTAINER_REGISTRY` containers.
- **Plugin discovery and loading mechanics:** Covered by [doc/designs/plugin-api.md](plugin-api.md).
- **In-place archive modification:** FRIT creates new containers or converts existing ones; it never mutates containers
  in place.

## Open Questions

None. This document captures the existing implementation of FRIT's container infrastructure, CLI commands, and MCP tools.

## Critical User Journeys (CUJs)

### CUJ 1: Detecting and Inspecting a Container (CLI and MCP)

- **Given:** A container file `pack.7z` or `game.nes.zst`.
- **When:** The user runs `frit container format detect pack.7z` or `frit container info pack.7z`, or an MCP client
  calls `container_format_detect` / `container_info`.
- **Then:** FRIT reports matching format IDs and confidence levels (or format metadata and member/compression details
  for `info`), respecting `--exclude-container-formats` / `exclude_container_formats`.

### CUJ 2: Verifying Container Integrity (CLI and MCP)

- **Given:** A potentially damaged archive `pack.zip` or compressed file `game.nes.gz`.
- **When:** The user runs `frit container verify pack.zip` or an MCP client calls `container_verify`.
- **Then:** FRIT loads the container without aborting on structural errors (`check_structure=False` on CLI), runs
  `verify_container()` to check structure, archive metadata, and per-member checksums/payloads, emits a structured
  `Verification` report, and exits with `ExitStatus.BAD_CONTAINER` on the CLI if any check fails.

### CUJ 3: Creating a Container with Format Flags (CLI and MCP)

- **Given:** A local file or directory `romdir/` (or a Base64 file submission in MCP) and a writable format such as
  `zip` or `zstd`.
- **When:** The user runs `frit container create --flag torrentzip zip romdir/ out/` or an MCP client calls
  `container_create`.
- **Then:** FRIT validates `CreateFlag` options against `cls.check_flags()`, rejects directory inputs for non-archive
  formats, stages the new container in a temporary location with progress updates, and publishes it without overwriting
  existing outputs (or returns Base64 in MCP).

### CUJ 4: Converting Between Container Formats (CLI and MCP)

- **Given:** An existing container `pack.7z` (or single-file archive `game.zip`) and a writable target format (`zip`,
  `zstd`, etc.).
- **When:** The user runs `frit container convert pack.7z zip out/` or an MCP client calls `container_convert`.
- **Then:** FRIT rejects multi-file archives when converting to a compressed-file format, transcodes member data
  through `source.convert(cls, target, flags)`, derives the output name when `OUTPUTFILE` is a directory on the CLI,
  and publishes the completed container atomically.

## Technical Plan (Architecture)

Container support is organized into four layers: the `Node` and `WritableContainer` model in `frit.core.file.node`,
expansion limits and stream adapters in `frit.core.file`, built-in container plugins in `frit.core.file.container`,
and parallel CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit container`)            |    | MCP (`container_*`)                |
| format, info, verify, create,     |    | container_format_*, info, verify,  |
| convert  (+ fs-cmds.md commands)  |    | create, convert (+ fs-cmds.md)     |
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.node & frit.core.verify                         |
      | - Node / File / Directory / Container / Archive / Compressed   |
      | - WritableContainer / WritableArchive / WritableCompressedFile |
      | - get_node() (cached, dependency-tracked) & verify_container() |
      +-------------------------------+--------------------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.expansion & stream adapters                     |
      | - LimitedExpansionReader / LimitedExpansionWriter (16 GiB def) |
      | - SpooledSequentialFile, ChunkedFile, SpooledCompressedTempFile|
      +-------------------------------+--------------------------------+
                                      |
                                      v
      +----------------------------------------------------------------+
      | frit.core.file.container (12 lazy plugins -> CONTAINER_REGISTRY|
      |   + _sfx, _volumes, _torrentzip, _seven_zip native helpers)    |
      +----------------------------------------------------------------+
```

### Virtual Node Hierarchy and `get_node()` Resolution

`frit.core.file.node` models all filesystem and container paths uniformly:

- **Read hierarchy:** `Node` branches into `DirectoryBase` (`Directory`, `ArchiveMemberDirectory`), `FileBase` (`File`,
  `ArchiveMemberFile`), and `Container` (`CompressedFile`, `Archive`).
- **Write mixins:** `WritableContainer` (specialized by `WritableCompressedFile` and `WritableArchive`) declares
  `CreateFlag` metadata, `check_flags()`, `create()`, and `convert()`. `observe_creation()` attaches a `ContextVar`
  progress callback to `_ObservedSource` streams during container generation.
- **`get_node()` resolution and caching:** Given a `Path` and `skip_container_formats`, `get_node()` resolves regular
  directories, detects containers on regular files via `CONTAINER_REGISTRY.detect_format()` (requiring
  `FormatMatch.PARTIAL_STRUCTURE_MATCH` or higher, breaking equal-priority ties by lexically first canonical ID for
  plugin-load-order independence), or resolves non-existent paths whose ancestor is an `Archive` into
  `ArchiveMemberFile` or `ArchiveMemberDirectory`. Results are cached in `_NODE_CACHE` keyed by
  `(path, skip_container_formats, get_max_expanded_size())` and validated on reuse via `path_fingerprint()` and
  `track_path_dependencies()`. Nodes created while `track_read_errors()` observed an error are not cached.

### Expansion Limits and Stream Adapters

- **Expansion bounds (`frit.core.file.expansion`):** `DEFAULT_MAX_EXPANDED_SIZE` (`16 GiB`, configured via
  `limits.max-expanded-size`) is enforced process-wide by `LimitedExpansionReader`, `LimitedExpansionWriter`,
  `open_shared_decoder()` (which opens files via `open_shared()` so Windows handles do not block rename/delete), and
  `open_zip_entry()` (which skips wrapping for `ZIP_STORED` entries and checks `entry.file_size` up front for
  compressed entries). Exceeding the cap raises `ExpansionLimitError`.
- **Stream adapters:** `SpooledSequentialFile` (`sequential.py`) wraps forward-only decoders to provide seekable reads
  backed by a spooled buffer; `ChunkedFile` (`chunked.py`) provides indexed block-cached random access;
  `SpooledCompressedTempFile` (`tempfile.py`) spools large intermediate streams to compressed temporary files.

### Built-In Container Plugins and Specialized Helpers

`frit.core.file.container` exposes 12 lazy `PluginKind.CONTAINER` plugins (`arj`, `bzip2`, `cab`, `gzip`, `lha`, `rar`,
`seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`) backed by Python stdlib, optional packages, or vendored native
extensions (`frit-native-7z`, `frit-native-lhasa`, `frit-native-zip`):

- **Writable formats (6):** `bzip2`, `gzip`, `xz`, and `zstd` (`WritableCompressedFile`), plus `zip` and `seven_zip`
  (`WritableArchive`).
- **Specialized archive helpers:** `_sfx.py` (`SFXArchive`, `OffsetFile`) detects PE, MZ, ELF, and Mach-O executable
  stubs and caches embedded archive offsets; `_volumes.py` (`numbered_paths()`, `VolumeFile`) concatenates numbered
  multi-volume archives; `_torrentzip.py` (`TorrentZipWriter`) writes deterministic TorrentZip archives and detects
  TorrentZip comments; `_seven_zip.py` (`NativeArchive`) adapts the vendored 7-Zip reader.

### Container Verification, CLI, and MCP Surfaces

- **Verification (`frit.core.verify.verify_container`, shared with `rom.md`):** Runs `container.check_structure()`,
  validates archive metadata/member listings, and checks `_verification_hashes()` per member (or compressed payload),
  falling back to draining the decompressed stream when a format records no digests.

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit container format list` | `container_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit container format info` | `container_format_info` | Includes `preferred_extension` and `create_flags` |
| Detect format | `frit container format detect` | `container_format_detect` | Both support all-matches & ignore-extensions; CLI adds `--quiet` |
| Inspect | `frit container info` | `container_info` | Emits `container.serializable_info`; CLI prompts on format ties |
| Verify | `frit container verify` | `container_verify` | CLI uses `check_structure=False`, exits `BAD_CONTAINER` on failure |
| Create | `frit container create` | `container_create` | Format `CreateFlag`s; dir input requires `Archive` format |
| Convert | `frit container convert` | `container_convert` | Compressed output requires single-file archive; atomic staging |

- **CLI staging and progress:** `container create` and `container convert` stage output in a sibling
  `TemporaryDirectory(prefix='.frit-')` and publish via `publish_new_output()`, reporting uncompressed byte progress
  through `observe_creation()`. When `OUTPUT` / `OUTPUTFILE` is an existing directory, the CLI derives the target
  filename from the source name (or single archive member name when converting an archive to a compressed file) plus
  the target format's preferred extension.

## Alternatives Considered

### Alternative A: Requiring Explicit Container Unpacking Before ROM/DAT Loading

Requiring users to extract archives and decompress files before running `rom info`, `dat match`, or `patch apply`
instead of resolving container paths transparently through `get_node()`.

- **Pros:** Eliminates virtual archive paths (`ArchivePath`), `_NODE_CACHE`, and seekable stream wrappers.
- **Cons:** Forces manual extraction workflows for zipped/7z/gzipped ROM libraries and breaks direct inspection of
  archive members.
- **Reason for Rejection:** Transparent `Node` resolution is foundational to FRIT's non-destructive inspection of
  compressed and archived ROM collections.

### Alternative B: Writing Created Containers Directly to the Final Output Path

Letting container writers write directly to `output` instead of staging in a sibling temporary directory and publishing
via `publish_new_output()`.

- **Pros:** Avoids temporary directory setup and atomic-rename logic.
- **Cons:** Interrupted or failed writes leave corrupt partial containers at the target path, and concurrent checks
  against existing outputs are weaker.
- **Reason for Rejection:** Staging in a sibling temporary directory ensures failed creation/conversion leaves no
  corrupt artifact at the destination.

### Alternative C: Relying Solely on Archive Header Sizes for Expansion Protection

Trusting container-recorded uncompressed sizes instead of wrapping decoders in `LimitedExpansionReader` /
`LimitedExpansionWriter`.

- **Pros:** Lower per-read wrapper overhead.
- **Cons:** Many formats (`gzip` mod-2^32 ISIZE, `bzip2`, `xz`, `zstd` without content size) either omit or can
  understate uncompressed sizes, allowing decompression bombs to bypass header checks.
- **Reason for Rejection:** Enforcing `limits.max-expanded-size` during streaming reads and writes bounds expansion
  even when recorded sizes are missing or spoofed.

## Non-Functional Requirements

- **Non-destructive reads and verification:** `container format`, `container info`, `container verify`, and `get_node()`
  MUST NOT modify input containers.
- **Non-overwriting creation and conversion:** `container create` and `container convert` (CLI and MCP) MUST NOT
  overwrite existing output files and MUST stage outputs before publishing.
- **Deterministic tie-breaking in `get_node()`:** When multiple container formats tie at the same priority and match
  level, `get_node()` MUST select the format with the lexically first canonical ID regardless of plugin load order.
- **Enforced expansion limits:** Decoders wrapped by `LimitedExpansionReader` / `LimitedExpansionWriter` MUST raise
  `ExpansionLimitError` when decoded bytes exceed `limits.max-expanded-size` (when configured).
- **Windows file-sharing compatibility:** Shared decoder openings (`open_shared_decoder()`) MUST use `open_shared()` so
  open container files do not prevent concurrent rename or deletion on Windows.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Process-global `_max_expanded_size` state:** `set_max_expanded_size()` mutates a lock-protected process-global
  variable (not a `ContextVar`), so concurrent callers in the same process share one limit.
  - *Mitigation:* Frontends configure `limits.max-expanded-size` once from `frit-config`, and `_NODE_CACHE` includes
    `get_max_expanded_size()` in its cache key.
- **Ambiguous container detection on CLI vs. `get_node()`:** `get_node()` breaks equal-priority ties by lexically first
  ID, whereas CLI `get_container()` prompts interactively on multi-format matches (which fails in non-interactive
  shells without `--format`).
  - *Mitigation:* Callers can pass `--format` / `format` or `--exclude-container-formats` to disambiguate.
- **Progress sizing overhead on unrecorded compressed sizes:** `_input_size()` in CLI `create`/`convert` measures
  uncompressed input sizes by decompressing streams whose format does not record size when progress bars are active.
  - *Mitigation:* Progress sizing runs only when `show_progress()` enables progress bars (can be disabled with
    `--no-progress`).

### Security Implications

- **Decompression bombs and spoofed header sizes:** Crafted archives or compressed streams could expand to terabytes.
  - *Mitigation:* `LimitedExpansionReader`, `LimitedExpansionWriter`, and `open_zip_entry()` enforce
    `limits.max-expanded-size` (default `16 GiB`) during streaming reads/writes.
- **Archive member path traversal and SFX stub spoofing:** Untrusted archives can contain `../` or absolute member
  paths, or disguised executable stubs.
  - *Mitigation:* `clean_member_path()` / `archive_member_path()` normalize member paths, extraction tools validate
    host names ([doc/designs/fs-cmds.md](fs-cmds.md)), and `SFXArchive` validates executable headers before scanning
    for archive signatures.
- **Unauthorized local file creation via MCP:** `container_create` and `container_convert` accept optional
  server-local `file_path` and `output_path` arguments.
  - *Mitigation:* Local paths are gated by `mcp.local-files` and `ToolOutputs.file()` (see
    [doc/designs/mcp-base.md](mcp-base.md)).

### Scalability Limits

- **Sequential decompression and random seeking on solid archives:** Seeking inside solid 7z/RAR/compressed streams
  requires decoding preceding data, and `SpooledSequentialFile` buffers decoded prefixes in memory/temp storage.
  - *Mitigation:* `_NODE_CACHE`, `ChunkedFile`, and `SpooledCompressedTempFile` reduce redundant decompression across
    repeated accesses.
- **Multi-volume archive handle usage:** `VolumeFile` opens numbered sibling volume files across a split archive.
  - *Mitigation:* Volumes are opened on demand and closed with the enclosing archive handle.

## Future Improvements

- **Context-scoped expansion limits:** Evaluate migrating `_max_expanded_size` to a `ContextVar` if multi-tenant
  in-process callers need per-request expansion caps.
- **Skip redundant progress decompression:** Pass `recorded_size` callbacks to `File(...)` in CLI `create._input_size()`
  so progress sizing uses recorded container sizes when available instead of seeking/decompressing.

## Additional Resources

- Container format documentation: `doc/formats/container/` (see [doc/formats/README.md](../formats/README.md))
- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- Filesystem commands design: [doc/designs/fs-cmds.md](fs-cmds.md)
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

#### 1. Core Virtual Nodes, Expansion Limits, and Stream Adapters

- **`packages/frit-core/frit/core/file/node.py`**: Implements `Node`, `DirectoryBase`, `Directory`, `FileBase`,
  `File`, `Container`, `CompressedFile`, `Archive`, `WritableContainer`, `WritableCompressedFile`, `WritableArchive`,
  `CreateFlag`, `ArchiveMemberBase`, `ArchiveMemberDirectory`, `ArchiveMemberFile`, `observe_creation()`, `get_node()`,
  and archive member path helpers.
- **`packages/frit-core/frit/core/file/expansion.py`**: Implements `DEFAULT_MAX_EXPANDED_SIZE` (`16 GiB`),
  `ExpansionLimitError`, `set_max_expanded_size()`, `get_max_expanded_size()`, `check_expanded_size()`,
  `LimitedExpansionReader`, `LimitedExpansionWriter`, `open_shared_decoder()`, and `open_zip_entry()`.
- **`packages/frit-core/frit/core/file/sequential.py`, `chunked.py`, `tempfile.py`**: Implement
  `SpooledSequentialFile`, `ChunkedFile`, and `SpooledCompressedTempFile`.
- **`packages/frit-core/frit/core/verify.py`** *(shared with [doc/designs/rom.md](rom.md))*: Implements
  `verify_container()` and `_container_checks()`.

#### 2. Built-In Container Plugins and Native/Format Helpers

- **`packages/frit-core/frit/core/file/container/__init__.py`**: Registers the 12 lazy `PluginKind.CONTAINER` plugins
  (`arj`, `bzip2`, `cab`, `gzip`, `lha`, `rar`, `seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`) into
  `CONTAINER_REGISTRY`.
- **`packages/frit-core/frit/core/file/container/_sfx.py`, `_volumes.py`, `_torrentzip.py`, `_seven_zip.py`**:
  Implement SFX executable header scanning (`SFXArchive`, `OffsetFile`), split-volume reading (`VolumeFile`),
  deterministic TorrentZip writing (`TorrentZipWriter`), and native 7-Zip adaptation (`NativeArchive`).
- **`packages/frit-native-7z/`, `packages/frit-native-lhasa/`, `packages/frit-native-zip/`**: Optional vendored native
  extensions backing 7-Zip, LHA, and fast ZIP/TorrentZip codecs.

#### 3. CLI and MCP Surfaces

- **`packages/frit-frontend-cli/frit/frontend/cli/container/__init__.py`, `format.py`, `info.py`, `create.py`,
  `util.py`**: Implement `frit container format list|info|detect`, `info`, `verify`, `create`, `convert`, and
  `get_container()`. (Filesystem commands `ls|stat|cat|cp|mount` live in `fs.py` and [doc/designs/fs-cmds.md](fs-cmds.md).)
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/container.py`** *(plus `_worker.py` and `_context.py` from
  [doc/designs/mcp-base.md](mcp-base.md))*: Implements `container_format_list`, `container_format_info`,
  `container_format_detect`, `container_info`, `container_verify`, `container_create`, and `container_convert`.

#### 4. Documentation and Test Suite Coverage

- **`doc/formats/container/`, `doc/user/cli/README.md`, `doc/user/mcp/README.md`**: Container format and user
  documentation.
- **`tests/core/file/test_node.py`, `test_expansion.py`, `test_sequential.py`, `test_chunked.py`, `test_tempfile.py`,
  and `tests/core/test_verify.py`**: Test `get_node()`, caching, expansion limits, stream adapters, and
  `verify_container()`.
- **`tests/core/file/container/`**: Tests all built-in container plugins, SFX, multi-volume archives, TorrentZip, and
  native readers.
- **`tests/frontend/cli/container/test_format.py`, `test_info.py`, `test_create.py`, `test_util.py`**: Test CLI
  container format, info, verify, create, and convert commands.
- **`tests/frontend/mcp/test_tools.py`, `test_workflows.py`, and `tools/test_coverage_gaps.py`**: Test MCP container
  inspection, verification, creation, and conversion tools.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` must run last):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting container infrastructure, commands, or tools, run the targeted test suite alongside
static analysis:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/file/test_node.py \
  tests/core/file/test_expansion.py \
  tests/core/file/test_sequential.py \
  tests/core/file/test_chunked.py \
  tests/core/file/test_tempfile.py \
  tests/core/file/container/ \
  tests/core/test_verify.py \
  tests/frontend/cli/container/ \
  tests/frontend/mcp/test_tools.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_coverage_gaps.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
