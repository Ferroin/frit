# `lha` plugin

This format is provided by the `lha` plugin in the `frit.core.file.container` [plugin module](../../user/PLUGINS.md).

## LHA / LZH, LArc, and PMarc

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Reading requires the `frit-core[lha]` extra. It supports the header variants and
  compression methods that [lhasa](https://github.com/fragglet/lhasa) can read.
- **Detection**: Without lhasa, FRIT identifies plain archives from the first member header at the start of the file.
- **File Extensions**: `.lha`, `.lzh`, `.lzs`, `.pma`
- **Format ID**: `lha`

## Self-extracting LHA / LZH, LArc, and PMarc

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Detection and reading require the `frit-core[lha]` extra. It supports the same header variants and
  compression methods as other LHA archives.
- **Detection**: The file must start with a header that appears to be a valid DOS, Windows (PE, NE, LE, or LX), ELF, or
  Mach-O executable, whatever program the stub is. As in lhasa, the archive starts at the first member header within the
  first 256 KiB, skipping the header that LHA-SFX and Amiga LhASFX stubs contain.
- **File Extensions**: `.exe`
- **Format ID**: `lha-sfx`
