# FRIT Container Infrastructure, Commands, and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's container infrastructure—virtual filesystem node resolution (`frit.core.file.node`),
expansion limits (`frit.core.file.expansion`), stream adapters, built-in archive and compressed-file plugins
(`frit.core.file.container`), container verification (`frit.core.verify.verify_container`), and the container CLI
commands (`frit container format`, `info`, `verify`, `create`, `convert`) and MCP tools (`container_format_*`,
`container_info`, `container_verify`, `container_create`, `container_convert`).

Core ROM, patch, and DAT loaders typically consume containers through `frit.core.file.open_file()` (layered above
`get_node()`, see [doc/designs/autopatch.md](autopatch.md)). Container browsing, extraction, and host mounting (`ls`,
`stat`, `cat`, `cp`, `mount`) are covered in [doc/designs/fs-cmds.md](fs-cmds.md). Plugin registration and
`CONTAINER_REGISTRY` loading are covered in [doc/designs/plugin-api.md](plugin-api.md). Shared CLI/MCP/config
frameworks and ROM-specific disc containers (such as CHD and RVZ) are covered in
[doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md), [doc/designs/config.md](config.md),
and [doc/designs/rom.md](rom.md). Per-format container specifications live under `doc/formats/container/`.

## Glossary

- **Archive (`Archive`):** A multi-entry container format (such as ZIP, 7z, tar, RAR, LHA, ARJ, CAB, or XAR)
  inheriting from both `DirectoryBase` and `Container`, whose members are addressed as virtual child paths
  (`ArchiveMemberFile`, `ArchiveMemberDirectory`).
- **Compressed File (`CompressedFile`):** A single-stream compressed container format (such as gzip, bzip2, xz, or
  zstd) inheriting from both `FileBase` and `Container` and presenting one decompressed payload stream.
- **Container (`Container`):** Base class in `frit.core.file.node` for both `Archive` and `CompressedFile` formats
  registered in `CONTAINER_REGISTRY`.
- **Create Flag (`CreateFlag`):** A declarative, typed creation option (`bool`, `int`, or `str`) advertised in a
  container format's metadata (`META.create_flags`) and validated via `check_flags()`.
- **DAT (Datafile):** A ROM catalog/database file (such as No-Intro, Redump, or Libretro DATs) often distributed inside
  compressed files or archives.
- **Expansion Limit (`limits.max-expanded-size`):** Process-wide per-stream byte cap (default `16 GiB`,
  `DEFAULT_MAX_EXPANDED_SIZE`) enforced by `LimitedExpansionReader` and `LimitedExpansionWriter`.
- **Node (`Node`):** Virtual filesystem abstraction in `frit.core.file.node` unifying host files (`File`), directories
  (`Directory`), containers (`Archive`, `CompressedFile`), and archive members (`ArchiveMemberFile`,
  `ArchiveMemberDirectory`).
- **SFX Archive (`SFXArchive`):** A self-extracting archive embedded after a PE, MZ, ELF, or Mach-O executable stub,
  accessed via a byte-offset slice (`OffsetFile`).
- **TorrentZip / RVZSTD:** Deterministic ZIP serialization variants (`TorrentZipWriter`) producing byte-identical
  deflate (`torrentzip`) or zstd (`rvzstd`) archives for ROM set distribution.

## The Problem

ROMs, patches, and DAT files are routinely distributed inside compressed files (`gzip`, `bzip2`, `xz`, `zstd`) or
archives (`zip`, `7z`, `tar`, `rar`, `lha`, `arj`, `cab`, `xar`), including self-extracting (SFX) and multi-volume
archives. Supporting containers transparently across FRIT requires solving four core problems:

1. **Transparent virtual path resolution:** Core file opening (`frit.core.file.open_file()`) and frontends need to
   resolve regular files, compressed files, and archive members (e.g., `pack.zip/dir/game.nes`) through a unified
   `Node` abstraction without duplicating container-detection logic.
2. **Protection against decompression bombs and corrupt streams:** Untrusted or damaged archives can expand far beyond
   their compressed size or fail mid-stream, requiring enforced expansion limits and structured verification.
