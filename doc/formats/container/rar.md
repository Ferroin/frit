# `rar` plugin

This format is provided by the `rar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## RAR

- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.rar`
- **Format IDs**: `rar`, `rar-libarchive`

Requires either frit.native.archive (limited support for only some RAR variants), unrar, or some other tool supported by
the Python rarfile package. Does not support encrypted RAR files.
