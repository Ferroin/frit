# FRIT ROM and Container Filesystem Commands and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Draft
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's read-only filesystem browsing, extraction, and host-mounting subsystem for both ROM
embedded filesystems and container archives/compressed files. It covers the shared path-resolution layers
(`frit.core.rom.fs.access` and `frit.frontend._common.container`), the CLI commands (`frit rom fs` and
`frit container ls|stat|cat|cp|mount`), the cross-platform read-only mount engine (`frit.frontend.cli.rom.mount` using
FUSE on UNIX-like systems and Dokany 2.x on Windows), and the corresponding MCP tools (`rom_fs_*` and
`container_ls|stat|cat|cp`).

Individual ROM filesystem parsers (such as ISO 9660, XDVDFS, OperaFS, and CD-i) belong to `doc/designs/rom.md`
(planned). Container format codecs, creation, verification, and conversion belong to `doc/designs/container.md`
(planned). Shared CLI/MCP framework mechanics and automatic softpatching are covered in
[doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md), and
[doc/designs/autopatch.md](autopatch.md).

## Glossary

- **Container Tree:** An in-memory read-only directory tree (`Directory` mapping names to nested `Directory` or `File`
  objects) built over a FRIT `Archive` or `CompressedFile` without decompressing member payloads.
- **Dokany 2.x:** User-mode filesystem driver and library (`dokan2.dll`) used via `ctypes` on Windows to mount
  read-only virtual trees at a drive letter or empty NTFS directory.
- **FUSE (Filesystem in Userspace):** Kernel/user-space filesystem interface accessed via `mfusepy` (optional `mount`
  extra of `frit-frontend-cli`) on UNIX-like operating systems.
- **Mount Extra:** Optional dependency group (`frit-frontend-cli[mount]`) providing `mfusepy` for FUSE mounting on
  UNIX-like hosts.
- **ReadOnlyTree:** Platform-independent protocol defining read-only lookup, directory enumeration, attribute, symlink,
  open, read, and release operations shared by the FUSE and Dokany mount backends.
- **ROMFSImage:** A named ROM part representing a parsed embedded filesystem root (`ROMFSDir` and `ROMFSFile` nodes).
- **Sanitized Path Report:** A virtual JSON file (`<fs>.sanitized_paths.json`) synthesized at a mounted ROM's virtual
  root whenever host-compatibility sanitization renames or truncates any entry in that filesystem.
- **Virtual Root:** The top-level `/` directory presented by `rom fs` commands and tools, containing one directory per
  named `ROMFSImage` part exposed by a ROM.

## The Problem

ROM images (optical discs, cartridge filesystems, floppy images) and container files (ZIP, 7z, tar, gzip, zstd, etc.)
both expose hierarchical trees of files, directories, and—for ROM filesystems—symbolic links and rich metadata such as
timestamps or resource forks. Users and automation clients frequently need to list contents, inspect metadata, read
byte ranges, extract subtrees, or browse images with native OS tools without mutating source files.

Exposing these trees reliably across CLI, MCP, POSIX, and Windows requires solving four recurring problems:

1. **Unified navigation across heterogeneous sources:** ROMs may contain multiple named filesystem parts (such as
   separate partitions or tracks), while containers range from single-file compressed streams to nested archives.
   Callers need consistent POSIX path semantics and root-escape prevention across both.
2. **Safe extraction onto host filesystems:** Untrusted or legacy images can contain path traversal components (`..`),
   NUL bytes, Windows reserved device names (`CON`, `NUL`, etc.), colliding paths, symlink loops, or destinations that
   already exist or are host symlinks/junctions.
3. **Cross-platform host mounting:** Mounting a ROM or container read-only requires translating virtual trees to FUSE
   on UNIX-like hosts and Dokany 2.x on Windows, sanitizing host-illegal characters and overly long names without
   losing provenance, and rewriting ROM symlinks so they remain confined to their containing ROM filesystem.
4. **Bounded remote access for MCP clients:** MCP clients without local filesystem access need to inspect and read
   embedded files in Base64 while respecting `mcp.max-cat-size` via byte-range (`offset`/`length`) reads, whereas
   recursive extraction to server disk must be gated behind `mcp.local-files`.

## Goals

- **Consistent POSIX browsing:** Provide `ls`, `stat`, `cat`, and `cp` across both ROM filesystems and containers in
  both the CLI and MCP server, plus read-only `mount` in the CLI.
