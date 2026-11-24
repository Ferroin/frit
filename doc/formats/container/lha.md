# `lha` plugin

This format is provided by the `lha` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## LHA / LZH

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires the optional `frit.native.archive` package; without it, LHA archives are neither detected nor
  read.
- **File Extensions**: `.lha`, `.lzh`
- **Format ID**: `lha-libarchive`
