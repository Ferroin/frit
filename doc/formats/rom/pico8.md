# PICO-8 ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `pico8_pico8` plugin

### PICO-8 cartridge in text format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: File header
- **File Extensions**: `.p8`
- **Format ID**: `pico8-pico8-p8`
- **Converts From**: None

Header detection requires the two lines that start every text cartridge: the signature naming the console, and the
version of the format. Cartridges must be no more than 1 MiB in size. Filename structure, the version of the format, and
the names of the sections of the cartridge are parsed.

### PICO-8 cartridge in PNG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: File header
- **File Extensions**: `.p8.png`
- **Format ID**: `pico8-pico8-png`
- **Converts From**: None

Header detection requires a PNG file whose picture is 160 by 205 pixels with four channels of eight bits each and is not
interlaced, and requires that the cartridge data hidden in the lowest bits of the picture can be decoded. Other PNG
files with the same properties cannot be told apart from cartridges. Cartridges must be no more than 1 MiB in size.
Filename structure, the version of the format, and whether the program is stored as plain text or compressed are parsed.

### PICO-8 cartridge in raw format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic
- **File Extensions**: `.p8.rom`
- **Format ID**: `pico8-pico8-rom`
- **Converts From**: None

Heuristic detection checks that the code area of the cartridge holds a program, which is either compressed in one of the
two formats that the console uses or plain text followed by nothing but zero bytes. Cartridges without a program are
only matched by file extension. Cartridges must be exactly 32 kiB in size. Only filename structure is parsed.