- **Pre-validated, non-destructive extraction:** Validate the entire copy plan before creating any directory or file,
  never overwrite existing files, reject link destinations and unsafe entry names, and merge existing directories.
- **Confined symbolic link handling:** Keep ROM symlink resolution confined to the containing filesystem with a
  bounded hop limit (`MAX_SYMLINKS = 40`), and support configurable CLI symlink modes (`auto`, `link`, `resolve`,
  `contents`).
- **Shared cross-platform mount engine:** Reuse a single `ReadOnlyTree` protocol and FUSE/Dokany backend pair for both
  `rom fs mount` and `container mount`, with deterministic name sanitization and provenance reporting.
- **Safe, bounded MCP reads and writes:** Support byte-range reads capped by `mcp.max-cat-size` for `rom_fs_cat` and
  `container_cat`, and gate server-local extraction (`rom_fs_cp`, `container_cp`) behind `mcp.local-files`.

## Non-Goals

- **Write-enabled mounts or in-place image editing:** All mounts and browsing commands are strictly read-only.
- **MCP host mounting:** Mounting is a long-lived, foreground OS operation and is intentionally omitted from MCP tools.
- **Container symbolic link support:** FRIT's container tree model represents files and directories only; container
  commands do not expose archive symlinks.
- **Implementing ROM filesystem or container codecs:** Format parsing and container creation/conversion belong to
  `doc/designs/rom.md` and `doc/designs/container.md`.

## Open Questions

None. This document captures the existing implementation of ROM and container filesystem commands, host mounting, and
MCP tools across `frit-core`, `frit-frontend-common`, `frit-frontend-cli`, and `frit-frontend-mcp`.

## Critical User Journeys (CUJs)

### CUJ 1: Browsing and Extracting Files from a Patched ROM (CLI)

- **Given:** A disc ROM `game.iso` with an optional sidecar patch and a named filesystem part `fs0`.
- **When:** The user runs `frit rom fs ls game.iso /`, `frit rom fs stat game.iso fs0/boot.bin`,
  `frit rom fs cat game.iso fs0/boot.bin > boot.bin`, or `frit rom fs cp game.iso fs0 extracted/`.
- **Then:** `ls` lists the virtual root's filesystem parts, `stat` reports entry metadata (size, type, timestamps),
  `cat` streams raw bytes to stdout ignoring `--output-format`, and `cp` validates the entire tree before extracting
  into `extracted/` with optional progress reporting and without overwriting existing files.

### CUJ 2: Browsing and Extracting Container Contents (CLI)

- **Given:** An archive `pack.zip` containing `dir/rom.nes` or a compressed file `rom.nes.gz`.
- **When:** The user runs `frit container ls pack.zip`, `frit container stat pack.zip/dir/rom.nes`,
  `frit container cat rom.nes.gz > rom.nes`, or `frit container cp pack.zip/dir out/`.
- **Then:** FRIT resolves either `CONTAINER/MEMBER` or `CONTAINER MEMBER` syntax, lists/stats entries using recorded
  uncompressed sizes when available, streams decompressed bytes on `cat`, and extracts safely on `cp`.

### CUJ 3: Mounting a ROM or Container Read-Only (CLI)

- **Given:** A ROM image with an embedded filesystem (or a container archive) and an empty mountpoint directory (or
  drive letter / empty NTFS directory on Windows).
- **When:** The user runs `frit rom fs mount game.iso /mnt/rom` or `frit container mount pack.zip /mnt/pack`.
- **Then:** FRIT mounts the virtual tree read-only in the foreground using FUSE (UNIX) or Dokany 2.x (Windows) until
  unmounted or interrupted. For ROM mounts where any entry name is sanitized for host compatibility, FRIT prints a
  warning to stderr and exposes `<fs>.sanitized_paths.json` at the mount root mapping mounted paths to original paths.

### CUJ 4: Remote Inspection and Bounded Extraction via MCP

- **Given:** An MCP client inspecting a ROM or container submitted via Base64 (or local `file_path` when
  `mcp.local-files` is enabled).
- **When:** The client calls `rom_fs_list`/`container_ls`, `rom_fs_stat`/`container_stat`, and `rom_fs_cat`/
  `container_cat` with `offset` and `length` parameters, or calls `rom_fs_cp`/`container_cp` to extract to a local
  destination.