3. **Random access over forward-only decoders:** Many ROM parsers seek freely across streams, whereas compression
   codecs (`gzip`, `bzip2`, `xz`, `zstd`, solid archives) are natively sequential or slow to seek.
4. **Non-overwriting, configurable container creation and conversion:** Users and MCP clients need to create and
   transcode containers (including deterministic TorrentZip/RVZSTD and format-specific flags) without overwriting
   existing files or leaving partial outputs on error.

## Goals

- **Unified `Node` resolution, caching, and handle pooling:** Resolve host files, directories, containers, and archive
  members through `get_node()` with deterministic tie-breaking, fingerprint-validated caching, and bounded idle archive
  handle pooling.
- **Bounded per-stream decompression:** Enforce `limits.max-expanded-size` across decoders via
  `LimitedExpansionReader`, `LimitedExpansionWriter`, and `open_zip_entry()`.
- **12 read-capable plugins, 6 writable:** Provide 12 lazy built-in container plugins (`arj`, `bzip2`, `cab`, `gzip`,
  `lha`, `rar`, `seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`), including SFX and multi-volume support, with
  creation/conversion on `bzip2`, `gzip`, `xz`, `zstd`, `zip`, and `7z` (`seven_zip`).
- **Structured container verification:** Verify container structure, archive metadata, and stored checksums (or full
  payload decompression) via `verify_container()` across CLI and MCP.
- **Staged, non-overwriting creation and conversion:** Stage new containers in a temporary directory and publish only
  on success, exposing format-specific `CreateFlag` options and progress reporting.

## Non-Goals

- **Container browsing, extraction, and mounting (`ls`, `stat`, `cat`, `cp`, `mount`):** Covered by
  [doc/designs/fs-cmds.md](fs-cmds.md).
- **Transparent nested container traversal:** `get_node()` resolves archive members directly to `ArchiveMemberFile`
  without re-running container detection, so nested containers (such as `outer.zip/inner.zip/rom.nes` or
  `outer.zip/game.nes.gz`) are not transparently unwrapped.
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
- **Then:** FRIT reports matching format IDs and confidence levels (or container metadata and member/compression
  details for `info`), respecting `--exclude-container-formats` / `exclude_container_formats`.

### CUJ 2: Verifying Container Integrity (CLI and MCP)

- **Given:** A potentially damaged archive `pack.zip` or compressed file `game.nes.gz`.
- **When:** The user runs `frit container verify pack.zip` or an MCP client calls `container_verify`.
- **Then:** Both CLI and MCP load the container leniently (deferring structural checks to `verify_container()`), check
  structure, archive metadata, and per-member checksums/payloads, and emit a structured `Verification` report. On the
  CLI, any failed check exits with `ExitStatus.BAD_CONTAINER`; in MCP, load failures become structured failed
  verification reports.

### CUJ 3: Creating a Container with Format Flags (CLI and MCP)

- **Given:** A local file or directory `romdir/` (or a Base64 file submission in MCP) and a writable format such as
  `zip` or `zstd`.
- **When:** The user runs `frit container create --flag type=torrentzip zip romdir/ out/` or an MCP client calls
  `container_create`.
- **Then:** FRIT validates format flags, rejects directory inputs for non-archive formats, stages the new container in a
  temporary location with progress updates, and publishes it without overwriting existing outputs (or returns Base64 /
  writes to a server-local `output_path` in MCP).

### CUJ 4: Converting Between Container Formats (CLI and MCP)

- **Given:** An existing container `pack.7z` (or single-file archive `game.zip`) and a writable target format (`zip`,
  `zstd`, `7z`, etc.).
- **When:** The user runs `frit container convert pack.7z zip out/` or an MCP client calls `container_convert`.
- **Then:** FRIT rejects multi-file archives when converting to a compressed-file format, transcodes member data into
  the target format, derives the output filename when the CLI `OUTPUTFILE` argument is an existing directory, and
  publishes the completed container without overwriting existing files (or returns Base64 / writes `output_path` in MCP).

## Technical Plan (Architecture)

