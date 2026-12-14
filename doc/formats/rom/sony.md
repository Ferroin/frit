# Sony ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
ISO 9660 entry recording times and flags are parsed.

## `sony_ps1` plugin

### Sony PlayStation disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.cbn`, `.cbin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sony-playstation-1-cue`
- **Converts From**: `sony-playstation-1-cbin`, `sony-playstation-1-ccd`, `sony-playstation-1-chd`,
  `sony-playstation-1-cue`, `sony-playstation-1-ecm`, `sony-playstation-1-iso`, `sony-playstation-1-isz`,
  `sony-playstation-1-mds`, `sony-playstation-1-nrg`, `sony-playstation-1-pbp`, `sony-playstation-1-toc`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sony PlayStation disc image in cdrdao TOC format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `sony-playstation-1-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Sony PlayStation disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sony-playstation-1-ccd`
- **Converts From**: None

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Sony PlayStation disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `sony-playstation-1-mds`
- **Converts From**: None

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Sony PlayStation disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `sony-playstation-1-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Sony PlayStation disc image in CBN format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: CISO header and PlayStation disc structure
- **File Extensions**: `.cbn` or `.cbin`
- **Format ID**: `sony-playstation-1-cbin`
- **Converts From**: None

The CISO index locates stored and raw Deflate blocks of 2,352-byte CD sectors. A standalone image
is treated as one data track. For a disc with a CUE descriptor, supply its path to preserve the
track layout. The descriptor names its image files relative to the descriptor.

[PCSX ReARMed reader](https://github.com/libretro/pcsx_rearmed/blob/master/libpcsxcore/cdriso.c)

### Sony PlayStation disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-1-chd`
- **Converts From**: `sony-playstation-1-cbin`, `sony-playstation-1-ccd`, `sony-playstation-1-cue`,
  `sony-playstation-1-ecm`, `sony-playstation-1-iso`, `sony-playstation-1-isz`, `sony-playstation-1-mds`,
  `sony-playstation-1-nrg`, `sony-playstation-1-pbp`, `sony-playstation-1-toc`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

### Sony PlayStation disc image in Error Code Modeler (ECM) format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: Yes
- **Detection**: ECM signature, decoded checksum, and disc structure
- **File Extensions**: `.ecm`
- **Format ID**: `sony-playstation-1-ecm`
- **Converts From**: None

Error Code Modeler v1 restores the original sector data, including error detection and correction bytes omitted by the
encoder. FRIT reads the decoded image as one Mode 2 data track with 2352-, 2336-, or 2048-byte sectors. Separate disc
descriptors hold multi-track layout and pregap metadata. FRIT parses the same boot metadata as for BIN/CUE images.
The `raw` part holds the encoded file and the `data` part holds the decoded track.

### Sony PlayStation disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-1-iso`
- **Converts From**: `sony-playstation-1-cbin`, `sony-playstation-1-ccd`, `sony-playstation-1-chd`,
  `sony-playstation-1-cue`, `sony-playstation-1-ecm`, `sony-playstation-1-isz`, `sony-playstation-1-mds`,
  `sony-playstation-1-nrg`, `sony-playstation-1-pbp`, `sony-playstation-1-toc`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode
2 data track. Detection requires that it contains an ISO 9660 filesystem image, which must contain either a SYSTEM.CNF
file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. The same fields as for BIN/CUE images are
parsed. A majority of commercial Sony PlayStation game discs utilized more than one track, and this format cannot
represent them accurately.

