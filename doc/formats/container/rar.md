# `rar` plugin

This format is provided by the `rar` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## RAR

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[rars]` to detect and read RAR archives directly. When this extra is absent,
  FRIT uses the base `rarfile` dependency with a supported tool such as `unrar`. Supply passwords
  directly through the underlying RAR library. For multi-volume archives, open the first `.rar` file and
  keep the remaining `.partNN.rar` or legacy `.r00`, `.r01`, … files alongside it. Self-extracting archives
  are not supported.
- **File Extensions**: `.rar`
- **Format IDs**: `rar-rars`, `rar`
