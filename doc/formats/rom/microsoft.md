# Microsoft ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. FAT entry attributes and
creation, modification, and access timestamps are parsed. CAS file types and binary addresses are exposed. XDVDFS entry
attributes and the volume timestamp are parsed.

## `microsoft_dos` plugin

### MS-DOS batch script

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Automatic detection requires the `.bat` extension and text content.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and DOS text heuristics
- **File Extensions**: `.bat`
- **Format ID**: `microsoft-dos-bat`
- **Converts From**: None

Detection accepts OEM text, BEL, ANSI.SYS escape characters, and a DOS end-of-file marker.

### MS-DOS executable in MZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: `MZ` or `ZM` header with valid page count, header size, and relocation table, excluding files with NE, LE, LX, or PE
  extended headers
- **File Extensions**: `.exe`
- **Format ID**: `microsoft-dos-mz`
- **Converts From**: None

FRIT validates the DOS MZ header and reports the signature, page count, relocation count, header size in paragraphs, and initial
`CS:IP` and `SS:SP` registers. Files containing a valid NE, LE, LX, or PE extended header at `e_lfanew` are excluded so the
corresponding extended executable format matches exclusively. Standard hashes cover the complete file.

### MS-DOS program in COM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Automatic detection requires the `.com` extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: File extension, size, and absence of an MZ-family signature
- **File Extensions**: `.com`
- **Format ID**: `microsoft-dos-com`
- **Converts From**: None

COM programs contain 1 to 65,280 bytes of flat x86 code and data loaded at offset `0x0100`.
Files starting with `MZ` or `ZM` are excluded from COM detection. Standard hashes cover the entire file.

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

### MSX cassette image in CSW format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Detection requires a sample rate of 16 kHz or higher and at least one standard 1,200- or 2,400-baud
  MSX BIOS cassette block. Custom modulation is unsupported.
