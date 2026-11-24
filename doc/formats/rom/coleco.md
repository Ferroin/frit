# Coleco ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `coleco_colecovision` plugin

### Coleco ColecoVision cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.col`
- **Format ID**: `coleco-colecovision`
- **Converts From**: None

Header detection requires one of the two signatures that the BIOS accepts at the start of the ROM, and requires at least
three of the eight restart and interrupt vectors in the header to look like vectors, because the signature alone is too
short to be reliable. ROMs must be no more than 1 MiB in size. Dumps larger than 32 KiB must consist of whole 16 KiB
banks. Headers may be at the start of the dump (including Activision-style banked cartridges), or in the final 16 KiB
bank for MegaCart dumps larger than 32 KiB. The initial header takes precedence if both locations match. Filename
structure and internal header fields are parsed, as is the text of the BIOS title screen relative to the selected
header. Mapper hardware is not identified.

Bank layout and the 1 MiB MegaCart limit are described in the
[MegaCart FAQ](https://adamarchive.org/archive/Technical/MegaCart%20PCB%20FAQ%20v1.02%20(2013)%20(CollectorVision).pdf).
