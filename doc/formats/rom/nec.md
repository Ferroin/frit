# NEC ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. N88-BASIC entry attributes
are exposed.

## `nec_pc88` plugin

### NEC PC-8000 / PC-8800 disk image in D88 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystems are not available for 1DD and 2DD disks.
- **Supported Filesystems**: [N88-BASIC (FAT8)](../filesystem.md#n88-basic-fat8)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (media type and filesystem)
- **File Extensions**: `.d88`, `.u88`
- **Format ID**: `nec-pc-88-d88`
- **Converts From**: None

D88 images holding several disks are supported. Images are heuristic matches if a disk is 2D or 1D or holds an N88-BASIC
filesystem. Disk headers and sectors are parsed, and N88-BASIC filesystems on 2D, 1D, and 2HD disks are parsed.
N88-BASIC filesystems on 1DD and 2DD disks are not parsed.

### NEC PC-8000 / PC-8800 floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Automatic detection and filesystem access require a decoded 1D, 2D, or 2HD N88-BASIC directory
  track with matching FAT copies; 1DD, 2DD, and disks without a recognized N88-BASIC layout are unsupported.
- **Supported Filesystems**: [N88-BASIC (FAT8)](../filesystem.md#n88-basic-fat8)
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM\0` header, validated track table, and N88-BASIC FAT track
- **File Extensions**: `.mfm`
- **Format ID**: `nec-pc-88-mfm`
- **Converts From**: None

Validates the 19-byte HxC MFM header and track offset table, reporting the track count, side count, and RPM. Decoded
MFM sectors expose N88-BASIC filesystems on 1D, 2D, and 2HD disks.

### NEC PC-8000 / PC-8800 floppy disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection, full sector reading, and filesystem access require a single-volume image with a
  recognized 1D, 2D, or 2HD N88-BASIC FAT track. 1DD and 2DD images are unsupported. Advanced compression (`td`) is
  supported for images of TeleDisk 2.x.
- **Supported Filesystems**: [N88-BASIC (FAT8)](../filesystem.md#n88-basic-fat8)
- **Verified Against Real Dumps**: No
- **Detection**: 12-byte `TD` or `td` header with valid CRC-16 and N88-BASIC FAT track
- **File Extensions**: `.td0`
- **Format ID**: `nec-pc-88-td0`
- **Converts From**: `nec-pc-88-d88`, `nec-pc-88-mfm`

Validates the 12-byte Sydex TeleDisk header and CRC-16, reporting the version, side count, and compression flag.
Decoded sectors from single-volume images expose N88-BASIC filesystems on 1D, 2D, and 2HD disks.

Converting from other formats keeps the sectors in the order they are recorded, including those that are deleted or
have a wrong CRC. Names and comments, write protection, and the lengths of gaps are not kept. The
`compression` option selects normal or TeleDisk 2.x advanced compression. D88 files with more than
one disk, and disks without the FAT track required for detection, cannot be converted.

## `nec_pce` plugin

### NEC PC Engine / TurboGrafx-16 raw card dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.pce`
- **Format ID**: `nec-pc-engine-raw`
- **Converts From**: `nec-pc-engine-copier`

Heuristic detection checks that the first part of a ROM looks like a valid first bank for a PC Engine / TurboGrafx-16
ROM. ROMs must be an exact multiple of 1 kiB between 8 kiB and 8 MiB in size. Only filename structure is parsed.

### NEC PC Engine / TurboGrafx-16 card dump with copier header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Copier header, or file size and heuristic
- **File Extensions**: `.pce`
- **Format ID**: `nec-pc-engine-copier`
- **Converts From**: None

The copier header does not have a reliably consistent structure, so it is mostly detected by file size. ROMs must be
exactly 512 bytes more than a size that would be valid for raw card dumps. A header with the Front Far East file
identifier confirms the structure of the file. Without it, the file extension must match, and the data after the
header is checked heuristically in the same way as for raw card dumps. Filename structure is always parsed, copier
header structure is only parsed if it appears to be meaningful.

### NEC SuperGrafx raw card dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sgx`
- **Format ID**: `nec-supergrafx-raw`
- **Converts From**: `nec-supergrafx-copier`

Heuristic detection checks that the first part of a ROM looks like a valid first bank for a SuperGrafx ROM. ROMs must be
an exact multiple of 1 kiB between 8 kiB and 8 MiB in size. Only filename structure is parsed.

### NEC SuperGrafx card dump with copier header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Copier header, or file size and heuristic
- **File Extensions**: `.sgx`
- **Format ID**: `nec-supergrafx-copier`
- **Converts From**: None

The copier header does not have a reliably consistent structure, so it is mostly detected by file size. ROMs must be
exactly 512 bytes more than a size that would be valid for raw card dumps. A header with the Front Far East file
identifier confirms the structure of the file. Without it, the file extension must match, and the data after the
header is checked heuristically in the same way as for raw card dumps. Filename structure is always parsed, copier
header structure is only parsed if it appears to be meaningful.

### NEC PC Engine sound rip in HES format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and data records
- **File Extensions**: `.hes`
- **Format ID**: `nec-pc-engine-hes`
- **Converts From**: None

The version 0 header gives the initial track, playback entry point, and bank registers. FRIT reads the load
address and size of every DATA record.

[Game Music Emu HES reader](https://github.com/libgme/game-music-emu/blob/master/gme/Hes_Emu.cpp).

## `nec_pcecd` plugin

### NEC CD-ROM² / TurboGrafx-CD disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `nec-pc-engine-cd-cue`
- **Converts From**: `nec-pc-engine-cd-ccd`, `nec-pc-engine-cd-chd`, `nec-pc-engine-cd-mds`, `nec-pc-engine-cd-nrg`,
  `nec-pc-engine-cd-toc`

Detection requires the first data track to be a Mode 1 data track whose second sector starts with an IPL information
data block with a `PC Engine CD-ROM SYSTEM` ID. CD-ROM², Super CD-ROM², and Arcade CD-ROM² discs share one structure and
are not told apart. Games Express discs are not recognized. Filename structure and IPL information data block fields are
parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### NEC CD-ROM² / TurboGrafx-CD disc image in cdrdao TOC format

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
- **Format ID**: `nec-pc-engine-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### NEC CD-ROM² / TurboGrafx-CD disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `nec-pc-engine-cd-ccd`
- **Converts From**: None

Detection requires the first data track to be a Mode 1 data track whose second sector starts with an IPL information
data block with a `PC Engine CD-ROM SYSTEM` ID. CD-ROM², Super CD-ROM², and Arcade CD-ROM² discs share one structure and
are not told apart. Games Express discs are not recognized. Filename structure and IPL information data block fields are
parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### NEC CD-ROM² / TurboGrafx-CD disc image in MDS/MDF format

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
- **Format ID**: `nec-pc-engine-cd-mds`
- **Converts From**: None

Detection requires the first data track to be a Mode 1 data track whose second sector starts with an IPL information
data block with a `PC Engine CD-ROM SYSTEM` ID. CD-ROM², Super CD-ROM², and Arcade CD-ROM² discs share one structure and
are not told apart. Games Express discs are not recognized. Filename structure and IPL information data block fields are
parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### NEC CD-ROM² / TurboGrafx-CD disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `nec-pc-engine-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### NEC CD-ROM² / TurboGrafx-CD disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `nec-pc-engine-cd-chd`
- **Converts From**: `nec-pc-engine-cd-ccd`, `nec-pc-engine-cd-cue`, `nec-pc-engine-cd-mds`, `nec-pc-engine-cd-nrg`,
  `nec-pc-engine-cd-toc`

Detection requires the first data track to be a Mode 1 data track whose second sector starts with an IPL information
data block with a `PC Engine CD-ROM SYSTEM` ID. CD-ROM², Super CD-ROM², and Arcade CD-ROM² discs share one structure and
are not told apart. Games Express discs are not recognized. Filename structure and IPL information data block fields are
parsed.

## `nec_pcfx` plugin

### NEC PC-FX disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Boot signature
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `nec-pc-fx-cue`
- **Converts From**: `nec-pc-fx-ccd`, `nec-pc-fx-chd`, `nec-pc-fx-mds`, `nec-pc-fx-nrg`, `nec-pc-fx-toc`

Requires the `PC-FX:Hu_CD-ROM` signature at the start of a Mode 1 data track.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### NEC PC-FX disc image in cdrdao TOC format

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
- **Format ID**: `nec-pc-fx-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### NEC PC-FX disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Boot signature
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `nec-pc-fx-ccd`
- **Converts From**: None

Requires the `PC-FX:Hu_CD-ROM` signature at the start of a Mode 1 data track.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### NEC PC-FX disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Verified Against Real Dumps**: No
- **Detection**: Boot signature
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `nec-pc-fx-mds`
- **Converts From**: None

Requires the `PC-FX:Hu_CD-ROM` signature at the start of a Mode 1 data track.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### NEC PC-FX disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `nec-pc-fx-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### NEC PC-FX disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Boot signature
- **File Extensions**: `.chd`
- **Format ID**: `nec-pc-fx-chd`
- **Converts From**: `nec-pc-fx-ccd`, `nec-pc-fx-cue`, `nec-pc-fx-mds`, `nec-pc-fx-nrg`, `nec-pc-fx-toc`

Requires the `PC-FX:Hu_CD-ROM` signature at the start of a Mode 1 data track.
