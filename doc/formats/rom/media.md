# Generic Media Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

The optical disc image formats match at priority 700, after platform-specific formats and MIL-CD images (690), and
before formats detected only by heuristics and fallback formats.
Filename structure is parsed for all formats.

## `media_bd` plugin

### BD-Video Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-bd-video-cue`
- **Converts From**: `media-bd-video-chd`, `media-bd-video-chd-cd`, `media-bd-video-iso`, `media-bd-video-isz`,
  `media-bd-video-toc`

Detection requires a CUE sheet with a single Mode 1 data track within dual-layer BD-ROM capacity containing a UDF or ISO
9660 filesystem with valid `BDMV/index.bdmv` (`INDX`) and `BDMV/MovieObject.bdmv` (`MOBJ`) files. The layer count is
estimated from the image size.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### BD-Video Disc Image (cdrdao TOC)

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
- **Format ID**: `media-bd-video-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### BD-Video Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-bd-video-chd`
- **Converts From**: `media-bd-video-chd-cd`, `media-bd-video-cue`, `media-bd-video-iso`, `media-bd-video-isz`,
  `media-bd-video-toc`

Detection requires a DVD-style CHD (`chdman createdvd`) within dual-layer BD-ROM capacity containing a UDF or ISO 9660
filesystem with valid `BDMV/index.bdmv` and `BDMV/MovieObject.bdmv` files. The layer count is estimated from the decoded
image size.

### BD-Video Disc Image (CD-style CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-bd-video-chd-cd`
- **Converts From**: None

Detection requires a CD-style CHD (`chdman createcd`) with a single Mode 1 data track containing a BD-Video filesystem.
Detection, size constraints, and layer estimation are the same as for BIN/CUE.

### BD-Video Disc Image (ISO)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `media-bd-video-iso`
- **Converts From**: `media-bd-video-chd`, `media-bd-video-chd-cd`, `media-bd-video-cue`, `media-bd-video-isz`,
  `media-bd-video-toc`

Detection requires a 2048-byte sector image within dual-layer BD-ROM capacity containing a BD-Video filesystem.
Detection, size constraints, and layer estimation are the same as for BIN/CUE.

### BD-Video Disc Image (ISZ)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Format ID**: `media-bd-video-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

## `media_cd` plugin

### Audio CD Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-audio-cd-cue`
- **Converts From**: `media-audio-cd-ccd`, `media-audio-cd-chd`, `media-audio-cd-mds`, `media-audio-cd-nrg`,
  `media-audio-cd-toc`

Detection requires a valid CUE sheet whose tracks are all `AUDIO` tracks.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Audio CD Disc Image (cdrdao TOC)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `media-audio-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Audio CD Disc Image (CloneCD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-audio-cd-ccd`
- **Converts From**: None

Detection requires a valid CCD file whose tracks are all `AUDIO` tracks.

The IMG file must be next to the CCD file and have the same name. The SUB file is optional, but if present must hold the
subchannel data of every track; tracks are only treated as having subcodes when its R-W channels hold data.

### Audio CD Disc Image (MDS/MDF)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `media-audio-cd-mds`
- **Converts From**: None

Detection requires a valid MDS file whose tracks are all `AUDIO` tracks.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Audio CD Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-audio-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Audio CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-audio-cd-chd`
- **Converts From**: `media-audio-cd-ccd`, `media-audio-cd-cue`, `media-audio-cd-mds`, `media-audio-cd-nrg`,
  `media-audio-cd-toc`

Detection requires a CD-style CHD (`chdman createcd`) whose tracks are all `AUDIO` tracks without subcode data.

### CD+EG Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-cdeg-cue`
- **Converts From**: `media-cdeg-ccd`, `media-cdeg-chd`, `media-cdeg-mds`, `media-cdeg-nrg`, `media-cdeg-toc`

Detection requires a CUE sheet whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track containing Extended
Graphics (Mode 2) R-W subchannel packs.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### CD+EG Disc Image (cdrdao TOC)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `media-cdeg-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### CD+EG Disc Image (CloneCD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-cdeg-ccd`
- **Converts From**: None

Detection requires a CCD file whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track containing Extended
Graphics (Mode 2) R-W subchannel packs.

