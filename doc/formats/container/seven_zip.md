# `seven_zip` plugin

This format is provided by the `seven_zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## 7-Zip

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Full feature support requires the optional `frit.native.archive` package; without it, only the
  features supported by `py7zr` are available.
- **File Extensions**: `.7z`
- **Format IDs**: `7z-py7zr`, `7z-libarchive`
