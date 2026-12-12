# `cab` plugin

This format is provided by the `cab` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## Microsoft CAB

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read this format.
  FRIT reads cabinets using Store, MSZIP, LZX, or Quantum, including files that span cabinets.
  Open the first `.cab` and keep the remaining cabinets in the same directory under the names recorded in the headers.
- **Detection**: FRIT identifies plain cabinets from the cabinet header.
- **File Extensions**: `.cab`
- **Format ID**: `microsoft-cab`

## Self-extracting Microsoft CAB

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format. The same compression methods are supported
  as for other cabinets. For a set spanning multiple cabinets, open the `.exe` and keep the remaining `.cab` volumes beside it under the
  names recorded in the cabinet headers.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the first cabinet is the first cabinet header within the
  first 8 MiB that passes 7-Zip's header checks and can be opened.
- **File Extensions**: `.exe`
- **Format ID**: `microsoft-cab-sfx`
