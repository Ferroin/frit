# VM Labs ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `vmlabs_nuon` plugin

### VM Labs NUON executable in BLES format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: `Bles` signature, version 1, big-endian 16-bit COFF offset at `0x52`, and embedded `0x0120` NUON COFF executable
- **File Extensions**: `.run`
- **Format ID**: `vmlabs-nuon-bles`
- **Converts From**: None

FRIT validates the version 1 `Bles` wrapper header and the wrapped big-endian `0x0120` COFF executable, reporting the BLES version,
COFF offset, entry point, and section headers. Standard hashes cover the complete file.

### VM Labs NUON executable in COFF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Big-endian `0x0120` COFF header, optional header, and section table
- **File Extensions**: `.cof`, `.run`
- **Format ID**: `vmlabs-nuon-coff`
- **Converts From**: None

FRIT validates the big-endian `0x0120` COFF header and section table, reporting the entry point and section headers. Standard hashes
cover the complete file.

### VM Labs NUON program image in NUONROM-DISK format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: `NUONROM-DISK` signature, `cd_app.cof` or `nuon.run` boot entry at `0x40`, and COFF or BLES boot payload
- **File Extensions**: `.cd`, `.nuon`, `.run`
- **Format ID**: `vmlabs-nuon-romdisk`
- **Converts From**: None

FRIT validates the `NUONROM-DISK` header, boot entry filename, payload bounds, and COFF or BLES boot payload signature, reporting the
boot filename, offset, length, and boot format. Standard hashes cover the complete file.