Container support is organized into four layers: the `Node` and `Container` model in `frit.core.file.node`, expansion
limits and stream adapters in `frit.core.file`, built-in container plugins in `frit.core.file.container`, and parallel
CLI/MCP frontends.

### High-Level System Architecture

```text
+-----------------------------------+    +------------------------------------+
| CLI (`frit container`)            |    | MCP (`container_*`)                |
| format, info, verify, create,     |    | container_format_*, info, verify,  |
| convert (+ fs-cmds.md commands)   |    | create, convert (+ fs-cmds.md)     |
+----------------+------------------+    +-----------------+------------------+
                 |                                         |
                 +--------------------+--------------------+
                                      |
                                      v
    +--------------------------------------------------------------------+
    | frit.core.file.node & frit.core.verify (consumed by open_file())   |
    | - Node / FileBase / DirectoryBase / Container / WritableContainer  |
    | - get_node() (cached, dependency-tracked), Archive handle pool     |
    | - verify_container() (shared with rom.md)                          |
    +---------------------------------+----------------------------------+
                                      |
                                      v
    +--------------------------------------------------------------------+
    | frit.core.file.expansion & stream adapters                         |
    | - LimitedExpansionReader / LimitedExpansionWriter (16 GiB default) |
    | - SpooledSequentialFile, ChunkedFile, SpooledCompressedTempFile    |
    +---------------------------------+----------------------------------+
                                      |
                                      v
    +--------------------------------------------------------------------+
    | frit.core.file.container (12 lazy plugins -> CONTAINER_REGISTRY)   |
    | - _sfx, _volumes, _torrentzip, _seven_zip native/format helpers    |
    +--------------------------------------------------------------------+
```

### Virtual Node Hierarchy, `get_node()`, and Archive Handle Pooling

`frit.core.file.node` models host paths and containers through polymorphic multiple inheritance:

- **Polymorphic read hierarchy:** `Node` branches into `DirectoryBase` (`Directory`, `ArchiveMemberDirectory`) and
  `FileBase` (`File`, `ArchiveMemberFile`). `CompressedFile` inherits from `(FileBase, Container)` so compressed files
  open transparently like regular files; `Archive` inherits from `(DirectoryBase, Container)` so archives walk
  transparently like directories.
- **Creation and conversion hooks:** `Container` declares `convert()` and `_ContainerMeta.create_flags` (so read-only
  containers can be converted *from*). `WritableContainer` (specialized by `WritableCompressedFile` and
  `WritableArchive`) declares `check_flags()` and abstract `create()`. Creation progress is reported via
  `observe_creation()`. Note that `WritableContainer` creation currently accepts host files/directories and
  `Container` instances, rejecting `ArchiveMemberBase` nodes.
- **`get_node()` resolution and caching:** Given a `Path` and `skip_container_formats`:
  - Existing directories resolve to `Directory`.
  - Existing regular files run `CONTAINER_REGISTRY.detect_format()` (see [doc/designs/plugin-api.md](plugin-api.md) for
    `FormatMatch` levels and priorities), instantiating a `Container` when the best match is at least
    `FormatMatch.PARTIAL_STRUCTURE_MATCH` (breaking equal-priority ties by lexically first canonical ID for
    plugin-load-order independence) and falling back to `File` otherwise.
  - Non-existent paths whose ancestor is an `Archive` (e.g., `pack.zip/dir/game.nes`) resolve to `ArchiveMemberFile` or
    `ArchiveMemberDirectory`.
  - Resolved nodes are cached in `_NODE_CACHE` (`maxsize = 4096`) keyed by `(path, skip_container_formats,
    get_max_expanded_size())` and validated on reuse via `path_fingerprint()` (size/mtime/inode metadata) and
    `track_path_dependencies()`. Nodes created when `track_read_errors()` observed an error are not cached.
- **Shared `Archive` handle pool:** Because `_NODE_CACHE` can retain up to 4,096 nodes, `Archive` leases backend
  handles from a shared pool (`ARCHIVE_HANDLE_LIMIT = 64`) to bound idle file descriptors. For non-thread-safe archive
  backends (`_HANDLE_THREAD_SAFE = False`), concurrent member reads on the same archive serialize on the handle's lock.

