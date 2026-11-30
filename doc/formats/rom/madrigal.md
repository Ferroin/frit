# Handheld electronic games ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `madrigal_mgw` plugin

### Handheld electronic game simulator bundle in MGW format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Compressed bundles with a late `main.bs` entry require the `.mgw` extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: TAR directory and entry script
- **File Extensions**: `.mgw`
- **Format ID**: `madrigal-mgw`
- **Converts From**: None

The parser recognizes raw and bzip2-compressed TAR v7 bundles with a nonempty `main.bs` entry. It reports member
names in archive order. Without the `.mgw` suffix, compressed bundles must expose the `main.bs` header within a probe
of 1 MiB of compressed input and 64 KiB of decoded data. Both the input and the uncompressed archive must be no
more than 64 MiB.
