# Emerson ROM Formats

## Emerson Arcadia 2001 cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`
- **Format ID**: `emerson-arcadia2001`

ROMs must be between 2 kiB and 32 kiB. The heuristic checks for a plausible S2650 startup instruction and at least 32 absolute loads or
stores targeting the video area at $1800-$1BFF. Only filename metadata is parsed.
