# `xdelta1` plugin

This format is provided by the `xdelta1` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## xdelta 1

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Historical normalized patches, obsolete instruction types rejected by the xdelta 1 decoder, patches
  with compressed-source or compressed-target flags, and multi-input patches are not supported.
- **File Extensions**: `.xdelta`
- **Generation Flags**: None
- **Format ID**: `xdelta1`

Reads the 1.0, 1.0.4, and 1.1/1.2 encodings supported by the restored xdelta 1 decoder, including gzip-compressed data
and control streams, sequential source offsets, and source/output MD5 validation. The no-verify flag disables checksum
checks, but sizes are still checked. Only single-input patches are supported. Historical normalized patches and obsolete
instruction types rejected by the restored decoder are unsupported. Patches with compressed-source or compressed-target
flags are rejected. Filenames are Latin-1 metadata and are never opened automatically.
