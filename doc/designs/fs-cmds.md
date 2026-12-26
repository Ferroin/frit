# FRIT ROM and Container Filesystem Commands and Tools

- **Author:** Austin S. Hemmelgarn
- **Status:** Accepted
- **Date:** 2026-12-26

--------------------------------------------------------------------------------

## Overview

This document describes FRIT's read-only filesystem browsing, extraction, and host-mounting subsystem for both ROM
embedded filesystems and container archives/compressed files. It covers the shared path-resolution layers
(`frit.core.rom.fs.access` and `frit.frontend._common.container`), the CLI commands
(`frit rom fs ls|stat|cat|cp|mount` and `frit container ls|stat|cat|cp|mount`), the cross-platform read-only mount
engine (`frit.frontend.cli.rom.mount` using FUSE on UNIX-like systems and Dokany 2.x on Windows), and the
corresponding MCP tools (`rom_fs_list|stat|cat|cp` and `container_ls|stat|cat|cp`).

This subsystem consumes `ROMFSImage`/`ROMFSDir`/`ROMFSFile` objects from `doc/designs/rom.md` (planned) and
`Archive`/`CompressedFile` container nodes from `doc/designs/container.md` (planned) as read-only inputs. Individual
ROM filesystem parsers and container codecs belong to those documents. Shared CLI/MCP framework mechanics and
automatic softpatching are covered in [doc/designs/cli-base.md](cli-base.md), [doc/designs/mcp-base.md](mcp-base.md),
and [doc/designs/autopatch.md](autopatch.md).

## Glossary

- **ArchivePath:** CLI path syntax (`archive.ext/member/path`) that addresses a member file inside a supported archive
  as if it were a filesystem path.
- **Container Mount Adapter (`ContainerTree`):** CLI class in `frit.frontend.cli.container.fs` implementing
  `ReadOnlyTree` over a container tree with handle tracking and cached entry sizes for `frit container mount`.
- **Container Tree:** The in-memory read-only `Directory`/`File` tree built by `frit.frontend._common.container` over
  a FRIT `Archive` or `CompressedFile` without decompressing member payloads.
- **Dokany 2.x:** User-mode filesystem driver and library (`dokan2.dll`) accessed via `ctypes` on Windows to mount
  read-only virtual trees at a drive letter or empty NTFS directory.
- **FUSE (Filesystem in Userspace):** Kernel/user-space filesystem interface on UNIX-like operating systems, accessed
  via the optional **Mount Extra**.
- **Mount Extra:** Optional dependency group (`frit-frontend-cli[mount]`) providing `mfusepy` for FUSE mounting on
  UNIX-like hosts.
- **ReadOnlyTree:** Platform-independent protocol defining read-only lookup, directory enumeration, attribute, symlink,
  open, read, and release operations shared by the FUSE and Dokany mount backends.
- **ROMFSImage:** A named ROM part representing a parsed embedded filesystem root (`ROMFSDir` and `ROMFSFile` nodes).
- **Sanitized Path Report:** A virtual JSON file (`<alias>.sanitized_paths.json`) synthesized at a mounted ROM's
  virtual root whenever host-compatibility sanitization renames or truncates any entry in that filesystem.
- **Virtual Root:** The top-level `/` directory presented by `rom fs` commands and tools, containing one directory per
  named `ROMFSImage` part exposed by a ROM.

## The Problem

ROM images (optical discs, cartridge filesystems, floppy images) and container files (ZIP, 7z, tar, gzip, zstd, etc.)
both expose hierarchical trees of files, directories, and—for ROM filesystems—symbolic links and filesystem metadata
such as timestamps or resource forks. Users and automation clients frequently need to list contents, inspect metadata,
read byte ranges, extract subtrees, or browse images with native OS tools without mutating source files.

Exposing these trees reliably across CLI, MCP, POSIX, and Windows requires solving four recurring problems:

