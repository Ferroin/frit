# Mattel ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `mattel_intellicart` plugin

### Mattel Intellivision Intellicart image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.rom`
- **Format ID**: `mattel-intellivision-intellicart`
- **Converts From**: None

Header detection requires the auto-baud byte `0xA8` at the start of the file, followed by the number of segments and its
one's complement. The address ranges and CRC-16 values of the segments and of the attribute tables that follow them are
validated. Any data after the attribute tables, such as metadata tags, is ignored. Filename structure, header fields,
the address ranges of the segments, and the memory map described by the attribute tables are parsed.

### Mattel Intellivision Cuttle Cart 3 image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.rom`
- **Format ID**: `mattel-intellivision-cuttle-cart-3`
- **Converts From**: None

Identical to the [Intellicart image](#mattel-intellivision-intellicart-image) format, except that the auto-baud byte is
`0x41` for the standard mode of the Cuttle Cart 3 or `0x61` for its advanced mode. The mode is parsed in addition to the
data parsed for Intellicart images.

## `mattel_intellivision` plugin

### Mattel Intellivision cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.int`, `.bin`
- **Format ID**: `mattel-intellivision-raw`
- **Converts From**: None

Heuristic detection checks that the ROM consists of 10-bit words stored as big-endian 16-bit words, which is the case
for all cartridges other than homebrew that uses 16-bit ROMs. ROMs must be an exact multiple of 2 bytes between 1 kiB
and 128 kiB in size. Only filename structure is parsed.

Images in the Intellicart and Cuttle Cart 3 formats, which use the `.rom` extension, are detected by their headers
instead (see below).
