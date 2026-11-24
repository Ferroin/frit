# Watara ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `watara_supervision` plugin

### Watara SuperVision cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sv`
- **Format ID**: `watara-supervision`
- **Converts From**: None

Heuristic detection checks that the reset vector at the end of the ROM points at a plausible first instruction within
the part of the cartridge that is mapped on reset, and that the ROM accesses the hardware registers of the console. ROMs
must be between 4 kiB and 512 kiB in size. Only filename structure is parsed.
