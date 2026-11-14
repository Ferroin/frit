# Container formats

File extensions are matched without regard to case. Some container formats are provided by more than one implementation, each with its own
format ID; the implementation that is used depends on which optional packages are installed.

`frit container format detect` reports the container formats a file is detected as, and `frit container info` describes a container.
Commands that detect containers accept `--exclude-container-formats`, which takes a comma-separated list of container format IDs or
aliases that are never used. A file in an excluded format is handled as a plain file, and a path to a file inside an archive in an excluded
format is handled as a path inside a regular file, which does not exist.

## Bzip2

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.bz2`
- **Format ID**: `bzip2`

## GZip

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.gz`
- **Format ID**: `gzip`

## RAR

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.rar`
- **Format IDs**: `rar`, `rar-libarchive`

Requires either frit.native.archive (limited support for only some RAR variants), unrar, or some other tool supported by the Python rarfile
package. Does not support encrypted RAR files.

## 7-Zip

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.7z`
- **Format IDs**: `7z-py7zr`, `7z-libarchive`

Requires frit.native.archive for full feature support.

## XZ / LZMA

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.xz`, `.lzma`
- **Format ID**: `xz`

Only XZ format is supported for creation.

## ZIP / ZIP64

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.zip`
- **Format ID**: `zip`

Supports writing TorrentZip and RVZSTD if frit.native.zip is installed, otherwise only supports writing regular ZIP archives.

## Zstd

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.zst`, `.zstd`
- **Format ID**: `zstd`
