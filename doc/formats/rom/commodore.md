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
