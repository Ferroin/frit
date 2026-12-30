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

## `commodore_c128` plugin

### Commodore 128 cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Only generic cartridges holding one function ROM of 8 KiB to 32 KiB from `$8000` are written.
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-c128-crt`
- **Converts From**: `commodore-c128-raw`

Images start with a header of at least 64 bytes holding the space-padded `C128 CARTRIDGE` signature, the header length,
the CRT version, a C128 hardware type from the VICE list, a subtype, and a 32-byte name. The CHIP packets that follow
must exactly fill the rest of the image; FRIT reports the chip type, bank, load address, and size of each. Generic
cartridges hold external function ROMs mapped from `$8000` and `$C000`. Images recording the incorrect header length
`0x20` are read with their CHIP packets at offset `0x40`.

### Commodore 128 raw function ROM dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Conversion requires a generic cartridge whose bank 0 chips hold one contiguous block of 8 KiB to
  32 KiB of ROM from `$8000` that carries the `CBM` module signature.
- **Verified Against Real Dumps**: No
- **Detection**: `CBM` module signature
- **File Extensions**: `.bin`, `.rom`
- **Format ID**: `commodore-c128-raw`
- **Converts From**: `commodore-c128-crt`

Headerless 8 KiB, 16 KiB, 24 KiB, or 32 KiB dumps of internal or external function ROMs mapped from `$8000`, with any
data past 16 KiB mapped from `$C000`. The ROM must start with the cold and warm start entries and a module ID byte,
followed by the `CBM` module signature at offset `0x07`; FRIT reports the module ID.

## `commodore_c64` plugin

### Commodore 64 cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Only generic cartridges holding one 8 KiB or 16 KiB block of ROM from `$8000` are written.
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-c64-crt`
- **Converts From**: `commodore-c64-raw`

Images start with a header of at least 64 bytes holding the space-padded `C64 CARTRIDGE` signature, the header length,
the CRT version (1.00, 1.01, or 2.00), a C64 hardware type from the VICE list, the EXROM and GAME line states, a
subtype, and a 32-byte name. The CHIP packets that follow must exactly fill the rest of the image; FRIT reports the
chip type, bank, load address, and size of each. Images recording the incorrect header length `0x20` are read with
their CHIP packets at offset `0x40`.

### Commodore 64 raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Conversion requires a generic cartridge whose bank 0 chips hold one contiguous 8 KiB or 16 KiB block of
  ROM from `$8000` that starts with the `CBM80` signature.
- **Verified Against Real Dumps**: No
- **Detection**: `CBM80` autostart signature
- **File Extensions**: `.bin`, `.rom`
- **Format ID**: `commodore-c64-raw`
- **Converts From**: `commodore-c64-crt`

Headerless 8 KiB or 16 KiB dumps of standard cartridges mapped from `$8000`. The ROM must start with the cold and warm
start vectors followed by the PETSCII `CBM80` autostart signature at offset `0x04`; FRIT reports both vectors.
Cartridges without the signature, such as Ultimax cartridges, are not detected.

## `commodore_cbm2` plugin

### Commodore CBM-II cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-cbm2-crt`
- **Converts From**: None

Images start with a header of at least 64 bytes holding the space-padded `CBM2 CARTRIDGE` signature, the header length,
the CRT version, the hardware type, a subtype, and a 32-byte name. The VICE list defines only the generic cartridge type
0, whose CHIP packets fill a 4 KiB block at `$1000` and 8 KiB blocks at `$2000`, `$4000`, and `$6000`. The CHIP packets
must exactly fill the rest of the image; FRIT reports the chip type, bank, load address, and size of each.

## `commodore_cbm8bit` plugin

### Commodore 1541 / 2031 / 3040 / 4040 disk image in D64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Conditions**: Conversion requires an X64 image holding a 1541 disk.
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (filesystem structures)
- **File Extensions**: `.d64`
- **Format ID**: `commodore-8bit-d64`
- **Converts From**: `commodore-8bit-x64`

Headerless sector images of 35, 40, or 42 track 1541 disks (174,848, 196,608, or 205,312 bytes), optionally followed by
one error byte per sector. Images whose header sector at track 18 sector 0 holds a DOS type such as `2A` and whose
directory chain from track 18 sector 1 is complete are heuristic matches. FRIT reports the track count, the number of
sectors with error codes, and the disk name, ID, and DOS type.