The IMG file must be next to the CCD file and have the same name. The SUB file is optional, but if present must hold the
subchannel data of every track; tracks are only treated as having subcodes when its R-W channels hold data.

### CD+EG Disc Image (MDS/MDF)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `media-cdeg-mds`
- **Converts From**: None

Detection requires an MDS file whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track containing Extended
Graphics (Mode 2) R-W subchannel packs.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### CD+EG Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-cdeg-nrg`
- **Converts From**: None

Detection requires a Nero NRG image with audio tracks and interleaved R-W graphics. FRIT inspects the subchannel packs
to distinguish CD+G and CD+EG.

### CD+EG Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-cdeg-chd`
- **Converts From**: `media-cdeg-ccd`, `media-cdeg-cue`, `media-cdeg-mds`, `media-cdeg-nrg`, `media-cdeg-toc`

Detection requires a CD-style CHD (`chdman createcd`) whose tracks are all `AUDIO` tracks, with at least one track
carrying R-W subcode data containing Extended Graphics (Mode 2) packs.

### CD+G Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-cdg-cue`
- **Converts From**: `media-cdg-ccd`, `media-cdg-chd`, `media-cdg-mds`, `media-cdg-nrg`, `media-cdg-toc`

Detection requires a CUE sheet whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track and no Extended
Graphics (Mode 2) R-W subchannel packs.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### CD+G Disc Image (cdrdao TOC)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `media-cdg-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### CD+G Disc Image (CloneCD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-cdg-ccd`
- **Converts From**: None

Detection requires a CCD file whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track and no Extended
Graphics (Mode 2) R-W subchannel packs.

The IMG file must be next to the CCD file and have the same name. The SUB file is optional, but if present must hold the
subchannel data of every track; tracks are only treated as having subcodes when its R-W channels hold data.

### CD+G Disc Image (MDS/MDF)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `media-cdg-mds`
- **Converts From**: None

Detection requires an MDS file whose tracks are all `AUDIO` or `CDG`, with at least one `CDG` track and no Extended
Graphics (Mode 2) R-W subchannel packs.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### CD+G Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-cdg-nrg`
- **Converts From**: None

Detection requires a Nero NRG image with audio tracks and interleaved R-W graphics. FRIT inspects the subchannel packs
to distinguish CD+G and CD+EG.

### CD+G Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-cdg-chd`
- **Converts From**: `media-cdg-ccd`, `media-cdg-cue`, `media-cdg-mds`, `media-cdg-nrg`, `media-cdg-toc`

Detection requires a CD-style CHD (`chdman createcd`) whose tracks are all `AUDIO` tracks, with at least one track
carrying R-W subcode data and no Extended Graphics (Mode 2) packs.

### Enhanced CD Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-enhanced-cd-cue`
- **Converts From**: `media-enhanced-cd-ccd`, `media-enhanced-cd-chd`, `media-enhanced-cd-mds`, `media-enhanced-cd-nrg`,
  `media-enhanced-cd-toc`

Detection requires a CUE sheet with at least two tracks consisting of one or more `AUDIO` tracks followed by exactly one
data track. If the data track contains an ISO 9660 or UDF filesystem, it is exposed as `fs0` and as that track's part.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Enhanced CD Disc Image (cdrdao TOC)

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
- **Format ID**: `media-enhanced-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Enhanced CD Disc Image (CloneCD)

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
- **Format ID**: `media-enhanced-cd-ccd`
- **Converts From**: None

Detection requires a CCD file with at least two tracks consisting of one or more `AUDIO` tracks followed by exactly one
data track. If the data track contains an ISO 9660 or UDF filesystem, it is exposed as `fs0` and as that track's part.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Enhanced CD Disc Image (MDS/MDF)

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
- **Format ID**: `media-enhanced-cd-mds`
- **Converts From**: None

Detection requires an MDS file with at least two tracks consisting of one or more `AUDIO` tracks followed by exactly one
data track. If the data track contains an ISO 9660 or UDF filesystem, it is exposed as `fs0` and as that track's part.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Enhanced CD Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-enhanced-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Enhanced CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-enhanced-cd-chd`
- **Converts From**: `media-enhanced-cd-ccd`, `media-enhanced-cd-cue`, `media-enhanced-cd-mds`, `media-enhanced-cd-nrg`,
  `media-enhanced-cd-toc`

