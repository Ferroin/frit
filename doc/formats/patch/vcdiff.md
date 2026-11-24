# `vcdiff` plugin

This format is provided by the `vcdiff` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## VCDIFF / xdelta3

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.vcd`, `.vcdiff`, `.xdelta`, `.xdelta3`
- **Generation Flags**: `xdelta3`
- **Format ID**: `vcdiff`

Reads VCDIFF and xdelta3 patches, including compressed patches. Creates uncompressed VCDIFF patches, with per-window
Adler-32 checksums when `xdelta3` is set. `frit patch check` cannot confirm source contents; checksummed patches
validate output when applied.
