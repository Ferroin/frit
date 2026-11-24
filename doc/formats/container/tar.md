# `tar` plugin

This format is provided by the `tar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## TAR

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.tar`, `.tar.bz2`, `.tar.gz`, `.tar.lzma`, `.tar.xz`, `.tar.zst`, `.tar.zstd`, `.tb2`, `.tbz`,
  `.tbz2`, `.tgz`, `.txz`, `.tzst`
- **Format ID**: `tar`

Archives compressed as a whole with gzip, bzip2, XZ / LZMA, or zstd are read directly as TAR archives, and take
precedence over the compressed file formats. Only regular files and directories are exposed as members; links, devices,
and other special entries are ignored. When several entries share a name, the last one is used. Leading `./` components
are removed from member names.
