# Accessing files inside ROMs

`frit rom fs` provides five commands:

```sh
frit rom fs ls image.rom /
frit rom fs stat image.rom fs0/path/to/file
frit rom fs cat image.rom fs0/path/to/file > contents.bin
frit rom fs cp image.rom fs0/path/to/directory extracted
frit rom fs mount image.rom /mnt/image
```

Each command other than `mount` requires a ROM path and a path inside the ROM. `cp` also requires a local destination,
and `mount` requires a local mount point instead of a path inside the ROM (see [Mounting](#mounting)). The virtual root
contains one directory for every named filesystem part of the ROM, including aliases. For example, `fs0/file.txt`
accesses `file.txt` in part `fs0`. Non-filesystem parts do not appear. Paths use `/` separators and are case-sensitive.
A leading `/` is accepted; `/` and `.` select the virtual root. `.` and `..` work within the virtual root, but paths
cannot escape it. A trailing `/` requires a directory. Symbolic links, such as those recorded by Rock Ridge, are
followed in intermediate path components and when a path ends with `/`. Link targets are resolved within the filesystem
containing the link, as if it were the root directory: absolute targets start from that filesystem's root, and `..`
stops there. Dangling links, and paths that follow more than 40 links, are errors. `ls` and `stat` report a final
symbolic link itself. ROMs without recognized filesystems have an empty virtual root.

`ls` returns a list of mappings with `name` and `type` keys. Types are `file`, `directory`, or `symlink`; symbolic links
also have a `target` key holding the recorded link target.
A directory lists its immediate children; a file lists only itself. Empty directories produce an empty list.

`stat` returns a single mapping with `name`, `type`, and `size` in bytes, plus the filesystem metadata available for
that entry. Directory sizes are `null` when unavailable; they are not calculated recursively. Additional fields depend
on the filesystem, including attributes, file types, addresses, ownership, permissions, and identifiers. Recorded
timestamps use ISO 8601 strings under `created`, `modified`, `accessed`, `changed`, or `recorded`, as appropriate.
Timezone offsets and date-only precision are preserved; local times have no timezone suffix. Missing and invalid
timestamps are omitted. Timestamp parsing covers FAT, ISO 9660 directory recording times, Rock Ridge time stamps, UDF
file entries, ProDOS, and CP/M Plus SFCBs. Rock Ridge also records `backed_up`, `expires`, and `effective` times, POSIX
attributes (`mode`, `nlink`, `uid`, `gid`, `ino`, and `rdev`), and `symlink_target` for symbolic links. Amiga Rock Ridge
records `amiga_protection` (the AmigaOS protection bits) and `amiga_comment`. Apple ISO 9660 extensions record
`file_type` and `aux_type` (ProDOS), or `hfs_type`, `hfs_creator`, and `finder_flags` (HFS). A resource fork, recorded
as an associated file, is reported as its size, `resource_fork_size`; it is not extracted by `cat` or `cp`. ISO 9660
images list the SUSP extensions they declare as `susp_extensions` on their root. ISO 9660 files compressed with zisofs
or zisofs2 are read decompressed, with their recorded `compressed_size` and `compression` (`zisofs`, `zisofs2-zlib`,
`zisofs2-xz`, `zisofs2-zstd`, or `zisofs2-bzip2`); zisofs2 LZ4 compression is not supported. Unsupported filesystem
extensions, such as third-party CP/M timestamp schemes, remain unsupported.

`ls` and `stat` follow the global `--output-format` setting, including JSON and YAML.
**`cat` always writes raw file bytes to stdout and ignores the selected output format.** It adds no newline and rejects
directories. `cat --symlinks resolve` (the default) follows a final symbolic link; `--symlinks contents` writes its
target instead.

`cp` copies files or directory trees using `cp -R` destination naming. If the destination is an existing directory (not
a symlink), the source basename is appended. Otherwise, the destination becomes the name of the copied file or
directory. Copying `/` or `.` copies the virtual root's contents directly into the destination. Existing directories are
merged, and empty directories are retained. Existing files cause an error and are never overwritten. Destination
symlinks, including dangling links and symlink entries inside the copied tree, are rejected. Source entry names that
could escape the local destination are rejected. Collisions are checked before copying begins; an I/O failure during
copying may leave completed files and directories in place. The parent of a new destination must already exist. Copying
preserves file contents; it does not preserve host permissions or timestamps. Successful copies produce no output.

`cp --symlinks` selects how symbolic links in the copied tree, including a symbolic link being copied, are handled:

- `link` recreates them as symbolic links with their recorded targets, unchanged. It is an error on platforms where frit
  does not create symbolic links, which currently includes Windows.
- `resolve` copies what they refer to. Dangling links, links that exceed the link limit, and links to a directory that
  contains them are skipped with a warning.
- `contents` writes each link as a regular file holding its target.
- `auto`, the default, behaves as `link` where symbolic links can be created and as `resolve` elsewhere.

Every command supports the usual ROM options: `--format`, `--patch`, `--patch-format`, `--autopatch`/`--no-autopatch`,
and the `--exclude-rom-formats`, `--exclude-patch-formats`, and `--exclude-container-formats` options. See
`frit rom fs COMMAND --help` for details.

## Examples and options

Use `ls` (not `list`) in the CLI. Global options go before `rom`; command options go after the subcommand:

```sh
frit --output-format json rom fs ls --no-autopatch image.rom fs0
frit rom fs stat --no-autopatch image.rom fs0/file.bin
frit rom fs cat --no-autopatch image.rom fs0/file.bin > file.bin
frit rom fs cp --no-autopatch image.rom fs0 extracted
```

The paths in these examples depend on the image. List `/` first to discover part names, then list a part to discover its
files. A file listing in JSON looks like `[{"name":"file.bin","type":"file"}]`. A minimal stat result looks like
`{"name":"file.bin","type":"file","size":5}`; additional fields depend on the filesystem. Names come from directory
entries, so a filesystem root is named by its part alias, such as `fs0`, rather than its volume label.

Automatic softpatching defaults to enabled through `cli.autopatch`. All five commands inspect, extract, or mount the
patched view of the ROM. Use `--no-autopatch` to disable discovery, or `--patch update.ips` (repeatable) to supply patches
explicitly. `--no-autopatch` does not disable explicit patches. `frit patch auto list image.rom` shows discovered
patches in application order.

`--format FORMAT_ID` selects a ROM format directly; otherwise detection may prompt if several formats match.
`--patch-format FORMAT_ID` selects the format of supplied patches. Exclusion options take comma-separated IDs; `none`
clears configured exclusions. ROM exclusions filter autodetection, not a format explicitly selected by `--format`.

Copying to a new destination `extracted` creates that file or directory; copying a part to an existing `extracted/`
creates `extracted/fs0/`. Copying `/` into `extracted/` instead creates its part directories immediately below
`extracted/`. Aliases are copied separately, so two part names referring to the same filesystem produce two copies. A
symlink in a user-selected parent path is allowed, but a destination symlink itself is rejected.

Failures have a nonzero exit status and diagnostics on stderr. A failed `cat` may already have written some file bytes;
check the exit status before using redirected output.

## Mounting

`mount` presents the virtual root of a ROM as a read-only filesystem mounted at a local mount point, with the same
directories, files, and names that the other commands use. It runs in the foreground until the filesystem is unmounted
or the command is interrupted, which also unmounts it, so run it in the background or in another terminal to use the
mounted files:

```sh
frit rom fs mount image.rom /mnt/image &
ls /mnt/image/fs0
fusermount -u /mnt/image
```

On Linux, macOS, and other UNIX-like systems, `mount` uses FUSE through [mfusepy](https://pypi.org/project/mfusepy/),
which is installed by the `mount` extra (`frit-frontend-cli[mount]`), and requires libfuse 2 or 3 (macFUSE or FUSE-T on
macOS). The mount point must be an existing directory. Unmount it with `fusermount -u` (or `fusermount3 -u`) on Linux,
or with `umount` elsewhere. On Linux the filesystem is listed with the type `fuse.frit` and the source `frit:` followed
by the ROM file name.

On Windows, `mount` uses [Dokany](https://github.com/dokan-dev/dokany) 2.x, which must be installed separately; no extra
is needed. The mount point is a drive letter, such as `M:\`, or an empty directory on an NTFS volume. The volume is
labeled with the ROM file name. Names are matched ignoring case, as Windows expects, preferring an exact match, and
entries whose names contain `\`, `:`, `*`, `?`, `"`, `<`, `>`, or `|`, or are longer than 259 UTF-16 code units, are
hidden because Windows cannot open them.

Writes are rejected. Files and directories belong to the user running `mount`, and their permissions are read-only:
recorded POSIX permissions, such as those recorded by Rock Ridge, are kept without their write bits, and other entries
use `r-xr-xr-x` for directories and `r--r--r--` for files. Modification, access, change, and creation times come from
the recorded `modified`, `accessed`, `changed`, and `created` timestamps, with `recorded` used as the modification time
when no modification time is recorded. Missing access and change times use the modification time, and entries without
any recorded time use the modification time of the ROM file. Local times without a timezone are taken to be in the
local timezone, and dates without a time are taken to be at midnight. Directory sizes are reported as 0, and the size of
the filesystem is that of the ROM file, with no free space. Other metadata reported by `stat` is not presented. Entries
whose names cannot be used in a local path, such as names containing `/`, are hidden.

`mount --symlinks` selects how symbolic links are presented:

- `link` presents them as symbolic links. Their targets are rewritten so that the host resolves them as frit does:
  absolute targets are made relative to the link, so that they start from the root of the filesystem containing it,
  and leading `..` components that would leave that filesystem are dropped. `..` components later in a target, such as
  after another symbolic link, are left unchanged and are resolved by the host. It is an error on platforms where frit
  does not present symbolic links, which currently includes Windows.
- `resolve` presents what they refer to. Dangling links and links that exceed the link limit are hidden, and links to
  directories present those directories, including links to a directory that contains them.
- `contents` presents each link as a regular file holding its target.
- `auto`, the default, behaves as `link` where symbolic links are presented and as `resolve` elsewhere.

Requests are handled one at a time. Failures to load FUSE or Dokany, and failures to mount, have a nonzero exit status
and diagnostics on stderr.
