# Coleco ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../PLUGINS.md), with one section per plugin.

## `coleco_colecovision` plugin

### Coleco ColecoVision cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.col`
- **Format ID**: `coleco-colecovision`

Header detection requires one of the two signatures that the BIOS accepts at the start of the ROM, and requires at least three of the
eight restart and interrupt vectors in the header to look like vectors, because the signature alone is too short to be reliable. ROMs must
be no more than 32 kiB in size, so dumps of cartridges with bank switching hardware, such as the MegaCart, are not supported. Filename
structure and internal header fields are parsed, as is the text of the BIOS title screen for cartridges that use it.
