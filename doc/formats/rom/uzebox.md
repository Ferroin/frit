# Uzebox ROM Formats

## Uzebox game dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: File header
- **File Extensions**: `.uze`
- **Format ID**: `uzebox-uzebox`

Header detection requires the `UZEBOX` marker at the start of the 512 byte header. ROMs must hold at least one byte after the header.
Filename structure and header fields are parsed. Programs in Intel HEX format are not supported.
