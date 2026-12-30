# SEGA ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
ISO 9660 entry recording times and flags are parsed where an ISO filesystem is recognized.

## `sega_dreamcast` plugin

### Sega Dreamcast disc image in GDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.gdi` descriptor and referenced track files (commonly `.bin` or `.raw`).
- **File Naming**: Track paths are taken from the GDI descriptor and resolved relative to it.
- **ROM Selection**: Supply the `.gdi` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `sega-dreamcast-gdi`
- **Converts From**: `sega-dreamcast-cdi`, `sega-dreamcast-chd`, `sega-dreamcast-cue`, `sega-dreamcast-toc`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000),
starting with a bootstrap including a system ID starting with `SEGA SEGAKATANA`. Filename structure and the fields in
the system ID are parsed. MIL-CD images are not GD-ROM images, and are not supported.

### Sega Dreamcast disc image in BIN/CUE format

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
- **Format ID**: `sega-dreamcast-cue`
- **Converts From**: `sega-dreamcast-cdi`, `sega-dreamcast-chd`, `sega-dreamcast-gdi`, `sega-dreamcast-toc`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000),
starting with a bootstrap including a system ID starting with `SEGA SEGAKATANA`. The CUE sheet must mark the start of
the high-density area with a remark of `REM HIGH-DENSITY AREA`, as Redump and chdman do. Filename structure and the
fields in the system ID are parsed. MIL-CD images are not GD-ROM images, and are not supported.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sega Dreamcast disc image in cdrdao TOC format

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
- **Format ID**: `sega-dreamcast-toc`
- **Converts From**: None

Detection checks the Dreamcast system ID in the high-density area. A `// HIGH-DENSITY AREA` comment before its first
track marks that area at LBA 45000. See [generic cdrdao TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images)
for descriptor support.

### Sega Dreamcast disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-dreamcast-chd`
- **Converts From**: `sega-dreamcast-cdi`, `sega-dreamcast-cue`, `sega-dreamcast-gdi`, `sega-dreamcast-toc`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000),
starting with a bootstrap including a system ID starting with `SEGA SEGAKATANA`. The CHD file must hold a GD-ROM, as
created by `chdman createcd` from a GDI or Redump CUE image. Filename structure and the fields in the system ID are
parsed. MIL-CD images are not GD-ROM images, and are not supported.

### Sega Dreamcast disc image in DiscJuggler CDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cdi`
- **Format ID**: `sega-dreamcast-cdi`
- **Converts From**: None

Detection requires a DiscJuggler descriptor and a Mode 1 track 3 starting at LBA 45000 with the Dreamcast system ID.
The descriptor gives the sector mode, address, and indexes of each track. Filename structure, system ID fields, and
readable ISO 9660 filesystems are parsed. Sectors before the addressable start of either density area remain available
in the original image.

### Sega Dreamcast MIL-CD disc image in BIN/CUE format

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
- **Format ID**: `media-mil-cd-cue`
- **Converts From**: `media-mil-cd-ccd`, `media-mil-cd-cdi`, `media-mil-cd-chd`, `media-mil-cd-iso`, `media-mil-cd-isz`,
  `media-mil-cd-mds`, `media-mil-cd-nrg`, `media-mil-cd-toc`

Detection requires a final data track starting with a Dreamcast system ID (`SEGA SEGAKATANA `). Earlier data tracks
require a session gap before the final track. Filename structure, the fields in the system ID, and any readable
ISO 9660 filesystem in the last track are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sega Dreamcast MIL-CD disc image in cdrdao TOC format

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
- **Format ID**: `media-mil-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Sega Dreamcast MIL-CD disc image in CloneCD format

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
- **Format ID**: `media-mil-cd-ccd`
- **Converts From**: None

Detection requires a final data track starting with a Dreamcast system ID (`SEGA SEGAKATANA `). Earlier data tracks
require a session gap before the final track. Filename structure, the fields in the system ID, and any readable
ISO 9660 filesystem in the last track are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Sega Dreamcast MIL-CD disc image in MDS/MDF format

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
- **Format ID**: `media-mil-cd-mds`
- **Converts From**: None

Detection requires a final data track starting with a Dreamcast system ID (`SEGA SEGAKATANA `). Earlier data tracks
require a session gap before the final track. Filename structure, the fields in the system ID, and any readable
ISO 9660 filesystem in the last track are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Sega Dreamcast MIL-CD disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-mil-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Sega Dreamcast MIL-CD disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-mil-cd-chd`
- **Converts From**: `media-mil-cd-ccd`, `media-mil-cd-cdi`, `media-mil-cd-cue`, `media-mil-cd-iso`, `media-mil-cd-isz`,
  `media-mil-cd-mds`, `media-mil-cd-nrg`, `media-mil-cd-toc`

Detection requires a CD-style CHD (`chdman createcd`) matching the same track layout and Dreamcast system ID as MIL-CD
BIN/CUE images.

### Sega Dreamcast MIL-CD disc image in DiscJuggler CDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.cdi`
- **Format ID**: `media-mil-cd-cdi`
- **Converts From**: None

