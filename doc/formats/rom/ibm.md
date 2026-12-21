# IBM ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `ibm_pc` plugin

### IBM PC floppy disk image in DSK format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Automatic IBM PC detection requires matching BIOS parameter block and sector geometry. FAT access requires
  a complete rectangular sector layout.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: CPCEMU disk and track headers plus a recognized IBM PC sector layout
- **File Extensions**: `.dsk`
- **Format ID**: `ibm-pc-dsk`
- **Converts From**: `ibm-pc-edsk`, `ibm-pc-floppy`, `ibm-pc-mfm`, `ibm-pc-td0`

The standard DSK container holds fixed-size track allocations and sector descriptors. A complete 512-byte sector layout
is exposed in logical order as `disk`. A standard track header can hold at most 29 sector records.
Recognized FAT volumes are exposed as `fs0`.
Select this format explicitly for images without IBM PC boot-sector evidence.

[MAME DSK disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/dsk_dsk.cpp)

### IBM PC floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a PC-style 512-byte sector layout and an IBM PC interface mode or a matching BIOS parameter
  block in a generic interface mode. FAT access requires a complete decoded sector layout.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: HxC MFM signature, track table, and PC interface or boot-sector evidence
- **File Extensions**: `.mfm`
- **Format ID**: `ibm-pc-mfm`
- **Converts From**: `ibm-pc-dsk`, `ibm-pc-edsk`, `ibm-pc-floppy`, `ibm-pc-td0`

The header reports track count, sides, rotational speed, bitrate, and interface. Complete 512-byte layouts expose decoded
sectors in logical order as `disk` and recognized FAT volumes as `fs0`.
Output uses standard IBM MFM address marks, gaps, and one revolution per track.
Sector-format export requires the recorded signal and timing to be reconstructible from the sector data.

[MAME HxC MFM disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/hxcmfm_dsk.cpp)

### IBM PC floppy disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires PC drive or boot-sector evidence. Single-volume images support normal compression
  and TeleDisk 2.x advanced compression. FAT access requires complete 512-byte sectors.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: TeleDisk header, track and sector records, and IBM PC evidence
- **File Extensions**: `.td0`
- **Format ID**: `ibm-pc-td0`
- **Converts From**: `ibm-pc-dsk`, `ibm-pc-edsk`, `ibm-pc-floppy`, `ibm-pc-mfm`

TeleDisk stores track and sector headers, status flags, and an optional comment. Complete rectangular 512-byte
layouts are exposed in logical order as `disk`, with recognized FAT volumes available as `fs0`.
Select this format explicitly if the image lacks PC drive or boot-sector
evidence. TeleDisk 1.x advanced compression and split volumes are unsupported.

Conversion writes ordinary TeleDisk 2.1 records. Standard and extended DSK conversions can preserve sector interleave,
deleted data marks, and recorded data CRC errors. Conversion requires a complete rectangular layout and rejects source
metadata that the destination cannot represent, such as TeleDisk comments and timing that differs from the customary
PC layout. TeleDisk output supports the 250 and 500 kbit/s PC layouts, including 21-sector tracks. Its data-rate field
cannot represent the 1000 kbit/s rate used by 2.88 MiB diskettes.

