# CHIP-8 / S-CHIP / XO-CHIP ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `chip8_chip8` plugin

### CHIP-8 / S-CHIP / XO-CHIP bytecode program

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.ch8`, `.sc8`, `.xo8`
- **Format ID**: `chip8-bytecode`
- **Converts From**: None

Detection checks the extension, the loadable size (2 to 65,024 bytes), and the first instruction. These dialects
share a headerless format. Detection identifies the family, and the extension provides a dialect hint. Programs can
include inline data. Filename structure is parsed, and detection requires a supported extension.