Detection requires a DiscJuggler descriptor and a final data track starting with the Dreamcast system ID. Earlier
data tracks require a session gap before the final track. The descriptor gives the session, sector mode, address,
and indexes of each track. Filename structure, system ID fields, and any readable ISO 9660 filesystem in the final
track are parsed. The initial lead-in remains available in the original image. Verified with a distributed Dreamcast
homebrew image.

### Sega Dreamcast MIL-CD disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `media-mil-cd-iso`
- **Converts From**: `media-mil-cd-ccd`, `media-mil-cd-cdi`, `media-mil-cd-chd`, `media-mil-cd-cue`, `media-mil-cd-isz`,
  `media-mil-cd-mds`, `media-mil-cd-nrg`, `media-mil-cd-toc`

Detection requires a 2048-byte sector image starting with a Dreamcast system ID (`SEGA SEGAKATANA `). Filename
structure, the fields in the system ID, and any readable ISO 9660 filesystem are parsed.

### Sega Dreamcast MIL-CD disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `media-mil-cd-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

## `sega_mcd` plugin

### Sega CD / Mega CD disc images in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sega-mega-cd-cue`
- **Converts From**: `sega-mega-cd-ccd`, `sega-mega-cd-chd`, `sega-mega-cd-iso`, `sega-mega-cd-isz`, `sega-mega-cd-mds`,
  `sega-mega-cd-nrg`, `sega-mega-cd-toc`

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with
`SEGADATADISC`, are not bootable and are not detected. Filename structure, as well as basic system ID and disc ID
structure, is parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sega CD / Mega CD disc images in cdrdao TOC format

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
- **Format ID**: `sega-mega-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Sega CD / Mega CD disc images in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `sega-mega-cd-ccd`
- **Converts From**: None

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with
`SEGADATADISC`, are not bootable and are not detected. Filename structure, as well as basic system ID and disc ID
structure, is parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Sega CD / Mega CD disc images in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `sega-mega-cd-mds`
- **Converts From**: None

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with
`SEGADATADISC`, are not bootable and are not detected. Filename structure, as well as basic system ID and disc ID
structure, is parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Sega CD / Mega CD disc images in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `sega-mega-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Sega CD / Mega CD disc images in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-mega-cd-chd`
- **Converts From**: `sega-mega-cd-ccd`, `sega-mega-cd-cue`, `sega-mega-cd-iso`, `sega-mega-cd-isz`, `sega-mega-cd-mds`,
  `sega-mega-cd-nrg`, `sega-mega-cd-toc`

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with
`SEGADATADISC`, are not bootable and are not detected. Filename structure, as well as basic system ID and disc ID
structure, is parsed.

### Sega CD / Mega CD disc images in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.iso`
- **Format ID**: `sega-mega-cd-iso`
- **Converts From**: `sega-mega-cd-ccd`, `sega-mega-cd-chd`, `sega-mega-cd-cue`, `sega-mega-cd-isz`, `sega-mega-cd-mds`,
  `sega-mega-cd-nrg`, `sega-mega-cd-toc`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode
1 data track. Detection requires that it starts with `SEGADISCSYSTEM`. The same fields as for BIN/CUE images are parsed.
A majority of commercial Sega CD / Mega CD game discs utilized additional tracks, and this format cannot represent those
discs accurately.

### Sega CD / Mega CD disc images in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `sega-mega-cd-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Sega CD / Mega CD standalone raw 2352-byte disc image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.iso`
- **Format ID**: `sega-mega-cd-raw`
- **Converts From**: None

A single 2352-byte Mode 1 track with no descriptor. The first sector has the CD sync pattern and a Sega CD boot header
in its user data. When present, the ISO 9660 filesystem is exposed as `fs0`.

[Genesis Plus GX raw and cooked disc reader][genesis-plus-gx-raw-and-cooked-disc-reader]

## `sega_md` plugin

### Sega 32X cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.32x`
- **Format ID**: `sega-32x`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at
least 1 kiB in size. Filename structure and most header fields that look correct are parsed.

### Sega CD / Mega CD boot firmware image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-mcd-boot`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the software type field in the header (`BR` or `OS`)
and their size. ROMs must be exactly 128 kiB in size. Filename structure and most header fields that look correct are
parsed.

### Sega Genesis / Mega Drive cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- **Format ID**: `sega-mega-drive`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at
least 1 kiB in size. Filename structure and most header fields that look correct are parsed.

### Sega Pico cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- **Format ID**: `sega-pico`
- **Converts From**: None

Sega Pico ROMs use the same internal header as Genesis / Mega Drive ROMs, and are matched only when the system type
field in the header identifies a Pico ROM. ROMs must be at least 1 kiB in size. Filename structure and most header
fields that look correct are parsed.

### Sega Tera Drive cartridge dump, 68k side

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.68k`
- **Format ID**: `sega-tera-drive-m68k`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at
least 1 kiB in size. Filename structure and most header fields that look correct are parsed.

### Sega Tera Drive cartridge dump, x86 side

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-tera-drive-x86`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at
least 1 kiB in size. Filename structure and most header fields that look correct are parsed.

