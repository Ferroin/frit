# Fujitsu ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
FAT entry attributes and creation, modification, and access timestamps are parsed.

## `fujitsu_fmtowns` plugin

### Fujitsu FM Towns disk image in D88 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (media type and filesystem)
- **File Extensions**: `.d88`
- **Format ID**: `fujitsu-fm-towns-d88`
- **Converts From**: None

D88 images holding several disks are supported. Images are heuristic matches if a disk is 2HD or holds a FAT volume.
Disk headers and sectors are parsed, and FAT12/FAT16 filesystems are parsed, including disks without a BIOS parameter
block.

### Fujitsu FM Towns disk image in HDM format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.hdm`
- **Format ID**: `fujitsu-fm-towns-hdm`
- **Converts From**: None

Images must be exactly 1,261,568 bytes (77 cylinders, 2 heads, 8 sectors of 1024 bytes). Images are heuristic matches if
they hold a FAT volume, which is parsed, including disks without a BIOS parameter block.
