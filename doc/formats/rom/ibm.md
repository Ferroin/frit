# IBM ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `ibm_pc` plugin

### IBM PC raw hard disk image

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires a matching extension and an MBR with at least one valid partition.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: File extension, 512-byte sector alignment, and primary MBR entries within the disk
- **File Extensions**: `.hdd`, `.img`, `.raw`
- **Format ID**: `ibm-pc-hd-raw`
- **Converts From**: None

The `disk` part contains the complete logical disk. Primary and logical MBR partitions are exposed as `partition01`,
`partition02`, and so on. FAT12 and FAT16 volumes are also available as `fs0`, `fs1`, and so on. Select the format
explicitly to open an unpartitioned disk.

[QEMU disk image documentation](https://www.qemu.org/docs/master/system/images.html#raw),
[UEFI legacy MBR layout](https://uefi.org/specs/UEFI/2.9_A/05_GUID_Partition_Table_Format.html#legacy-master-boot-record-mbr)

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
