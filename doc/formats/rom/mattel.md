# Mattel ROM Formats

## Mattel Intellivision cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.int`, `.bin`
- **Format ID**: `mattel-intellivision-raw`

Heuristic detection checks that the ROM consists of 10-bit words stored as big-endian 16-bit words, which is the case for all cartridges
other than homebrew that uses 16-bit ROMs. ROMs must be an exact multiple of 2 bytes between 1 kiB and 128 kiB in size. Only filename
structure is parsed.

Images in the Intellicart format, which use the `.rom` extension, are not supported.
