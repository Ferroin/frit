# Container formats

File extensions are matched without regard to case. Some container formats are provided by more than one implementation, each with its own
format ID; the implementation that is used depends on which optional packages are installed.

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
- **Format IDs**: `zip`, `zip-libarchive`

Supports writing TorrentZip and RVZSTD if frit.native.zip is installed, otherwise only supports writing regular ZIP archives.

## Zstd

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.zst`, `.zstd`
- **Format ID**: `zstd`
