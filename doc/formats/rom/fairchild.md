# Fairchild ROM Formats

## Fairchild Channel F cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.chf`, `.bin`
- **Format ID**: `fairchild-channel-f`

Heuristic detection checks that the ROM starts with the marker byte that the BIOS requires, and that it holds a number of call and jump
instructions that target the area in which the BIOS and the cartridge are mapped. ROMs must be between 1 kiB and 62 kiB in size. Only
filename structure is parsed.

Images in the Videocart image format, which also use the `.chf` extension, are not supported.
