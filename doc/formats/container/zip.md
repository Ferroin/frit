# `zip` plugin

This format is provided by the `zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ZIP / ZIP64

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Conditions**: Writing TorrentZip and RVZSTD archives requires the optional `frit.native.zip` package; without it,
  only regular ZIP archives can be written.
- **File Extensions**: `.zip`
- **Format ID**: `zip`