Detection requires a CD-style CHD (`chdman createcd`) with one or more `AUDIO` tracks followed by exactly one data
track. Filesystem handling is the same as for BIN/CUE.

### Photo CD Disc Image (BIN/CUE)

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
- **Format ID**: `media-pcd-cue`
- **Converts From**: `media-pcd-ccd`, `media-pcd-chd`, `media-pcd-mds`, `media-pcd-nrg`, `media-pcd-toc`

Detection requires a CUE sheet whose first track is a data track containing an ISO 9660 filesystem with
`PHOTO_CD/INFO.PCD`, and whose remaining tracks (if any) are data or `AUDIO` tracks.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Photo CD Disc Image (cdrdao TOC)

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
- **Format ID**: `media-pcd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Photo CD Disc Image (CloneCD)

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
- **Format ID**: `media-pcd-ccd`
- **Converts From**: None

Detection requires a CCD file whose first track is a data track containing an ISO 9660 filesystem with
`PHOTO_CD/INFO.PCD`, and whose remaining tracks (if any) are data or `AUDIO` tracks.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Photo CD Disc Image (MDS/MDF)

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
- **Format ID**: `media-pcd-mds`
- **Converts From**: None

Detection requires an MDS file whose first track is a data track containing an ISO 9660 filesystem with
`PHOTO_CD/INFO.PCD`, and whose remaining tracks (if any) are data or `AUDIO` tracks.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Photo CD Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-pcd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Photo CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-pcd-chd`
- **Converts From**: `media-pcd-ccd`, `media-pcd-cue`, `media-pcd-mds`, `media-pcd-nrg`, `media-pcd-toc`

Detection requires a CD-style CHD (`chdman createcd`) matching the same track and ISO 9660 filesystem layout as Photo CD
BIN/CUE images.

### Super Video CD Disc Image (BIN/CUE)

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
- **Format ID**: `media-svcd-cue`
- **Converts From**: `media-svcd-ccd`, `media-svcd-chd`, `media-svcd-mds`, `media-svcd-nrg`, `media-svcd-toc`

Detection requires a CUE sheet whose first track is a data track containing an ISO 9660 filesystem with `SVCD/INFO.SVD`
and `SVCD/ENTRIES.SVD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Super Video CD Disc Image (cdrdao TOC)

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
- **Format ID**: `media-svcd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Super Video CD Disc Image (CloneCD)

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
- **Format ID**: `media-svcd-ccd`
- **Converts From**: None

Detection requires a CCD file whose first track is a data track containing an ISO 9660 filesystem with `SVCD/INFO.SVD`
and `SVCD/ENTRIES.SVD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Super Video CD Disc Image (MDS/MDF)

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
- **Format ID**: `media-svcd-mds`
- **Converts From**: None

Detection requires an MDS file whose first track is a data track containing an ISO 9660 filesystem with `SVCD/INFO.SVD`
and `SVCD/ENTRIES.SVD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Super Video CD Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-svcd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Super Video CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-svcd-chd`
- **Converts From**: `media-svcd-ccd`, `media-svcd-cue`, `media-svcd-mds`, `media-svcd-nrg`, `media-svcd-toc`

Detection requires a CD-style CHD (`chdman createcd`) matching the same track and ISO 9660 filesystem layout as Super
Video CD BIN/CUE images.

### Video CD Disc Image (BIN/CUE)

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
- **Format ID**: `media-vcd-cue`
- **Converts From**: `media-vcd-ccd`, `media-vcd-chd`, `media-vcd-mds`, `media-vcd-nrg`, `media-vcd-toc`

Detection requires a CUE sheet whose first track is a data track containing an ISO 9660 filesystem with `VCD/INFO.VCD`
and `VCD/ENTRIES.VCD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Video CD Disc Image (cdrdao TOC)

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
- **Format ID**: `media-vcd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Video CD Disc Image (CloneCD)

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
- **Format ID**: `media-vcd-ccd`
- **Converts From**: None

Detection requires a CCD file whose first track is a data track containing an ISO 9660 filesystem with `VCD/INFO.VCD`
and `VCD/ENTRIES.VCD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Video CD Disc Image (MDS/MDF)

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
- **Format ID**: `media-vcd-mds`
- **Converts From**: None