### Commodore 1541 flux pulse disk image in P64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: No
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`P64-1541`), version, and chunk checksums
- **File Extensions**: `.p64`
- **Format ID**: `commodore-8bit-p64`
- **Converts From**: None

NRZI flux pulse images of 1541 disks, following the
[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html). A 24-byte header holding the
signature, the version, write protection and side count flags, and the size and CRC-32 of the chunk stream is followed
by checksummed chunks, of which `HTP` chunks hold the range-coded flux pulses of one half-track of either side and an
empty `DONE` chunk ends the stream. FRIT parses the header, checks the checksums, and reports the number of stored tracks
and half-tracks and their total number of flux pulses. The flux pulses are not decoded, so the filesystem of the disk is
not exposed. Images with an unknown version match partially. Images whose chunk stream or chunks are truncated or have
bad checksums, or that store a half-track more than once, match partially and cannot be loaded. Chunks other than `HTP`
and `DONE`, half-tracks outside the 42 tracks of a 1541 disk, and data after the `DONE` chunk or the chunk stream are
ignored.

### Commodore 1541 GCR disk image in G64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`GCR-1541`) and track tables
- **File Extensions**: `.g41`, `.g64`
- **Format ID**: `commodore-8bit-g64`
- **Converts From**: None

GCR-encoded track images of 1541 disks. A 12-byte header holding the signature, the version, the number of half-track
entries (up to 84), and the maximum stored track size is followed by tables of the file offsets and speed zones of the
half-tracks. FRIT parses the header and reports the number of stored tracks and half-tracks. Images with an unknown
version or entry count match partially, and images whose stored half-tracks or speed zone data run past the end of the
file or exceed the maximum track size cannot be loaded. FRIT decodes the standard 1541 sectors of the stored whole
tracks, including those that are not byte aligned or wrap around the end of a track, into a 35, 40, or 42 track disk,
and reports the track count, the number of sectors that could not be decoded, and the disk name, ID, and DOS type.
Half-tracks, speed zones, and sectors with bad checksums or headers naming another track are ignored.

### Commodore 1541 GCR disk image in NBZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (decompresses to a NIB header signature)
- **File Extensions**: `.nbz`
- **Format ID**: `commodore-8bit-nbz`
- **Converts From**: `commodore-8bit-nib`

