# Inspecting files inside a ROM through MCP

The filesystem tools share the virtual root and entry metadata described in the
[common filesystem guide](../rom-fs.md) with the CLI and return structured results for submitted ROMs.

## Arguments

All four tools require `path` and a ROM submission. Supply either `file_path`, the pair `data` and `filename`, or, for a
ROM made of several files, `files` and `filename`.

| Argument | Meaning |
| --- | --- |
| `file_path` | ROM path on the server when `features` reports `local_files: true`. |
| `data` | Base64 encoding of the complete ROM file. |
| `files` | For a ROM made of several files, such as a CUE sheet and its tracks, a mapping of each plain filename to the Base64 encoding of that file, in place of `data`. |
| `filename` | Nonempty submitted filename, including its extension where available. With `files`, the name of the primary file, such as the CUE sheet. |
| `path` | POSIX path within the ROM's virtual filesystem root. |

Optional `format` selects a ROM format ID. Without it, the server detects the format; ambiguous results require another
call with `format`. Optional `exclude_rom_formats` and `exclude_container_formats` default to configuration values when
omitted or `null`. An empty list clears that exclusion. ROM exclusions apply to detection, not an explicit format
selection. The server does not discover patches automatically or accept patches as extra arguments to these tools.

Paths are interpreted as described in the [common filesystem guide](../rom-fs.md#paths). `rom_fs_list` and
`rom_fs_stat` report a final symbolic link itself, and `rom_fs_cat` follows it.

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
Empty directories return `{"result":[]}`. The entry keys are described in the
[common filesystem guide](../rom-fs.md#entries).

## Inspect metadata: `rom_fs_stat`

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"fs0/file.bin"}
```

For a five-byte file, a minimal structured result is:

```json
{"result":{"name":"file.bin","type":"file","size":5}}
```

The mapping also includes any metadata exposed for the entry; see the
[metadata reference](../rom-fs.md#metadata) for the fields and timestamp format.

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
than [`mcp.max-cat-size`](../CONFIG.md#mcp-server-options) are tool errors, so larger files must be read in ranges:

```json
{"data":"ROM_BASE64","filename":"image.rom","path":"fs0/file.bin","offset":16777216,"length":16777216}
```

## Errors and availability

Missing paths, file paths used as directories, paths above the virtual root, and malformed filesystem data produce tool
errors (see [Errors](../rom-fs.md#errors)). `rom_fs_cat` rejects directories, including the virtual root. Tools can be
disabled individually through `mcp.disabled-tools`; check your client's tool discovery if a tool is unavailable. See
[server setup](README.md) for connection and configuration instructions.

## Copy files to the server with `rom_fs_cp`

Provide a local `destination` in addition to the ROM submission and virtual `path`. The server copies the selected file
or directory tree. When the destination is already a directory, the selected entry is copied under its own name.
The virtual root copies all of its entries into the destination. Existing files are never overwritten. Symbolic links
are copied as text files containing their targets. The tool is available only when local files are enabled.