1. **Unified navigation across heterogeneous sources:** ROMs may contain multiple named filesystem parts (such as
   separate partitions or tracks), while containers range from single-file compressed streams to nested archives.
   Callers need consistent POSIX path semantics and root-escape prevention across both.
2. **Safe extraction onto host filesystems:** Untrusted or legacy images can contain path traversal components (`..`),
   NUL bytes, Windows reserved device names (`CON`, `NUL`, etc.), colliding paths, or symlink loops; meanwhile, host
   destinations may already exist or be symlinks/junctions that extraction must not overwrite or traverse blindly.
3. **Cross-platform host mounting:** Mounting a ROM or container read-only requires translating virtual trees to FUSE
   on UNIX-like hosts and Dokany 2.x on Windows, sanitizing host-illegal characters and names exceeding host
   component-length limits without losing provenance, and rewriting ROM symlinks for the mounted view.
4. **Bounded remote access for MCP clients:** MCP clients without local filesystem access need to inspect and read
   embedded files in Base64 while respecting `mcp.max-cat-size` (configured in `frit-config`, see
   [doc/designs/mcp-base.md](mcp-base.md)) via byte-range (`offset`/`length`) reads, whereas recursive extraction to
   server disk must be gated behind `mcp.local-files`.

## Goals

- **Consistent POSIX browsing:** Provide `ls`/`list`, `stat`, `cat`, and `cp` across both ROM filesystems and
  containers in both the CLI and MCP server, plus read-only `mount` in the CLI.
- **Pre-validated, non-destructive extraction:** Validate the copy plan before creating any directory or file, never
  overwrite existing files, reject link destinations and unsafe entry names, and merge existing directories.
- **Confined symbolic link resolution:** Keep ROM symlink resolution confined to the containing filesystem with a
  bounded hop limit (`MAX_SYMLINKS = 40`), and expose configurable CLI symlink modes (`auto`, `link`, `resolve`,
  `contents`).
- **Shared cross-platform mount engine:** Reuse a single `ReadOnlyTree` protocol and FUSE/Dokany backend pair for both
  `rom fs mount` and `container mount`, with deterministic name sanitization and provenance reporting for ROM mounts
  (`MountTree`).
- **Safe, bounded MCP reads and writes:** Support byte-range reads capped by `mcp.max-cat-size` for `rom_fs_cat` and
  `container_cat`, and gate server-local extraction (`rom_fs_cp`, `container_cp`) behind `mcp.local-files`.

## Non-Goals

- **Write-enabled mounts or in-place image editing:** All mounts and browsing commands are strictly read-only.
- **MCP host mounting:** Mounting is a long-lived, foreground OS operation omitted from MCP tools.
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
  `cat` streams raw bytes to stdout ignoring `--output-format`, and `cp` validates the tree before extracting into
  `extracted/` with optional progress reporting and without overwriting existing files.

### CUJ 2: Browsing and Extracting Container Contents (CLI)

- **Given:** An archive `pack.zip` containing `dir/rom.nes` or a compressed file `rom.nes.gz` (whose container tree
  exposes `rom.nes` beneath `/`).
- **When:** The user runs `frit container ls pack.zip`, `frit container stat pack.zip/dir/rom.nes`,
  `frit container cat rom.nes.gz/rom.nes > rom.nes`, or `frit container cp pack.zip/dir out/`.
- **Then:** FRIT resolves either `CONTAINER/MEMBER` or `CONTAINER MEMBER` syntax, lists/stats entries using recorded
  uncompressed sizes when available, streams decompressed bytes on `cat`, and extracts without overwriting existing
  files on `cp`.

### CUJ 3: Mounting a ROM or Container Read-Only (CLI)

- **Given:** A ROM image with an embedded filesystem (or a container archive) and an empty mountpoint directory (or
  drive letter / empty NTFS directory on Windows).