[NIB](#commodore-1541-gcr-disk-image-in-nib-format) images compressed by nibtools with the LZ77 coding of the Basic
Compression Library, which has no header of its own. Files whose start decompresses to the `MNIB-1541-RAW` signature
are heuristic matches. FRIT decompresses the whole image, reports its decompressed size, and reads it as a NIB image.
Files that do not decompress to a valid NIB image cannot be loaded.

### Commodore 1541 GCR disk image in NIB format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`MNIB-1541-RAW`) and track table
- **File Extensions**: `.nib`
- **Format ID**: `commodore-8bit-nib`
- **Converts From**: `commodore-8bit-nbz`

Raw GCR captures of 1541 disks written by nibtools. A 256-byte header holding the signature, the version, a flag telling
whether half-tracks were read, and a table of up to 120 captured half-tracks and their densities is followed by one
8192-byte capture of each half-track, holding more than one revolution. FRIT parses the header, reports the number of
captured tracks and half-tracks, and decodes the standard 1541 sectors of the captured whole tracks, including those
that are not byte aligned, into a 35, 40, or 42 track disk, reporting the track count, the number of sectors that could
not be decoded, and the disk name, ID, and DOS type. Images listing half-tracks outside the 42 tracks of a 1541 disk or
not holding exactly one capture for each listed half-track match partially and cannot be loaded. Half-tracks, densities,
and sectors with bad checksums or headers naming another track are ignored.

### Commodore 1571 disk image in D71 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Conditions**: Conversion requires an X64 image holding a double-sided 1571 disk.
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (filesystem structures)
- **File Extensions**: `.d71`
- **Format ID**: `commodore-8bit-d71`
- **Converts From**: `commodore-8bit-x64`

Headerless sector images of double-sided 1571 disks (349,696 bytes), storing both sides in sequence as 70 tracks and
optionally followed by one error byte per sector. Images whose header sector at track 18 sector 0 holds a DOS type such
as `2A` and whose directory chain from track 18 sector 1 is complete are heuristic matches. FRIT reports the track count,
the number of sectors with error codes, and the disk name, ID, and DOS type.

### Commodore 1571 GCR disk image in G71 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`GCR-1571`) and track tables
- **File Extensions**: `.g71`
- **Format ID**: `commodore-8bit-g71`
- **Converts From**: None

GCR-encoded track images of double-sided 1571 disks, laid out as [G64](#commodore-1541-gcr-disk-image-in-g64-format)
images with up to 168 half-track entries, of which the second 84 belong to the second side. FRIT parses the header and
reports the number of stored tracks and half-tracks, and decodes the standard 1571 sectors of the stored whole tracks,
including tracks 1 to 35 of the second side as tracks 36 to 70, into a 1571 disk. It reports the track count, the
number of sectors that could not be decoded, and the disk name, ID, and DOS type. Half-tracks, speed zones, and sectors
with bad checksums or headers naming another track are ignored.

### Commodore 1581 disk image in D81 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Conditions**: Conversion requires an X64 image holding an 80 track 1581 disk.
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (filesystem structures)
- **File Extensions**: `.d81`
- **Format ID**: `commodore-8bit-d81`
- **Converts From**: `commodore-8bit-x64`

Headerless sector images of 1581 disks with 40 sectors per track, holding 80 tracks (819,200 bytes) or the 81, 82, or 83
tracks supported by VICE, optionally followed by one error byte per sector. Images whose header sector at track 40
sector 0 holds a DOS type such as `3D` and whose directory chain from track 40 sector 3 is complete are heuristic
matches. FRIT reports the track count, the number of sectors with error codes, and the disk name, ID, and DOS type.

### Commodore 8-bit cassette image in CSW format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`Compressed Square Wave` followed by `$1A`) and a block recorded by the Commodore ROM
  tape routines
- **File Extensions**: `.csw`
- **Format ID**: `commodore-8bit-csw`
- **Converts From**: None

Compressed Square Wave recordings of Commodore 8-bit tapes. The CSW version 1 or 2 header and the RLE or Z-RLE
compressed half-wave lengths are read as for the
[Sinclair ZX Spectrum CSW format](./sinclair.md#sinclair-zx-spectrum-cassette-image-in-csw-format), and FRIT reports the
version, sample rate, compression, initial polarity, and size of the encoded data. Files match when the start of the
pulse stream holds a block recorded by the ROM tape routines, following the tape decoder of VICE: a pilot of at least
32 short pulses followed by the 9-byte synchronization countdown of the block, in which each byte starts with a long
and a medium pulse and holds 8 data bits and an odd parity bit. Pairs of half-waves are read as pulses, and the pulse
lengths of the C64, VIC-20, and PET routines are checked at the tape timer clock rates of both the C64 and the VIC-20,
and those of the C16 and Plus/4 routines at the C16 clock rate. The machines whose routines matched are reported. CSW
images without such a block are left to the [generic CSW format](./fallback.md#generic-csw-cassette-images). The files
recorded on the tape are not decoded.

### Commodore 8050 disk image in D80 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Conditions**: Conversion requires an X64 image holding an 8050 disk.
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (filesystem structures)
- **File Extensions**: `.d80`
- **Format ID**: `commodore-8bit-d80`
- **Converts From**: `commodore-8bit-x64`

Headerless sector images of single-sided 8050 disks (533,248 bytes) holding 77 tracks of 23 to 29 sectors. Images whose
header sector at track 39 sector 0 holds a DOS type such as `2C` and whose directory chain from track 39 sector 1 is
complete are heuristic matches. FRIT reports the track count and the disk name, ID, and DOS type.

### Commodore 8250 / SFD-1001 disk image in D82 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Conditions**: Conversion requires an X64 image holding an 8250 or SFD-1001 disk.
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (filesystem structures)
- **File Extensions**: `.d82`
- **Format ID**: `commodore-8bit-d82`
- **Converts From**: `commodore-8bit-x64`

Headerless sector images of double-sided 8250 and SFD-1001 disks (1,066,496 bytes), storing both sides in sequence as 154
tracks of 23 to 29 sectors. Images whose header sector at track 39 sector 0 holds a DOS type such as `2C` and whose
directory chain from track 39 sector 1 is complete are heuristic matches. FRIT reports the track count and the disk name,
ID, and DOS type.

### Commodore cassette image in T64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore T64](../filesystem.md#commodore-t64)
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`C64 tape image file`, `C64S tape file`, or `C64S tape image file`) and directory
  size
- **File Extensions**: `.t64`
- **Format ID**: `commodore-8bit-t64`
- **Converts From**: None

Containers of tape files created for the C64S emulator, following the
[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html) and the T64 reader of VICE. A 64-byte
header holding the signature, the version, the numbers of directory entries and used entries, and a description is
followed by 32-byte directory entries, each holding the entry type, the CBM file type, the start and end addresses, the
offset of the file contents, and the file name, and then by the file contents. FRIT parses the header and reports the
used directory entries. Since many images hold wrong end addresses, the size of each file is the distance from its
contents to those of the next file, and that of the last file is limited to the end of the image, as in VICE. Headers
listing no directory entries are read as listing one, as in VICE. Images listing more used entries than directory
entries, or more directory entries than they hold, match partially and cannot be loaded. Files whose contents do not
start after the directory inside the image are reported as unreadable.

### Commodore CMD FD-2000 / FD-4000 double density disk image in D1M format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (system partition signature)
- **File Extensions**: `.d1m`
- **Format ID**: `commodore-8bit-d1m`
- **Converts From**: None

Headerless sector images of 3,240 sectors (829,440 bytes), optionally followed by one error byte per sector. The last
40 sectors form the system partition, whose sixth sector holds the `CMD FD SERIES` signature and the default
partition number, followed by a partition table of up to 31 native, 1541, 1571, 1581, and 1581 CP/M emulation
partitions. Images holding the signature are heuristic matches. FRIT reports the number of sectors with error codes,
the default partition, and the number, name, type, offset, and size of each partition that ends before the system
partition, with the disk name, ID, and DOS type of the Commodore DOS disks in native, 1541, 1571, and 1581 emulation
partitions.

### Commodore CMD FD-2000 / FD-4000 high density disk image in D2M format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (system partition signature)
- **File Extensions**: `.d2m`
- **Format ID**: `commodore-8bit-d2m`
- **Converts From**: None

Headerless sector images of 6,480 sectors (1,658,880 bytes), optionally followed by one error byte per sector. The last
80 sectors form the system partition, whose sixth sector holds the `CMD FD SERIES` signature and the default
partition number, followed by a partition table of up to 31 native, 1541, 1571, 1581, and 1581 CP/M emulation
partitions. Images holding the signature are heuristic matches. FRIT reports the number of sectors with error codes,
the default partition, and the number, name, type, offset, and size of each partition that ends before the system
partition, with the disk name, ID, and DOS type of the Commodore DOS disks in native, 1541, 1571, and 1581 emulation
partitions.

### Commodore CMD FD-4000 extra density disk image in D4M format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: File size and heuristic (system partition signature)
- **File Extensions**: `.d4m`
- **Format ID**: `commodore-8bit-d4m`
- **Converts From**: None

Headerless sector images of 12,960 sectors (3,317,760 bytes), optionally followed by one error byte per sector. The last
160 sectors form the system partition, whose sixth sector holds the `CMD FD SERIES` signature and the default
partition number, followed by a partition table of up to 31 native, 1541, 1571, 1581, and 1581 CP/M emulation
partitions. Images holding the signature are heuristic matches. FRIT reports the number of sectors with error codes,
the default partition, and the number, name, type, offset, and size of each partition that ends before the system
partition, with the disk name, ID, and DOS type of the Commodore DOS disks in native, 1541, 1571, and 1581 emulation
partitions.

### Commodore disk image in X64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Commodore DOS](../filesystem.md#commodore-dos)
- **Verified Against Real Dumps**: No
- **Detection**: X64 header and file size
- **File Extensions**: `.x64`
- **Format ID**: `commodore-8bit-x64`
- **Converts From**: `commodore-8bit-d64`

A 64-byte header holding the `C\x15Ad` magic (`43 15 41 64`), the header version, the drive type, the track count, the
number of sides, an error data flag, and a description precedes the sector data of a disk, optionally followed by one
error byte per sector. The drive type, track count, and number of sides select a 1541 (35, 40, or 42 tracks), 1571,
1581, 8050, or 8250 layout, and the size of the data must match it. A track count of 0, written before version 1.02 of
the header, is resolved from the size. FRIT reports the header, the track count, and the number of sectors with error
codes. Conversion from D64 writes a version 1.02 header for a 1541 drive with an empty description.

### Commodore program file in PRG format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and load address
- **File Extensions**: `.prg`
- **Format ID**: `commodore-8bit-prg`
- **Converts From**: None

A 2-byte little-endian load address followed by the data loaded there, which must not run past `$FFFF`. Nothing else
marks the format, so files only match by extension, and match heuristically when they load at the start of BASIC memory
of one of the Commodore 8-bit computers (`$0401`, `$0801`, `$1001`, `$1201`, or `$1C01`). FRIT reports the load address
and the machine whose BASIC memory starts there.

### Commodore raw cassette image in TAP format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header signature (`C64-TAPE-RAW` or `C16-TAPE-RAW`), version, and data size
- **File Extensions**: `.tap`
- **Format ID**: `commodore-8bit-tap`
- **Converts From**: None

Recordings of the pulses on Commodore tapes, following the
[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html) and the TAP reader of VICE. A 20-byte
header holding the signature, the version, the platform, the video standard, and the size of the pulse data is followed
by the pulse data, in which each byte is the length of a pulse in units of 8 cycles of the tape timer. In version 0, a 0
byte stands for a pulse longer than 255 units, and from version 1 on it is followed by the exact length of the pulse in
cycles. Version 2 stores half-waves of C16 and Plus/4 tapes in the same way. FRIT parses the header and reports the size
of the pulse data, the number of pulses or half-waves, and, for the known platforms and video standards, the tape timer
clock rate and the length of the recording in seconds. As in VICE, the pulse data runs to the end of the image whatever
size the header gives, and images must hold at least 3 bytes of it. Images with an unknown version, or holding less
pulse data than the header gives, match partially. The files recorded on the tape are not decoded.

## `commodore_plus4` plugin

### Commodore Plus/4 / C16 cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Only generic cartridges are written, with one CHIP packet per filled socket.
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-plus4-crt`
- **Converts From**: `commodore-plus4-raw`

Images start with a header of at least 64 bytes holding the space-padded `PLUS4 CARTRIDGE` signature, the header length,
the CRT version, a Plus/4 hardware type from the VICE list, a subtype, and a 32-byte name. The CHIP packets that follow
must exactly fill the rest of the image; FRIT reports the chip type, bank, load address, and size of each. Generic
cartridges place the C1 sockets in bank 0 and the C2 sockets in bank 1, with the low ROM at `$8000` and the high ROM at
`$C000`.

### Commodore Plus/4 / C16 raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Conversion requires a generic cartridge whose chips fill the sockets in order from c1lo, each holding
  16 KiB except the last, which may hold 8 KiB, with the `CBM` module signature in c1lo.
- **Verified Against Real Dumps**: No
- **Detection**: `CBM` module signature
- **File Extensions**: `.bin`, `.rom`
- **Format ID**: `commodore-plus4-raw`
- **Converts From**: `commodore-plus4-crt`

Headerless dumps of 8 KiB to 64 KiB in 8 KiB steps, holding the c1lo, c1hi, c2lo, and c2hi sockets in that order as
used by VICE, up to 16 KiB each. The ROM must start with the cold and warm start entries and a module ID byte, followed
by the `CBM` module signature at offset `0x07`; FRIT reports the module ID.

## `commodore_vic20` plugin

### Commodore VIC-20 cartridge image in CRT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CRT header and CHIP packet structure
- **File Extensions**: `.crt`
- **Format ID**: `commodore-vic20-crt`
- **Converts From**: None

Images start with a header of at least 64 bytes holding the space-padded `VIC20 CARTRIDGE` signature, the header length,
the CRT version, a VIC-20 hardware type from the VICE list, a subtype, and a 32-byte name. The CHIP packets that follow
must exactly fill the rest of the image; FRIT reports the chip type, bank, load address, and size of each. Generic
cartridges place each block at its load address in the `$0400`, `$2000`, `$4000`, `$6000`, and `$A000` expansion
areas.