### Sony PlayStation disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `sony-playstation-1-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Sony PlayStation disc image in PBP format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Conditions**: PBP images encrypted for the PlayStation Store with PGD are neither detected nor read; see
  [encrypted PlayStation PBP images](../UNSUPPORTED.md#sony-playstation-encrypted-disc-image-in-pbp-format).
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, disc table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-1-pbp`
- **Converts From**: `sony-playstation-1-cbin`, `sony-playstation-1-ccd`, `sony-playstation-1-chd`,
  `sony-playstation-1-cue`, `sony-playstation-1-ecm`, `sony-playstation-1-iso`, `sony-playstation-1-isz`,
  `sony-playstation-1-mds`, `sony-playstation-1-nrg`, `sony-playstation-1-toc`

Unencrypted PSISOIMG and PSTITLEIMG archives with up to five bootable PlayStation discs are supported. Stored and
DEFLATE-compressed 2352-byte sectors are decoded using the track table. Audio tracks must share the sector block table
with data tracks. The first disc supplies boot metadata, and subsequent discs expose their data and filesystems in
package order.

### Sony PlayStation sound rip in PSF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and section bounds
- **File Extensions**: `.minipsf`, `.minipsf1`, `.psf`, `.psf1`, `.psf1lib`, `.psflib`
- **Format ID**: `sony-playstation-1-psf`
- **Converts From**: None

Uses Portable Sound Format version byte 0x01. Section sizes and the compressed program CRC are reported. Tags
up to 1 MiB are parsed. Program data remains compressed and library references are reported as tags.

### Sony PlayStation standalone raw 2352-byte disc image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.img`, `.iso`
- **Format ID**: `sony-playstation-1-raw`
- **Converts From**: None

A single 2352-byte Mode 1 or Mode 2 track with no descriptor. The sector sync and mode identify the storage layout.
The ISO 9660 filesystem must contain a valid PlayStation boot executable named by `SYSTEM.CNF` or the fallback
`PSX.EXE`. The filesystem is exposed as `fs0`.

[DuckStation single-file track reader][duckstation-single-file-track-reader]

### Sony PlayStation executable in PS-X EXE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 2,048-byte header starting with `PS-X EXE` and declared payload size within file bounds
- **File Extensions**: `.exe`, `.ps-exe`, `.psexe`
- **Format ID**: `sony-playstation-1-exe`
- **Converts From**: None

Parses the 2,048-byte PS-X EXE header, reporting initial PC, GP, destination address, payload size, memory-fill
range, initial stack pointer base and offset, and ASCII region marker.

## `sony_ps2` plugin

### Sony PlayStation 2 disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sony-playstation-2-cue`
- **Converts From**: `sony-playstation-2-ccd`, `sony-playstation-2-chd`, `sony-playstation-2-chd-cd`,
  `sony-playstation-2-cso`, `sony-playstation-2-iso`, `sony-playstation-2-isz`, `sony-playstation-2-mds`,
  `sony-playstation-2-nrg`, `sony-playstation-2-toc`, `sony-playstation-2-zso`

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sony PlayStation 2 disc image in cdrdao TOC format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `sony-playstation-2-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Sony PlayStation 2 disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sony-playstation-2-ccd`
- **Converts From**: None

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Sony PlayStation 2 disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `sony-playstation-2-mds`
- **Converts From**: None

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported. Images of DVD-ROMs are supported, with the layer count estimated from the size of track 1.

### Sony PlayStation 2 disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `sony-playstation-2-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD-ROM or DVD-ROM image and the PlayStation 2 boot structure.
The recorded medium distinguishes CDs from DVDs. DVD layer count is estimated from the size of the data track.

### Sony PlayStation 2 disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-2-iso`
- **Converts From**: `sony-playstation-2-ccd`, `sony-playstation-2-chd`, `sony-playstation-2-chd-cd`,
  `sony-playstation-2-cso`, `sony-playstation-2-cue`, `sony-playstation-2-isz`, `sony-playstation-2-mds`,
  `sony-playstation-2-nrg`, `sony-playstation-2-toc`, `sony-playstation-2-zso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, up to dual-layer DVD-ROM
capacity. Detection requires that it contains an ISO 9660 filesystem image with a SYSTEM.CNF file whose BOOT2 entry
points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF fields are parsed. Layer count is estimated
from size; CD-ROM images in ISO format are reported as single-layer DVD-ROMs.

### Sony PlayStation 2 disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `sony-playstation-2-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Sony PlayStation 2 disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd`
- **Converts From**: `sony-playstation-2-ccd`, `sony-playstation-2-chd-cd`, `sony-playstation-2-cso`,
  `sony-playstation-2-cue`, `sony-playstation-2-iso`, `sony-playstation-2-isz`, `sony-playstation-2-mds`,
  `sony-playstation-2-nrg`, `sony-playstation-2-toc`, `sony-playstation-2-zso`

DVD-style CHDs up to dual-layer DVD-ROM capacity containing an ISO 9660 filesystem with a SYSTEM.CNF file whose BOOT2
entry points at an ELF (`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are parsed. Layer
count is estimated from decoded size.

### Sony PlayStation 2 disc image in CD-style CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd-cd`
- **Converts From**: `sony-playstation-2-ccd`, `sony-playstation-2-chd`, `sony-playstation-2-cso`,
  `sony-playstation-2-cue`, `sony-playstation-2-iso`, `sony-playstation-2-isz`, `sony-playstation-2-mds`,
  `sony-playstation-2-nrg`, `sony-playstation-2-toc`, `sony-playstation-2-zso`

CD-style CHDs whose track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem with a SYSTEM.CNF file
whose BOOT2 entry points at an ELF (`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are
parsed. GD-ROMs are unsupported.

### Sony PlayStation 2 disc image in CSO format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: CISO version 2 images are not supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: CISO header, block index, and disc structure
- **File Extensions**: `.cso`
- **Format ID**: `sony-playstation-2-cso`
- **Converts From**: None

CISO versions 0 and 1 use stored and raw Deflate blocks. Block sizes are powers of two from 2 KiB through 16 MiB. The
decoded image must be a whole number of 2048-byte sectors. Detection, parsed fields, disc capacity, and layer estimation
follow the ISO format. CISO version 2 is unsupported.

### Sony PlayStation 2 disc image in ZSO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: ZISO header, block index, and disc structure
- **File Extensions**: `.zso`
- **Format ID**: `sony-playstation-2-zso`
- **Converts From**: None

ZISO versions 0 and 1 use the CSO layout with stored and raw LZ4 blocks. Block size, sector, detection, parsed field,
capacity, and layer estimation constraints follow the CSO format.

### Sony PlayStation 2 standalone raw 2336-byte disc image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`
- **Format ID**: `sony-playstation-2-raw2336`
- **Converts From**: None

The 16-byte sync and address header is omitted from each Mode 2 sector. The XA subheader is retained.
Detection requires an ISO 9660 filesystem containing a boot ELF named by the `BOOT2` entry in `SYSTEM.CNF`.
The filesystem is exposed as `fs0`.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272)

### Sony PlayStation 2 standalone raw 2352-byte disc image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`
- **Format ID**: `sony-playstation-2-raw2352`
- **Converts From**: None

Each sector has a CD sync pattern, a sector address and a Mode 1 or Mode 2 header. A leading pregap is supported.
Detection requires an ISO 9660 filesystem containing a boot ELF named by the `BOOT2` entry in `SYSTEM.CNF`.
The filesystem is exposed as `fs0`.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272)