### Expansion Limits and Stream Adapters

- **Per-stream expansion bounds (`frit.core.file.expansion`):** The process-wide expansion limit (configured via
  `limits.max-expanded-size` in [doc/designs/config.md](config.md), defaulting to `DEFAULT_MAX_EXPANDED_SIZE` /
  `16 GiB`) is enforced per stream by `LimitedExpansionReader`, `LimitedExpansionWriter`, `open_shared_decoder()`
  (which opens underlying files via `open_shared()` so Windows handles do not block rename/delete), and
  `open_zip_entry()` (which skips wrapping uncompressed `ZIP_STORED` entries). Exceeding the limit raises
  `ExpansionLimitError`.
- **Stream adapters and their distinct roles:**
  - `SpooledSequentialFile` (`sequential.py`): wraps forward-only decoders (such as gzip/bzip2/xz/zstd/archive members)
    to provide seekable random access by spooling decoded prefixes into a `SpooledCompressedTempFile`.
  - `ChunkedFile` (`chunked.py`): provides block-indexed random access with index and block caches, backing compressed
    spooled temporary files.
  - `SpooledCompressedTempFile` (`tempfile.py`): writable temporary buffer holding up to `128 MiB` in RAM before
    rolling over to a compressed `ChunkedFile` on disk.

### Built-In Container Plugins and Specialized Helpers

`frit.core.file.container` exposes 12 lazy `PluginKind.CONTAINER` plugins (`arj`, `bzip2`, `cab`, `gzip`, `lha`, `rar`,
`seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`) backed by Python stdlib, optional Python packages, or vendored native
extensions (`frit-native-7z`, `frit-native-lhasa`, `frit-native-zip`). When an optional backend is unavailable,
formats either fall back to a pure-Python reader/writer (e.g., stdlib `zipfile` for `zip`, `py7zr` for `7z`) or become
read-only/unavailable (for example `zip` falls back to `'zip'` and rejects `'torrentzip'`/`'rvzstd'` if
`frit-native-zip` is absent; `arj`/`cab`/`xar` require `frit-native-7z`).

- **Writable format IDs (6):** `bzip2`, `gzip`, `xz`, and `zstd` (`WritableCompressedFile`), plus `zip` and `7z`
  (module `seven_zip`, `WritableArchive`).
- **Specialized archive helpers:** `_sfx.py` (`SFXArchive`, `OffsetFile`) detects PE, MZ, ELF, and Mach-O executable
  stubs (scanning up to `8 MiB`) and caches embedded archive offsets; `_volumes.py` (`numbered_paths()`, `VolumeFile`)
  concatenates numbered split volumes (`.001`...) and spanned ZIP sets (`.z01`...`.zip`) while keeping at most one
  volume file descriptor open at a time; `_torrentzip.py` (`TorrentZipWriter`) writes deterministic `torrentzip` (zlib
  1.1.3) and `rvzstd` (zstd 1.5.5 level 19) archives; `_seven_zip.py` (`NativeArchive`, `ReadOnlyNativeArchive`) adapts
  the vendored 7-Zip backend.

### Container Verification

`verify_container()` in `frit.core.verify` (shared with [doc/designs/rom.md](rom.md)) checks container structure
(`check_structure()`), archive metadata/member listings, and stored payload digests per member or compressed stream,
falling back to draining the decompressed stream when a format records no digests. Both CLI `container verify` and MCP
`container_verify` load containers with structural pre-checking disabled (`check_structure=False`) so structural errors
appear in the `Verification` report rather than aborting load. Note that `Archive` raises `ValueError` on duplicate
member names during verification, whereas `Zip` overrides verification entry enumeration to check every central
directory entry including duplicates.

### CLI and MCP Surfaces

CLI commands load containers via `get_container()` (which prompts interactively on multi-format detection ties) rather
than `get_node()` (which silently picks the lexically first ID), while MCP's `_load_container()` raises `ToolError` on
multi-format ties.