- **Then:** Listing and stat tools return structured metadata; `cat` tools return Base64 payloads bounded by
  `mcp.max-cat-size` (instructing clients to read in ranges when exceeded); `cp` tools succeed only when
  `mcp.local-files` is enabled and validate all output paths before writing.

## Technical Plan (Architecture)

The subsystem is organized into four layers: shared tree/path resolution, CLI command frontends, a shared read-only
mount engine, and MCP tool adapters.

### High-Level System Architecture

```text
+----------------------------------+    +------------------------------------+
| CLI Frontends                    |    | MCP Frontends                      |
| - rom fs {ls,stat,cat,cp,mount}  |    | - rom_fs_{list,stat,cat,cp}        |
| - container {ls,stat,cat,cp,mnt} |    | - container_{ls,stat,cat,cp}       |
+--------+-----------------+-------+    +---------+-----------------+--------+
         |                 |                      |                 |
         v                 v                      v                 v
+-----------------+ +---------------+    +-----------------+ +---------------+
| ROM FS Access   | | Container     |    | Shared MCP Copy | | MCP Worker &  |
| frit.core.rom   | | Tree          |    | Validation      | | max-cat-size  |
| .fs.access      | | _common       |    | (ToolContext)   | | Enforcement   |
+--------+--------+ | .container    |    +-----------------+ +---------------+
         |          +-------+-------+
         |                  |
         +--------+---------+
                  | (CLI mount only)
                  v
    +-----------------------------------------+
    | ReadOnlyTree Protocol (rom/mount/_tree) |
    | - MountTree (ROMs, name sanitization)   |
    | - ContainerTree (containers, handles)   |
    +--------------------+--------------------+
                         |
          +--------------+--------------+
          |                             |
          v                             v
+-------------------+         +--------------------+
| FUSE Backend      |         | Dokany 2.x Backend |
| (UNIX / mfusepy)  |         | (Windows / ctypes) |
+-------------------+         +--------------------+
```

### Shared Path Resolution and Tree Models

- **ROM filesystem access (`frit.core.rom.fs.access`):** Builds a virtual root mapping each named `ROMFSImage` part of
  a `ROM` to its root directory. Path resolution splits POSIX `/` paths, rejects escapes above `/`, always follows
  intermediate symbolic links, and follows a final symlink only when `follow=True` or the path ends with `/`. Symlink
  targets are confined to the containing filesystem (absolute targets restart from that filesystem's root and `..`
  stops at it), and resolution fails with `ValueError` on dangling links or after `MAX_SYMLINKS = 40` hops.
  `list_entries()` reports `name`, `type` (`file`, `directory`, or `symlink`), and `target` (for symlinks).
  `stat_entry()` copies entry metadata, replaces `symlink_target` with `type: symlink` and `target`, reports embedded
  metadata `ROMFSFile` objects (such as `resource_fork`) by `<key>_size`, and sets unknown directory sizes to `null`.
- **Container trees (`frit.frontend._common.container`):** `container_tree()` builds an in-memory `Directory` tree for
  `Archive` and `CompressedFile` nodes without opening member streams (raising `UnsupportedContainerError` for other
  containers and `ValueError` for conflicting archive member paths). `File.size()` returns the container's recorded
  uncompressed size when available, falling back to an end-seek or 1 MiB chunked read. `resolve_entry()` resolves
  POSIX paths beneath the container root, rejecting `..` escapes above root and trailing `/` on files.

### CLI Commands (`rom fs` and `container`)

