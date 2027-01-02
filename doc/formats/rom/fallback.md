# Generic ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

These formats match files in formats that are shared by ROM formats for several platforms, when the file does not match
any more specific format. They are only checked when no other format matches the file better than not matching it at
all, and they are not specific to any platform, so their platform is reported as `Unknown`. No serial number is
detected.

## `fallback_coff` plugin

### Generic COFF executables

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: COFF, ECOFF, or XCOFF file header, optional header, and section table
- **File Extensions**: `.cof`, `.coff`, `.ecoff`, `.o`, `.obj`, `.out`, `.xcoff`
- **Format ID**: `unknown-coff`
- **Converts From**: None

FRIT validates standard 32- and 64-bit COFF (little- and big-endian), MIPS and Alpha ECOFF, and 32- and 64-bit XCOFF headers, optional
headers, and section tables, reporting the variant, bitness, byte order, machine, flags, optional entry point, and section headers.
Standard hashes cover the complete file.

## `fallback_csw` plugin

### Generic CSW cassette images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: `Compressed Square Wave` signature and v1 RLE or v2 RLE/Z-RLE header
- **File Extensions**: `.csw`
- **Format ID**: `unknown-csw`
- **Converts From**: None

FRIT validates the `Compressed Square Wave` header for v1 RLE and v2 RLE/Z-RLE recordings and reports the version,
sample rate, compression, initial polarity, and encoded byte count. Standard hashes cover the complete cassette image.

## `fallback_d88` plugin

### Generic D88 floppy disk images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: N88-BASIC filesystem layouts are available for 1D, 2D, and 2HD disks. FAT access requires sectors that
  can be laid out using the first track's geometry.
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16),
  [N88-BASIC (FAT8)](../filesystem.md#n88-basic-fat8)
- **Verified Against Real Dumps**: No
- **Detection**: File extension and disk structure
- **File Extensions**: `.88d`, `.98d`, `.d77`, `.d88`, `.d98`, `.u88`
- **Format ID**: `unknown-d88`
- **Converts From**: None

FRIT parses the name, density, write-protection flag, and sectors of every disk in the file. Each disk is exposed as a
`diskNN` part containing its filesystem or its complete D88 image. FRIT checks FAT before N88-BASIC and reports the
physical media size as unknown. Standard hashes cover the entire image, including all disk and sector headers.

## `fallback_disc` plugin

Generic disc images expose filesystems only when their data contains a recognized ISO 9660 or UDF filesystem.
Recognized filesystems are exposed as `fs0`, `fs1`, and so on in track order.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. ISO 9660 recording times and
flags, and UDF file entry timestamps, ownership, permissions, link counts, and identifiers are parsed.

### Generic BIN/CUE disc images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.cue`, `.ins`, or `.inst` descriptor, referenced track files (commonly `.bin`, `.gog`, `.wav`,
  `.aif`/`.aiff`, or `.mp3`), optional `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue`, `.ins`, or `.inst` path, including its member path when archived. FRIT locates
  the companion files.
- **Format ID**: `unknown-cue`
- **Converts From**: `unknown-ccd`, `unknown-chd`, `unknown-iso9660`, `unknown-isz`, `unknown-mds`, `unknown-
  nrg`, `unknown-toc`, `unknown-udf`

