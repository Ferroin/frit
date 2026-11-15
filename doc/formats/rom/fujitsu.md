# Fujitsu ROM Formats

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
FAT entry attributes and creation, modification, and access timestamps are parsed.

## Fujitsu FM Towns disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## Fujitsu FM Towns disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

## Fujitsu FM Towns disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`

## Fujitsu FM Towns disk image in D88 format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (media type and filesystem)
- **File Extensions**: `.d88`
- **Format ID**: `fujitsu-fm-towns-d88`

D88 images holding several disks are supported. Images are heuristic matches if a disk is 2HD or holds a FAT volume. Disk headers and sectors are
parsed, and FAT12/FAT16 filesystems are parsed, including disks without a BIOS parameter block.

## Fujitsu FM Towns disk image in HDM format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.hdm`
- **Format ID**: `fujitsu-fm-towns-hdm`

Images must be exactly 1,261,568 bytes (77 cylinders, 2 heads, 8 sectors of 1024 bytes). Images are heuristic matches if they hold a FAT volume,
which is parsed, including disks without a BIOS parameter block.

## Fujitsu FM Towns hard disk image

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.hdi`, `.h0`, `.h1`, `.h2`, `.h3`
