# `zip` plugin

This format is provided by the `zip` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ZIP / ZIP64

- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.zip`
- **Format ID**: `zip`

Supports writing TorrentZip and RVZSTD if frit.native.zip is installed, otherwise only supports writing regular ZIP
archives.
