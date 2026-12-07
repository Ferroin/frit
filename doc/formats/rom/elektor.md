# Elektor ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `elektor_tvgc` plugin

### Elektor TV Games Computer program in TVC format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Files without the `.tvc` extension are not detected, because the format only has a one-byte marker.
- **Verified Against Real Dumps**: Yes
- **Detection**: Header
- **File Extensions**: `.tvc`
- **Format ID**: `elektor-tv-games-computer`
- **Converts From**: None

Detection requires the `.tvc` extension. The five-byte header starts with $02, followed by big-endian load and execution
addresses. Both addresses are parsed. The payload must be nonempty, fit within the 15-bit address space, and contain the
execution address. Expanded memory configurations are accepted, including files extending into the PVI area. The data
part excludes the header.
