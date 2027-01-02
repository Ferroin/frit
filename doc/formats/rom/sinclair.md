# Sinclair ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `sinclair_zx80` plugin

### Sinclair ZX80 program in O format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: File extension and valid memory bounds from system variables
- **File Extensions**: `.o`, `.80`
- **Format ID**: `sinclair-zx80-o`
- **Converts From**: None

A memory dump starting at `0x4000`. The system variables give the display, variable, and end pointers.
FRIT uses the end pointer at `0x400A` when it gives valid memory bounds. Otherwise it tries the MAME calculation,
which uses the display pointer at `0x4004` minus one as the exclusive end address. FRIT accepts trailing padding.

[Sinclair ZX specifications](https://k1.spdns.de/Vintage/Sinclair/80/Sinclair%20ZX81/Tech%20specs/zxdocs.htm),
[MAME cassette reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

## `sinclair_zx81` plugin

### Sinclair ZX80 / ZX81 cassette image in TZX format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires machine-specific evidence. FRIT does not decode arbitrary pulse layouts or reconstruct a tape audio signal.
- **Verified Against Real Dumps**: No
- **Detection**: TZX signature and ZX80 or ZX81 block evidence
- **File Extensions**: `.tzx`
- **Format ID**: `sinclair-zx81-tzx`
- **Converts From**: None

FRIT recognizes ZX80/ZX81 generalized pulse data, ZX80/ZX81 hardware declarations, and explicitly named ZX80/ZX81
custom blocks. It reports the TZX version, block count, and names it can decode from generalized data.

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

### Sinclair ZX81 cassette image in T81 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: EO81 signature and complete tape block framing
- **File Extensions**: `.t81`
- **Format ID**: `sinclair-zx81-t81`
- **Converts From**: None

Each block has a 32-byte name and a 16-byte decimal length. A silence block gives its duration in milliseconds and
has no payload. FRIT reports block count, program names, and pause durations.

[Libretro core documentation](https://docs.libretro.com/library/eightyone/),
[Format documentation](https://github.com/leiradel/tape2wav/blob/674fc108d5787227432944753cb8cfcad18f6889/src/t81.c)

### Sinclair ZX81 program in P format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: Yes
- **Detection**: File extension and ordered display, variable, and end pointers
- **File Extensions**: `.p`, `.81`
- **Format ID**: `sinclair-zx81-p`
- **Converts From**: None

A memory dump starting at `0x4009`. FRIT reports the load address and the display, variable, and end pointers.
Timex TS1000 and TS1500, Lambda 8300, and Ringo R470 programs use the same layout.

[MAME ZX80 / ZX81 program reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

### Sinclair ZX81 program in P81 format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires the `.p81` extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension, terminated filename, and valid program memory bounds
- **File Extensions**: `.p81`
- **Format ID**: `sinclair-zx81-p81`
- **Converts From**: None

A P-format memory dump prefixed by a ZX81 filename of up to 127 characters. The last character has bit 7 set. FRIT
reports the filename and the program memory pointers.

[MAME ZX80 / ZX81 program reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

### Sinclair ZX80 / ZX81 cassette image in CSW format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a CSW v1 RLE or v2 RLE/Z-RLE pulse stream containing standard 4-pulse / 9-pulse
  ZX80 or ZX81 cassette encoding; other CSW images fall back to the generic CSW format.
- **Verified Against Real Dumps**: No
- **Detection**: CSW v1/v2 header and ZX80/ZX81 pulse-burst encoding
- **File Extensions**: `.csw`
- **Format ID**: `sinclair-zx81-csw`
- **Converts From**: None

Validates the CSW v1 RLE or v2 RLE/Z-RLE header and scans the pulse stream for standard ZX80/ZX81 bit bursts,
reporting format metadata and any decoded ZX81 program name.

## `sinclair_zx_spectrum` plugin

### Sinclair ZX Spectrum +D / DISCiPLE disk image in IMG format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access covers flat +D/DISCiPLE and SAMDOS catalogs with intact sector chains.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.img`
- **Format ID**: `sinclair-zx-spectrum-img`
- **Converts From**: `sinclair-zx-spectrum-mgt`

An 800 KiB +D/DISCiPLE disk dump with one complete side followed by the other.

Files are listed under `fs0`. Recognized file wrappers and sector links are omitted from extracted payloads.

### Sinclair ZX Spectrum +D / DISCiPLE disk image in MGT format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access covers flat +D/DISCiPLE and SAMDOS catalogs with intact sector chains.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.mgt`
- **Format ID**: `sinclair-zx-spectrum-mgt`
- **Converts From**: `sinclair-zx-spectrum-img`

An 800 KiB +D/DISCiPLE disk dump with alternating sides at each cylinder.

Files are listed under `fs0`. Recognized file wrappers and sector links are omitted from extracted payloads.

### Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in SCL format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.scl`
- **Format ID**: `sinclair-zx-spectrum-scl`
- **Converts From**: None

The `SINCLAIR` signature identifies a TR-DOS catalog followed by sector data. The additive checksum is validated.

TR-DOS catalog files are exposed under `fs0`. BASIC files retain their recorded sector padding and loader data.

### Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in TRD format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.trd`
- **Format ID**: `sinclair-zx-spectrum-trd`
- **Converts From**: None

The TR-DOS volume descriptor identifies disk geometry and names. The catalog lists files. Sector-aligned trimmed images are accepted.

The TR-DOS catalog is exposed under `fs0`. Deleted entries and file extents outside a trimmed dump are omitted.

### Sinclair ZX Spectrum Didaktik disk image in D40 format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access requires the MDOS boot signature and intact FAT chains.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.d40`
- **Format ID**: `sinclair-zx-spectrum-d40`
- **Converts From**: None

A 360 KiB, 40-track Didaktik disk dump. MDOS volume names are parsed when the boot sector identifies MDOS.

MDOS files are exposed under `fs0` with their stored file type suffixes.

### Sinclair ZX Spectrum Didaktik disk image in D80 format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access requires the MDOS boot signature and intact FAT chains.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.d80`
- **Format ID**: `sinclair-zx-spectrum-d80`
- **Converts From**: None

A 720 KiB, 80-track Didaktik disk dump. MDOS volume names are parsed when the boot sector identifies MDOS.

MDOS files are exposed under `fs0` with their stored file type suffixes.

### Sinclair ZX Spectrum IDE hard disk image in HDF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires an IDEDOS partition table with a supported +3DOS, FAT16, TR-DOS, or MGT partition.
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.hdf`
- **Format ID**: `sinclair-zx-spectrum-hdf`
- **Converts From**: None

The `RS-IDE` signature and `0x1A` byte identify a v1.0 or v1.1 disk. ATA geometry, sector size, sector count, and data offset are reported.

Recognized partitions are exposed as `fs0`, `fs1`, and so on, in partition-table order.

### Sinclair ZX Spectrum Microdrive cartridge image in MDR format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access requires recognizable Microdrive records. Only files with a complete sequence through EOF are listed.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.mdr`
- **Format ID**: `sinclair-zx-spectrum-mdr`
- **Converts From**: None

The image stores 10 to 254 543-byte sectors, optionally followed by a write-protect byte and a zero padding byte.

Records are assembled under `fs0` in file order, preserving any Spectrum file header.

### Sinclair ZX Spectrum Opus Discovery disk image in OPD format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Detection requires a recognized file extension.
  Filesystem access requires a valid Opus catalog descriptor.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and size
- **File Extensions**: `.opd`, `.opu`
- **Format ID**: `sinclair-zx-spectrum-opd`
- **Converts From**: None

A 180 or 360 KiB disk dump with 40 tracks per side, 18 sectors per track, and 256 bytes per sector.

Opus Discovery files are exposed under `fs0` with their stored bytes, including any file header.

### Sinclair ZX Spectrum cassette image in CSW format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a standard ZX Spectrum ROM tape block (pilot tone, sync pulses, and parity-valid
  header or data block) in the RLE or Z-RLE pulse stream; other CSW images fall back to the generic CSW format.
- **Verified Against Real Dumps**: No
- **Detection**: Signature, header structure, and decoded ZX Spectrum tape block
- **File Extensions**: `.csw`
- **Format ID**: `sinclair-zx-spectrum-csw`
- **Converts From**: None

The `Compressed Square Wave` signature identifies v1 RLE and v2 RLE/Z-RLE recordings. Sampling and compression metadata are read.

### Sinclair ZX Spectrum cassette image in LTP format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.ltp`
- **Format ID**: `sinclair-zx-spectrum-ltp`
- **Converts From**: `sinclair-zx-spectrum-spc`, `sinclair-zx-spectrum-sta`, `sinclair-zx-spectrum-tap`

Lengths count only the payload, and the stored parity includes the flag byte. Program names and parity errors are reported.

### Sinclair ZX Spectrum cassette image in PZX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.pzx`
- **Format ID**: `sinclair-zx-spectrum-pzx`
- **Converts From**: None

The `PZXT` version chunk precedes pulse, data, and ancillary chunks. Title and block count are reported.

### Sinclair ZX Spectrum cassette image in SPC format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.spc`
- **Format ID**: `sinclair-zx-spectrum-spc`
- **Converts From**: `sinclair-zx-spectrum-ltp`, `sinclair-zx-spectrum-sta`, `sinclair-zx-spectrum-tap`

Lengths count only the payload, and the stored parity excludes the flag byte. Program names and parity errors are reported.

### Sinclair ZX Spectrum cassette image in STA format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension. Conversion requires valid parity because STA omits the parity byte.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.sta`
- **Format ID**: `sinclair-zx-spectrum-sta`
- **Converts From**: `sinclair-zx-spectrum-ltp`, `sinclair-zx-spectrum-spc`, `sinclair-zx-spectrum-tap`

Lengths count only the payload, and no parity byte is stored. Parity is reconstructed for conversion.

### Sinclair ZX Spectrum cassette image in TAP format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: Conditional
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension. Conversion requires that each complete block fit in a 16-bit length.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.tap`
- **Format ID**: `sinclair-zx-spectrum-tap`
- **Converts From**: `sinclair-zx-spectrum-ltp`, `sinclair-zx-spectrum-spc`, `sinclair-zx-spectrum-sta`

The tape contains length-prefixed ROM blocks. Program names, block count, and parity errors are reported.

### Sinclair ZX Spectrum cassette image in TZX format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Autodetection requires Spectrum encoding or hardware evidence.
- **Verified Against Real Dumps**: No
- **Detection**: TZX signature, block framing, and Spectrum evidence
- **File Extensions**: `.tzx`
- **Format ID**: `sinclair-zx-spectrum-tzx`
- **Converts From**: None

Automatic detection checks for standard-speed data, Spectrum program headers, a 48K stop command, or an explicit
Spectrum hardware declaration. FRIT reads the version, block count, and any program names found in Spectrum tape headers.

### Sinclair ZX Spectrum cassette image in Warajevo TAP format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.tap`
- **Format ID**: `sinclair-zx-spectrum-warajevo-tap`
- **Converts From**: None

The end marker at offset eight identifies a linked tape block list. Record offsets and the block count are checked.

### Sinclair ZX Spectrum cassette image in Z80Em format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.raw`
- **Format ID**: `sinclair-zx-spectrum-z80em-tap`
- **Converts From**: None

The 64-byte `Raw tape sample` header identifies a Z80Em raw pulse recording. Its pulse stream size is reported.

### Sinclair ZX Spectrum disk image in FDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires complete standard sector layouts for TR-DOS, MGT, MDOS, or Opus Discovery.
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.fdi`
- **Format ID**: `sinclair-zx-spectrum-fdi`
- **Converts From**: None

The `FDI` header supplies geometry, write protection, a description, and offsets to track and sector data.

Recognized filesystems are exposed under `fs0`.

### Sinclair ZX Spectrum disk image in SAD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires the standard 800 KiB geometry and a flat, chained MGT catalog.
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.sad`
- **Format ID**: `sinclair-zx-spectrum-sad`
- **Converts From**: None

The full 18-byte `Aley's disk backup` signature precedes four geometry bytes. The image length must match the geometry.

Recognized +D/DISCiPLE and SAMDOS files are exposed under `fs0`.

### Sinclair ZX Spectrum disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection and filesystem access require a single-volume image with a recognized TR-DOS, MGT, MDOS,
  or Opus Discovery filesystem; other TD0 images fall back to the generic TeleDisk format. Advanced compression (`td`)
  is supported for images of TeleDisk 2.x.
- **Verified Against Real Dumps**: No
- **Detection**: Signature, file structure, and recognized ZX Spectrum filesystem
- **File Extensions**: `.td0`
- **Format ID**: `sinclair-zx-spectrum-td0`
- **Converts From**: `sinclair-zx-spectrum-d40`, `sinclair-zx-spectrum-d80`, `sinclair-zx-spectrum-fdi`, `sinclair-zx-spectrum-img`,
  `sinclair-zx-spectrum-mfm`, `sinclair-zx-spectrum-mgt`, `sinclair-zx-spectrum-opd`, `sinclair-zx-spectrum-sad`,
  `sinclair-zx-spectrum-trd`, `sinclair-zx-spectrum-udi`

The `TD` or `td` header is validated using its CRC. Comment and track metadata is only read from images with normal
compression.

TR-DOS, MGT, MDOS, and Opus Discovery filesystems are exposed under `fs0` when recognized.

Converting from other formats keeps the sectors in the order they are recorded, including those that are deleted or
have a wrong CRC. Names and comments, write protection, and the lengths of gaps are not kept. The
`compression` option selects normal or TeleDisk 2.x advanced compression. Disks without a
recognized filesystem cannot be converted. SCL images only
hold the files of a disk, and cannot be converted.

### Sinclair ZX Spectrum floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Detection and filesystem access require standard MFM sectors holding a recognized TR-DOS, MGT, MDOS,
  or Opus Discovery filesystem; other HxC MFM images fall back to the generic HxC MFM format.
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM\0` header, validated track table, and recognized ZX Spectrum filesystem
- **File Extensions**: `.mfm`
- **Format ID**: `sinclair-zx-spectrum-mfm`
- **Converts From**: None

Validates the 19-byte HxC MFM header and track offset table, reporting the track count, side count, and RPM.

TR-DOS, MGT, MDOS, and Opus Discovery filesystems are exposed under `fs0` when recognized.

### Sinclair ZX Spectrum disk image in UDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires ordinary MFM sectors and a complete standard layout for TR-DOS, MGT, MDOS, or Opus Discovery.
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.udi`
- **Format ID**: `sinclair-zx-spectrum-udi`
- **Converts From**: None

The `UDI!` header supplies geometry and version. Track types and the file CRC are reported.

Recognized filesystems are exposed under `fs0`. Standard zlib-compressed MFM tracks are readable.

### Sinclair ZX Spectrum multi-load snapshot in SLT format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.slt`, `.z80`
- **Format ID**: `sinclair-zx-spectrum-slt`
- **Converts From**: None

An extended Z80 snapshot ends with an SLT directory and level data. Both `.slt` and `.z80` extensions are accepted.

### Sinclair ZX Spectrum screen dump in SCR format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires the `.scr` extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and exact size of 6,912 bytes
- **File Extensions**: `.scr`
- **Format ID**: `sinclair-zx-spectrum-scr`
- **Converts From**: None

The dump contains 6,144 bytes of interleaved bitmap rows, followed by 768 bytes of colour attributes in
character-cell order. [Spectrum SCR format reference](https://documentation.help/BASin/format_scr.html)

### Sinclair ZX Spectrum snapshot in SNA format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.sna`
- **Format ID**: `sinclair-zx-spectrum-sna`
- **Converts From**: None

The RAM extent distinguishes 48K and 128K snapshots. The program counter, stack pointer, and border colour are read.

### Sinclair ZX Spectrum snapshot in SNP format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.snp`
- **Format ID**: `sinclair-zx-spectrum-snp`
- **Converts From**: None

A 31-byte register trailer follows the 48 KiB RAM dump. Program counter, stack pointer, and border colour are read.

### Sinclair ZX Spectrum snapshot in SP format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.sp`
- **Format ID**: `sinclair-zx-spectrum-sp`
- **Converts From**: None

The `SP` header records the saved RAM range, program counter, stack pointer, and border colour.

### Sinclair ZX Spectrum snapshot in SZX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.szx`
- **Format ID**: `sinclair-zx-spectrum-szx`
- **Converts From**: None

The `ZXST` version header precedes typed state chunks. Machine, register, and RAM page metadata are read.

### Sinclair ZX Spectrum snapshot in Z80 format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a recognized file extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension and file structure
- **File Extensions**: `.z80`
- **Format ID**: `sinclair-zx-spectrum-z80`
- **Converts From**: None

The base and extended Z80 headers identify versions 1–3. Register and page metadata are read and compressed RAM lengths are checked.

### Sinclair ZX Spectrum snapshot in ZXS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Signature and file structure
- **File Extensions**: `.zxs`
- **Format ID**: `sinclair-zx-spectrum-zxs`
- **Converts From**: None

The RIFF `SNAP` form identifies this snapshot. The lengths and identifiers of its chunks are read.
