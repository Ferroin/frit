# ROM and Container Filesystem Presentation Overhaul

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2027-01-02

--------------------------------------------------------------------------------

## Overview

This design overhauls how FRIT presents ROM filesystems and container contents across mounted views and `stat` interfaces (`frit.core`, CLI, and
MCP). It unifies mounted virtual roots for ROMs (`fs0/`..`fsN/`) and containers (`fs0/`) alongside an eagerly generated `_frit/` metadata directory,
applies host-path sanitization uniformly to both, and exposes raw ROM part streams under `_frit/parts/`. It also exposes secondary named streams and
resource forks via NTFS Alternate Data Streams (ADS) on Windows and `<filename>:<stream_name>` files on FUSE, extends `stat` with root `volume`
metadata and in-scope per-format metadata fields, aligns container symlink behavior with ROM filesystems, and standardizes host-safe ROM part naming
across formats.

## Glossary

- **`.info`**: The structured report dictionary produced by a `ROM` or `Container` object, containing format identity, component metadata, and (for
  ROMs) cryptographic hashes.
- **`metadata-gaps.md`**: The source audit attached to [Ferroin/frit#181](https://github.com/Ferroin/frit/issues/181) cataloging metadata fields
  missing from FRIT's ROM filesystem and container `stat` reports as of commit `6b27c009`.
- **`NTFS ADS` (Alternate Data Streams)**: Windows NTFS mechanism for attaching named secondary data streams (`<filename>:<stream_name>:$DATA`) to a
  file, exposed via Dokany's `FindStreams` API.
- **`Prek`**: The pre-commit hook runner configured in this repository to run linting, type checking, REUSE compliance, and formatting checks.
- **`ReadOnlyTree`**: The platform-independent read-only filesystem protocol implemented by FRIT's mount tree and consumed by both the FUSE and
  Dokany adapters.
- **`ROMFSImage`**: A `ROMPart` subclass representing a mounted filesystem root inside a ROM; inherits `_Stream` to provide seekable binary access to
  its backing image bytes.
- **`ROMInfoCacheAction.REFRESH_ALL`**: Cache invalidation action returned by a format plugin's `rom_info_cache_action()` method in
  `frit/core/formats/__init__.py` when component identities or hash inputs change, forcing cached ROM reports to be recomputed.
- **`open_shared()` / `replace_file()`**: Cross-platform file helpers in `frit.core.util` that use Windows shared-access flags and POSIX-semantics
  atomic renames.

## The Problem

FRIT's current filesystem and container presentation has four structural gaps:

1. **Metadata loss on mount and in `stat`**: Host operating systems cannot represent many filesystem and archive attributes through native mount APIs
   (for example, permissions/ownership shadowed by FUSE/Dokany mount options, VFAT 8.3 aliases, ProDOS Finder types, ExeFS SHA-256 digests, NitroROM
   overlay bounds, or archive comments). Meanwhile, `frit container stat` reports only entry type and uncompressed size, and neither ROM nor
   container `stat` exposes embedded volume metadata.
2. **Divergent ROM and container mount layouts**: ROM mounts place filesystems under `fs0/`..`fsN/`, sanitize host-unsafe names, emit sibling
   `<name>.sanitized_paths.json` files at the mount root, and support symlinks. Container mounts place entries directly at the mount root, silently
   drop entries whose names fail host-safety checks, and do not support symlinks—making unsafe container entries inaccessible and creating root-level
   name collisions if a virtual metadata directory is added.
3. **No mounted access to ROM metadata or raw parts**: Users mounting a ROM cannot inspect the ROM's origin path, format ID, `.info` report,
   per-filesystem volume metadata, or raw part byte streams (including backing streams of filesystem parts) without running separate CLI commands.
4. **Inconsistent ROM part naming**: Four ROM formats (`arcade`, `a7800`, `snes`, `midp`) use external/host filenames or `/`-joined paths as ROM part
   names, which are not guaranteed to be single host-safe path segments.

## Goals

- Present all FRIT-recognized metadata for every entry in each mounted ROM filesystem and container under `_frit/<name>/meta.json` (keyed by original
  POSIX paths, excluding `volume` on root) and volume metadata under `_frit/<name>/volume.json`, generated eagerly on mount with a progress bar or
  spinner.
- Present ROM and container identity metadata in `_frit/origin`, `_frit/format`, and `_frit/info.json` (a pretty-printed dump of the object's
  `serializable_info`, reusing the persistent ROM disk cache when available).
- Expose all named ROM parts as readable files under `_frit/parts/`, including raw backing streams for `ROMFSImage` parts.
- Unify mounted virtual roots so ROMs keep `fs0/`..`fsN/` and containers move under `fs0/` (accepted breaking change), removing legacy
  `<name>.sanitized_paths.json` files in favor of `_frit/<name>/sanitized_paths.json` and applying host-path sanitization uniformly to both ROMs and
  containers.
- Expose secondary named streams and resource forks via native NTFS ADS on Windows (Dokany) and `<filename>:<stream_name>` sibling files on POSIX
  (FUSE).
- Make symlinks within containers behave equivalently to symlinks in ROM filesystems across `stat`, `ls`, path resolution, and `mount`.
- Expose embedded container and filesystem volume metadata under a `volume` sub-object on root `stat` results across `frit.core`, CLI (`frit rom fs
  stat`, `frit container stat`), and MCP tools.
- Close the in-scope per-format metadata gaps listed in Technical Plan Section 3 (extending native extensions `frit-native-lhasa` and
  `frit-native-7z` where supported by the underlying vendored libraries, and excluding single-stream compressed files: Bzip2, XZ/LZMA, Zstandard).
- Standardize host-safe ROM part naming across ROM formats, updating `rom_info_cache_action()` in `frit/core/formats/__init__.py` to return
  `ROMInfoCacheAction.REFRESH_ALL` for formats whose part names change.

## Non-Goals

- Exposing `_frit/` through `ls`, `stat`, `cat`, `cp`, or MCP tools (`_frit/` is strictly a mount-time presentation layer).
- Prefixing container paths with `fs0/` in non-mount CLI or MCP commands (`frit container ls`, `stat`, `cat`, `cp` remain container-relative).
- Adding metadata reporting for single-stream compressed files (Bzip2, XZ/LZMA, Zstandard).
- Adding custom Python binary parsers for metadata that the vendored `lhasa` or `7zip` native libraries cannot provide.
- Providing a legacy compatibility flag for the previous root-level container mount layout.
- Implementing writable mounts or switching the existing single-threaded FUSE/Dokany mount backends to multi-threaded execution.

## Critical User Journeys (CUJs)

### CUJ 1: Inspecting a Mounted ROM's Filesystems, Metadata, and Raw Parts

- **Given**: A multi-part ROM image containing at least one filesystem part (`fs0`) and raw parts (e.g., header, tracks, or partitions).
- **When**: The user runs `frit rom fs mount <rom> <mountpoint>`.
- **Then**: The CLI displays a progress indicator while generating `_frit/` metadata, then mounts `<mountpoint>` with `fs0/` (sanitized host-safe
  view of the filesystem) and `_frit/` containing `origin`, `format`, `info.json`, `fs0/{type,volume.json,meta.json,sanitized_paths.json}`, and
  `parts/<part_name>` files providing streaming read access to every named part (including raw backing streams for `ROMFSImage` parts).

### CUJ 2: Mounting a Container with Host-Unsafe Names and Symlinks

- **Given**: A ZIP, TAR, or 7z archive containing entries with host-unsafe characters, Windows reserved names, symlinks, timestamps, permissions, and
  archive comments.
- **When**: The user runs `frit container mount <archive> <mountpoint>`.
- **Then**: The CLI displays a progress indicator while generating `_frit/` metadata, then mounts `<mountpoint>` with container entries under `fs0/`
  (sanitized rather than dropped, with symlinks handled equivalently to ROM mounts) and `_frit/` containing `origin`, `format`, `info.json`, and
  `fs0/{type,volume.json,meta.json,sanitized_paths.json}` where `type` is `Container Contents`, `volume.json` holds embedded container volume
  metadata, `meta.json` holds original POSIX-path-keyed `stat` metadata, and `sanitized_paths.json` records every host rename.

### CUJ 3: Querying Volume and Entry Metadata via `stat` (CLI, MCP, and Python API)

- **Given**: A ROM filesystem or supported archive container with embedded volume metadata and format-specific entry metadata.
- **When**: A user or agent invokes `frit rom fs stat`, `frit container stat`, the corresponding MCP tool, or `frit.core` `stat` helpers on the root
  (`/`) or a member entry.
- **Then**: Root `stat` results include a `volume` sub-object with embedded volume metadata (when present), and entry `stat` results include all
  in-scope format-specific metadata fields in a consistent JSON-serializable schema across `frit.core`, CLI, and MCP.

## Technical Plan (Architecture)

### 1. Unified Mount Tree and `_frit/` Presentation

Lift the platform-independent read-only mount tree and FUSE/Dokany adapters out of `packages/frit-frontend-cli/frit/frontend/cli/rom/mount/` into a
shared CLI package `packages/frit-frontend-cli/frit/frontend/cli/_mount/` (keeping FUSE/Dokany dependencies out of `frit-frontend-common`). Both
`frit rom fs mount` and `frit container mount` construct a single `VirtualMountTree` implementing `ReadOnlyTree`:

```text
<mountpoint>/
├── fs0/                         # ROM fs0 (or Container contents, sanitized)
├── fs1/                         # Additional ROM filesystems (fs1..fsN)
└── _frit/                       # Generated eagerly on mount (with progress UI)
    ├── origin                   # Absolute path to source ROM or container (+ \n)
    ├── format                   # Format ID of source ROM or container (+ \n)
    ├── info.json                # Pretty-printed serializable_info dump
    ├── fs0/
    │   ├── type                 # Filesystem type, or "Container Contents" (+ \n)
    │   ├── volume.json          # Pretty-printed volume metadata ({} if none)
    │   ├── meta.json            # POSIX-path -> stat dict (root excludes "volume")
    │   └── sanitized_paths.json # Host-path rename map ({} if none)
    ├── fs1/ ...                 # (ROMs with multiple filesystems)
    └── parts/                   # (ROMs only)
        ├── data                 # Streaming read view of ROM part "data"
        ├── fs0                  # Streaming read view of ROMFSImage "fs0" (_Stream)
        └── ...                  # Every named part in rom.items() at mount time
```

- **Exact `_frit/` File Schemas**:
  - `origin`, `format`, and `<name>/type` are UTF-8 text files ending with a single `\n`. `origin` records the normalized absolute source path for
    `rom.primary_path` (ROMs, including multi-file and archive-member ROMs) or `str(container.path)` (containers).
  - `info.json`, `volume.json`, `meta.json`, and `sanitized_paths.json` are pretty-printed JSON (`indent=2, sort_keys=True`) ending with `\n`. Empty
    `volume.json` and `sanitized_paths.json` are emitted as `{}\n`.
  - For `CompressedFile` (`gzip`) containers, `fs0/meta.json` keys the root directory as `"/"` and the single inner file as `"/<inner_name>"`
    (matching `container_tree()`).
- **Eager Mount-Time Generation & Cache Reuse**:
  - Before FUSE/Dokany begins serving requests, `VirtualMountTree` builds all `_frit/` virtual files in memory while displaying a CLI progress
    bar/spinner via `frit.frontend.cli._progress`.
  - For ROM `_frit/info.json`, `frit rom fs mount` consults the persistent ROM disk cache (`frit.frontend._common.rom_info`) when enabled, falling
    back to live `rom.serializable_info` on cache miss.
  - For container `fs0/meta.json`, `stat_entry()` uses `recorded_size` when available and reports `size: null` when a container format does not
    record uncompressed size, avoiding full-archive decompression or `ExpansionLimitError` during mount initialization.
- **Streaming `_frit/parts/`**: All `ROMFSImage` subclasses inherit `_Stream` and implement the `ROMPart` seekable stream interface
  (`read`/`seek`/`tell`/`size` under `stream_lock`). `_frit/parts/` maps every `(name, part)` present in `rom.items()` at mount time (excluding
  lazily-created `untrimmed-*` parts) directly to a streaming read-only file node with no full-part buffering.
- **Uniform Host-Path Sanitization**: Extract the host-path sanitizer (unsafe characters, max length, Windows reserved names, and collision
  suffixing) into `cli/_mount/_sanitize.py` and apply it identically to ROM filesystems (`fs0/`..`fsN/`) and container trees (`fs0/`). Remove legacy
  `<name>.sanitized_paths.json` files from the mount root; record all renames in `_frit/<name>/sanitized_paths.json`.
- **Multi-Stream and Fork Exposure (NTFS ADS Model)**:
  - Model secondary streams on `ROMFSFile` via `streams: Mapping[str, ROMFSFile]` (defaulting to `frozendict()`).
  - Extend `ReadOnlyTree` with `streams(entry) -> Mapping[str, Entry]` (defaulting to empty) so both backends can enumerate and open secondary
    streams.
  - **Windows (Dokany)**: Set `FILE_NAMED_STREAMS` in `GetVolumeInformation`, wire `FindStreams` on `DOKAN_OPERATIONS` using
    `WIN32_FIND_STREAM_DATA`, and resolve `<filename>:<stream_name>:$DATA` on lookup/open/read.
  - **POSIX (FUSE)**: Perform `<filename>:<stream_name>` sibling projection inside `VirtualMountTree` / `_sanitize.py` (controlled by a platform
    stream-projection mode) rather than in `_fuse.py`, so length truncation, collision disambiguation against real entries, and
    `sanitized_paths.json` provenance all go through one sanitizer. In `meta.json`, secondary streams appear under a reserved `'streams'` mapping
    (`{<stream_name>: <size>}`, omitted when empty) on the parent entry rather than as separate top-level keys.
- **Container Mount Breaking Change**: Container entries move under `fs0/`. Non-mount commands (`frit container ls`, `stat`, `cat`, `cp`) keep
  container-relative paths without an `fs0/` prefix.

### 2. Unified `stat`, Root `volume` Metadata, and Container Symlinks (`frit.core`, CLI, MCP)

- **ROM Filesystems (`frit.core.rom.base`, `frit.core.rom.fs.access`)**:
  - Add `volume_metadata: Mapping[str, object]` (default empty `frozendict`) on `ROMFSImage` and `streams: Mapping[str, ROMFSFile]` (default empty
    `frozendict`) on `ROMFSFile`.
  - Update `stat_entry(name, entry)` in `frit/core/rom/fs/access.py` to inject `'volume': dict(entry.volume_metadata)` on `ROMFSImage` roots when
    non-empty and to report secondary streams in `entry.streams` under a reserved `'streams'` mapping (`{stream_name: stream.size}`, omitted when
    empty).
- **Containers (`frit.core.file.node`, `frit.frontend._common.container`)**:
  - Add `volume_metadata: Mapping[str, object]` on `Container` (default empty `frozendict`), `member_metadata(member: str) -> Mapping[str, object]`
    on `Archive` (default empty `frozendict`), and `entry_metadata: Mapping[str, object]` on `CompressedFile` (default empty `frozendict`).
  - Convert `frit.frontend._common.container.Directory` from a `dict` type alias to a dataclass/class with `.children`, lazy `.metadata`, and
    `.volume_metadata` (on root), and add lazy `.metadata` on `File` so single-entry commands (`ls`, `cat`, single-file `stat`) do not pay
    full-archive metadata extraction overhead.
  - **Container Symlinks**: Support symlinks in `frit.frontend._common.container` equivalently to `frit.core.rom.fs.access` (`symlink_target` in
    metadata, `type: 'symlink'`, `target`, link resolution confined to the container root with `MAX_SYMLINKS = 40`, and `--symlinks` support in `frit
    container mount`), superseding the container-symlink Non-Goal in `doc/designs/fs-cmds.md`.
  - Add `stat_entry(name, entry)` in `frit.frontend._common.container` matching `frit.core.rom.fs.access.stat_entry()` (including `'volume'` on root
    when non-empty), consumed by `frit container stat`, MCP container tools, and `_frit/fs0/meta.json`.

### 3. Per-Format Metadata Scope and Key/Type Conventions

Single-stream compressed files (Bzip2, XZ/LZMA, Zstandard) are excluded. All metadata values MUST be JSON-serializable using consistent types: ISO
8601 strings for timestamps, lowercase hex strings for digests/IDs, `0x`-prefixed lowercase hex strings for raw binary fields (matching
`serializable_info`, e.g., Gzip `extra`), integers for POSIX modes/UIDs/GIDs/addresses/sizes/flags, and strings for labels/comments/names. For `lha`,
`cab`, `arj`, and `xar`, exposed fields are bounded by what the vendored `lhasa` and `7zip` libraries provide via extended `frit-native-lhasa` /
`frit-native-7z` bindings.

| Format | In-Scope `stat` / `stat.volume` Fields | Deferred / Out of Scope |
| --- | --- | --- |
| **FAT12/16** | `volume`: `label`, `bpb_label`, `serial`, `oem_name`. Entry: VFAT long names + `short_name` (8.3 alias). | None |
| **ISO 9660 / Joliet** | `volume`: `system_id`, `volume_set_id`, `publisher`, `preparer`, `application_id`, `copyright_file`, `abstract_file`, `bibliographic_file`, `created`, `modified`, `expires`, `effective`. Entry: existing `resource_fork` exposed via `streams` / ADS. | None |
| **ISO 13490** | Entry: scalar extended attributes already parsed by `iso9660.py`. | Associated-file graphs; arbitrary vendor extended attributes |
| **UDF** | `volume`: `implementation_id`. Entry: `checkpoint`, decoded scalar extended attributes, named `streams` (exposed via Dokany ADS / FUSE `<filename>:<stream>`). | None |
| **Apple ProDOS** | Entry: `finder_type`, `finder_creator`, extended-file `resource_fork` via `streams` (Dokany ADS / FUSE `<filename>:resource_fork`, `streams.resource_fork` size in `stat`). | None |
| **CP/M Plus** | `volume`: `label`, `label_flags`. | Third-party timestamp schemes |
| **3DO Opera** | Entry: `unique_id`, `file_type`, `flags`. | None |
| **Nintendo 3DS ExeFS** | Entry: `sha256` (lowercase hex). | None |
| **Nintendo DS NitroROM** | Entry (overlays): `ram_address`, `ram_size`, `bss_size`, `static_init_start`, `static_init_end`. | None |
| **ZIP** | `volume`: `comment`. Entry: `modified`, `accessed`, `created`, `internal_attributes`, `external_attributes`, `creator_os`, `comment`, `uid`, `gid`, `mode`. | Arbitrary unknown extra-field blobs |
| **TAR / PAX** | Entry: `mode`, `uid`, `gid`, `owner`, `group`, `modified`, `accessed`, `created`, scalar PAX xattrs/ACLs, `symlink_target` (`type: symlink`, `target`). | Mounting special device nodes / FIFOs |
| **7z (native 7-Zip)** | Entry: `attributes`, `created`, `accessed`, `modified` (already in `frit.native.seven_zip`). | Anti-items (deletion markers) |
| **RAR** | `volume`: `comment`. Entry: `modified`, `accessed`, `created`, `host_os`, `attributes`, `uid`, `gid`, `symlink_target` / redirection metadata. | None |
| **CAB** | `volume` & Entry: DOS timestamps, attributes, and cabinet-set identifiers exposed by vendored `7zip` via `frit-native-7z`. | Fields unavailable from `7zip` |
| **ARJ** | `volume` & Entry: archive/member comments, timestamps, host OS, and mode exposed by vendored `7zip` via `frit-native-7z`. | Fields unavailable from `7zip` |
| **LHA** | Entry: extended timestamps, permissions, and Unix owner/group exposed by vendored `lhasa` via `frit-native-lhasa`. | Fields unavailable from `lhasa` |
| **XAR** | Entry: TOC timestamps, mode, ownership, and extended attributes exposed by vendored `7zip` via `frit-native-7z`. | Fields unavailable from `7zip` |
| **Gzip** | Entry (single member): `original_name`, `modified`, `comment`, `os`, `extra_flags`, `extra` (`0x`-prefixed lowercase hex). | None |

### 4. ROM Part Naming Standard and Cache Invalidation

- **Standard**:
  - Part names MUST be single host-safe path segments matching `^[a-z0-9][a-z0-9_]*$` (with a documented legacy exception only for existing fixed PSP
    EBOOT section names such as `PARAM.SFO`), MUST NOT start with `_` (reserving `_frit` at the mount root), and MUST NOT be Windows-reserved device
    names. Enforced at `ROM` part registration (raising `ValueError`) and by unit tests across all built-in formats.
  - Indexed sequences use 0-based `file{i:02}` in deterministic sorted order with natural unpadded overflow for >=100 entries (`file100`), alongside
    existing `fs{i}` and `track{n:02}` conventions.
- **Required Format Updates (4 formats using external filenames as part names)**:
  - `formats/arcade/arcade.py`: replace `/`-joined member paths with `file{i:02}`; preserve original member paths in part metadata / `.info`.
  - `formats/atari/a7800.py`: replace CDF descriptor relative paths with `file{i:02}`; preserve original component paths in part metadata / `.info`.
  - `formats/nintendo/snes.py`: replace BML manifest `node.file_name` with `manifest` and `file{i:02}`; preserve original filenames in part metadata
    / `.info`.
  - `formats/j2me/midp.py`: replace host `.jad`/`.jar` filenames with `jad` and `jar`; preserve original filenames in part metadata / `.info`.
- **ROM Info Cache Compatibility**: Update `rom_info_cache_action()` on the corresponding `FormatPlugin` subclasses in
  `packages/frit-core/frit/core/formats/__init__.py` to return `ROMInfoCacheAction.REFRESH_ALL` across this transition.

### 5. Phased Delivery Sequence

1. **Phase 1 — ROM Part Naming & Cache Invalidation**: Part-name validation in `rom/base.py`, updates to `arcade`, `a7800`, `snes`, `midp`,
   `ROMInfoCacheAction.REFRESH_ALL` in `formats/__init__.py`, and documentation updates (`formats/AGENTS.md`, `doc/designs/rom.md`).
2. **Phase 2 — Core `volume_metadata`, `streams`, Container Symlinks & Unified `stat`**: `ROMFSImage.volume_metadata`, `ROMFSFile.streams`,
   `Container`/`Archive`/`CompressedFile` metadata hooks, `Directory` dataclass + lazy metadata + symlink support in
   `frit.frontend._common.container`, CLI/MCP `stat` parity, and corresponding design/user doc updates.
3. **Phase 3 — Unified `cli/_mount/`, `_frit/` Presentation & ADS Support**: Shared `cli/_mount/` package, eager `_frit/` generation with progress UI
   and `rom_cache` reuse, `_frit/parts/`, container `fs0/` move, uniform sanitization, FUSE/Dokany ADS support, and mount doc updates.
4. **Phase 4 — Native Metadata Bindings: `frit-native-7z`**: Extend `packages/frit-native-7z/` to expose additional archive/member metadata supported
   by vendored `7zip`.
5. **Phase 5 — Native Metadata Bindings: `frit-native-lhasa`**: Extend `packages/frit-native-lhasa/` to expose member metadata supported by vendored
   `lhasa`.
6. **Phase 6 — Per-Format ROM Filesystem & Container Metadata Backfill**: Populate `volume_metadata`, `streams`, and entry/member metadata across the
   9 ROM filesystems and 9 archive containers, with corresponding user doc and `REUSE.toml` updates.

## Alternatives Considered

### Alternative A: Generate `_frit/` Virtual Files Lazily on First Access

- **Pros**: Minimal mount startup latency; avoids computing `.info` hashes or walking large filesystems if `_frit/` is never read.
- **Cons**: FUSE and Dokany require file sizes during `getattr` before `open()`/`read()`, so routine directory browsing (`ls -l _frit/`, file
  managers) triggers unpredictable stalls while materializing `info.json` or `meta.json`.
- **Reason for Rejection**: Generating `_frit/` virtual files eagerly on mount with a progress bar/spinner (and reusing `rom_cache` for ROM
  `info.json`) gives clear user feedback and eliminates post-mount `getattr`-triggered generation stalls.

### Alternative B: Skip Hashes in `_frit/info.json` via `_SKIP_INFO_HASHES`

- **Pros**: Lower `_frit/info.json` generation time on uncached large ROMs.
- **Cons**: Diverges from `rom.info` / `container.info`, making `_frit/info.json` incomplete for callers expecting the full `.info` report.
- **Reason for Rejection**: `info.json` must be a pretty-printed dump of `serializable_info` (matching the serialized report stored in `rom_cache`);
  repeat-mount latency is mitigated by consulting `rom_cache`.

### Alternative C: Keep Container Mount Entries at the Mount Root

- **Pros**: Preserves backward compatibility for existing container mount paths without a breaking change.
- **Cons**: Forces a different mount layout from ROMs (`fs0/`..`fsN/`) and creates top-level name collisions if a container already contains a
  `_frit` entry.
- **Reason for Rejection**: Moving container entries under `fs0/` aligns container mounts with ROM mounts and avoids root collisions with `_frit/`.

### Alternative D: Exclude `ROMFSImage` Backing Streams from `_frit/parts/`

- **Pros**: Avoids exposing raw filesystem images alongside their mounted directory trees.
- **Cons**: Prevents users from reading or hashing the raw filesystem partition/image bytes directly from a mounted ROM.
- **Reason for Rejection**: `_frit/parts/` must expose raw backing streams for `ROMFSImage` parts as well as regular stream-backed ROM parts.

### Alternative E: Keep External Filenames as ROM Part Names and Sanitize/Nest in `_frit/parts/`

- **Pros**: Zero ROM info cache invalidation (`REFRESH_ALL`) for `arcade`, `a7800`, `snes`, and `midp`; preserves original filenames as part keys.
- **Cons**: Violates the invariant that ROM part names never contain host-unsafe characters or `/`, and forces `_frit/parts/` to implement nested
  directories or a second sanitization layer.
- **Reason for Rejection**: Standardizing indexed/fixed part names in all four formats guarantees flat, host-safe part names across all ROM formats.

### Alternative F: Include Single-Stream Compressed File Metadata (Bzip2, XZ/LZMA, Zstandard)

- **Pros**: Covers every row in `metadata-gaps.md` by placing compression parameters in `stat.volume`.
- **Cons**: Adds format-specific compression-stream parsing for formats that lack archive-style member metadata.
- **Reason for Rejection**: Single-stream compressed files are out of scope for this overhaul.

### Alternative G: Store `volume` Metadata Directly Inside `ROMFSImage.metadata`

- **Pros**: Avoids adding a separate `volume_metadata` property to `ROMFSImage`.
- **Cons**: Couples `volume.json` to `stat_entry()` and forces `meta.json` generation to copy and strip `'volume'` from root entries.
- **Reason for Rejection**: A dedicated `volume_metadata` property on `ROMFSImage` (and container root `Directory`), injected into `stat_entry()`
  under `'volume'` when non-empty, keeps `volume.json` and `meta.json` separated.

--------------------------------------------------------------------------------

## Non-Functional Requirements

- **Concurrency & Thread Safety**: All newly written code MUST be thread-safe (including on free-threaded Python builds): `_frit/` virtual files are
  immutable once built on mount, and all `_frit/parts/` and filesystem stream reads MUST acquire `frit.core.util.stream_lock()` around seek+read
  sequences. Existing FUSE (`nothreads=True`) and Dokany (`SingleThread = 1`) mount backends remain single-threaded in this work.
- **Memory & Startup Latency**: Eagerly generating `_frit/info.json` and `_frit/<name>/meta.json` during mount initialization trades upfront mount
  time (communicated via a CLI progress bar/spinner and mitigated by `rom_cache` reuse) and in-memory JSON storage to avoid post-mount
  metadata-generation stalls on `getattr`/`read`. `_frit/parts/` streams directly without buffering.
- **Backward Compatibility & Cache Invalidation**: Moving mounted container entries under `fs0/` and removing legacy `<name>.sanitized_paths.json`
  files are intentional breaking changes. Renaming ROM parts in `arcade`, `a7800`, `snes`, and `midp` changes component identities and MUST be paired
  with `ROMInfoCacheAction.REFRESH_ALL` in `formats/__init__.py`.

## Risks & Mitigations

- **Eager mount startup latency on uncached multi-GB optical ROMs**: Mitigated by consulting the persistent ROM disk cache (`rom_info`) when enabled
  and displaying phased progress (`Scanning filesystem`, `Computing info/hashes`, `Mounting`) so users can cancel cleanly.
- **Decompression bombs / unrecorded member sizes in containers**: Mitigated by using `recorded_size` (or `null` when unrecorded) in `meta.json`
  instead of draining streams via `File.size()` during mount initialization.
- **POSIX `<filename>:<stream_name>` filename collisions and length limits**: Mitigated by performing POSIX stream projection inside
  `VirtualMountTree` / `_sanitize.py` so collision disambiguation, `MAX_NAME_LENGTH` truncation, and `sanitized_paths.json` recording run through one
  path.
- **Native library metadata limitations (`lhasa`, `7zip`)**: Mitigated by bounding `lha`, `cab`, `arj`, and `xar` metadata strictly to what the
  vendored native libraries expose, without writing custom duplicate binary parsers.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

### Phase 1: ROM Part Naming Standardization & Cache Invalidation

1. `packages/frit-core/frit/core/rom/base.py` (Modify)
   - **Scope**: Core `ROM` base class.
   - **Changes**: Add part-name validation enforcing host-safe single-segment names (`^[a-z0-9][a-z0-9_]*$`, no leading `_`, no Windows reserved
     names, plus documented legacy exception for existing fixed PSP EBOOT section names), raising `ValueError` on violation.
2. `packages/frit-core/frit/core/formats/arcade/arcade.py` (Modify)
   - **Scope**: Arcade ROM format plugin.
   - **Changes**: Replace `/`-joined member paths with 0-based `file{i:02}` part names; retain original member paths in part metadata / `.info`.
3. `packages/frit-core/frit/core/formats/atari/a7800.py` (Modify)
   - **Scope**: Atari 7800 CDF ROM format plugin.
   - **Changes**: Replace CDF descriptor relative paths with 0-based `file{i:02}` part names; retain original paths in part metadata / `.info`.
4. `packages/frit-core/frit/core/formats/nintendo/snes.py` (Modify)
   - **Scope**: SNES BML manifest ROM format plugin.
   - **Changes**: Replace `node.file_name` part names with `manifest` / 0-based `file{i:02}` part names; retain original filenames in part metadata /
     `.info`.
5. `packages/frit-core/frit/core/formats/j2me/midp.py` (Modify)
   - **Scope**: J2ME MIDP ROM format plugin.
   - **Changes**: Replace host `.jad`/`.jar` filenames with fixed `jad` and `jar` part names; retain original filenames in part metadata / `.info`.
6. `packages/frit-core/frit/core/formats/__init__.py` (Modify)
   - **Scope**: Built-in ROM format plugin registry & cache actions.
   - **Changes**: Update `rom_info_cache_action()` for the `arcade`, `a7800`, `snes`, and `midp` format plugins to return
     `ROMInfoCacheAction.REFRESH_ALL`.
7. `packages/frit-core/frit/core/formats/AGENTS.md` & `doc/designs/rom.md` (Modify)
   - **Scope**: Format implementation rules and ROM design documentation.
   - **Changes**: Document the host-safe ROM part-naming standard and `_frit` reservation, and cross-link `doc/designs/rom.md` to this design.
8. `tests/core/formats/` (Modify / Add)
   - **Scope**: Part-naming compliance and cache-action tests.
   - **Changes**: Add host-safety / no-leading-`_` compliance tests across all built-in ROM formats plus updated tests and
     `ROMInfoCacheAction.REFRESH_ALL` tests for `arcade`, `a7800`, `snes`, and `midp`.

### Phase 2: Core `volume_metadata`, `streams`, Container Symlinks & Unified `stat`

9. `packages/frit-core/frit/core/rom/base.py` (Modify)
   - **Scope**: `ROMFSImage` and `ROMFSFile` base classes.
   - **Changes**: Add `volume_metadata: Mapping[str, object]` property on `ROMFSImage` (default empty `frozendict`) and `streams: Mapping[str,
     ROMFSFile]` property on `ROMFSFile` (default empty `frozendict`).
10. `packages/frit-core/frit/core/rom/fs/access.py` (Modify)
    - **Scope**: Shared ROM filesystem `stat` helper.
    - **Changes**: Update `stat_entry()` to inject `'volume': dict(entry.volume_metadata)` when `isinstance(entry, ROMFSImage)` and
      `entry.volume_metadata` is non-empty, and to report secondary streams in `entry.streams` under a reserved `'streams'` mapping
      (`{stream_name: stream.size}`, omitted when empty) in a JSON-serializable dict.
11. `packages/frit-core/frit/core/file/node.py` (Modify)
    - **Scope**: `Container`, `Archive`, and `CompressedFile` base classes.
    - **Changes**: Add `volume_metadata: Mapping[str, object]` on `Container` (default empty `frozendict`), `member_metadata(member: str) ->
      Mapping[str, object]` on `Archive` (default empty `frozendict`), and `entry_metadata: Mapping[str, object]` on `CompressedFile` (default empty
      `frozendict`).
12. `packages/frit-frontend-common/frit/frontend/_common/container.py` (Modify)
    - **Scope**: Shared container tree, symlink resolution, and `stat` helper for CLI and MCP.
    - **Changes**: Convert `Directory` from a `dict` type alias to a dataclass/class with `.children`, lazy `.metadata`, and `.volume_metadata` (on
      root); add lazy `.metadata` on `File`; add symlink resolution (`symlink_target`, `MAX_SYMLINKS = 40`, confined to container root) matching
      `frit.core.rom.fs.access`; add `stat_entry(name, entry)` returning JSON-serializable `stat` metadata (using `recorded_size` / `null` when
      unrecorded, and injecting `'volume'` on root when non-empty).
13. `packages/frit-frontend-cli/frit/frontend/cli/rom/fs.py` & `packages/frit-frontend-cli/frit/frontend/cli/container/fs.py` (Modify)
    - **Scope**: `frit rom fs stat` and `frit container` (`ls`, `stat`, `cat`, `cp`) CLI commands.
    - **Changes**: Update all `Directory`-as-`dict` callers in `container/fs.py` for the new `Directory` class; wire `frit container stat` to
      `frit.frontend._common.container.stat_entry()`; ensure `frit rom fs stat` outputs extended `stat_entry()` including `volume`.
14. `packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py` & `packages/frit-frontend-mcp/frit/frontend/mcp/tools/container.py` (Modify)
    - **Scope**: MCP `rom` and `container` fs tools.
    - **Changes**: Update `Directory` callers in `container.py`, return unified `stat_entry()` metadata (including `volume` on roots and in-scope
      format-specific fields), and update in-band tool descriptions.
15. `doc/designs/container.md`, `doc/designs/fs-cmds.md`, `doc/user/rom-fs.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/rom-fs.md` (Modify)
    - **Scope**: Design and user documentation for `stat`, `volume`, and container symlinks.
    - **Changes**: Document `Container.volume_metadata` / `Archive.member_metadata()` / `CompressedFile.entry_metadata` in `container.md`, container
      symlink support and `Directory` changes in `fs-cmds.md`, and extended `stat` / `volume` output and container symlink behavior in `doc/user/`.
16. `tests/core/rom/fs/`, `tests/frontend/_common/`, `tests/frontend/cli/`, `tests/frontend/mcp/` (Modify / Add)
    - **Scope**: Unit tests for `volume_metadata`, `streams`, `Directory` dataclass + lazy metadata, container symlinks, and CLI/MCP `stat` parity.

### Phase 3: Unified `cli/_mount/`, Eager `_frit/` Presentation & ADS Support

17. `packages/frit-frontend-cli/frit/frontend/cli/_mount/__init__.py` (Create — moved from `cli/rom/mount/__init__.py`)
    - **Scope**: Shared mount entrypoint for ROMs and containers.
    - **Changes**: Provide `mount_tree()` and platform backend dispatch (`_fuse.py`, `_dokan.py`).
18. `packages/frit-frontend-cli/frit/frontend/cli/_mount/_sanitize.py` (Create)
    - **Scope**: Shared host-path sanitizer and POSIX stream projector.
    - **Changes**: Extract host-safe name sanitization (unsafe characters, max length, Windows reserved names, collision suffixing), rename-map
      tracking, and POSIX `<filename>:<stream_name>` projection/collision handling.
19. `packages/frit-frontend-cli/frit/frontend/cli/_mount/_tree.py` (Create — refactored from `cli/rom/mount/_tree.py`)
    - **Scope**: Unified `VirtualMountTree`, `ReadOnlyTree` with `streams()`, and eager `_frit/` builder.
    - **Changes**: Present `fs0/`..`fsN/` (or `fs0/` for containers) alongside eagerly generated `_frit/` (`origin`, `format`, `info.json` with
      `rom_cache` reuse, per-fs `type`/`volume.json`/`meta.json`/`sanitized_paths.json`, and ROM `parts/` streaming every `rom.items()` entry at
      mount time under `stream_lock`), with a progress callback. Remove legacy `.sanitized_paths.json` root files. Support container symlinks
      identically to ROM symlinks.
20. `packages/frit-frontend-cli/frit/frontend/cli/_mount/_fuse.py` (Create — moved from `cli/rom/mount/_fuse.py`)
    - **Scope**: FUSE mount adapter (single-threaded, `nothreads=True`).
    - **Changes**: Consume `VirtualMountTree` (including POSIX-projected `<filename>:<stream_name>` entries from `_tree.py` / `_sanitize.py`).
21. `packages/frit-frontend-cli/frit/frontend/cli/_mount/_dokan.py` (Create — moved/extended from `cli/rom/mount/_dokan.py`)
    - **Scope**: Dokany mount adapter (Windows, single-threaded, `SingleThread = 1`).
    - **Changes**: Set `FILE_NAMED_STREAMS` in `GetVolumeInformation`, wire `FindStreams` on `DOKAN_OPERATIONS` with `WIN32_FIND_STREAM_DATA`, and
      handle `<filename>:<stream_name>:$DATA` lookup/open/read.
22. `packages/frit-frontend-cli/frit/frontend/cli/rom/mount/` (`__init__.py`, `_tree.py`, `_fuse.py`, `_dokan.py`) (Delete)
    - **Scope**: Replaced by `cli/_mount/`.
23. `packages/frit-frontend-cli/frit/frontend/cli/rom/fs.py` & `packages/frit-frontend-cli/frit/frontend/cli/container/fs.py` (Modify)
    - **Scope**: `frit rom fs mount` and `frit container mount`.
    - **Changes**: Wire both mount commands to `cli/_mount/` with progress bar/spinner, `rom_cache` reuse for ROMs, `fs0/` container root, and
      `--symlinks` support on container mounts; remove standalone `ContainerTree`.
24. `doc/designs/fs-cmds.md`, `doc/user/rom-fs.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/rom-fs.md` (Modify)
    - **Scope**: Mount design and user documentation.
    - **Changes**: Update `fs-cmds.md` to reflect `cli/_mount/`, container `fs0/` mount layout, `_frit/`, and ADS; document the unified `fs0/` +
      `_frit/` mount layout, `_frit/parts/`, ADS / `<filename>:<stream>` multi-stream access, and container `fs0/` mount layout in `doc/user/`.
25. `tests/frontend/cli/` (including moving/updating `tests/frontend/cli/rom/mount/`) (Modify / Add)
    - **Scope**: Mount, `_frit/`, ADS, and concurrency tests.
    - **Changes**: Move/update mount tests for `cli/_mount/`; add tests for eager `_frit/` generation, `_frit/parts/` streaming under `stream_lock`,
      uniform container/ROM sanitization, container `fs0/` + symlink mounts, FUSE `<filename>:<stream>`, and Dokany ADS.

### Phase 4: Native Metadata Bindings — `frit-native-7z`

26. `packages/frit-native-7z/` (`frit/native/seven_zip/_metadata.py` and native binding sources) (Modify)
    - **Scope**: Native 7-Zip extension.
    - **Changes**: Expose additional archive-level and member-level properties supported by vendored `7zip` (comments, host OS, cabinet-set IDs, XAR
      ownership/xattrs where available from `7zip`).
27. `tests/native/` (Modify / Add)
    - **Scope**: Native 7-Zip metadata tests.
    - **Changes**: Verify newly exposed archive and member metadata fields on Linux and Windows.

### Phase 5: Native Metadata Bindings — `frit-native-lhasa`

28. `packages/frit-native-lhasa/` (`frit/native/lhasa/_lhasa.pyi` and native binding sources) (Modify)
    - **Scope**: Native lhasa extension.
    - **Changes**: Expose member metadata supported by vendored `lhasa` (extended timestamps, permissions, Unix owner/group) alongside member names.
29. `tests/native/` (Modify / Add)
    - **Scope**: Native lhasa metadata tests.
    - **Changes**: Verify newly exposed LHA member metadata fields on Linux and Windows.

### Phase 6: Per-Format ROM Filesystem & Container Metadata Backfill

30. `packages/frit-core/frit/core/rom/fs/fat.py` (Modify)
    - **Scope**: FAT12/16 filesystem reader.
    - **Changes**: Populate `volume_metadata` (`label`, `bpb_label`, `serial`, `oem_name`); expose VFAT long names and 8.3 `short_name` alias in
      entry metadata.
31. `packages/frit-core/frit/core/rom/fs/iso9660.py` (Modify)
    - **Scope**: ISO 9660 / Joliet / ISO 13490 filesystem reader.
    - **Changes**: Populate `volume_metadata` (`system_id`, `volume_set_id`, `publisher`, `preparer`, `application_id`, `copyright_file`,
      `abstract_file`, `bibliographic_file`, `created`, `modified`, `expires`, `effective`); expose ISO 13490 parsed scalar extended attributes and
      expose existing `resource_fork` via `ROMFSFile.streams`.
32. `packages/frit-core/frit/core/rom/fs/udf.py` (Modify)
    - **Scope**: UDF filesystem reader.
    - **Changes**: Populate `volume_metadata` (`implementation_id`); expose `checkpoint`, decoded scalar extended attributes, and named streams via
      `ROMFSFile.streams`.
33. `packages/frit-core/frit/core/formats/apple/apple2.py` (Modify)
    - **Scope**: Apple ProDOS filesystem reader (`ProDOSImage`).
    - **Changes**: Expose `finder_type`, `finder_creator`, and extended-file `resource_fork` via `ROMFSFile.streams` (reporting
      `streams.resource_fork` size in `stat`).
34. `packages/frit-core/frit/core/rom/fs/cpm.py` (Modify)
    - **Scope**: CP/M Plus filesystem reader.
    - **Changes**: Populate `volume_metadata` (`label`, `label_flags`).
35. `packages/frit-core/frit/core/rom/fs/operafs.py` (Modify)
    - **Scope**: 3DO Opera filesystem reader.
    - **Changes**: Expose `unique_id`, `file_type`, and `flags` in entry metadata.
36. `packages/frit-core/frit/core/rom/fs/ctr.py` (Modify)
    - **Scope**: Nintendo 3DS ExeFS reader.
    - **Changes**: Expose recorded per-file `sha256` (lowercase hex) in entry metadata.
37. `packages/frit-core/frit/core/rom/fs/nitro.py` (Modify)
    - **Scope**: Nintendo DS NitroROM reader.
    - **Changes**: Expose `ram_address`, `ram_size`, `bss_size`, `static_init_start`, and `static_init_end` on overlay entries.
38. `packages/frit-core/frit/core/file/container/zip.py` (Modify)
    - **Scope**: ZIP container reader.
    - **Changes**: Expose archive `comment` in `volume_metadata`; expose timestamps, internal/external attributes, `creator_os`, `comment`, and
      Info-ZIP `uid`/`gid`/`mode` in `member_metadata()`.
39. `packages/frit-core/frit/core/file/container/tar.py` (Modify)
    - **Scope**: TAR / PAX container reader.
    - **Changes**: Expose `mode`, `uid`, `gid`, `owner`, `group`, timestamps, scalar PAX xattrs/ACLs, and `symlink_target` in `member_metadata()`.
40. `packages/frit-core/frit/core/file/container/_seven_zip.py`, `cab.py`, `arj.py`, `xar.py` (Modify)
    - **Scope**: Native 7-Zip-backed container readers (7z, CAB, ARJ, XAR).
    - **Changes**: Surface `attributes`, `created`, `accessed`, `modified`, and newly exposed Phase 4 `frit-native-7z` archive/member properties via
      `volume_metadata` and `member_metadata()`.
41. `packages/frit-core/frit/core/file/container/rar.py` (Modify)
    - **Scope**: RAR container reader.
    - **Changes**: Expose archive `comment` in `volume_metadata`; expose timestamps, `host_os`, `attributes`, `uid`, `gid`, and `symlink_target` /
      redirection metadata in `member_metadata()`.
42. `packages/frit-core/frit/core/file/container/lha.py` (Modify)
    - **Scope**: LHA container reader.
    - **Changes**: Map newly exposed Phase 5 `frit-native-lhasa` member metadata into `member_metadata()`.
43. `packages/frit-core/frit/core/file/container/gzip.py` (Modify)
    - **Scope**: Gzip container reader.
    - **Changes**: Expose `original_name`, `modified`, `comment`, `os`, `extra_flags`, and `extra` (`0x`-prefixed lowercase hex) in `entry_metadata`.
44. `doc/user/rom-fs.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/rom-fs.md`, `REUSE.toml` (Modify)
    - **Scope**: Per-format metadata user documentation and REUSE 3.3 compliance.
    - **Changes**: Document newly exposed per-format metadata fields in `doc/user/` and update `REUSE.toml` for any new non-commentable test fixtures
      or copyright years.
45. `tests/core/rom/fs/` & `tests/core/file/container/` (Modify / Add)
    - **Scope**: Per-format ROM filesystem and container metadata tests.
    - **Changes**: Add unit tests verifying `volume_metadata`, `streams`, and entry/member metadata for all 9 filesystems and 9 archive containers.

### Verification Plan

- **Unit & Integration Tests (Linux)**: `uv run --no-group pex-bootstrap --locked pytest --cov` (targeting 100% coverage on new/modified modules,
  plus a sandbox-safety check inside the standard sandbox).
- **Windows Verification (`ssh win-test`)**: Push `fs-overhaul` to `win-test` and run `pytest --basetemp D:\ai-workspace\frit\tmp\antigravity-<run>`
  to verify Dokany ADS (`FindStreams` / `:$DATA`), Windows reserved-name sanitization, native `7z`/`lhasa` builds, and
  `open_shared()`/`replace_file()` compliance.
- **Static Analysis, Linting & REUSE**: Run all Prek hooks (`ruff`, `mypy`, `bandit -c pyproject.toml -r .`, `rumdl check .`, `reuse lint`,
  `typos`, `uv lock --check`).

--------------------------------------------------------------------------------

Drafted with EGM.
