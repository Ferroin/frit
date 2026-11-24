# LowRes NX ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `lowresnx_lowresnx` plugin

### LowRes NX program

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: BASIC statements or ROM data entries
- **File Extensions**: `.nx`
- **Format ID**: `lowresnx-nx`
- **Converts From**: None

Detection checks for recognizable BASIC statements with a matching filename extension, or for LowRes NX
statements or inline ROM entries. The parser reports title and author comments and the numbers of embedded ROM
entries. Text files must be no more than 1 MiB, with at most 32 KiB of decoded ROM data.
