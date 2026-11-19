# Inspecting files inside a ROM through MCP

The three filesystem tools share the CLI's virtual root and entry metadata, but accept submitted ROM bytes and return
structured results. They never take a local ROM path. There is no MCP equivalent of `rom fs cp`.

## Arguments

All three tools require:

| Argument | Meaning |
| --- | --- |
| `data` | Base64 encoding of the complete ROM file. |
| `filename` | Nonempty submitted filename, including its extension where available. |
| `path` | POSIX path within the ROM's virtual filesystem root. |

Optional `format` selects a ROM format ID. Without it, the server detects the format; ambiguous results require another
call with `format`. Optional `exclude_rom_formats` and `exclude_container_formats` default to configuration values when
omitted or `null`. An empty list clears that exclusion. ROM exclusions apply to detection, not an explicit format
selection. The server does not discover patches automatically or accept patches as extra arguments to these tools.

Each named filesystem part appears as a directory in the virtual root. `fs0/file.bin` accesses a file in `fs0`; aliases
such as `data` may expose the same filesystem. Non-filesystem parts are omitted. Paths are case-sensitive, accept a
leading `/`, and support `.` and `..` without allowing escape above the root. `/` and `.` select the root. A trailing
`/` requires a directory. Images without recognized filesystems have an empty root. Symbolic links in intermediate path
components are followed; see the CLI documentation for how link targets are resolved. `rom_fs_list` and `rom_fs_stat`
report a final symbolic link itself, and `rom_fs_cat` follows it.

## Discover parts and list files: `rom_fs_list`

Send a tool call named `rom_fs_list` with arguments like the following. Replace `ROM_BASE64` with actual encoded image
bytes:

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"/"}
```

For an image exposing `fs0`, an illustrative structured result is:

```json
{"result":[{"name":"fs0","type":"directory"}]}
```

Your image may expose more parts or aliases. Submit the ROM data again with `path: "fs0"` to list that filesystem.
Directories list immediate children. File paths list just the file itself, and empty directories return `{"result":[]}`.
Entry types are `file`, `directory`, or `symlink`. Symbolic links also have a `target` key holding the recorded link
target.

## Inspect metadata: `rom_fs_stat`

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"fs0/file.bin"}
```

For a five-byte file, a minimal structured result is:

```json
{"result":{"name":"file.bin","type":"file","size":5}}
```

The mapping also includes any metadata exposed for the entry, such as attributes, filesystem file types, permissions,
owner IDs, or addresses. Names are directory-entry names or part aliases; the virtual root's name is `/`.
Directory sizes are `null` when unknown; sizes are not recursively totaled.

Valid recorded timestamps are ISO 8601 strings under `created`, `modified`, `accessed`, `changed`, or `recorded`. Dates
without times stay date-only strings; local times have no timezone suffix, and known offsets are retained. Missing or
invalid timestamps are omitted. See the [CLI metadata reference](../cli/rom-fs.md) for parser coverage and limitations.

## Read binary contents: `rom_fs_cat`

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"fs0/file.bin"}
```

If the file contains the five bytes `hello`, the structured result is:

```json
{"result":"aGVsbG8="}
```

Decode `result` as Base64 to recover the exact bytes. The server does not decode file contents as text or append a
newline. An empty file returns `{"result":""}`. This differs from CLI `cat`, which writes raw bytes directly to stdout.

The optional `offset` and `length` arguments select a byte range; by default the whole file is returned. A range that
extends past the end of the file is shortened, and an `offset` at or past the end returns `{"result":""}`. Reads larger
than `mcp.max-cat-size` (16 MiB by default) are tool errors, so larger files must be read in ranges:

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"fs0/file.bin","offset":16777216,"length":16777216}
```

## Errors and availability

Missing paths, file paths used as directories, paths above the virtual root, and malformed filesystem data produce tool
errors. `rom_fs_cat` rejects directories, including the virtual root. Tools can be disabled individually through
`mcp.disabled-tools`; check your client's tool discovery if a tool is unavailable. See [server setup](README.md) for
connection and configuration instructions.