| Operation | CLI Command | MCP Tool | Key Behavior / Differences |
| --- | --- | --- | --- |
| List formats | `frit container format list` | `container_format_list` | Optional aliases (`--aliases` / `aliases`) |
| Format details | `frit container format info` | `container_format_info` | Includes `preferred_extension` and `create_flags` |
| Detect format | `frit container format detect` | `container_format_detect` | All-matches & ignore-extensions; CLI adds `--quiet` (exit code only) |
| Inspect | `frit container info` | `container_info` | Emits `serializable_info`; CLI prompts on ties, MCP raises `ToolError` |
| Verify | `frit container verify` | `container_verify` | Both defer structure checks; CLI exits `BAD_CONTAINER` on failure |
| Create | `frit container create` | `container_create` | Format `CreateFlag`s; dir input requires `Archive` format |
| Convert | `frit container convert` | `container_convert` | Multi-file archives cannot convert to compressed formats; staged publish |

CLI `container create FORMAT INPUT OUTPUT` and `container convert INPUTFILE OUTPUTFORMAT OUTPUTFILE` stage outputs in
a sibling temporary directory (ensuring same-filesystem atomic publication via `publish_new_output()`) and report
uncompressed byte progress via `observe_creation()`. When the CLI output path is an existing directory, the filename is
derived from the source name (or single archive member name when converting an archive to a compressed file) plus
`REGISTRY.output_extension(cls)`; MCP `output_path` always expects a file path.

## Alternatives Considered

### Alternative A: Requiring Explicit Container Unpacking Before ROM/DAT Loading

Requiring users to extract archives and decompress files before running `rom info`, `dat match`, or `patch apply`
instead of resolving container paths transparently through `get_node()`.

- **Pros:** Eliminates virtual archive member nodes (`ArchiveMemberFile` / `ArchiveMemberDirectory`), `_NODE_CACHE`,
  and seekable stream wrappers.
- **Cons:** Forces manual extraction workflows for zipped/7z/gzipped ROM libraries and breaks direct inspection of
  archive members.
- **Reason for Rejection:** Transparent `Node` resolution is foundational to FRIT's non-destructive inspection of
  compressed and archived ROM collections.

### Alternative B: Writing Created Containers Directly to the Final Output Path

Letting container writers write directly to the final destination path instead of staging in a sibling temporary
directory and publishing via `publish_new_output()`.

- **Pros:** Avoids temporary directory setup and atomic-publish logic.
- **Cons:** Interrupted or failed writes leave corrupt partial containers at the target path, and checking path
  existence before opening for write introduces a TOCTOU overwrite race.
- **Reason for Rejection:** Staging in a sibling temporary directory and publishing via an exclusive publish step
  ensures failed creation/conversion leaves no corrupt artifact at the destination.

### Alternative C: Relying Solely on Archive Header Sizes for Expansion Protection

Trusting container-recorded uncompressed sizes instead of wrapping decoders in `LimitedExpansionReader` /
`LimitedExpansionWriter`.

- **Pros:** Lower per-read wrapper overhead.
- **Cons:** Many formats (`gzip` mod-2^32 ISIZE, `bzip2`, `xz`, `zstd` without content size) either omit or can
  understate uncompressed sizes, allowing decompression bombs to bypass header checks.
- **Reason for Rejection:** Enforcing `limits.max-expanded-size` during streaming reads and writes bounds per-stream
  expansion even when recorded sizes are missing or spoofed.

## Non-Functional Requirements

- **Non-destructive reads and verification:** `container format`, `container info`, `container verify`, and `get_node()`
  MUST NOT modify input containers.
- **Non-overwriting creation and conversion:** `container create` and `container convert` (CLI and MCP) MUST NOT
  overwrite existing output files and MUST stage outputs before publishing.
- **Deterministic tie-breaking in `get_node()`:** When multiple container formats tie at the same priority and match
  level, `get_node()` MUST select the format with the lexically first canonical ID regardless of plugin load order.
- **Enforced per-stream expansion limits:** Container decompression paths MUST raise `ExpansionLimitError` when decoded
  bytes for a stream exceed `limits.max-expanded-size` (when non-null; default `16 GiB`).
