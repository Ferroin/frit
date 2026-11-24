# Amstrad ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
CP/M file users and attributes are exposed. CP/M Plus SFCB creation/access and modification timestamps are parsed.

## `amstrad_cpc` plugin

### Amstrad CPC disk image in DSK format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-dsk`
- **Converts From**: None

Images must start with the `MV - CPC` disk information block. Tracks and sectors are parsed. CP/M filesystems are parsed
in the AMSDOS data and system formats, the IBM format, and the PCW / Spectrum +3 formats described by the disk
specification in the first sector (or its 173 KiB default), including double-sided disks in either side order and disks
with 16-bit block numbers. AMSDOS and +3DOS file headers are left in file data. Disks in other formats are not parsed.
CP/M Plus disk labels select timestamp mode but are not exposed as files.

### Amstrad CPC disk image in extended DSK format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-edsk`
- **Converts From**: None

Images must start with the `EXTENDED CPC DSK File` disk information block. Tracks, including unformatted ones, and
sectors with their recorded sizes are parsed. CP/M filesystems are parsed as for DSK images.
