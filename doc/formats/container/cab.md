# `cab` plugin

This format is provided by the `cab` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## Microsoft CAB

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format.
  FRIT reads cabinets using Store, MSZIP, LZX, or Quantum, including files that span cabinets.
  Keep the cabinets in the same directory under the names recorded in the cabinet headers. Self-extracting
  archives are not supported.
- **File Extensions**: `.cab`
- **Format ID**: `microsoft-cab`
