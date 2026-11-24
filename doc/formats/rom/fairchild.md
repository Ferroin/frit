# Fairchild ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `fairchild_channel_f` plugin

### Fairchild Channel F cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.chf`, `.bin`
- **Format ID**: `fairchild-channel-f-raw`
- **Converts From**: None

Heuristic detection checks that the ROM starts with the marker byte that the BIOS requires, and that it holds a number
of call and jump instructions that target the area in which the BIOS and the cartridge are mapped. ROMs must be between
1 kiB and 62 kiB in size. Only filename structure is parsed.

Images in the Videocart image format, which also use the `.chf` extension, are detected by their file header instead
(see below).

### Fairchild Channel F Videocart image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.chf`
- **Format ID**: `fairchild-channel-f-chf`
- **Converts From**: None

Header detection requires the `CHANNEL F` signature at the start of the file header. The header length, the major
version of the format, the hardware type, the name of the Videocart, and the structure of the packets that follow the
header are validated. RAM packets are also accepted when their length includes the size of their memory region. Filename
structure, header fields, and descriptions of the packets are parsed.
