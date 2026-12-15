# 3DO ROM formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `threedo_threedo` plugin

The read-only Opera filesystem on track 1 is exposed as `fs0`. Literal path separators, colons, percent signs,
and the reserved names `.` and `..` are percent-escaped in filesystem paths.

### 3DO Interactive Multiplayer disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `3do-3do-cue`
- **Converts From**: `3do-3do-ccd`, `3do-3do-chd`, `3do-3do-iso`, `3do-3do-isz`, `3do-3do-mds`, `3do-3do-nrg`,
  `3do-3do-toc`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and
volume header fields are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### 3DO Interactive Multiplayer disc image in cdrdao TOC format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `3do-3do-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### 3DO Interactive Multiplayer disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `3do-3do-ccd`
- **Converts From**: None

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and
volume header fields are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### 3DO Interactive Multiplayer disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `3do-3do-mds`
- **Converts From**: None

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and
volume header fields are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### 3DO Interactive Multiplayer disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `3do-3do-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### 3DO Interactive Multiplayer disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `3do-3do-chd`
- **Converts From**: `3do-3do-ccd`, `3do-3do-cue`, `3do-3do-iso`, `3do-3do-isz`, `3do-3do-mds`, `3do-3do-nrg`,
  `3do-3do-toc`

Detection requires track 1 to be a Mode 1 data track with a valid Opera filesystem volume header. Filename structure and
volume header fields are parsed.

### 3DO Interactive Multiplayer disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.iso`
- **Format ID**: `3do-3do-iso`
- **Converts From**: `3do-3do-ccd`, `3do-3do-chd`, `3do-3do-cue`, `3do-3do-isz`, `3do-3do-mds`, `3do-3do-nrg`,
  `3do-3do-toc`

The image contains a single raw Mode 1 data track with 2352-byte sectors. Detection requires a raw Mode 1 sector and a
valid Opera filesystem volume header in the first sector. Filename structure and volume header fields are parsed.

### 3DO Interactive Multiplayer disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Format ID**: `3do-3do-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The payload may contain cooked or raw Mode 1 sectors. The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### 3DO Interactive Multiplayer disc image with cooked 2048-byte sectors

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [3DO Opera](../filesystem.md#3do-opera)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.bin`, `.iso`
- **Format ID**: `3do-3do-cooked`
- **Converts From**: None

A descriptorless Mode 1 data track with 2048-byte sectors. The Opera volume header at byte zero identifies the disc
and describes its logical blocks and root directory.

[Opera standalone disc reader](https://github.com/libretro/opera-libretro/blob/e01f1dc83e325596b2d09e7f286b0219459433e6/retro_cdimage.c#L677)
