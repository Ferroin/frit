# Lutro ROM Formats

These formats are provided by the built-in `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `lutro_lutro` plugin

### Lutro game package

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: ZIP signature and entry script
- **File Extensions**: `.lutro`
- **Format ID**: `lutro-lutro`
- **Converts From**: None

ZIP packages contain a root file named `main.lua` or `main.luac`. The parser lists file members from the central
directory.
