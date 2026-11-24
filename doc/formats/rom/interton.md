# Interton ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `interton_vc4000` plugin

### Interton VC 4000 cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`
- **Format ID**: `interton-vc4000`
- **Converts From**: None

ROMs must be between 2 kiB and 6 kiB, without an alignment requirement. The heuristic checks for a plausible S2650
startup instruction and at least 32 absolute loads or stores targeting the PVI register areas at $1700-$17FF or
$1F00-$1FFF. Only filename metadata is parsed.
