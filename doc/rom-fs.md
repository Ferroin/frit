# Accessing files inside ROMs

`frit rom fs` provides four commands:

```sh
frit rom fs ls image.rom /
frit rom fs stat image.rom fs0/path/to/file
frit rom fs cat image.rom fs0/path/to/file > contents.bin
frit rom fs cp image.rom fs0/path/to/directory extracted
```

Each command requires a ROM path and a path inside the ROM. `cp` also requires a local destination.
The virtual root contains one directory for every named filesystem part of the ROM, including aliases.
For example, `fs0/file.txt` accesses `file.txt` in part `fs0`. Non-filesystem parts do not appear.
Paths use `/` separators and are case-sensitive. A leading `/` is accepted; `/` and `.` select the virtual root.
`.` and `..` work within the virtual root, but paths cannot escape it. A trailing `/` requires a directory.
ROMs without recognized filesystems have an empty virtual root.

`ls` returns a list of mappings with `name` and `type` keys. Types are `file` or `directory`.
A directory lists its immediate children; a file lists only itself. Empty directories produce an empty list.

`stat` returns a single mapping with `name`, `type`, and `size` in bytes, plus the filesystem metadata available for that entry.
Directory sizes are `null` when unavailable; they are not calculated recursively.
Additional fields depend on the filesystem, including attributes, file types, addresses, ownership, permissions, and identifiers.
Recorded timestamps use ISO 8601 strings under `created`, `modified`, `accessed`, `changed`, or `recorded`, as appropriate.
Timezone offsets and date-only precision are preserved; local times have no timezone suffix. Missing and invalid timestamps are omitted.
Timestamp parsing covers FAT, ISO 9660 directory recording times, UDF file entries, ProDOS, and CP/M Plus SFCBs.
Unsupported filesystem extensions, such as Rock Ridge and third-party CP/M timestamp schemes, remain unsupported.

`ls` and `stat` follow the global `--output-format` setting, including JSON and YAML.
**`cat` always writes raw file bytes to stdout and ignores the selected output format.** It adds no newline and rejects directories.

`cp` copies files or directory trees using `cp -R` destination naming. If the destination is a directory, the source basename is appended.
Otherwise, the destination becomes the name of the copied file or directory. Copying `/` or `.` copies the virtual root's contents directly
into the destination. Existing directories are merged, and empty directories are retained. Existing files cause an error and are never
overwritten. Destination symlinks, including dangling links and symlink entries inside the copied tree, are rejected. Source entry names that could escape the
local destination are rejected. Collisions are checked before copying begins; an I/O failure during copying may leave completed files and
directories in place. The parent of a new destination must already exist. Copying preserves file contents; it does not preserve host permissions
or timestamps. Successful copies produce no output.

Each command supports the usual ROM options: `--format`, `--patch`, `--patch-format`, `--autopatch`/`--no-autopatch`, and the
`--exclude-rom-formats`, `--exclude-patch-formats`, and `--exclude-container-formats` options. See `frit rom fs COMMAND --help` for details.
