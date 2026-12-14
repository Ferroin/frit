# BytePusher ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `bytepusher_bytepusher` plugin

### BytePusher memory image

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a supported file extension.
- **Verified Against Real Dumps**: No
- **Detection**: Extension
- **File Extensions**: `.bp`, `.bytepusher`
- **Format ID**: `bytepusher-memory-image`
- **Converts From**: None

Detection checks the extension and file size (8 bytes to 16 MiB). The file initializes VM memory starting at address
zero. The opening bytes are parsed for the initial program counter at offsets `0x02`–`0x04` (big-endian), the video
bank at `0x05`, and the audio page at `0x06`–`0x07` (big-endian). Filename structure is parsed.
