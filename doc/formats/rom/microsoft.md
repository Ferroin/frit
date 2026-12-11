# Microsoft ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. FAT entry attributes and
creation, modification, and access timestamps are parsed. CAS file types and binary addresses are exposed. XDVDFS entry
attributes and the volume timestamp are parsed.

## `microsoft_msx` plugin

### MSX cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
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

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [MSX cassette files](../filesystem.md#msx-cassette-files)
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.cas`
- **Format ID**: `microsoft-msx-cas`
- **Converts From**: None

Images must start with the CAS block header. Binary, tokenized BASIC, and ASCII files are parsed and exposed as a
filesystem; blocks of custom loaders are exposed individually.

### MSX disk image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.dsk`, `.di1`, `.di2`, `.360`, `.720`
- **Format ID**: `microsoft-msx-disk`
- **Converts From**: None

Images must be a whole number of 512-byte sectors between 160 KiB and 720 KiB. Images are heuristic matches if they hold
a FAT12 volume, described by a BIOS parameter block or, for disks without one, by the media descriptor in the FAT. The
filesystem is parsed, including subdirectories. Long file names are ignored.

### MSX hard disk image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.dsk`
- **Format ID**: `microsoft-msx-hdd`
- **Converts From**: None

Images must be a whole number of 512-byte sectors larger than 720 KiB and no larger than 4 GiB. Images hold a single
FAT12 or FAT16 volume, or an MBR with primary and logical partitions, and are heuristic matches if a FAT12 or FAT16
volume is found. The partition table and the filesystem of each partition are parsed. FAT32 volumes are not supported.

## `microsoft_xbox` plugin

All Xbox formats require the XDVDFS filesystem of the game partition to hold a `default.xbe` in its root directory,
matched without regard to case, that starts with `XBEH` and contains the first 0xB0 bytes of its certificate. Images
must be a whole number of 2048-byte sectors no larger than a DVD-9. The certificate is parsed, including the title ID,
title name, and region flags. The serial number is derived from the title ID, such as `MS-004` for 0x4D530004. No serial number is derived when the
publisher code is not two ASCII uppercase letters or digits.

### Microsoft Xbox disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [XDVDFS](../filesystem.md#xdvdfs)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `microsoft-xbox-iso`
- **Converts From**: `microsoft-xbox-cci`

This is an image of the complete disc, including the DVD-Video partition, as catalogued by Redump. The game partition
must start at offset 0x18300000. CCI images holding only the game partition cannot be converted to this format.

### Microsoft Xbox disc image in XISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [XDVDFS](../filesystem.md#xdvdfs)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`, `.xiso`
- **Format ID**: `microsoft-xbox-xiso`
- **Converts From**: `microsoft-xbox-cci`, `microsoft-xbox-iso`

This is an image of only the XDVDFS game partition of the disc, starting at offset 0.

### Microsoft Xbox disc image in CCI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [XDVDFS](../filesystem.md#xdvdfs)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cci`
- **Format ID**: `microsoft-xbox-cci`
- **Converts From**: `microsoft-xbox-iso`, `microsoft-xbox-xiso`

This is a Cerbios Compressed Image, as written by Team Resurgent's Repackinator and XboxToolkit: 2048-byte blocks, each
stored as is or LZ4-compressed. The decoded image may hold either the complete disc or only the game partition. Split
images (`Game.1.cci`, `Game.2.cci`, and so on) are read as one image when opened from the first part.