- **ROM filesystem group (`frit rom fs`):** Registers `ls`, `stat`, `cat`, `cp`, and `mount`, all sharing standard
  ROM-loading options (`ArchivePath` `ROMFILE`, `--format`, `--patch`/`-p`, `--patch-format`,
  `--autopatch/--no-autopatch`, and format exclusions).
  - `ls` and `stat` do not follow a final symlink and emit formatted output via `emit_output()`.
  - `cat` streams raw bytes in 1 MiB chunks directly to stdout (ignoring `--output-format`), supports
    `--symlinks resolve|contents` (default `resolve`), and suppresses progress spinners (`quiet=True`).
  - `cp` supports `--symlinks auto|link|resolve|contents` (default `auto`: `link` when host symlink creation works,
    `resolve` otherwise) and `--progress/--no-progress`. It plans the entire recursive copy before writing, rejecting
    existing files, symlink destinations, non-directory collisions, and unsafe names, while merging existing
    directories and creating missing parent directories. Under `resolve`, dangling links and directory cycles are
    skipped with warnings. On Windows, symlink targets replace `/` with `\` and record `target_is_directory`.
  - `mount` supports `--symlinks auto|link|resolve|contents` (default `auto`: `link` on UNIX, `resolve` on Windows
    because Dokany 2.x cannot present symlinks) and validates that non-Windows mountpoints are existing directories.
- **Container filesystem commands (`frit container ls|stat|cat|cp|mount`):** Mounted directly under `frit container`
  with `--format` and `--exclude-container-formats`.
  - `ls`, `stat`, `cat`, and `cp` accept combined `CONTAINER[/MEMBER]` syntax (split via `split_container_path`) or
    separate `CONTAINER [MEMBER]` arguments; `cp` also accepts the legacy three-argument `cp CONTAINER MEMBER
    DESTINATION` form and `--progress/--no-progress`.
  - `cp` validates the entire copy plan before writing, rejecting symlink/junction destinations, existing files, path
    collisions, and unsafe or Windows-reserved names, while merging existing directories.
  - `mount` builds a `ContainerTree` (caching measured sizes per entry, opening independent member streams per handle
    under a lock, and performing case-insensitive lookup on Windows) and delegates to the shared mount engine.

### Cross-Platform Read-Only Mount Engine

Both `rom fs mount` and `container mount` implement the `ReadOnlyTree` protocol and pass their tree to `mount_tree()`:

- **ROM `MountTree` sanitization and symlinks:** Before mounting, `MountTree` scans the entire virtual root to produce
  a read-only name index. It replaces invalid characters (`/\0`, plus Windows `\:*?"<>|`, ASCII control characters
  `< 32`, trailing spaces/dots, and reserved names when `casefold=True`) with `_`, replaces `.`/`..`/empty names with
  underscores, truncates names to `MAX_NAME_LENGTH = 255` (UTF-8 bytes on UNIX, UTF-16 code units on Windows), and
  resolves collisions with `_N` suffixes after reserving valid unchanged names first. Whenever any path in a
  filesystem changes, `MountTree` emits a warning to stderr and synthesizes `<fs>.sanitized_paths.json` at the virtual
  root. In `link` mode, `readlink()` rewrites absolute targets into relative paths anchored at the containing
  filesystem root and maps target components to their sanitized aliases. Concurrent reads on shared `ROMFSFile`
  streams are serialized per stream via `stream_lock()`.
