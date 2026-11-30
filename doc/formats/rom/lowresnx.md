# LowRes NX ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `lowresnx_lowresnx` plugin

### LowRes NX program

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Programs without early LowRes NX evidence require the `.nx` extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: BASIC statements or ROM data entries
- **File Extensions**: `.nx`
- **Format ID**: `lowresnx-nx`
- **Converts From**: None

Detection checks for recognizable BASIC statements with a matching filename extension, or for LowRes NX command
forms or nonempty inline ROM data within the first 16 KiB. The parser reports title and author comments and the
numbers of embedded ROM entries. Text files must be no more than 1 MiB, with at most 32 KiB of decoded ROM data.
