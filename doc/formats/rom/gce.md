# GCE ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `gce_vectrex` plugin

### GCE Vectrex raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.vec`
- **Format ID**: `gce-vectrex`
- **Converts From**: None

Header detection requires the header to be no more than 512 bytes in length, and requires that the copyright string at
the start of the header is correct. ROMs must be no more than 16 kiB in size. Filename structure and internal header
fields are parsed.
