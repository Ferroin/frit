# `lha` plugin

This format is provided by the `lha` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## LHA / LZH, LArc, and PMarc

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Detection and reading require the `frit-core[lha]` extra. It supports the header variants,
  self-extracting archives, and compression methods that [lhasa](https://github.com/fragglet/lhasa) can read.
- **File Extensions**: `.lha`, `.lzh`, `.lzs`, `.pma`
- **Format ID**: `lha`
