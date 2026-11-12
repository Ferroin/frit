# Fairchild ROM Formats

The format ID `fairchild-channel-f` (aliases `channel-f` and `chf`) automatically selects between the two Channel F formats below,
preferring the Videocart image format when its file header is present.

## Fairchild Channel F cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.chf`, `.bin`
- **Format ID**: `fairchild-channel-f-raw`

Heuristic detection checks that the ROM starts with the marker byte that the BIOS requires, and that it holds a number of call and jump
instructions that target the area in which the BIOS and the cartridge are mapped. ROMs must be between 1 kiB and 62 kiB in size. Only
filename structure is parsed.

Images in the Videocart image format, which also use the `.chf` extension, are detected by their file header instead (see below).

## Fairchild Channel F Videocart image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.chf`
- **Format ID**: `fairchild-channel-f-chf`

Header detection requires the `CHANNEL F` signature at the start of the file header. The header length, the major version of the format,
the hardware type, the name of the Videocart, and the structure of the packets that follow the header are validated. RAM packets are also
accepted when their length includes the size of their memory region, as written by the `bin2chf` converter. Filename structure, header
fields, and descriptions of the packets are parsed.
