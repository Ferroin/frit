# Microsoft ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. FAT entry attributes and
creation, modification, and access timestamps are parsed. CAS file types and binary addresses are exposed.

## `microsoft_msx` plugin

### MSX cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.rom`, `.mx1`, `.mx2`, `.ri`
- **Format ID**: `microsoft-msx-cartridge`
- **Converts From**: None

The `AB` cartridge header must be present at offset 0 or 0x4000, its initialization, CALL statement, device, and BASIC
text addresses must each be zero or within 0x4000-0xBFFF, and at least one of the initialization and BASIC text
addresses must be set. ROMs must be between 16 bytes and 8 MiB in size. Header fields are parsed. For ROMs larger than
64 KiB, the mapper (ASCII 8, ASCII 16, Konami, or Konami SCC) is guessed from writes to bank switching addresses.

### MSX cassette image in CAS format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.cas`
- **Format ID**: `microsoft-msx-cas`
- **Converts From**: None

Images must start with the CAS block header. Binary, tokenized BASIC, and ASCII files are parsed and exposed as a
filesystem; blocks of custom loaders are exposed individually.

### MSX disk image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.dsk`, `.di1`, `.di2`, `.360`, `.720`
- **Format ID**: `microsoft-msx-disk`
- **Converts From**: None

Images must be a whole number of 512-byte sectors between 160 KiB and 720 KiB. Images are heuristic matches if they hold
a FAT12 volume, described by a BIOS parameter block or, for disks without one, by the media descriptor in the FAT. The
filesystem is parsed, including subdirectories. Long file names are ignored.

### MSX hard disk image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.dsk`
- **Format ID**: `microsoft-msx-hdd`
- **Converts From**: None

Images must be a whole number of 512-byte sectors larger than 720 KiB and no larger than 4 GiB. Images hold a single
FAT12 or FAT16 volume, or an MBR with primary and logical partitions, and are heuristic matches if a FAT12 or FAT16
volume is found. The partition table and the filesystem of each partition are parsed. FAT32 volumes are not supported.
