# `xar` plugin

This format is provided by the `xar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## XAR

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format.
  FRIT reads files with stored, zlib-compressed, or bzip2-compressed data.
  Package files must have a XAR header. FRIT extracts package data without signature verification.
- **File Extensions**: `.pkg`, `.xar`, `.xip`
- **Format ID**: `xar`
