# `seven_zip` plugin

This format is provided by the `seven_zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## 7-Zip

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Conditions**: Install `frit-core[7z]` to read and write through the official 7-Zip engine. When the native engine
  is unavailable, FRIT reads the subset supported by `py7zr`. Each installation exposes the format ID for its active
  backend. Both backends read numbered volumes; open `.7z.001` and keep `.7z.002`, `.7z.003`, … alongside it.
  Self-extracting archives are not supported.
- **File Extensions**: `.7z`, `.7z.001`
- **Format IDs**: `7z-native`, `7z-py7zr`
