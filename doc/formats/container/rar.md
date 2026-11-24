# `rar` plugin

This format is provided by the `rar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## RAR

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires either the optional `frit.native.archive` package (which only supports some RAR variants) or
  a tool supported by the Python `rarfile` module, such as `unrar`. Without one of them, RAR archives are neither
  detected nor read. Encrypted RAR files are not supported.
- **File Extensions**: `.rar`
- **Format IDs**: `rar`, `rar-libarchive`
