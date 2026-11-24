# Emerson ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `emerson_arcadia2001` plugin

### Emerson Arcadia 2001 cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`
- **Format ID**: `emerson-arcadia2001`
- **Converts From**: None

ROMs must be between 2 kiB and 32 kiB. The heuristic checks for a plausible S2650 startup instruction and at least 32
absolute loads or stores targeting the video area at $1800-$1BFF. Only filename metadata is parsed.