- **When:** The user runs `frit rom fs mount game.iso /mnt/rom` or `frit container mount pack.zip /mnt/pack`.
- **Then:** FRIT mounts the virtual tree read-only in the foreground using FUSE (UNIX) or Dokany 2.x (Windows) until
  unmounted or interrupted. For ROM mounts where any entry name is sanitized for host compatibility, FRIT prints a
  warning to stderr and exposes `<alias>.sanitized_paths.json` at the mount root mapping mounted paths to original
  paths.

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
+-----------------------------------+    +-----------------------------------+
| CLI Frontends                     |    | MCP Frontends                     |
| - rom fs {ls,stat,cat,cp,mount}   |    | - rom_fs_{list,stat,cat,cp}       |
| - container {ls,stat,cat,cp,mount}|    | - container_{ls,stat,cat,cp}      |
+--------+-----------------+--------+    +--------+-----------------+--------+
         |                 |                      |                 |
         |                 |    +-----------------+                 |
         |                 |    |                                   |
         v                 |    v                                   v
+------------------------+ | +------------------------+   +------------------+
| ROM FS Access          | | | MCP Worker & Copy      |   | MCP Container IO |
| frit.core.rom.fs       | | | - max-cat-size checks  |   | & ToolContext    |
|   .access              |<+ | - ToolContext copy     |   |   copy_tree      |
+-----------+------------+ | +-----------+------------+   +--------+---------+
            |              |             |                         |
            |              v             v                         |
            |    +-------------------------------------+           |
            |    | Container Tree                      |<----------+
            |    | frit.frontend._common.container     |
            |    +------------------+------------------+
            |                       |
            +-----------+-----------+
                        | (CLI mount only)
                        v
      +-------------------------------------------+
      | ReadOnlyTree Protocol (cli/rom/mount)     |
      | - MountTree (ROMs, name sanitization)     |
      | - ContainerTree (containers, handles)     |
      +---------------------+---------------------+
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

FRIT intentionally keeps two lightweight, domain-specific tree models rather than a single heavy virtual filesystem
abstraction:

- **ROM filesystem access (`frit.core.rom.fs.access`):** Lives in `frit-core` so both library callers and frontends can
  navigate embedded ROM filesystems. It exposes a virtual root mapping each named `ROMFSImage` part of a `ROM` to its
  root directory, resolves POSIX `/` paths without allowing root escapes, follows intermediate symlinks unconditionally,
  and follows a final symlink only when `follow=True` or the path ends with `/`. Symlink targets are confined to the
  containing filesystem (absolute targets restart at that filesystem's root and `..` stops at it), failing with
  `ValueError` on dangling links or after `MAX_SYMLINKS = 40` hops. Listing and stat helpers report entry types
  (`file`, `directory`, `symlink`), symlink targets, recorded timestamps, unknown directory sizes as `null`, and
  nested `ROMFSFile` metadata entries (such as resource forks) by size.
- **Container trees (`frit.frontend._common.container`):** Lives in `frit-frontend-common` because container browsing is
  a frontend workflow over `Archive` and `CompressedFile` nodes. `container_tree()` constructs an in-memory `Directory`
  tree without decompressing member payloads—wrapping a `CompressedFile` as a single entry under `/` named after its
  inner filename (`container.file_name or container.name`), rejecting other container kinds with
  `UnsupportedContainerError`, and rejecting conflicting archive member paths with `ValueError`. `File.size()` returns
  the container's recorded uncompressed size when available before falling back to end-seeking or chunked reading.
  `resolve_entry()` resolves POSIX paths beneath `/`, rejecting `..` escapes and trailing `/` on files.

### CLI Commands (`rom fs` and `container`)

- **Symlink modes (`rom fs`):** Commands that expose `--symlinks` support up to four modes:
  - `link`: create host symlinks (`cp`) or present symlinks on the mount (`mount`).
  - `resolve`: follow symlinks and expose or copy their target entries (skipping dangling links and directory cycles
    with warnings in `cp`, and hiding unresolvable links in `mount`).
  - `contents`: output (`cat`) or present/write (`cp`, `mount`) the raw UTF-8 symlink target string as regular file
    bytes.
  - `auto`: select `link` where supported by the host/backend and fall back to `resolve` elsewhere.
- **ROM filesystem group (`frit rom fs`):** Registers `ls`, `stat`, `cat`, `cp`, and `mount`, all sharing standard
  ROM-loading and softpatching options (see [doc/designs/autopatch.md](autopatch.md)).
  - `ls` and `stat` do not follow a final symlink and emit formatted output via the CLI output formatter.
  - `cat` streams raw bytes in 1 MiB chunks directly to stdout (ignoring `--output-format`), defaults to
    `--symlinks resolve` (also supporting `contents`), and is classified as a **quiet invocation** in
    [doc/designs/cli-base.md](cli-base.md) so progress spinners are suppressed.
  - `cp` defaults to `--symlinks auto`, supports `--progress/--no-progress`, and follows `cp -R` destination rules
    (copying into `DESTINATION/<name>` if `DESTINATION` is an existing directory and the source is not `/`, otherwise
    creating `DESTINATION` directly). It plans the recursive copy before writing, merging existing directories and
    never overwriting existing files. Note that in `link` mode, raw ROM symlink targets are written to disk without
    confinement (see Security Implications).
  - `mount` defaults to `--symlinks auto` (`link` on UNIX, `resolve` on Windows because Dokany 2.x cannot present
    symlinks) and requires an existing directory mountpoint on non-Windows hosts.
- **Container filesystem commands (`frit container ls|stat|cat|cp|mount`):** Registered directly under `frit container`
  with `--format` and `--exclude-container-formats`.
  - `ls`, `stat`, and `cat` accept either combined `CONTAINER[/MEMBER]` syntax (split at the container boundary by
    `split_container_path`) or separate `CONTAINER [MEMBER]` arguments. `cat` is a quiet invocation streaming raw bytes
    and requires naming an actual file entry (so a `CompressedFile` requires `CONTAINER/INNER_NAME`).
  - `cp` takes two-argument `cp CONTAINER[/MEMBER] DESTINATION` (and accepts the legacy three-argument
    `cp CONTAINER MEMBER DESTINATION` form), supports `--progress/--no-progress`, validates the entire copy plan before
    writing (rejecting symlink/junction destinations, existing files, collisions, and unsafe or Windows-reserved names),
    and merges existing directories.
  - `mount` wraps the container tree in `ContainerTree` (implementing `ReadOnlyTree` with cached entry sizes,
    per-handle member streams, and case-insensitive lookup on Windows) and delegates to the shared mount engine. Unlike
    ROM mounts, `ContainerTree` silently hides entries whose names fail host-safety checks rather than sanitizing them.

Note that copy-plan validation is currently implemented independently across CLI `rom fs cp`, CLI `container cp`, and
MCP `ToolContext.copy_tree` with minor rule differences (tracked under Future Improvements).

### Cross-Platform Read-Only Mount Engine

Both `rom fs mount` and `container mount` delegate to the shared mount engine (currently housed in
`frit.frontend.cli.rom.mount`) via the `ReadOnlyTree` protocol:

- **ROM `MountTree` sanitization and symlinks:** Before mounting, `MountTree` pre-scans the virtual root to build a
  read-only name index. It sanitizes host-illegal characters (always `/` and NUL, plus platform-supplied Windows unsafe
  characters, control characters, trailing spaces/dots, and unencodable characters), prefixes Windows reserved device
  names with `_`, truncates components to host encoding limits (UTF-8 bytes on UNIX, UTF-16 code units on Windows), and
  disambiguates collisions with numeric suffixes after reserving valid unchanged names first. When any path in a
  filesystem changes, `MountTree` invokes its warning callback (printing to stderr under `mount_rom()`) and exposes
  `<alias>.sanitized_paths.json` at the virtual root. In `link` mode, `readlink()` rewrites absolute targets and
  leading `..` segments relative to the containing filesystem root and maps components to sanitized aliases.
- **Backend threading vs. tree thread-safety:** Both the UNIX FUSE backend (`mfusepy`, requiring the `mount` extra) and
  the Windows Dokany 2.x backend (pure `ctypes` bindings to `dokan2.dll`) run foreground, single-threaded, read-only
  mounts with interrupt-driven unmounting. `MountTree` and `ContainerTree` still synchronize handle tables and shared
  stream reads so `ReadOnlyTree` implementations remain safe regardless of backend threading mode. For directory-backed
  ROMs, the reported mount volume size reflects the host directory inode size rather than total ROM payload size.

### MCP Filesystem Tools

MCP filesystem tools reuse `frit.core.rom.fs.access` and `frit.frontend._common.container`, integrating with
`mcp-base.md`'s worker pool, input/output helpers, and `LOCAL_ONLY_TOOLS` gating:

- **ROM tools (`rom_fs_list`, `rom_fs_stat`, `rom_fs_cat`, `rom_fs_cp`):** Accept single-file Base64, multi-file
  `files` mappings, or server-local `file_path` (always `autopatch=False`, and without explicit `patches` parameters).
  - `rom_fs_list` and `rom_fs_stat` resolve with `follow=False` and return structured metadata.
  - `rom_fs_cat` follows symlinks, validates nonnegative `offset`/`length`, enforces `mcp.max-cat-size`, and returns
    Base64 bytes.
  - `rom_fs_cp` (gated by `mcp.local-files`) resolves with `follow=False` and writes symlinks as UTF-8 text files
    containing their targets (avoiding server-side host symlink creation).
- **Container tools (`container_ls`, `container_stat`, `container_cat`, `container_cp`):** Accept Base64 or local
  `file_path`.
  - `container_ls` lists entries sorted alphabetically; `container_stat` reports `name`, `type`, and uncompressed
    `size` (`null` for directories).
  - `container_cat` validates nonnegative `offset`/`length` and enforces `mcp.max-cat-size` (checking `recorded_size`
    up front when available and capping reads defensively whenever a limit is configured).
  - `container_cp` (gated by `mcp.local-files`) extracts via `ToolContext`'s pre-validated copy planner and atomic file
    writer.

| Aspect | CLI (`rom fs` / `container`) | MCP (`rom_fs_*` / `container_*`) |
| --- | --- | --- |
| Listing name | `rom fs ls` / `container ls` | `rom_fs_list` / `container_ls` (existing naming asymmetry) |
| Listing order | Source order | Source order (`rom_fs_list`); sorted (`container_ls`) |
| Patching on ROMs | `--autopatch` + explicit `--patch` | `autopatch=False`; no explicit `patches` parameter |
| ROM symlinks (`cat`/`cp`) | Configurable `--symlinks` | `cat` follows symlinks; `cp` writes target text (`contents`) |
| Host `mount` | Supported (FUSE / Dokany 2.x) | Omitted (long-lived OS operation) |
| Error reporting | `ClickException` | `ToolError` (`rom_fs_*`); raw OS errors may propagate (`container_*`) |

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
- **Reason for Rejection:** Pre-validating the full copy plan ensures that collisions, link destinations, and unsafe
  names present during planning fail before any filesystem mutation occurs.

### Alternative C: Allowing Arbitrary Unbounded `cat` Responses in MCP

Returning full file contents from `rom_fs_cat` and `container_cat` without `mcp.max-cat-size` or byte-range
parameters.

- **Pros:** Simpler tool signatures without `offset` and `length`.
- **Cons:** A single tool call on a multi-gigabyte optical disc asset would exhaust server memory and exceed MCP
  transport/client payload limits.
- **Reason for Rejection:** Enforcing `mcp.max-cat-size` with `offset`/`length` range reads bounds memory and response
  size while still allowing clients to read large files in chunks.

### Alternative D: Third-Party Python Wrapper or WinFsp Instead of Pure-`ctypes` Dokany 2.x

Depending on an external Python Dokany/WinFsp wrapper package for Windows mounting.

- **Pros:** Less C-struct boilerplate to maintain inside FRIT.
- **Cons:** Adds a fragile native/third-party wheel dependency on Windows and prevents testing Windows callback
  semantics on Linux CI without a mockable library boundary.
- **Reason for Rejection:** Pure-`ctypes` bindings to `dokan2.dll` require zero extra Python dependencies on Windows
  and are unit-tested cross-platform using a stand-in library.

## Non-Functional Requirements

- **Read-only access:** All ROM and container filesystem commands, mounts, and MCP tools MUST NOT modify source ROMs
  or containers.
- **Non-destructive extraction:** `cp` commands and tools MUST validate target paths before writing, MUST NOT
  overwrite existing files, and MUST reject symlink destinations and path-traversal entry names. (`container cp` and
  MCP `cp` tools also reject Windows reserved device names and destination junctions; aligning `rom fs cp` is tracked
  under Future Improvements.)
- **Bounded symlink traversal:** ROM symlink resolution MUST confine targets to their containing filesystem and MUST
  terminate with an error after `MAX_SYMLINKS` (40) hops.
- **Bounded MCP binary reads:** `rom_fs_cat` and `container_cat` MUST reject negative `offset`/`length` values and MUST
  enforce `mcp.max-cat-size` when configured.
- **Local-file access gating:** `rom_fs_cp` and `container_cp` MUST require `mcp.local-files` to be enabled.
- **Thread-safe mount trees:** `MountTree` and `ContainerTree` MUST synchronize handle tables and shared stream reads.

## Risks & Mitigations

### Failure Modes and Concurrency

- **Mid-copy I/O failure or TOCTOU during extraction:** An I/O error mid-stream can leave earlier files/directories on
  disk. Additionally, a concurrent process could replace a planned directory with a symlink before `mkdir(exist_ok=True)`
  runs, or race file creation on filesystems (such as FAT/exFAT/network FS) where atomic exclusive publish falls back
  to non-atomic replacement.
  - *Mitigation:* Individual files are published via atomic-where-supported `new_output()` / `outputs.file()` helpers,
    and extraction assumes a non-adversarial local destination directory.
- **Host mount interruption, missing OS driver, or backend quirks:** Users may invoke `mount` without `mfusepy` (UNIX)
  or `dokan2.dll` (Windows). On UNIX FUSE, hardcoding `st_nlink = 2` for directories can confuse leaf-optimizing tools
  such as `find`; on Windows Dokany, leaving `nFileIndex = 0` makes distinct files appear identical to handle-based
  tools, an unguarded `memmove` trusts stream read lengths, and `KeyboardInterrupt` waits indefinitely if a handle
  remains pinned after `DokanRemoveMountPoint()`.
  - *Mitigation:* Missing bindings/drivers raise `ClickException` diagnostics; Dokany polls every 500 ms for
    interruption; backend correctness fixes (`st_nlink = 1`, unique `nFileIndex`, clamped `memmove`, bounded unmount
    wait) are tracked under Future Improvements.
- **Seekability and lock contention in `ContainerTree` and MCP `rom_fs_cp`:** `ContainerTree.read()` assumes seekable
  member streams and holds a single lock across blocking I/O; MCP `rom_fs_cp` holds the cached ROM's lock for the full
  duration of writing extracted files to disk.
  - *Mitigation:* Mount backends are single-threaded so mount lock contention does not occur today; callers needing
    non-seekable container extraction use `container cp`.
- **Windows case-collision ambiguity in `ContainerTree`:** Archives containing case-colliding names (e.g., `Foo` and
  `foo`) list both on Windows while case-insensitive lookup resolves to the first match, and entries reaching Windows
  `MAX_PATH` are hidden from directory enumeration.
  - *Mitigation:* `MountTree`-style sanitization for `ContainerTree` is tracked under Future Improvements.

### Security Implications

- **Path traversal and host-illegal names from untrusted images:** Malicious ROMs or archives can embed `..`, path
  separators, NUL bytes, or Windows reserved names (`CON`, `NUL`, etc.).
  - *Mitigation:* `container cp` and MCP `cp` tools reject unsafe and Windows-reserved names during planning; `rom fs
    cp` rejects unsafe child names (extending checks to the top-level name, collisions, Windows reserved names, and
    junctions is tracked under Future Improvements); `MountTree` sanitizes unsafe names before mounting.
- **Unconfined host symlinks from `rom fs cp --symlinks link` and `MountTree.readlink()` edge cases:** In `link` mode
  (default on UNIX via `--symlinks auto`), `rom fs cp` writes raw, unrewritten ROM symlink targets to disk, allowing a
  crafted ROM to create host symlinks pointing outside the extraction directory. In `MountTree.readlink()`, non-leading
  `..` segments following a dangling or looping component are emitted verbatim without clamping.
  - *Mitigation:* Use `--symlinks resolve` or `--symlinks contents` when extracting untrusted ROMs; MCP `rom_fs_cp`
    always writes symlink targets as text files (`contents` behavior); clamping all `..` segments in `readlink()` is
    tracked under Future Improvements.
- **Symlink loops in ROM filesystems:** Crafted symlinks could attempt infinite recursion.
  - *Mitigation:* `frit.core.rom.fs.access` confines targets to the containing filesystem and caps hops at 40; `rom fs
    cp` skips directory cycles and dangling links in `resolve` mode.
- **Unbounded decompression or memory exhaustion in MCP:** Crafted compressed files with missing or understated
  recorded sizes could expand beyond `mcp.max-cat-size`.
  - *Mitigation:* `container_cat` caps reads to `limit + 1` bytes whenever a limit is configured, and `rom_fs_cat` checks
    the requested slice size against `max_cat_size` before reading (assuming cheap end-seeking on `ROMFSFile`).
- **Unauthorized server filesystem writes via MCP:** Extraction tools write files to the server host.
  - *Mitigation:* `rom_fs_cp` and `container_cp` are registered in `LOCAL_ONLY_TOOLS` (gated by `mcp.local-files`) and
    validate paths through `ToolInputs.local_path()` and `ToolContext.copy_tree()`.

### Scalability Limits

- **Full-tree pre-scan and recursion depth:** `MountTree._scan()`, `container_tree()`, and `cp` planning load all
  directory entries into memory upfront, and `cp` planners (plus MCP `rom_fs_cp`) use Python recursion that can hit
  `RecursionError` on pathologically deep (~1000+ level) trees.
  - *Mitigation:* Only metadata/path structures are materialized (file payloads open lazily); converting `cp` planners
    to iterative traversal is tracked under Future Improvements.
- **Unrecorded container sizes causing synchronous decompression:** When a container format does not record member
  sizes, `File.size()` decompresses the full payload—affecting `stat`, `cp --progress`, and `ContainerTree.attributes()`
  (which Windows Dokany calls for every entry during directory listing).
  - *Mitigation:* `ContainerTree` caches measured sizes per entry, and formats with recorded sizes avoid decompression.
- **`O(N²)` pagination cost in MCP `container_cat`:** Reading a large container file in chunks with `offset`/`length`
  currently reads and discards `offset` bytes from the start of the stream on every call.
  - *Mitigation:* Using `stream.seek(offset)` when supported by the container stream is tracked under Future
    Improvements.
- **Single-threaded mount request processing:** Both FUSE and Dokany backends process callbacks sequentially.
  - *Mitigation:* Sequential processing avoids thread contention on shared underlying ROM/archive streams; callers
    needing high-throughput batch extraction can use `cp`.

## Future Improvements

- **Consistent `rom fs cp` name and destination validation:** Align `rom fs cp` with `container cp` and MCP
  `copy_name()` by rejecting Windows reserved device names, destination junctions, unsafe top-level source names, and
  planned target collisions, and convert recursive `cp` planners to iterative traversal.
- **Mount backend hardening:** Set FUSE directory `st_nlink = 1`, assign unique Dokany `nFileIndex` values, clamp
  Dokany `memmove` lengths, bound Dokany unmount waits on `KeyboardInterrupt`, and clamp non-leading `..` in
  `MountTree.readlink()` after dangling/looping components.
- **Optional container mount name sanitization:** Extend `MountTree`-style path sanitization and
  `.sanitized_paths.json` reporting to `ContainerTree` (which currently hides entries failing host-name validation).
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
- **`packages/frit-frontend-cli/frit/frontend/cli/container/fs.py` and `__init__.py`**: Implement `_host_name()`,
  `_plan()`, `_copy()`, `ContainerTree`, and `LS`, `STAT`, `CAT`, `CP`, and `MOUNT` commands registered on
  `frit container`.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/__init__.py`**: Implements `mount_rom()` (passing Windows
  `UNSAFE_CHARACTERS` and stderr `warn` callback) and `mount_tree()` dispatching to `_dokan` on Windows and `_fuse` on
  UNIX-like hosts.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_tree.py`**: Implements `ReadOnlyTree`, `Kind`,
  `Attributes`, `MountTree`, `_PathReport`, `timestamp_ns()`, and `link_target()`.
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_fuse.py`**: Implements `FuseOperations` and FUSE `mount()`
  via `mfusepy` (`nothreads=True`, `ro=True`, `fsname=frit:<name>`, Linux `subtype=frit`, `use_ns=True`).
- **`packages/frit-frontend-cli/frit/frontend/cli/rom/mount/_dokan.py`**: Implements Dokany 2.x `ctypes` structures
  (`DOKAN_VERSION = 200`, `SingleThread = 1`, `DOKAN_OPTION_WRITE_PROTECT`, 500 ms poll), `DokanCallbacks`,
  `UNSAFE_CHARACTERS`, `load_library()`, and Windows `mount()`.

#### 3. MCP Tools and Integration Points

- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/rom.py`**: Implements `rom_fs_list`, `rom_fs_stat`,
  `rom_fs_cat`, and `rom_fs_cp`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/container.py`**: Implements `container_ls`, `container_stat`,
  `container_cat`, and `container_cp`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/tools/_context.py`** *(shared `mcp-base.md` integration point)*:
  Implements `ToolContext.copy_name()`, `copy_destination()`, and `copy_tree()`.
- **`packages/frit-frontend-mcp/frit/frontend/mcp/_io.py`, `_worker.py`, and `_dispatch.py`** *(shared `mcp-base.md`
  integration points)*: Implement `ToolInputs.container()` / `local_path()`, `ToolOutputs.file()`, `rom_fs_list()`,
  `rom_fs_stat()`, `rom_fs_cat()`, `rom_file_reader()`, `check_cat_size()`, and `LOCAL_ONLY_TOOLS` gating for
  `rom_fs_cp` and `container_cp`.

#### 4. Documentation and Test Suite Coverage

- **`doc/user/rom-fs.md`, `doc/user/cli/rom-fs.md`, `doc/user/mcp/rom-fs.md`**: User documentation for ROM filesystem
  access across core concepts, CLI, and MCP.
- **`tests/core/rom/fs/helpers.py`**: Shared in-memory test fixtures (`MemoryFile`, `MemoryDir`, `MemoryImage`,
  `LINKED_TREE`) imported across core, CLI, mount, and MCP filesystem tests.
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