Detection requires an MDS file whose first track is a data track containing an ISO 9660 filesystem with `VCD/INFO.VCD`
and `VCD/ENTRIES.VCD`, and whose remaining tracks (if any) are Mode 2 or `AUDIO` tracks.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Video CD Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-vcd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Video CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-vcd-chd`
- **Converts From**: `media-vcd-ccd`, `media-vcd-cue`, `media-vcd-mds`, `media-vcd-nrg`, `media-vcd-toc`

Detection requires a CD-style CHD (`chdman createcd`) matching the same track and ISO 9660 filesystem layout as Video CD
BIN/CUE images.

## `media_dvd` plugin

### DVD Video Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-dvd-video-cue`
- **Converts From**: `media-dvd-video-chd`, `media-dvd-video-chd-cd`, `media-dvd-video-iso`, `media-dvd-video-isz`,
  `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`

Detection requires a CUE sheet with a single Mode 1 data track within dual-layer DVD-ROM capacity containing a UDF or
ISO 9660 filesystem with a valid `VIDEO_TS/VIDEO_TS.IFO` (`DVDVIDEO-VMG`) file. Allowed region codes (1–8) are parsed
from the region mask and exposed in `regions`. The layer count is estimated from the image size.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### DVD Video Disc Image (cdrdao TOC)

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
- **Format ID**: `media-dvd-video-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### DVD Video Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-dvd-video-chd`
- **Converts From**: `media-dvd-video-chd-cd`, `media-dvd-video-cue`, `media-dvd-video-iso`, `media-dvd-video-isz`,
  `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`

Detection requires a DVD-style CHD (`chdman createdvd`) within dual-layer DVD-ROM capacity containing a DVD Video
filesystem. Detection, parsed regions, size constraints, and layer estimation are the same as for BIN/CUE.

### DVD Video Disc Image (CD-style CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-dvd-video-chd-cd`
- **Converts From**: None

Detection requires a CD-style CHD (`chdman createcd`) with a single Mode 1 data track containing a DVD Video filesystem.
Detection, parsed regions, size constraints, and layer estimation are the same as for BIN/CUE.

### DVD Video Disc Image (ISO)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `media-dvd-video-iso`
- **Converts From**: `media-dvd-video-chd`, `media-dvd-video-chd-cd`, `media-dvd-video-cue`, `media-dvd-video-isz`,
  `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`

Detection requires a 2048-byte sector image within dual-layer DVD-ROM capacity containing a DVD Video filesystem.
Detection, parsed regions, size constraints, and layer estimation are the same as for BIN/CUE.

### DVD Video Disc Image (ISZ)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Format ID**: `media-dvd-video-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### DVD Video Disc Image (MDS/MDF)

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
- **Format ID**: `media-dvd-video-mds`
- **Converts From**: None

Detection requires a 2048-byte sector image within dual-layer DVD-ROM capacity containing a DVD Video filesystem.
Detection, parsed regions, size constraints, and layer estimation are the same as for BIN/CUE.

The MDS file must record a DVD-ROM or DVD-R medium. The MDF file is the one named in the MDS file. Only MDS version 1
files whose tracks are each stored in a single data file are supported.