- **Supported Filesystems**: [MSX cassette files](../filesystem.md#msx-cassette-files)
- **Verified Against Real Dumps**: No
- **Detection**: CSW v1/v2 header and MSX cassette signal
- **File Extensions**: `.csw`
- **Format ID**: `microsoft-msx-csw`
- **Converts From**: None

Validates the CSW v1 RLE or v2 RLE/Z-RLE header, reporting the format version, sample rate, compression mode, and
initial polarity. Decoded 1,200- and 2,400-baud BIOS blocks are available as the `cas` part and their files are
exposed through the CAS filesystem.

[MSX Technical Data Book](https://map.grauw.nl/resources/system/msxtech.pdf#page=175)

### MSX cassette recording in WAV format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [MSX cassette files](../filesystem.md#msx-cassette-files)
- **Verified Against Real Dumps**: No
- **Detection**: PCM WAV framing and MSX cassette signal
- **File Extensions**: `.wav`
- **Format ID**: `microsoft-msx-wav`
- **Converts From**: None

PCM recordings at 16 kHz or higher are scanned for standard 1,200- and 2,400-baud BIOS blocks. Decoded blocks are
available as the `cas` part and their files are exposed through the CAS filesystem. Custom modulation and compressed audio
are unsupported.

[MSX Technical Data Book](https://map.grauw.nl/resources/system/msxtech.pdf#page=175)

### MSX compressed floppy disk image in XSA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: A recognizable FAT volume is required for filesystem access.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: File header and compressed stream
- **File Extensions**: `.xsa`
- **Format ID**: `microsoft-msx-xsa`
- **Converts From**: None

The `PCK\x08` signature precedes length fields, a NUL-terminated original filename, and an adaptive LZ77 stream.
The decoded image is limited to 2 MiB, padded to a 512-byte sector boundary, and exposed as `disk`. FAT filesystem
access requires a recognizable volume.

[openMSX XSA reader](https://github.com/openMSX/openMSX/blob/412aed44839bba56a9f8cb3eb44498225983a6fd/src/fdc/XSAExtractor.cc)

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
Detection of raw `.dsk` images excludes CPCEMU DSK containers.

### MSX floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires either the HxC MSX2 interface mode (`0x09`) or an MSX-DOS boot sector
  in decoded track 0, side 0, sector 1 with a generic interface mode.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM\0` header, validated track table, and MSX2 interface mode or MSX-DOS boot sector
- **File Extensions**: `.mfm`
- **Format ID**: `microsoft-msx-mfm`
- **Converts From**: None

Validates the 19-byte HxC MFM header and track offset table, reporting the track count, side count, and RPM. Decoded
MFM sectors expose recognized FAT12/FAT16 filesystems.

### MSX floppy disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection, full sector reading, and filesystem access require a single-volume image containing an
  MSX-DOS boot sector in track 0, side 0, sector 1. Other images fall back to the generic TeleDisk format. Advanced
  compression (`td`) is supported for images of TeleDisk 2.x.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 12-byte `TD` or `td` header with valid CRC-16 and MSX-DOS boot sector
- **File Extensions**: `.td0`
- **Format ID**: `microsoft-msx-td0`
- **Converts From**: `microsoft-msx-disk`, `microsoft-msx-dmk`, `microsoft-msx-fdi`, `microsoft-msx-mfm`, `microsoft-msx-xsa`

Validates the 12-byte Sydex TeleDisk header and CRC-16, reporting the version, side count, and compression flag.
Decoded sectors from single-volume images expose recognized FAT12/FAT16 filesystems.

Converting from other formats keeps the sectors in the order they are recorded, including those that are deleted or
have a wrong CRC. Names and comments, write protection, and the lengths of gaps are not kept. The
`compression` option selects normal or TeleDisk 2.x advanced compression. Disks without the boot
sector required for detection, and DMK images with single density sectors, cannot be converted.

### MSX floppy image in fMSX FDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: A recognizable FAT volume is required for filesystem access.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: File header and sector tables, with a FAT volume or EMULib description
- **File Extensions**: `.fdi`
- **Format ID**: `microsoft-msx-fdi`
- **Converts From**: None

The `FDI` header and offset tables describe the disk geometry and sector records. The `disk` part holds sectors ordered
by cylinder, side, and sector ID. FAT filesystem access requires a recognizable volume. Select the format explicitly to
open an image without MSX detection evidence. Images with evidence for multiple platforms can match more than one ROM
format.

[fMSX FDI reader](https://github.com/libretro/fmsx-libretro/blob/4de11755ce4f196ac1c8a7bb20bb4eccbc87a7d4/EMULib/FDIDisk.c)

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

### MSX floppy disk image in DMK format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 16-byte DMK header, exact track-geometry file size, and valid track IDAM pointer table
- **File Extensions**: `.dmk`, `.dsk`
- **Format ID**: `microsoft-msx-dmk`
- **Converts From**: None

Parses the 16-byte DMK header and validates the track geometry and IDAM pointer table, reporting write-protection
status, track count, side count, and track length.

## `microsoft_windows` plugin

### Microsoft Windows executable in LE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DOS MZ stub with `e_lfanew` pointing to an `LE` linear executable header
- **File Extensions**: `.386`, `.dll`, `.exe`, `.vxd`
- **Format ID**: `microsoft-windows-le`
- **Converts From**: None

FRIT validates the MZ stub and `LE` linear executable header, reporting CPU type, target OS, page count, page size, and entry point.
Standard hashes cover the complete file.

### Microsoft Windows executable in LX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DOS MZ stub with `e_lfanew` pointing to an `LX` linear executable header
- **File Extensions**: `.dll`, `.exe`
- **Format ID**: `microsoft-windows-lx`
- **Converts From**: None

FRIT validates the MZ stub and `LX` linear executable header, reporting CPU type, target OS, page count, page size, and entry point.
Standard hashes cover the complete file.

### Microsoft Windows executable in NE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DOS MZ stub with `e_lfanew` pointing to a 16-bit `NE` header
- **File Extensions**: `.dll`, `.drv`, `.exe`, `.fon`
- **Format ID**: `microsoft-windows-ne`
- **Converts From**: None

FRIT validates the MZ stub and 16-bit New Executable (NE) header, reporting linker version, target OS, segment count, and initial
`CS:IP` entry point. Standard hashes cover the complete file.

### Microsoft Windows executable in PE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DOS MZ stub with `e_lfanew` pointing to a `PE\0\0` signature, COFF header, PE32 (`0x010B`) optional header, and section
  table
- **File Extensions**: `.cpl`, `.dll`, `.efi`, `.exe`, `.ocx`, `.scr`, `.sys`
- **Format ID**: `microsoft-windows-pe`
- **Converts From**: None

FRIT validates the MZ stub, `PE\0\0` COFF header, PE32 optional header, and section table, reporting machine type, subsystem, entry
point RVA, image base, and section headers. Standard hashes cover the complete file.

### Microsoft Windows executable in PE32+ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DOS MZ stub with `e_lfanew` pointing to a `PE\0\0` signature, COFF header, PE32+ (`0x020B`) optional header, and
  section table
- **File Extensions**: `.cpl`, `.dll`, `.efi`, `.exe`, `.ocx`, `.scr`, `.sys`
- **Format ID**: `microsoft-windows-pe32plus`
- **Converts From**: None

FRIT validates the MZ stub, `PE\0\0` COFF header, PE32+ optional header, and section table, reporting machine type, subsystem, entry
point RVA, 64-bit image base, and section headers. Standard hashes cover the complete file.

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
- **Supported Filesystems**: [Microsoft Xbox XDVDFS](../filesystem.md#microsoft-xbox-xdvdfs)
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
- **Supported Filesystems**: [Microsoft Xbox XDVDFS](../filesystem.md#microsoft-xbox-xdvdfs)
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
- **Supported Filesystems**: [Microsoft Xbox XDVDFS](../filesystem.md#microsoft-xbox-xdvdfs)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cci`
- **Format ID**: `microsoft-xbox-cci`
- **Converts From**: `microsoft-xbox-iso`, `microsoft-xbox-xiso`

This is a Cerbios Compressed Image, as written by Team Resurgent's Repackinator and XboxToolkit: 2048-byte blocks, each
stored as is or LZ4-compressed. The decoded image may hold either the complete disc or only the game partition. Split
images (`Game.1.cci`, `Game.2.cci`, and so on) are read as one image when opened from the first part.