### Sega TMSS boot firmware image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-tmss`
- **Converts From**: None

Internal header detection accepts known variations in commercial ROM headers. Invalid header fields may prevent
identification.

ROMs that use this same type of header are differentiated based on the software type field in the header (`BR` or `OS`) and their size. ROMs must be
exactly 2 kiB in size. Filename structure and most header fields that look correct are parsed.

## `sega_saturn` plugin

### Sega Saturn disc image in BIN/CUE format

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
- **Format ID**: `sega-saturn-cue`
- **Converts From**: `sega-saturn-ccd`, `sega-saturn-chd`, `sega-saturn-iso`, `sega-saturn-isz`, `sega-saturn-mds`,
  `sega-saturn-nrg`, `sega-saturn-toc`

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID
starting with `SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Sega Saturn disc image in cdrdao TOC format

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
- **Format ID**: `sega-saturn-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Sega Saturn disc image in CloneCD format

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
- **Format ID**: `sega-saturn-ccd`
- **Converts From**: None

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID
starting with `SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Sega Saturn disc image in MDS/MDF format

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
- **Format ID**: `sega-saturn-mds`
- **Converts From**: None

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID
starting with `SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Sega Saturn disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `sega-saturn-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Sega Saturn disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-saturn-chd`
- **Converts From**: `sega-saturn-ccd`, `sega-saturn-cue`, `sega-saturn-iso`, `sega-saturn-isz`, `sega-saturn-mds`,
  `sega-saturn-nrg`, `sega-saturn-toc`

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID
starting with `SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

### Sega Saturn disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sega-saturn-iso`
- **Converts From**: `sega-saturn-ccd`, `sega-saturn-chd`, `sega-saturn-cue`, `sega-saturn-isz`, `sega-saturn-mds`,
  `sega-saturn-nrg`, `sega-saturn-toc`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode
1 data track. Detection requires that it starts with an IPL block including a system ID starting with `SEGA SEGASATURN`.
The same fields as for BIN/CUE images are parsed. A majority of commercial Sega Saturn game discs utilized multiple
tracks, and this format cannot represent those discs accurately.

### Sega Saturn disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `sega-saturn-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Sega Saturn sound rip in SSF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and section bounds
- **File Extensions**: `.minissf`, `.ssf`, `.ssflib`
- **Format ID**: `sega-saturn-ssf`
- **Converts From**: None

Uses Portable Sound Format version byte 0x11. Section sizes and the compressed program CRC are reported. Tags
up to 1 MiB are parsed. Program data remains compressed and library references are reported as tags.

## `sega_sg1k` plugin

### Sega SG-1000 / SC-3000 raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.bin`, `.mv`, `.sc`, `.sc3`, `.sg`, `.sg1`, `.sgd`
- **Format ID**: `sega-sg-1000`
- **Converts From**: None

Heuristic detection is only attempted for files of up to 48 kiB, and requires that the reset address has a plausible
opcode present, that the VDP is accessed, and that it does not show any traits common to Master System code. ROMs must
be between 8 kiB and 512 kiB in size. Only filename structure is parsed.

## `sega_sms` plugin

### Sega Game Gear cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal header
- **File Extensions**: `.gg`, `.rom`, `.bin`
- **Format ID**: `sega-game-gear`
- **Converts From**: None

Internal header detection requires the header area to start with `TMR SEGA`. Supplementary SDSC and Codemasters headers
are also supported. ROMs must be between 8 kiB and 8 MiB in size. Filename structure and all seemingly valid header
fields are parsed.

### Sega Master System / Mark III raw cartridge dump with internal header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.sms`, `.bms`, `.rom`, `.bin`
- **Format ID**: `sega-master-system-modern`
- **Converts From**: None

Internal header detection requires the header area to start with `TMR SEGA`. Supplementary SDSC and Codemasters headers
are also supported. ROMs must be between 8 kiB and 8 MiB in size. Filename structure and all seemingly valid header
fields are parsed. This format almost exclusively covers ‘export’ games. Japanese Master System and Mark III games
almost exclusively lacked the internal header, and are instead covered by the `sega-master-system-legacy` format. Many
commercial releases have bad data in multiple header fields.

### Sega Master System / Mark III raw cartridge dump without internal header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sms`, `.bms`, `.rom`, `.bin`
- **Format ID**: `sega-master-system-legacy`
- **Converts From**: None

Heuristic detection requires that the reset address has a plausible opcode present, that the VDP is accessed, and that
it shows traits common to Master System code. ROMs must be between 8 kiB and 8 MiB in size. Only filename structure is
parsed. This format covers both Japanese Master System / Mark III dumps that lack the internal header, and Master System
BIOS images with embedded games.

[genesis-plus-gx-raw-and-cooked-disc-reader]:
  https://github.com/libretro/Genesis-Plus-GX/blob/099c962e7374eb84cae9bba180c9e0e49e767b40/core/cd_hw/cdd.c#L579
