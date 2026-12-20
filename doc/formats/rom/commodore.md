# Commodore ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `commodore_amiga` plugin

### Commodore Amiga executable in Hunk format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Big-endian `HUNK_HEADER` (`0x000003F3`) magic, hunk size table, and initial hunk block type
- **File Extensions**: `.exe`, `.hunk`
- **Format ID**: `commodore-amiga-hunk`
- **Converts From**: None

FRIT validates the `HUNK_HEADER` resident library list, hunk table range, hunk size table (including Chip, Fast, and Extended memory
flags), and initial executable hunk block type (`HUNK_CODE`, `HUNK_DATA`, `HUNK_BSS`, or `HUNK_OVERLAY`). Standard hashes cover the
complete file.

## `commodore_c64` plugin

### Commodore 64 cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-c64-crt`
- **Converts From**: None

Images start with a header of at least 64 bytes holding the space-padded `C64 CARTRIDGE` signature, the header length,
the CRT version (1.00, 1.01, or 2.00), a C64 hardware type from the VICE list, the EXROM and GAME line states, a
subtype, and a 32-byte name. The CHIP packets that follow must exactly fill the rest of the image; FRIT reports the
chip type, bank, load address, and size of each. Images recording the incorrect header length `0x20` are read with
their CHIP packets at offset `0x40`.
