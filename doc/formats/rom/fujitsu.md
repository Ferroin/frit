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
- **File Extensions**: `.d77`, `.d88`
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

### Fujitsu FM Towns disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: CUE sheet with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional `.sbi` subchannel file
- **Format ID**: `fujitsu-fm-towns-cue`
- **Converts From**: `fujitsu-fm-towns-ccd`, `fujitsu-fm-towns-chd`, `fujitsu-fm-towns-iso`, `fujitsu-fm-towns-isz`,
  `fujitsu-fm-towns-mds`, `fujitsu-fm-towns-nrg`, `fujitsu-fm-towns-toc`

Select the `.cue` descriptor; FRIT locates referenced track files relative to it.

### Fujitsu FM Towns disc image in cdrdao TOC format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only cdrdao TOC files with supported track modes and referenced files are supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: cdrdao TOC file with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`)
- **Format ID**: `fujitsu-fm-towns-toc`
- **Converts From**: None

Select the `.toc` descriptor; FRIT locates referenced track files relative to it.

### Fujitsu FM Towns disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: CHD disc image with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.chd`
- **Format ID**: `fujitsu-fm-towns-chd`
- **Converts From**: `fujitsu-fm-towns-ccd`, `fujitsu-fm-towns-cue`, `fujitsu-fm-towns-iso`, `fujitsu-fm-towns-isz`,
  `fujitsu-fm-towns-mds`, `fujitsu-fm-towns-nrg`, `fujitsu-fm-towns-toc`

Reads CD-style CHD disc images and exposes the ISO 9660 filesystem on Track 1.

### Fujitsu FM Towns disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: CloneCD `.ccd` descriptor with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data
- **Format ID**: `fujitsu-fm-towns-ccd`
- **Converts From**: None

Select the `.ccd` descriptor; FRIT locates the `.img` and optional `.sub` files sharing its stem and directory.

### Fujitsu FM Towns disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: 2048-byte sector image starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.iso`
- **Format ID**: `fujitsu-fm-towns-iso`
- **Converts From**: `fujitsu-fm-towns-ccd`, `fujitsu-fm-towns-chd`, `fujitsu-fm-towns-cue`, `fujitsu-fm-towns-isz`,
  `fujitsu-fm-towns-mds`, `fujitsu-fm-towns-nrg`, `fujitsu-fm-towns-toc`

Single-track 2048-byte sector FM Towns CD-ROM image.

### Fujitsu FM Towns disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: `IsZ!` header whose decoded ISO image starts with `IPL4` and holds an ISO 9660 filesystem
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Format ID**: `fujitsu-fm-towns-isz`
- **Converts From**: None

Select the first segment (`name.isz`, `name.part01.isz`, or `name.part001.isz`); FRIT locates continuation segments.

### Fujitsu FM Towns disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only Alcohol 120% MDS/MDF images with supported track modes are supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: MDS descriptor with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`)
- **Format ID**: `fujitsu-fm-towns-mds`
- **Converts From**: None

Select the `.mds` descriptor; FRIT locates referenced `.mdf` data files relative to it.

### Fujitsu FM Towns disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: Nero NRG disc image with Track 1 starting with `IPL4` and holding an ISO 9660 filesystem
- **File Extensions**: `.nrg`
- **Format ID**: `fujitsu-fm-towns-nrg`
- **Converts From**: None

Reads Nero NRG disc images and exposes the ISO 9660 filesystem on Track 1.

### Fujitsu FM Towns floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires an FM Towns `IPL4` boot sector in decoded track 0, side 0, sector 1; non-bootable
  FM Towns MFM images fall back to the generic HxC MFM format.
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM` header, validated track table, and `IPL4` signature in track 0, side 0, sector 1
- **File Extensions**: `.mfm`
- **Format ID**: `fujitsu-fm-towns-mfm`
- **Converts From**: None

Parses the HxC MFM header and track table, reporting track count, side count, and rotational speed in RPM.

### Fujitsu FM Towns floppy disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection, full sector reading, and filesystem access require a single-volume image containing an
  FM Towns `IPL4` boot sector in track 0, side 0, sector 1. Other images fall back to the generic TeleDisk format.
  Advanced compression (`td`) is supported for images of TeleDisk 2.x.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 12-byte `TD` or `td` header with valid CRC-16 and `IPL4` signature in track 0, side 0, sector 1
- **File Extensions**: `.td0`
- **Format ID**: `fujitsu-fm-towns-td0`
- **Converts From**: `fujitsu-fm-towns-d88`, `fujitsu-fm-towns-hdm`, `fujitsu-fm-towns-mfm`

Validates the 12-byte Sydex TeleDisk header and CRC-16, reporting the version, side count, and compression flag.
Decoded sectors from single-volume images expose recognized FAT12/FAT16 filesystems.

Converting from other formats keeps the sectors in the order they are recorded, including those that are deleted or
have a wrong CRC. Names and comments, write protection, and the lengths of gaps are not kept. The
`compression` option selects normal or TeleDisk 2.x advanced compression. D88 files with more than
one disk, and disks without the boot sector required for detection, cannot be converted.

### Fujitsu FM Towns hard disk image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: `IPL4` boot sector and `SCSI` partition table signature, raw or after a 4,096-byte HDI header
- **File Extensions**: `.h0`, `.h1`, `.h2`, `.h3`, `.h4`, `.h5`, `.h6`, `.hdi`
- **Format ID**: `fujitsu-fm-towns-hdd`
- **Converts From**: None

Supports raw SCSI hard disk images and 4,096-byte HDI-headered images.
