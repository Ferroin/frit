# `cab` plugin

This format is provided by the `cab` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## Microsoft CAB

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format.
  FRIT reads standalone cabinets using Store, MSZIP, LZX, or Quantum. Files spanning multiple cabinets are unsupported.
- **File Extensions**: `.cab`
- **Format ID**: `microsoft-cab`