- **Windows file-sharing compatibility:** Shared decoder openings (`open_shared_decoder()`) MUST use `open_shared()` so
  open container files do not prevent concurrent rename or deletion on Windows.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Idle-only FD ceiling and per-archive locking in `Archive` handle pool:** `ARCHIVE_HANDLE_LIMIT = 64` bounds idle
  pooled handles, but actively leased handles remain open after eviction (so high concurrency or long leases such as
  `Zip` verification can exceed 64 FDs), and non-thread-safe backends (`_HANDLE_THREAD_SAFE = False`) serialize
  concurrent reads on one archive lock.
  - *Mitigation:* Idle handles are evicted promptly on release; callers should avoid unbounded concurrent archive opens.
- **Process-global limits and stream-open snapshotting:** `set_max_expanded_size()` and `SpooledCompressedTempFile`
  memory/compression settings are process-global (not `ContextVar`), and `LimitedExpansionReader` /
  `LimitedExpansionWriter` snapshot the expansion limit at open time.
  - *Mitigation:* Frontends configure limits once at startup from `frit-config`, and `_NODE_CACHE` keys include
    `get_max_expanded_size()`.
- **`_NODE_CACHE` `node_type` caching and unnormalized path keys:** Calling `get_node(path, node_type=ForcedClass)` on
  a cache miss caches `ForcedClass` under `(path, skip, limit)` for subsequent untyped lookups; unnormalized path
  aliases (`./a.zip` vs `a.zip`) can bypass per-path locking; and `ArchiveMemberBase` locks child-before-parent
  (requiring container `__init__` methods never to call `get_node()` on descendants).
  - *Mitigation:* Callers pass consistent paths and avoid forcing mismatched `node_type` values on shared paths.
- **Creation/conversion edge cases in `WritableContainer`:** `WritableCompressedFile.create()` validates but does not
  forward `flags` to `_create_from_stream()`; `WritableArchive._source_members()` iterates `source.members` (including
  directory entries); and CLI `create`/`convert` progress sizing opens streams without passing `recorded_size`.
  - *Mitigation:* Progress sizing runs only when progress bars are enabled (`--no-progress` disables it); fixing flag
    forwarding, directory-member filtering, and recorded-size progress lookup is tracked under Future Improvements.
- **Disambiguation across CLI, MCP, and `get_node()`:** Multi-format ties prompt on CLI (failing in non-interactive
  shells), raise `ToolError` in MCP, and pick lexically first in `get_node()`.
  - *Mitigation:* Callers can pass `--format` (for `info`/`verify`), `--input-format` / `--source-format` (for
    `convert`), MCP `format`, or container exclusions to disambiguate.

### Security Implications

- **Per-stream vs. aggregate decompression bombs:** `limits.max-expanded-size` (`16 GiB` default) bounds each decoded
  stream individually, not aggregate expansion across all members of an archive, so an archive with many large
  compressed members can still exhaust disk or memory during full extraction, verification, or conversion.
  - *Mitigation:* Per-stream bounds block single-entry bombs and spoofed header sizes; tracking an aggregate archive
    expansion budget is listed under Future Improvements.
- **Archive member path normalization and extraction confinement:** `clean_member_path()` silently strips `..` and
  drive/UNC prefixes (which can cause path remapping or collisions) rather than rejecting them; `Archive` extraction
  uses `dir_fd` + `O_NOFOLLOW` on POSIX but falls back to check-then-create on Windows (residual TOCTOU window), and
  failed extractions leave earlier files on disk.
  - *Mitigation:* Extraction commands/tools add upfront host-name and collision validation
    ([doc/designs/fs-cmds.md](fs-cmds.md)), and `SFXArchive` validates executable headers (within its `8 MiB` scan cap)
    before locating embedded archives.
- **Unauthorized local file access via MCP:** `container_create` and `container_convert` accept optional server-local
  `file_path` and `output_path` arguments.
  - *Mitigation:* Local paths are gated by `mcp.local-files` and `ToolOutputs.file()` (see
    [doc/designs/mcp-base.md](mcp-base.md)).

### Scalability Limits

