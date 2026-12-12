# `arj` plugin

This format is provided by the `arj` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## ARJ

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Install `frit-core[7z]` to read this format.
  FRIT reads unencrypted ARJ archives using methods 0 through 4, including files that span volumes.
  Open the first volume and keep the subsequent volumes alongside it with the same stem. A set can start with
  `.arj`, `.a00`, or `.a01` and continue with the next `.aNN` extension (`.a01` follows `.arj` or an initial
  `.a00`, and a set starting at `.arj` can use `.a00` after `.a99`). Numeric sets start at `.000` or `.001` and
  continue with consecutive three-digit extensions.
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
  ARJ archives. For archives that span volumes, open the `.exe` and keep the further volumes alongside it with the
  same stem and extensions `.a01`, `.a02`, …
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in 7-Zip, the archive starts at the first ARJ main header within
  the first 8 MiB that passes 7-Zip's header checks and can be opened.
- **File Extensions**: `.exe`
- **Format ID**: `arj-sfx`
