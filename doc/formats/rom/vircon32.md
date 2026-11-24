# Vircon32 ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `vircon32_vircon32` plugin

### Vircon32 virtual console ROM

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: ROM header and section headers
- **File Extensions**: `.v32`
- **Format ID**: `vircon32-v32`
- **Converts From**: None

Detection recognizes the `V32-CART` and `V32-BIOS` signatures and validates the layout and lengths of the
program, texture, and sound sections. The parser reports the ROM title, console and ROM versions and revisions,
section offsets and lengths, and texture and sound counts.
