# Handheld electronic games ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `madrigal_mgw` plugin

### Handheld electronic game simulator bundle in MGW format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: TAR directory and entry script
- **File Extensions**: `.mgw`
- **Format ID**: `madrigal-mgw`
- **Converts From**: None

The parser recognizes raw and bzip2-compressed TAR v7 bundles with a nonempty `main.bs` entry. It reports member
names in archive order. Both the input and the uncompressed archive must be no more than 64 MiB.
