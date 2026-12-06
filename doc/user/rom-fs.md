# Files inside ROMs

Some ROMs contain filesystems, such as FAT, ISO 9660, UDF, ProDOS, or CP/M. FRIT can list these files, report
their metadata, and read their contents. The [CLI](cli/rom-fs.md) and the [MCP server](mcp/rom-fs.md) do this the same
way, and this document describes what they share: the virtual root, how paths are interpreted, and what is reported
for each entry. See the [format catalog](../formats/README.md) for which filesystems are supported.

## The virtual root

The virtual root contains one directory for every named filesystem part of the ROM, including aliases. For example,
`fs0/file.txt` is `file.txt` in part `fs0`. Parts that are not filesystems do not appear. A ROM without recognized
filesystems has an empty virtual root. Names come from directory entries, so a filesystem's root directory is named by
its part alias, such as `fs0`, rather than its volume label, and the virtual root itself is named `/`. Two part names
that refer to the same filesystem are both listed.

The part names depend on the ROM. List the root first to discover them, then list a part to discover its files.

## Paths

- Paths use `/` separators and are case-sensitive.
- A leading `/` is accepted. `/` and `.` select the virtual root.
- `.` and `..` work within the virtual root, but a path cannot escape it.
- A trailing `/` requires the entry to be a directory.

### Symbolic links

Symbolic links, such as those recorded by Rock Ridge, are followed in intermediate path components and when a path ends
with `/`. Link targets are resolved within the filesystem containing the link, as if it were the root directory:
absolute targets start from that filesystem's root, and `..` stops there. Dangling links, and paths that follow more
than 40 links, are errors. Listing or inspecting a final symbolic link reports the link itself; whether reading or
copying one follows it depends on the command.

## Entries

Listing a directory returns its immediate children; listing a file returns only that file. An empty directory returns
an empty list. Each entry is a mapping with these keys:

| Key | Meaning |
| --- | --- |
| `name` | The directory-entry name. |
| `type` | `file`, `directory`, or `symlink`. |
| `target` | For symbolic links only, the recorded link target. |

Inspecting an entry returns a mapping with `name`, `type`, and `size` in bytes, plus any metadata the filesystem
records for it. Directory sizes are `null` when unavailable; they are never totaled recursively. A minimal result for a
five-byte file is `{"name":"file.bin","type":"file","size":5}`.

### Metadata

The additional fields depend on the filesystem, and include attributes, file types, addresses, ownership, permissions,
and identifiers. Fields that FRIT does not recognize or that a filesystem does not record are omitted.

- **Timestamps** are ISO 8601 strings under `created`, `modified`, `accessed`, `changed`, or `recorded`, as appropriate.
  Timezone offsets and date-only precision are preserved; local times have no timezone suffix. Missing and invalid
  timestamps are omitted. Timestamps are parsed from FAT, ISO 9660 directory recording times, Rock Ridge time stamps,
  UDF file entries, Philips CD-i (CD-RTOS) directory records, the Xbox XDVDFS volume header, Nintendo 64DD MFS, ProDOS,
  and CP/M Plus SFCBs. Unsupported filesystem extensions, such as third-party CP/M timestamp schemes, remain
  unsupported.
- **Rock Ridge** also records `backed_up`, `expires`, and `effective` times, POSIX attributes (`mode`, `nlink`, `uid`,
  `gid`, `ino`, and `rdev`), and symbolic links, whose target is reported as `target` like that of every symbolic link.
  Amiga Rock Ridge records `amiga_protection` (the AmigaOS protection bits) and `amiga_comment`.
- **Famicom Disk System** files report the numeric `file_type` and a `file_type_name` of `PRG`, `CHR`, or `VRAM`.
  The name is `null` for an unrecognized code.
- **Apple ISO 9660 extensions** record `file_type` and `aux_type` (ProDOS), or `hfs_type`, `hfs_creator`, and
  `finder_flags` (HFS). A resource fork, recorded as an associated file, is reported as its size,
  `resource_fork_size`; it cannot be read or copied.
- **ISO 9660 images** list the SUSP extensions they declare as `susp_extensions` on their root. Files compressed with
  zisofs or zisofs2 are read decompressed, with their recorded `compressed_size` and `compression` (`zisofs`,
  `zisofs2-zlib`, `zisofs2-xz`, `zisofs2-zstd`, or `zisofs2-bzip2`). zisofs2 LZ4 compression is not supported.

## Reading files

Reading a file returns its exact bytes, undecoded and with no newline added. Reading a directory, including the virtual
root, is an error. Whether a final symbolic link is followed when
reading depends on the command, as described above.

## Errors

Missing paths, file paths used as directories, paths above the virtual root, and malformed filesystem data are errors.
