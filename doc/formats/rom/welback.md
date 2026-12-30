# Welback ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `welback_megaduck` plugin

### Welback Mega Duck / Cougar Boy cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`, `.cb`, `.duck`
- **Format ID**: `welback-megaduck`
- **Converts From**: None

ROMs must be between 16 kiB and 128 kiB. The heuristic checks for a plausible reset sequence at offset zero and at least
eight LDH accesses to the video registers at $FF10-$FF1F in the first 32 kiB. Only filename metadata is parsed.
