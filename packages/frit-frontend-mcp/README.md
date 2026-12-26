# frit-frontend-mcp: MCP server frontend for FRIT

`frit-frontend-mcp` provides the `frit-mcp` command and the `frit.frontend.mcp` Python package, the MCP server
frontend for FRIT (Ferroin’s ROM Indexing Tool). It is built on [`frit-core`](https://pypi.org/project/frit-core/),
which provides the underlying `frit.core` library.

It requires Python 3.15 or newer.

Each release of `frit-frontend-mcp` requires the releases of `frit-core`, `frit-config`, and `frit-frontend-common` with the
same version number. Optional features of the library are enabled by installing the matching extras of `frit-core`
alongside `frit-frontend-mcp`, for example `pip install frit-frontend-mcp 'frit-core[chd]'`. The `remote` extra
(`frit-frontend-mcp[remote]`) installs `frit-core[remote]`, which features that download data over the network, such
as fetching managed databases, require. The `native` extra (`frit-frontend-mcp[native]`) installs `frit-core[native]`,
which provides every native extension.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.

## ROM filesystem tools

`rom_fs_list`, `rom_fs_stat`, `rom_fs_cat`, and `rom_fs_cp` mirror the CLI filesystem commands. Each takes `path` (an
entry inside the ROM) and a ROM submission. Supply `file_path` when local files are enabled, or pass `data`
(Base64 ROM bytes) and `filename`, or, for ROMs made of several files, `files`, mapping each filename to its Base64
data, with `filename` naming the primary file. Tools accept optional `format`, `exclude_rom_formats`, and
`exclude_container_formats`, following the same defaults as `rom_info`. Explicit empty exclusion lists
override configuration defaults. Automatic patch discovery is disabled; ROMs are inspected as submitted.

Paths use POSIX `/` separators beneath a virtual root containing a directory for every named filesystem part, including
aliases. For example, `fs0/path/file.bin` accesses a file in `fs0`. `/` and `.` select the virtual root, and leading `/`
is accepted. `.` and `..` work within the virtual root; paths cannot escape it. A trailing `/` requires a directory.
ROMs with no recognized filesystems have an empty virtual root.

All four return a mapping with a `result` field:

| Tool | `result` |
| --- | --- |
| `rom_fs_list` | List of mappings with `name` and `type` (`file`, `directory`, or `symlink`). Symlinks include `target`. Directories list immediate children; other entries list only themselves. |
| `rom_fs_stat` | Mapping with `name`, `type`, `size` in bytes, and available filesystem-specific metadata and ISO 8601 timestamps. Unknown directory sizes are `null`. |
| `rom_fs_cat` | Base64 string containing the exact file bytes selected by the optional `offset` and `length`. Empty files return an empty string. |
| `rom_fs_cp` | Mapping with `path`, the local path of the copied file or directory. Requires local files to be enabled and a `destination`. |

Missing paths, traversing a file as a directory, and malformed filesystem data return tool errors.
`rom_fs_cat` rejects directories. `mcp.max-cat-size` limits the bytes returned in a single call. Tools may be disabled
individually through `mcp.disabled-tools`.
See [ROM filesystem commands](https://github.com/Ferroin/frit/blob/main/doc/user/rom-fs.md) for metadata and timestamp details.

See the [MCP user guide](https://github.com/Ferroin/frit/blob/main/doc/user/mcp/README.md) for setup and all tools, and the
[filesystem tools guide](https://github.com/Ferroin/frit/blob/main/doc/user/mcp/rom-fs.md) for request and result examples.