[TeleDisk format documentation](https://old-file-viewer.bobpritchett.com/docs/teledisk-format/),
[MAME TeleDisk reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/td0_dsk.cpp)

### IBM PC floppy disk image in extended DSK format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Automatic IBM PC detection requires matching BIOS parameter block and sector geometry. FAT access requires
  a complete rectangular sector layout.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Extended CPCEMU disk and track headers plus a recognized IBM PC sector layout
- **File Extensions**: `.dsk`
- **Format ID**: `ibm-pc-edsk`
- **Converts From**: `ibm-pc-dsk`, `ibm-pc-floppy`, `ibm-pc-mfm`, `ibm-pc-td0`

The disk header records per-track allocation sizes. Sector descriptors record each stored data length and status.
A complete 512-byte sector layout is exposed as `disk` and recognized FAT volumes as `fs0`.
Select this format explicitly for images without
IBM PC boot-sector evidence. Standard DSK requires formatted tracks whose sector data lengths agree with their track size codes.

[MAME DSK disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/dsk_dsk.cpp)

### IBM PC raw floppy disk image

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires a matching extension and a supported geometry.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: File extension, a standard diskette size, or matching BIOS parameter block geometry
- **File Extensions**: `.ima`, `.img`
- **Format ID**: `ibm-pc-floppy`
- **Converts From**: `ibm-pc-dsk`, `ibm-pc-edsk`, `ibm-pc-mfm`, `ibm-pc-td0`

The `disk` part exposes 512-byte sectors in cylinder, head, and sector order. Standard capacities range from
160 KiB to 2.88 MiB. A BIOS parameter block can describe other geometries within that capacity range. Recognized FAT
volumes are exposed as `fs0`, including early DOS disks whose layout is recorded by the FAT media byte.
Raw output requires a geometry and track layout that the raw sectors can reconstruct without losing metadata.

### IBM PC raw hard disk image

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires a matching extension and an MBR with at least one valid partition.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: File extension, 512-byte sector alignment, and primary MBR entries within the disk
- **File Extensions**: `.hdd`, `.img`, `.raw`
- **Format ID**: `ibm-pc-hd-raw`
- **Converts From**: `ibm-pc-qcow`, `ibm-pc-qcow2`, `ibm-pc-vhd`

The `disk` part contains the complete logical disk. Primary and logical MBR partitions are exposed as `partition01`,
`partition02`, and so on. FAT12 and FAT16 volumes are also available as `fs0`, `fs1`, and so on. Select the format
explicitly to open an unpartitioned disk.

[QEMU disk image documentation](https://www.qemu.org/docs/master/system/images.html#raw),
[UEFI legacy MBR layout](https://uefi.org/specs/UEFI/2.9_A/05_GUID_Partition_Table_Format.html#legacy-master-boot-record-mbr)

### IBM PC virtual hard disk image in QCOW format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Guest disk access requires an unencrypted image and any referenced backing image.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: QCOW header magic and version 1, including images declaring encryption
- **File Extensions**: `.qcow` image, backing image with a variable extension or no extension
- **Format ID**: `ibm-pc-qcow`
- **Converts From**: None

Select the QCOW image to read its guest sectors as `disk` and recognized FAT volumes as `fs0`, `fs1`, and so on.
Relative backing names resolve from the image directory.
Supports sparse and deflate-compressed clusters and raw, QCOW, QCOW2, or VHD backing files.

[libqcow format specification](https://github.com/libyal/libqcow/blob/main/documentation/QEMU%20Copy-On-Write%20file%20format.asciidoc)

### IBM PC virtual hard disk image in QCOW2 format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Conditions**: Guest disk access requires an unencrypted image, supported features, and any referenced files.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: QCOW header magic and version 2 or 3, including images declaring encryption
- **File Extensions**: `.qcow2` image, backing image and external data file with variable or no extensions
- **Format ID**: `ibm-pc-qcow2`
- **Converts From**: `ibm-pc-hd-raw`, `ibm-pc-qcow`, `ibm-pc-vhd`

Select the QCOW2 image to read its active guest sectors as `disk` and recognized FAT volumes as `fs0`, `fs1`, and so on.
Relative backing and external data names are resolved
from the image directory. Supported backing formats are raw, QCOW, QCOW2, and VHD. The active disk supports sparse, zero, deflate,
Zstandard, extended L2, and external data clusters. Internal snapshots are reported by count. Output uses the standalone v3 layout with 64 KiB clusters.

[QEMU QCOW2 specification](https://www.qemu.org/docs/master/interop/qcow2.html)

### IBM PC virtual hard disk image in VHD format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: A differencing image requires its parent with the recorded disk identifier and size.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: VHD footer signature, checksum, and disk geometry
- **File Extensions**: `.vhd` image and parent VHD files
- **Format ID**: `ibm-pc-vhd`
- **Converts From**: None

Select the leaf VHD to read logical sectors as `disk` and recognized FAT volumes as `fs0`, `fs1`, and so on.
Dynamic and differencing images use the
block allocation table and sector bitmaps. Differencing parents are resolved through Unicode Windows locators,
local file URLs, or the recorded filename in the image directory.

[Microsoft VHD documentation](https://learn.microsoft.com/en-us/windows/win32/vstor/about-vhd)

## `ibm_pcjr` plugin

### IBM PCjr cartridge dump in JrRipCart JRC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 512-byte header with `PCjr` signature and 1 to 65,536 bytes of cartridge data
- **File Extensions**: `.jrc`
- **Format ID**: `ibm-pcjr-jrc`
- **Converts From**: None

The header reports the little-endian x86 load segment at offset `0x1CE`. The `data` part contains the cartridge bytes.

[Libretro core documentation](https://docs.libretro.com/library/dosbox_pure/),
[Format documentation](https://github.com/libretro/dosbox-pure/blob/e39497e7c2a32c67c26e6598dd14f6d58c384bfd/src/dos/dos_programs.cpp)