### Sony PlayStation 2 standalone raw 2448-byte disc image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`
- **Format ID**: `sony-playstation-2-raw2448`
- **Converts From**: None

Each raw Mode 1 or Mode 2 sector is followed by 96 subchannel bytes. A leading pregap is supported.
Detection requires an ISO 9660 filesystem containing a boot ELF named by the `BOOT2` entry in `SYSTEM.CNF`.
The filesystem is exposed as `fs0`.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272)

### Sony PlayStation 2 block dump in BDV2 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Only sectors recorded in the dump can be read; files and directories whose sectors are not recorded
  are unavailable.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: BDV2 header, record layout, and disc structure
- **File Extensions**: `.dump`
- **Format ID**: `sony-playstation-2-bdv2`
- **Converts From**: None

A sparse PCSX2 disc capture starts with `BDV2`, then little-endian 32-bit block size, logical block count, and block
offset. Each record contains a 32-bit logical sector number and one block of recorded data. Block sizes are 2048 bytes
for DVD-ROMs and 2352 bytes for raw Mode 2 CD-ROM sectors. As in PCSX2, the block offset is ignored, the first record
of a sector is used, and records past the logical block count are ignored. The file must end on a record boundary.
Detection and parsed fields follow the other formats when the dump holds the sectors of the ISO 9660 filesystem
structures, `SYSTEM.CNF`, and the start of the boot executable. Disc capacity and layer estimation follow the ISO format
for DVD-ROMs. Standard digests are computed over the dump file.