- **UNIX FUSE backend (`_fuse.py`):** Uses `mfusepy` (requiring the optional `mount` extra). Mounts foreground,
  single-threaded, read-only, with `fsname=frit:<name>` (escaping `\` and `,`), Linux `subtype=frit`, nanosecond
  timestamps, caller UID/GID ownership, and `EROFS` for non-read-only opens.
- **Windows Dokany 2.x backend (`_dokan.py`):** Uses pure `ctypes` bindings against `dokan2.dll` (`DOKAN_VERSION = 200`,
  `SingleThread = 1`, `DOKAN_OPTION_WRITE_PROTECT`), presenting a read-only `FRIT` volume. It polls
  `DokanWaitForFileSystemClosed` every 500 ms so `KeyboardInterrupt` calls `DokanRemoveMountPoint()` and shuts down
  cleanly.

### MCP Filesystem Tools

- **ROM tools (`rom_fs_list`, `rom_fs_stat`, `rom_fs_cat`, `rom_fs_cp`):** Accept single-file Base64, multi-file
  `files` mappings, or server-local `file_path` (always `autopatch=False`). `rom_fs_list` and `rom_fs_stat` do not
  follow a final symlink; `rom_fs_cat` follows symlinks, validates nonnegative `offset`/`length`, enforces
  `mcp.max-cat-size`, and returns Base64 bytes; `rom_fs_cp` (local-only, requiring `mcp.local-files`) resolves with
  `follow=False` and writes symlinks as UTF-8 text files containing their target string.
- **Container tools (`container_ls`, `container_stat`, `container_cat`, `container_cp`):** Accept Base64 or local
  `file_path`. `container_ls` sorts entries by name; `container_stat` reports `name`, `type`, and uncompressed `size`
  (`null` for directories); `container_cat` enforces nonnegative `offset`/`length` and `mcp.max-cat-size` (checking
  `recorded_size` up front when available and capping reads to `limit + 1` bytes otherwise); `container_cp` (local-only,
  requiring `mcp.local-files`) extracts trees through the shared `ToolContext` copy validator and atomic file writer.

## Alternatives Considered

### Alternative A: Separate Mount Backends for ROMs and Containers

Implementing independent FUSE and Dokany adapters for `rom fs mount` and `container mount`.

- **Pros:** Slight simplification in each adapter without a shared protocol.
- **Cons:** Duplicates ctypes Dokany structures, FUSE option escaping, NTSTATUS/errno translation, and signal
  handling across two codepaths.
- **Reason for Rejection:** Abstracting both behind `ReadOnlyTree` keeps platform mount code in one place and allows
  cross-platform unit testing of the Dokany bindings using a stand-in library.

### Alternative B: Streaming Extraction Without Pre-Validation

Creating directories and writing files incrementally during `cp` traversal without building an upfront plan.

- **Pros:** Lower memory overhead for trees with millions of entries and faster time-to-first-byte.
- **Cons:** Unsafe names, destination collisions, or symlink targets discovered mid-copy would leave partially
  extracted directory trees on disk.
- **Reason for Rejection:** Pre-validating the full copy plan guarantees that collisions, link destinations, and unsafe
  names fail before any filesystem mutation occurs.

### Alternative C: Allowing Arbitrary Unbounded `cat` Responses in MCP

Returning full file contents from `rom_fs_cat` and `container_cat` without `mcp.max-cat-size` or byte-range
parameters.

- **Pros:** Simpler tool signatures without `offset` and `length`.
- **Cons:** A single tool call on a multi-gigabyte optical disc asset would exhaust server memory and exceed MCP
  transport/client payload limits.
- **Reason for Rejection:** Enforcing `mcp.max-cat-size` with `offset`/`length` range reads bounds memory and response
  size while still allowing clients to read large files in chunks.

## Non-Functional Requirements

- **Read-only access:** All ROM and container filesystem commands, mounts, and MCP tools MUST NOT modify source ROMs
  or containers.
- **Non-destructive extraction:** `cp` commands and tools MUST validate all target paths before writing, MUST NOT
  overwrite existing files, and MUST reject symlink or junction destinations and unsafe entry names.
- **Bounded symlink traversal:** ROM symlink resolution MUST confine targets to their containing filesystem and MUST
  terminate with an error after `MAX_SYMLINKS` (40) hops.
- **Bounded MCP binary reads:** `rom_fs_cat` and `container_cat` MUST reject negative `offset`/`length` values and MUST
  enforce `mcp.max-cat-size` when configured.
- **Local-file access gating:** `rom_fs_cp` and `container_cp` MUST require `mcp.local-files` to be enabled.
- **Thread-safe mount reads:** `MountTree` and `ContainerTree` MUST synchronize handle tables and shared stream reads.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Mid-copy I/O failure during extraction:** Although `cp` pre-validates names and collisions, an I/O error or
  corrupt archive payload during streaming can leave partially created directories or earlier files on disk.
  - *Mitigation:* Individual output files are written via atomic `new_output()` / `outputs.file()` helpers so no
    half-written file replaces an existing target.
- **Host mount interruption or missing OS driver:** Users may invoke `mount` without `mfusepy` (UNIX) or `dokan2.dll`
  (Windows), or kill the process abruptly leaving a stale mountpoint.
  - *Mitigation:* Missing bindings or drivers raise clear `ClickException` diagnostics; both backends run in the
    foreground, and Dokany polls every 500 ms to unmount cleanly on `KeyboardInterrupt`.
- **TOCTOU between copy planning and writing:** Another process could create a conflicting file or symlink at the
  destination between `_plan()` and `_copy()`.
  - *Mitigation:* `new_output()` / `outputs.file()` refuse to overwrite existing files when creating each target.

### Security Implications

- **Path traversal and host-illegal names from untrusted images:** Malicious ROMs or archives can embed `..`, path
  separators, NUL bytes, or Windows reserved names (`CON`, `NUL`, etc.).
  - *Mitigation:* Extraction rejects unsafe names during planning (`_host_name` / `copy_name` / ROM `cp` check), and
    `MountTree` sanitizes unsafe characters, reserved names, and overly long components before mounting.
- **Symlink escape and infinite loops in ROM filesystems:** Crafted symlinks could attempt to escape the virtual root
  or loop indefinitely.
  - *Mitigation:* `frit.core.rom.fs.access` confines targets to the containing filesystem and caps hops at 40;
    `MountTree` rewrites absolute symlink targets to relative paths within the mounted filesystem; `rom fs cp` skips
    directory cycles and dangling links in `resolve` mode.
- **Unbounded decompression or memory exhaustion in MCP:** Crafted compressed files without recorded sizes could
  expand beyond `mcp.max-cat-size`.
  - *Mitigation:* `container_cat` caps reads to `limit + 1` bytes before checking `check_cat_size()`, and `rom_fs_cat`
    checks the requested slice size against `max_cat_size` before reading.
- **Unauthorized server filesystem writes via MCP:** Extraction tools write files to the server host.
  - *Mitigation:* `rom_fs_cp` and `container_cp` are registered in `LOCAL_ONLY_TOOLS` (gated by `mcp.local-files`) and
    validate paths through `ToolInputs.local_path()` and `ToolContext.copy_tree()`.

### Scalability Limits

- **Full-tree pre-scan before mounting or copying:** `MountTree._scan()`, `container_tree()`, and `cp` planning load
  all directory entries into memory upfront.
  - *Mitigation:* Only metadata/path structures are materialized (file payloads are opened lazily on read); `File.size`
    uses recorded container sizes when available to avoid decompressing payloads during `stat` or progress sizing.
- **Single-threaded mount request processing:** Both FUSE (`nothreads=True`) and Dokany (`SingleThread=1`) process
  filesystem callbacks sequentially, and `container_cat` seeks into non-seekable streams by reading and discarding
  `offset` bytes.
  - *Mitigation:* Sequential processing avoids backend thread contention on shared underlying ROM/archive streams;
    callers needing high-throughput batch extraction can use `cp`.

## Future Improvements

- **Consistent container name validation:** Align `rom fs cp` name checks with `container cp` and MCP `copy_name()` by
  also rejecting Windows reserved device names (`ntpath.isreserved`) and destination junctions on Windows.
- **Optional container mount name sanitization:** Extend `MountTree`-style path sanitization and
  `.sanitized_paths.json` reporting to `ContainerTree` (which currently hides entries failing `_host_name()`).
- **Seekable stream fast path in `container_cat`:** Use `stream.seek(offset)` when supported by the container stream
  instead of always reading and discarding `offset` bytes.

## Additional Resources

- User ROM filesystem overview: [doc/user/rom-fs.md](../user/rom-fs.md)
- User CLI ROM filesystem guide: [doc/user/cli/rom-fs.md](../user/cli/rom-fs.md)
- User MCP ROM filesystem guide: [doc/user/mcp/rom-fs.md](../user/mcp/rom-fs.md)
- User CLI guide: [doc/user/cli/README.md](../user/cli/README.md)
- User MCP guide: [doc/user/mcp/README.md](../user/mcp/README.md)
- CLI framework design: [doc/designs/cli-base.md](cli-base.md)
- MCP server design: [doc/designs/mcp-base.md](mcp-base.md)
- Automatic softpatching design: [doc/designs/autopatch.md](autopatch.md)

--------------------------------------------------------------------------------

## Detailed Implementation Plan

This is a baseline design document for an existing implementation; no code changes are proposed here. Future changes
to files under `doc/` are covered by `REUSE.toml` (`CC-BY-SA-4.0`, `Copyright (c) 2026 Austin S. Hemmelgarn`).

### Existing Implementation Inventory

#### 1. Shared Path Resolution and Container Tree

- **`packages/frit-core/frit/core/rom/fs/access.py`**: Implements `MAX_SYMLINKS` (40), `symlink_target()`,
  `resolve_path()`, `resolve_entries()`, `follow_link()`, `list_entries()`, and `stat_entry()`.
- **`packages/frit-frontend-common/frit/frontend/_common/container.py`**: Implements `UnsupportedContainerError`,
  `File` (with `recorded_size` and `size()`), `Directory`, `Entry`, `container_tree()`, and `resolve_entry()`.

#### 2. CLI Commands and Read-Only Mount Engine

- **`packages/frit-frontend-cli/frit/frontend/cli/rom/fs.py`**: Implements `FS` command group (`ls`, `stat`, `cat`,
  `cp`, `mount`), `_plan()`, `_copy()`, `_symlinks_supported()`, and `_mount_symlinks_supported()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/container/fs.py` and `__init__.py`**: Implement `ContainerTree` and
  `LS`, `STAT`, `CAT`, `CP`, and `MOUNT` commands registered on `frit container`.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/__init__.py`**: Implements `mount_rom()` and `mount_tree()`
  dispatching to `_dokan` on Windows and `_fuse` on UNIX-like hosts.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_tree.py`**: Implements `ReadOnlyTree`, `Kind`,
  `Attributes`, `MountTree`, `_PathReport`, `timestamp_ns()`, and `link_target()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_fuse.py`**: Implements `FuseOperations` and FUSE `mount()`
  via `mfusepy`.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_dokan.py`**: Implements Dokany 2.x `ctypes` structures,
  `DokanCallbacks`, `load_library()`, and Windows `mount()`.

#### 3. MCP Tools and Shared Helpers

- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py`**: Implements `rom_fs_list`, `rom_fs_stat`,
  `rom_fs_cat`, and `rom_fs_cp`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/container.py`**: Implements `container_ls`, `container_stat`,
  `container_cat`, and `container_cp`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/_context.py`**: Implements `ToolContext.copy_name()`,
  `copy_destination()`, and `copy_tree()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_worker.py` and `_dispatch.py`**: Implement `rom_fs_list()`,
  `rom_fs_stat()`, `rom_fs_cat()`, `check_cat_size()`, and `LOCAL_ONLY_TOOLS` gating for `rom_fs_cp` and
  `container_cp`.

#### 4. Documentation and Test Suite Coverage

- **`doc/user/rom-fs.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/rom-fs.md`**: User documentation for ROM filesystem
  access across core concepts, CLI, and MCP.
- **`tests/core/rom/fs/test_access.py`**: Tests virtual root resolution, symlink confinement, `MAX_SYMLINKS`,
  `list_entries()`, and `stat_entry()`.
- **`tests/frontend/_common/test_container.py`**: Tests `container_tree()`, `resolve_entry()`, `File.size()`, and
  conflicting/unsupported container errors.
- **`tests/frontend/cli/rom/test_fs.py`**: Tests `rom fs ls|stat|cat|cp|mount`, symlink modes, Windows symlink probing,
  collision/safety checks, and mount error handling.
- **`tests/frontend/cli/container/test_fs.py`**: Tests `container ls|stat|cat|cp|mount`, combined and legacy argument
  forms, progress reporting, path validation, and mount error handling.
- **`tests/frontend/cli/rom/mount/test___init__.py`, `test__tree.py`, `test__fuse.py`, `test__dokan.py`**: Test mount
  dispatch, `MountTree` sanitization/reporting/symlink rewriting, FUSE callbacks, and Dokany 2.x ctypes bindings.
- **`tests/frontend/mcp/test_fs.py`, `test_workflows.py`, and `tools/test_coverage_gaps.py`**: Test `rom_fs_*` and
  `container_ls|stat|cat|cp`, byte-range reads, `max-cat-size` enforcement, symlink handling, and `mcp.local-files`
  gating.

### Verification Plan

For documentation-only updates, run the repository documentation and licensing checks (`reuse lint` must run last):

```bash
uv run --no-group pex-bootstrap --locked rumdl check .
uv run --no-group pex-bootstrap --locked typos .
uv run --no-group pex-bootstrap --locked prek run detect-secrets --all-files
uv run --no-group pex-bootstrap --locked reuse lint
```

For future code changes affecting ROM or container filesystem commands and tools, run the targeted test suite
alongside static analysis:

```bash
uv run --no-group pex-bootstrap --locked pytest \
  tests/core/rom/fs/test_access.py \
  tests/frontend/_common/test_container.py \
  tests/frontend/cli/rom/test_fs.py \
  tests/frontend/cli/container/test_fs.py \
  tests/frontend/cli/rom/mount/ \
  tests/frontend/mcp/test_fs.py \
  tests/frontend/mcp/test_workflows.py \
  tests/frontend/mcp/tools/test_coverage_gaps.py
uv run --no-group pex-bootstrap --locked ruff check
uv run --no-group pex-bootstrap --locked mypy packages/ tests/
uv run --no-group pex-bootstrap --locked bandit -c pyproject.toml -r packages/
```

--------------------------------------------------------------------------------

*Bootstrapped from the existing implementation using the Elephant-and-Goldfish Model (EGM) workflow.*
