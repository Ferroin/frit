# `arj` plugin

This format is provided by the `arj` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ARJ

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read this format.
  FRIT reads unencrypted ARJ archives using methods 0 through 4, including files that span volumes.
  Open the first volume and keep the subsequent volumes alongside it.
- **Detection**: FRIT identifies plain ARJ archives from the main header and its checksum. With `frit-core[7z]`, FRIT
  also reads the archive catalog, so continuation volumes and incomplete multi-volume sets are not detected; without
  it, they are detected but cannot be read.
- **File Extensions**: `.arj`, `.a00`, `.a01`, `.000`, `.001`
- **Format ID**: `arj`

## Self-extracting ARJ

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to detect and read this format. The same methods are supported as for other
  ARJ archives. For archives that span volumes, keep the further volumes, such as `.a01` and `.a02`, alongside the
  executable.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the archive starts at the first ARJ main header within
  the first 8 MiB that passes 7-Zip's header checks and can be opened.
- **File Extensions**: `.exe`
- **Format ID**: `arj-sfx`