Detection requires a valid CUE sheet whose referenced files all exist and match the layout of the tracks it describes.
Data tracks holding an ISO 9660 or UDF filesystem are exposed as that filesystem. Discs are reported as GD-ROMs when the
CUE sheet places tracks in the high-density area with a `REM HIGH-DENSITY AREA` remark, and as CD-ROMs otherwise.
Filename structure is parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Generic cdrdao TOC disc images

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `unknown-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, including within archives. It supports raw data, raw and PCM WAVE
audio, and R-W subchannels. It uses byte offsets, sector timestamps, track indexes, and pregaps to
locate track data.

FIFO inputs, compressed audio, and Mode 0 are unsupported. FRIT skips CD-Text and track
flags. A `// HIGH-DENSITY AREA` comment before a track marks the start of a GD-ROM high-density area at LBA 45000. See
the [cdrdao manual](https://github.com/cdrdao/cdrdao/blob/master/dao/cdrdao.man) for the descriptor syntax.

### Generic CloneCD disc images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `unknown-ccd`
- **Converts From**: None

Detection requires a valid CCD file and an IMG file next to it with the same name that holds every track it describes.
Data tracks holding an ISO 9660 or UDF filesystem are exposed as that filesystem. Discs are reported as CD-ROMs. The SUB
file, if present, must hold the subchannel data of every track. Filename structure is parsed.

### Generic MDS/MDF disc images

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `unknown-mds`
- **Converts From**: None

Detection requires a valid MDS version 1 file whose tracks are each stored in the single data file it names, which must
hold every track it describes. Data tracks holding an ISO 9660 or UDF filesystem are exposed as that filesystem. Discs
are reported as CD-ROMs, or as single or dual layer DVD-ROMs, estimated from the size of the image, when the MDS file
records a DVD. Filename structure is parsed.

### Generic Nero NRG disc images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `unknown-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD or DVD image. FRIT reads both 32-bit and 64-bit footers, disc-at-once and
track-at-once layouts, track indexes and session boundaries. Tracks exclude the image metadata and the CD lead-in.
Without a media-type chunk, a single 2048-byte data track larger than CD capacity is treated as a DVD.
Data tracks containing an ISO 9660 or UDF filesystem are exposed as that filesystem. Filename structure is parsed.

FRIT skips CD-Text and track flags. The track layout follows the [libMirage NRG parser][libmirage-nrg-parser].

### Generic CHD images

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Conditional
- **Filesystem Access**: Conditional
- **Conditions**: Detection and reading support CHD versions 3 through 5. Filesystem handling only supports CD, GD-ROM, and DVD-style images.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: Yes
- **Detection**: File Structure and Metadata
- **File Extensions**: `.chd`
- **Format ID**: `unknown-chd`
- **Converts From**: `unknown-ccd`, `unknown-cue`, `unknown-iso9660`, `unknown-isz`, `unknown-mds`, `unknown-
  nrg`, `unknown-toc`, `unknown-udf`

FRIT detects raw, hard disk, laserdisc, CD, GD-ROM, and DVD-style CHDs by their structure and metadata.
A differential CHD requires its parent image. CD and GD-ROM CHDs expose tracks as generic BIN/CUE images do.
For DVD-style CHDs, FRIT checks the disc data for UDF first and then ISO 9660 and estimates media type from the
image size. Raw and hard disk CHDs expose their unpacked bytes. Laserdisc CHDs expose the decoded A/V frames
in CHD's packed frame layout. Hard disk and raw CHDs can only be
written from discs with a single track of user data. Filename structure is parsed.

See the [MAME chdman documentation](https://docs.mamedev.org/tools/chdman.html).

### Generic ISO 9660 filesystem images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `unknown-iso9660`
- **Converts From**: `unknown-ccd`, `unknown-chd`, `unknown-cue`, `unknown-isz`, `unknown-mds`, `unknown-nrg`,
  `unknown-toc`, `unknown-udf`

Detection requires a valid ISO 9660 filesystem with 2048-byte sectors and no sector headers. The media type is reported
as the smallest single or dual layer DVD-ROM or BD-ROM that the image fits on, or as unknown if it would also fit on a
CD-ROM. Filename structure and the volume label are parsed.

### Generic ISZ disc images

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Supports unencrypted version 1 images with a single cooked 2048-byte or raw Mode 1 2352-byte data track.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: ISZ header and disc structure
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **ROM Selection**: Supply the first segment, such as `name.isz`, `name.part01.isz`, or `name.part001.isz`.
  FRIT locates any continuation files in the same directory or archive.
- **Format ID**: `unknown-isz`
- **Converts From**: None

ISZ stores disc sectors in zlib-compressed, bzip2-compressed, uncompressed, or zero-filled chunks. FRIT exposes the
decoded data as one track and checks it for ISO 9660 and UDF. Raw Mode 1 tracks are reported as CD-ROMs. For cooked
tracks, FRIT estimates the media type by size as it does for generic ISO 9660 filesystem images.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt)

### Generic UDF filesystem images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`, `.img`
- **Format ID**: `unknown-udf`
- **Converts From**: `unknown-ccd`, `unknown-chd`, `unknown-cue`, `unknown-iso9660`, `unknown-isz`, `unknown-
  mds`, `unknown-nrg`, `unknown-toc`

Detection requires a valid UDF filesystem. Images holding both a UDF and an ISO 9660 filesystem, such as UDF bridge
images, are detected as this format. The media type and parsed data are as for generic ISO 9660 filesystem images.

## `fallback_dsk` plugin

### Generic DSK floppy disk images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: CP/M access requires a recognized disk layout. FAT access requires a valid BIOS parameter block
  and a first track with consecutive sector IDs starting at 1 and a uniform sector size code.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm), [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: DSK disk and track structure
- **File Extensions**: `.dsk`
- **Format ID**: `unknown-dsk`
- **Converts From**: None

FRIT reports the creator, track and side counts, and optional filesystem. Standard DSK stores tracks of a fixed
size. FRIT supports CP/M on AMSDOS, IBM, and PCW / Spectrum +3 geometries and checks for FAT before trying CP/M.
Standard hashes cover the complete image file.

### Generic extended DSK floppy disk images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: CP/M access requires a recognized disk layout. FAT access requires a valid BIOS parameter block
  and a first track with consecutive sector IDs starting at 1 and a uniform sector size code.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm), [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Extended DSK disk and track structure
- **File Extensions**: `.dsk`
- **Format ID**: `unknown-edsk`
- **Converts From**: None

Extended DSK records individual track sizes and sector lengths and allows unformatted tracks. FRIT handles
filesystem access and hashing as for standard DSK.

## `fallback_elf` plugin

### Generic ELF executables

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: ELF identification block, file header, and program header table
- **File Extensions**: `.axf`, `.elf`, `.irx`, `.o`, `.out`, `.prx`, `.so`
- **Format ID**: `unknown-elf`
- **Converts From**: None

FRIT validates 32- and 64-bit little- and big-endian ELF headers and program headers for any ELF object type, reporting the object type,
bitness, byte order, OS/ABI, machine, entry point, flags, and load segments. Standard hashes cover the complete file.

## `fallback_mfm` plugin

### Generic HxC MFM floppy disk images

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM` header and validated track table
- **File Extensions**: `.mfm`
- **Format ID**: `unknown-mfm`
- **Converts From**: None

FRIT parses the HxC MFM header and validates the track table bounds, reporting track count, side count, and rotational
speed in RPM. It reports the physical media size as unknown. Standard hashes cover the complete image file.

## `fallback_psf` plugin

### Generic Portable Sound Format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and section bounds
- **File Extensions**: `.2sf`, `.2sflib`, `.dsf`, `.dsflib`, `.gsf`, `.gsflib`, `.mini2sf`, `.minidsf`, `.minigsf`,
  `.minincsf`, `.minipsf`, `.minipsf1`, `.minipsf2`, `.miniqsf`, `.minisnsf`, `.minissf`, `.miniusf`, `.ncsf`,
  `.ncsflib`, `.psf`, `.psf1`, `.psf1lib`, `.psf2`, `.psf2lib`, `.psflib`, `.qsf`, `.qsflib`, `.snsf`,
  `.snsflib`, `.ssf`, `.ssflib`, `.usf`, `.usflib`
- **Format ID**: `unknown-portable-sound-format`
- **Converts From**: None

The fallback recognizes the common PSF container with any version byte and reports its version, section sizes, and the
stored compressed program CRC. Tags up to 1 MiB are parsed. Program data remains compressed and library references are
reported as tags.

[PSFLIB parser](https://github.com/kode54/psflib/blob/master/psflib.c).

[libmirage-nrg-parser]:
  https://github.com/cdemu/cdemu/blob/master/libmirage/images/image-nrg/parser.c

## `fallback_raw` plugin

### Unrecognized file

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires the final fallback tier to be enabled, a priority override, or explicit selection.
- **Verified Against Real Dumps**: No
- **Detection**: Any regular file, including the sole file in an archive
- **File Extensions**: Any, including files without an extension
- **Format ID**: `unknown-raw`
- **Converts From**: None

The format exposes the entire file for hashing and softpatching. Empty files are supported.

## `fallback_td0` plugin

### Generic TeleDisk (TD0) floppy disk images

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Advanced-compression (`td`) images provide header metadata only.
- **Verified Against Real Dumps**: No
- **Detection**: TeleDisk signature, header CRC, and normal-compression record structure
- **File Extensions**: `.td0`
- **Format ID**: `unknown-td0`
- **Converts From**: None

FRIT validates the `TD` or `td` header using its CRC and parses version, volume, data rate, drive type, and side count.
For normal-compression images, FRIT also parses any comment block and validates the track and sector records. It reports
the physical media size as unknown. Standard hashes cover the complete image file.

## `fallback_tzx` plugin

### Generic TZX tape dumps

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: TZX signature and block framing
- **File Extensions**: `.tzx`
- **Format ID**: `unknown-tzx`
- **Converts From**: None

FRIT checks the signature and block boundaries of TZX version 1 tapes. It reports the version, block count, and any
program names found in standard Spectrum tape headers. Standard hashes cover the original tape dump.

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

## `fallback_voc` plugin

### Generic VOC audio files

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Creative Voice File header and block structure
- **File Extensions**: `.voc`
- **Format ID**: `unknown-voc`
- **Converts From**: None

FRIT reports the container version, audio data offset, and number of audio and control blocks. It preserves
the original encoded audio and hashes the entire recording file.

[Creative Voice File block format](https://moddingwiki.shikadi.net/wiki/VOC_Format)

## `fallback_wav` plugin

### Generic WAV audio files

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Requires a RIFF or RIFX WAVE container with a format chunk and a top-level audio data chunk.
- **Verified Against Real Dumps**: No
- **Detection**: WAVE signature and chunk structure
- **File Extensions**: `.wav`
- **Format ID**: `unknown-wav`
- **Converts From**: None

FRIT reports the codec ID, channel count, sample rate, and sample width. Standard hashes cover the entire
recording file, including its headers and ancillary chunks.
