# `arj` plugin

This format is provided by the `arj` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ARJ

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format.
  FRIT reads unencrypted ARJ archives using methods 0 through 4, including files that span volumes.
  Open the first volume and keep the subsequent volumes alongside it. Self-extracting executables are unsupported.
- **File Extensions**: `.arj`, `.a00`, `.a01`, `.000`, `.001`
- **Format ID**: `arj`
