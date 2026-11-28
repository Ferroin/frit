# `zip` plugin

This format is provided by the `zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ZIP / ZIP64

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Conditions**: Self-extracting archives are not supported. Writing TorrentZip and RVZSTD archives requires the
  optional `frit.native.zip` package; without it, only regular ZIP archives can be written.
- **Multi-volume archives**: Open the final `.zip` with `.z01`, `.z02`, … beside it. For numbered byte
  splits, open `.zip.001` and keep the remaining parts beside it.
- **File Extensions**: `.zip`, `.zip.001`
- **Format ID**: `zip`
