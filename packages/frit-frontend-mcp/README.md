# frit-frontend-mcp: MCP server frontend for FRIT

`frit-frontend-mcp` provides the `frit-mcp` command and the `frit.frontend.mcp` Python package, the MCP server
frontend for FRIT (Ferroin’s ROM Indexing Tool). It is built on [`frit-core`](https://pypi.org/project/frit-core/),
which provides the underlying `frit.core` library.

It requires Python 3.15 or newer.

Each release of `frit-frontend-mcp` requires the release of `frit-core` with the same version number. Optional features
of the library are enabled by installing the matching extras of `frit-core` alongside `frit-frontend-mcp`, for example
`pip install frit-frontend-mcp 'frit-core[chd]'`.

See the [project repository](https://github.com/Ferroin/frit/) for full documentation.

## ROM filesystem tools

`rom_fs_list`, `rom_fs_stat`, and `rom_fs_cat` mirror the CLI filesystem inspection commands. Each takes mandatory
`data` (Base64 ROM bytes), `filename` (the submitted ROM's filename), and `path` (a path inside the ROM). A filename
never selects a local file. Tools accept optional `format`, `exclude_rom_formats`, and `exclude_container_formats`
arguments, following the same detection and configuration defaults as `rom_info`. Explicit empty exclusion lists
override configuration defaults. Automatic patch discovery is disabled; ROMs are inspected as submitted.

Paths use POSIX `/` separators beneath a virtual root containing a directory for every named filesystem part, including
aliases. For example, `fs0/path/file.bin` accesses a file in `fs0`. `/` and `.` select the virtual root, and leading `/`
is accepted. `.` and `..` work within the virtual root; paths cannot escape it. A trailing `/` requires a directory.
ROMs with no recognized filesystems have an empty virtual root.

All three return a mapping with a `result` field:

| Tool | `result` |
| --- | --- |
| `rom_fs_list` | List of mappings with `name` and `type` (`file` or `directory`). Directories list immediate children; files list only themselves. |
| `rom_fs_stat` | Mapping with `name`, `type`, `size` in bytes, and available filesystem-specific metadata and ISO 8601 timestamps. Unknown directory sizes are `null`. |
| `rom_fs_cat` | Base64 string containing the exact file bytes. No text decoding or newline is added. Empty files return an empty string. |

Missing paths, traversing a file as a directory, and malformed filesystem data return tool errors.
`rom_fs_cat` rejects directories. Tools may be disabled individually through `mcp.disabled-tools`.
See [ROM filesystem commands](../../doc/user/cli/rom-fs.md) for metadata and timestamp details.

See the [MCP user guide](../../doc/user/mcp/README.md) for setup and all tools, and the
[filesystem tools guide](../../doc/user/mcp/rom-fs.md) for request and result examples.