[PCSX2 BDV2 reader](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/BlockdumpFileReader.cpp#L30),
[PCSX2 BDV2 writer](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/OutputIsoFile.cpp#L58)

### Sony PlayStation 2 executable in ELF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Recognizes ELF executables marked as R5900 or identified by a known ps2-packer stub.
- **Verified Against Real Dumps**: Yes
- **Detection**: ELF header and load segments
- **File Extensions**: `.elf`
- **Format ID**: `sony-playstation-2-elf`
- **Converts From**: None

Detects standalone 32-bit little-endian MIPS executables with load segments in Emotion Engine RAM or scratchpad
and a file-backed entry point. Reports the entry point and load segment layout. Packed executable bytes are
available as stored.

[System V ELF ABI](https://gabi.xinuos.com/elf/02-eheader.html),
[ps2-packer ELF writer](https://github.com/ps2dev/ps2-packer/blob/d43ac514cd9bcce3e04f0ea54509d88d1f4b9719/ps2-packer.c),
[ps2-packer stub header](https://github.com/ps2dev/ps2-packer/blob/d43ac514cd9bcce3e04f0ea54509d88d1f4b9719/stub/crt0.s)

### Sony PlayStation 2 IOP module in IRX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 32-bit little-endian MIPS ELF header with Sony IOP relocatable executable type (`0xFF80` or `0xFF81`)
- **File Extensions**: `.irx`
- **Format ID**: `sony-playstation-2-irx`
- **Converts From**: None

Parses the ELF header and, when present, the `PT_SCE_IOPMOD` segment to report the entry point, module name, and
module version.

## `sony_psp` plugin

### Sony PlayStation Portable disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-portable-iso`
- **Converts From**: `sony-playstation-portable-chd`, `sony-playstation-portable-chd-cd`,
  `sony-playstation-portable-cso`, `sony-playstation-portable-isz`, `sony-playstation-portable-npdrm`,
  `sony-playstation-portable-pbp`, `sony-playstation-portable-zso`

Game UMD images with 2048-byte sectors and an ISO 9660 filesystem are supported. Detection requires PSP_GAME/PARAM.SFO
with category UG and PSP_GAME/SYSDIR/EBOOT.BIN starting with a PSP encrypted executable or ELF signature. Typed
PARAM.SFO entries, including title, disc ID, and version when present, are parsed. Layer count is estimated from decoded
size; trimmed dual-layer discs may appear single-layer. Images larger than dual-layer UMD capacity and PARAM.SFO files
larger than 1 MiB are rejected. UMD Video and UMD Audio are unsupported.

### Sony PlayStation Portable disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `sony-playstation-portable-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Sony PlayStation Portable disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd`
- **Converts From**: `sony-playstation-portable-chd-cd`, `sony-playstation-portable-cso`,
  `sony-playstation-portable-iso`, `sony-playstation-portable-isz`, `sony-playstation-portable-npdrm`,
  `sony-playstation-portable-pbp`, `sony-playstation-portable-zso`

DVD-style CHDs containing a game UMD are supported. Detection, parsed fields, size constraints, and layer estimation are
the same as for ISO images.

### Sony PlayStation Portable disc image in CD-style CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd-cd`
- **Converts From**: None

CD-style CHDs containing exactly one Mode 1 data track with a game UMD filesystem are supported. Detection, parsed
fields, size constraints, and layer estimation are the same as for ISO images.
GD-ROMs and images with extra tracks are unsupported.

### Sony PlayStation Portable disc image in CSO format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: CISO version 2 images are not supported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: CISO header, block index, and disc structure
- **File Extensions**: `.cso`
- **Format ID**: `sony-playstation-portable-cso`
- **Converts From**: None

CISO versions 0 and 1 use stored and raw Deflate blocks. Block sizes are powers of two from 2 KiB through 16 MiB.
Game detection, parsed fields, and disc capacity follow the ISO format.

### Sony PlayStation Portable disc image in ZSO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: ZISO header, block index, and disc structure
- **File Extensions**: `.zso`
- **Format ID**: `sony-playstation-portable-zso`
- **Converts From**: None

ZISO versions 0 and 1 use the CSO layout with stored and raw LZ4 blocks. Block size, game detection, parsed field, and
disc capacity constraints follow the CSO format.

### Sony PlayStation Portable disc image in NPDRM PBP format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: All six PSP NPDRM keys (`kirk_38`, `kirk_39`, `kirk_63`, `amctrl_1cd4`, `amctrl_1ce4`, and
  `amctrl_1cf4` in the `sony_psp` plugin configuration, see [PSP NPDRM keys](../../user/CONFIG.md#psp-npdrm-keys)) are
  required to decrypt the archive header. Without them, images are not detected, and their data and filesystem are
  unavailable.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: PBP and NPUMDIMG signatures, decrypted header fields, block table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-npdrm`
- **Converts From**: None

Fixed-key NPUMDIMG archives with encrypted headers and stored or LZRC-compressed blocks are supported with configured
PSP key material. Game detection, parsed fields, and size constraints follow the ISO format.

### Sony PlayStation Portable disc image in PBP format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, NPUMDIMG block table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-pbp`
- **Converts From**: `sony-playstation-portable-chd`, `sony-playstation-portable-chd-cd`,
  `sony-playstation-portable-cso`, `sony-playstation-portable-iso`, `sony-playstation-portable-isz`,
  `sony-playstation-portable-npdrm`, `sony-playstation-portable-zso`

NPUMDIMG archives with plaintext headers and unencrypted blocks are supported. Stored and LZRC-compressed blocks are
decoded. Game detection, parsed fields, size constraints, and layer estimation follow the ISO format.

### Sony PlayStation Portable homebrew in EBOOT.PBP format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, PARAM.SFO, and ELF signature
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-eboot-pbp`
- **Converts From**: None

Packages must contain a memory stick game PARAM.SFO and an unencrypted ELF payload in DATA.PSP. Typed PARAM.SFO entries
are parsed and nonempty package sections are exposed by name.

[duckstation-single-file-track-reader]:
  https://github.com/stenzek/duckstation/blob/0403d3c45a33c7a7e2b3d5c27db364e6c2e08da0/src/util/cd_image_cue.cpp#L879

### Sony PlayStation Portable executable in ELF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 32-bit little-endian MIPS `ET_EXEC` ELF header with PSP Allegrex machine flags and `PT_LOAD` segments in PSP RAM
- **File Extensions**: `.elf`
- **Format ID**: `sony-playstation-portable-elf`
- **Converts From**: None

Parses the ELF header and, when present, the `SceModuleInfo` record to report the entry point, module name, and
module version.

### Sony PlayStation Portable relocatable module in PRX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 32-bit little-endian MIPS ELF header with type `0xFFA0`, or `~PSP` encrypted module header
- **File Extensions**: `.prx`
- **Format ID**: `sony-playstation-portable-prx`
- **Converts From**: None

Supports both unencrypted relocatable PRX ELF modules and encrypted `~PSP` containers, reporting encryption status,
module name, and module version.
