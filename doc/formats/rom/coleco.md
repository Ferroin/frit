# Coleco ROM Formats

## Coleco ColecoVision cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.col`
- **Format ID**: `coleco-colecovision`

Header detection requires one of the two signatures that the BIOS accepts at the start of the ROM, and requires at least three of the
eight restart and interrupt vectors in the header to look like vectors, because the signature alone is too short to be reliable. ROMs must
be no more than 32 kiB in size, so dumps of cartridges with bank switching hardware, such as the MegaCart, are not supported. Filename
structure and internal header fields are parsed, as is the text of the BIOS title screen for cartridges that use it.

## Coleco ColecoVision MegaCart cartridge dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.col`, `.rom`

Bank-switched images larger than 32 KiB; the last 16 KiB bank is mapped at 0x8000 and carries the BIOS signature.
