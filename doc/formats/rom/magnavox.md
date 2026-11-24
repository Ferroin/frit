# Magnavox ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `magnavox_odyssey2` plugin

### Magnavox Odyssey² cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.o2`, `.bin`
- **Format ID**: `magnavox-odyssey2`
- **Converts From**: None

Heuristic detection checks that at least four of the six entry points at the start of the bank that is selected on reset
hold a jump instruction. A few commercial cartridges hold fewer of them there and are only matched by file extension.
ROMs must be an exact multiple of 1 kiB between 1 kiB and 16 kiB in size. Only filename structure is parsed. Philips
Videopac cartridges use the same format.
