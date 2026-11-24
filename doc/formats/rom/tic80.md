# TIC-80 ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `tic80_tic80` plugin

### TIC-80 cartridge

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Cartridges in PNG format and projects in text formats are not supported.
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.tic`
- **Format ID**: `tic80-tic80`
- **Converts From**: None

Heuristic detection checks that the file consists of a sequence of chunks of defined types that ends exactly at the end
of the file, and that one of the chunks holds a program. Only filename structure is parsed. Cartridges in PNG format and
projects in text formats are not supported.