### DVD Video Disc Image (Nero NRG)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490),
  [UDF](../filesystem.md#udf)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `media-dvd-video-nrg`
- **Converts From**: None

Detection requires a Nero NRG DVD image with one 2048-byte data track and a valid `VIDEO_TS.IFO` file.
FRIT reads the region mask from the video manager header. The DVD layer count is estimated from the data track size.

## `media_m3u` plugin

### M3U Playlist

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: File extension and text contents
- **File Extensions**: `.m3u`
- **Format ID**: `m3u`
- **Converts From**: None

FRIT reads UTF-8 (with an optional byte-order mark) and Windows-1252 playlists with at least one entry. Blank lines
and lines starting with `#` are skipped. The ROM contains the playlist bytes, and its metadata lists the paths in
playlist order. Each path is reported as written, with surrounding whitespace stripped. FRIT leaves referenced
files unopened and hashes the playlist itself.

## `media_sacd` plugin

### Super Audio CD Disc Image (BIN/CUE)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `media-sacd-cue`
- **Converts From**: `media-sacd-chd`, `media-sacd-chd-cd`, `media-sacd-iso`, `media-sacd-isz`, `media-sacd-toc`

Detection requires a CUE sheet with a single Mode 1 data track within dual-layer DVD-ROM capacity containing the
`SACD_TOC` Master TOC signature at LBA 510 (`0xff000`). The layer count is estimated from the image size.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Super Audio CD Disc Image (cdrdao TOC)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported.
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: Supply the `.toc` path, including its member path when archived. FRIT locates the track files.
- **Format ID**: `media-sacd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Super Audio CD Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-sacd-chd`
- **Converts From**: `media-sacd-chd-cd`, `media-sacd-cue`, `media-sacd-iso`, `media-sacd-isz`, `media-sacd-toc`

Detection requires a DVD-style CHD (`chdman createdvd`) within dual-layer DVD-ROM capacity containing the `SACD_TOC`
Master TOC signature at LBA 510.

### Super Audio CD Disc Image (CD-style CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-sacd-chd-cd`
- **Converts From**: `media-sacd-chd`, `media-sacd-cue`, `media-sacd-iso`, `media-sacd-isz`, `media-sacd-toc`

Detection requires a CD-style CHD (`chdman createcd`) with a single Mode 1 data track containing the `SACD_TOC` Master
TOC signature at LBA 510.

### Super Audio CD Disc Image (ISO)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `media-sacd-iso`
- **Converts From**: `media-sacd-chd`, `media-sacd-chd-cd`, `media-sacd-cue`, `media-sacd-isz`, `media-sacd-toc`

Detection requires a 2048-byte sector image within dual-layer DVD-ROM capacity containing the `SACD_TOC` Master TOC
signature at LBA 510.

### Super Audio CD Disc Image (ISZ)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: ISZ encryption is unsupported.
- **Format ID**: `media-sacd-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

## `media_umd` plugin

### UMD Video Disc Image (BIN/CUE)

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
- **Format ID**: `media-umd-video-cue`
- **Converts From**: `media-umd-video-chd`, `media-umd-video-chd-cd`, `media-umd-video-iso`, `media-umd-video-isz`,
  `media-umd-video-toc`

Detection requires a CUE sheet with a single Mode 1 data track within dual-layer UMD capacity containing an ISO 9660
filesystem with `UMD_VIDEO/PARAM.SFO` (`CATEGORY == 'UV'`). `PARAM.SFO` entries are exposed in `parameters`, `DISC_ID`
as `serial`, and `REGION_CODE` (when present) as `region`.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### UMD Video Disc Image (cdrdao TOC)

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
- **Format ID**: `media-umd-video-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### UMD Video Disc Image (CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-umd-video-chd`
- **Converts From**: `media-umd-video-chd-cd`, `media-umd-video-cue`, `media-umd-video-iso`, `media-umd-video-isz`,
  `media-umd-video-toc`

Detection requires a DVD-style CHD (`chdman createdvd`) within dual-layer UMD capacity containing a UMD Video
filesystem. Detection, parsed fields, size constraints, and layer estimation are the same as for BIN/CUE.

### UMD Video Disc Image (CD-style CHD)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `media-umd-video-chd-cd`
- **Converts From**: None

Detection requires a CD-style CHD (`chdman createcd`) with a single Mode 1 data track containing a UMD Video filesystem.
Detection, parsed fields, size constraints, and layer estimation are the same as for BIN/CUE.

### UMD Video Disc Image (ISO)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `media-umd-video-iso`
- **Converts From**: `media-umd-video-chd`, `media-umd-video-chd-cd`, `media-umd-video-cue`, `media-umd-video-isz`,
  `media-umd-video-toc`

Detection requires a 2048-byte sector image within dual-layer UMD capacity containing a UMD Video filesystem. Detection,
parsed fields, size constraints, and layer estimation are the same as for BIN/CUE.

### UMD Video Disc Image (ISZ)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Format ID**: `media-umd-video-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)
