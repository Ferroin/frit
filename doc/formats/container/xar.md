# `xar` plugin

This format is provided by the `xar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## XAR

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read this format.
  FRIT reads files with stored, zlib-compressed, or bzip2-compressed data.
  Package files must have a XAR header. FRIT extracts package data without signature verification.
- **Detection**: FRIT identifies XAR archives from their header and table of contents bounds.
- **File Extensions**: `.pkg`, `.xar`, `.xip`
- **Format ID**: `xar`
