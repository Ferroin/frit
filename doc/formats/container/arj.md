# `arj` plugin

This format is provided by the `arj` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ARJ

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format.
  FRIT reads standalone, unencrypted ARJ archives using methods 0 through 4. Self-extracting executables and
  files spanning multiple volumes are unsupported.
- **File Extensions**: `.arj`
- **Format ID**: `arj`