- **Sequential decompression, `SEEK_END` draining, and per-stream spool memory:** Seeking inside solid or sequential
  streams requires decoding preceding data (`LimitedExpansionReader.seek(..., 2)` drains in 1 MiB chunks up to the
  limit), and each open `SpooledSequentialFile` can buffer up to `128 MiB` in RAM before rolling over to `ChunkedFile`
  on disk.
  - *Mitigation:* `_NODE_CACHE` and `ChunkedFile` reduce redundant decompression, and `SpooledCompressedTempFile`
    compresses spilled temporary files on disk.
- **Multi-volume seek thrashing:** `VolumeFile` keeps at most one volume FD open at a time ($O(1)$ descriptors), which
  avoids FD exhaustion at the cost of closing and reopening volumes when seeking across volume boundaries.
  - *Mitigation:* Sequential reads cross each boundary once; spanned ZIP detection caches volume offsets at open.

## Future Improvements

- **Aggregate archive expansion budgets and context-scoped limits:** Enforce an aggregate byte cap across multi-member
  archive operations alongside the per-stream limit, and evaluate migrating process-global limits to `ContextVar`.
- **Harden `WritableContainer` and progress sizing:** Forward validated flags in `WritableCompressedFile.create()`,
  filter directory entries in `WritableArchive._source_members()`, and use container-recorded sizes when computing CLI
  creation/conversion progress totals.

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
  `File`, `Container`, `CompressedFile`, `Archive` (with `_ArchiveHandle` / `ARCHIVE_HANDLE_LIMIT = 64`),
  `WritableContainer`, `WritableCompressedFile`, `WritableArchive`, `CreateFlag`, `ArchiveMemberBase`,
  `ArchiveMemberDirectory`, `ArchiveMemberFile`, `observe_creation()`, `_ObservedSource`, `get_node()` (with
  `_NODE_CACHE`), and archive member path helpers (`clean_member_path()`, `archive_member_path()`,
  `join_archive_member()`).
- **`packages/frit-core/frit/core/file/expansion.py`**: Implements `DEFAULT_MAX_EXPANDED_SIZE` (`16 GiB`),
  `ExpansionLimitError`, `set_max_expanded_size()`, `get_max_expanded_size()`, `check_expanded_size()`,
  `LimitedExpansionReader`, `LimitedExpansionWriter`, `open_shared_decoder()`, and `open_zip_entry()`.
- **`packages/frit-core/frit/core/file/sequential.py`, `chunked.py`, `tempfile.py`**: Implement
  `SpooledSequentialFile`, `ChunkedFile`, and `SpooledCompressedTempFile` (with `128 MiB` memory threshold).
- **`packages/frit-core/frit/core/verify.py`** *(shared with [doc/designs/rom.md](rom.md))*: Implements
  `verify_container()` and `_container_checks()`.

#### 2. Built-In Container Plugins and Native/Format Helpers

- **`packages/frit-core/frit/core/file/container/__init__.py`**: Registers the 12 lazy `PluginKind.CONTAINER` plugins
  (`arj`, `bzip2`, `cab`, `gzip`, `lha`, `rar`, `seven_zip`, `tar`, `xar`, `xz`, `zip`, `zstd`) into
  `CONTAINER_REGISTRY`.
- **`packages/frit-core/frit/core/file/container/_sfx.py`, `_volumes.py`, `_torrentzip.py`, `_seven_zip.py`**:
  Implement SFX executable header scanning (`SFXArchive`, `OffsetFile`, `8 MiB` cap), split/spanned volume reading
  (`VolumeFile`), deterministic `torrentzip` / `rvzstd` ZIP writing (`TorrentZipWriter`), and native 7-Zip adaptation
  (`NativeArchive`, `ReadOnlyNativeArchive`).
- **`packages/frit-native-7z/`, `packages/frit-native-lhasa/`, `packages/frit-native-zip/`**: Optional vendored native
  extensions backing 7-Zip, LHA, and native ZIP/TorrentZip/RVZSTD codecs.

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
- **`tests/core/file/container/`**: Tests all built-in container plugins, SFX, multi-volume archives, TorrentZip/RVZSTD,
  and native readers.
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
