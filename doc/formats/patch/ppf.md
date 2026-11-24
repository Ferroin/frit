# `ppf` plugin

This format is provided by the `ppf` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## PPF 1.0, 2.0, and 3.0

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **File Extensions**: `.ppf`
- **Generation Flags**: None
- **Format ID**: `ppf`

Supports PPF 1.0, 2.0, and 3.0 patches, including `FILE_ID.DIZ` trailers, PPF 2.0 source size and BIN block checks, and
PPF 3.0 64-bit offsets, BIN (`0x9320`) and GI (`0x80a0`) block checks, and undo data (ignored during forward
application). Records writing past the end of the source extend the output with zero-filled gaps. Description and
`FILE_ID.DIZ` metadata are decoded as Latin-1.
