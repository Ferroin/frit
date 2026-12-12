# SNK ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `snk_neocd` plugin

Neo Geo CD disc images expose the ISO 9660 filesystem from track 1 as `fs0`.

### SNK Neo Geo CD disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: ISO 9660 startup file
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `snk-neo-geo-cd-cue`
- **Converts From**: `snk-neo-geo-cd-ccd`, `snk-neo-geo-cd-chd`, `snk-neo-geo-cd-mds`, `snk-neo-geo-cd-nrg`,
  `snk-neo-geo-cd-toc`

Requires an ISO 9660 filesystem in Mode 1 track 1 with an `IPL.TXT` file in its root directory.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### SNK Neo Geo CD disc image in cdrdao TOC format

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
- **Format ID**: `snk-neo-geo-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### SNK Neo Geo CD disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: ISO 9660 startup file
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `snk-neo-geo-cd-ccd`
- **Converts From**: None

Requires an ISO 9660 filesystem in Mode 1 track 1 with an `IPL.TXT` file in its root directory.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### SNK Neo Geo CD disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: ISO 9660 startup file
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `snk-neo-geo-cd-mds`
- **Converts From**: None

Requires an ISO 9660 filesystem in Mode 1 track 1 with an `IPL.TXT` file in its root directory.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### SNK Neo Geo CD disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `snk-neo-geo-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### SNK Neo Geo CD disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [ISO 9660](../filesystem.md#iso-9660), [ISO 13490](../filesystem.md#iso-13490)
- **Verified Against Real Dumps**: Yes
- **Detection**: ISO 9660 startup file
- **File Extensions**: `.chd`
- **Format ID**: `snk-neo-geo-cd-chd`
- **Converts From**: `snk-neo-geo-cd-ccd`, `snk-neo-geo-cd-cue`, `snk-neo-geo-cd-mds`, `snk-neo-geo-cd-nrg`,
  `snk-neo-geo-cd-toc`

Requires an ISO 9660 filesystem in Mode 1 track 1 with an `IPL.TXT` file in its root directory.

## `snk_neosd` plugin

### SNK Neo Geo AES cartridge dump in NeoSD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: NeoSD header
- **File Extensions**: `.neo`
- **Format ID**: `snk-neo-geo-aes-neosd`
- **Converts From**: `arcade`

Requires the `NEO` signature and version 1 in a complete 4 KiB header, followed by a nonempty payload. The combined P,
S, M, V1, V2, and C region sizes must equal the payload size. Parses those sizes, year, numeric genre, screenshot index,
NGH number, title, and manufacturer. Reserved header bytes are unconstrained. Region contents are not validated, and the
format does not distinguish AES from MVS cartridges.

## `snk_ngp` plugin

### SNK Neo Geo Pocket cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ngp`
- **Format ID**: `snk-neo-geo-pocket`
- **Converts From**: None

Header detection requires one of the two license texts that commercial cartridges use at the start of the ROM. ROMs must
be no more than 4 MiB in size. Filename structure and all internal header fields are parsed, and the entry point is
validated to be within the ROM.

Neo Geo Pocket and Neo Geo Pocket Color ROMs share one structure, and dumps of Neo Geo Pocket Color cartridges exist
whose header does not indicate that console. Files with a `.ngp` or `.ngc` extension are therefore told apart by that
extension alone, and other files by the system byte in the header.

### SNK Neo Geo Pocket Color cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ngc`
- **Format ID**: `snk-neo-geo-pocket-color`
- **Converts From**: None

Detected, limited, and parsed in the same way as [Neo Geo Pocket cartridge dumps](#snk-neo-geo-pocket-cartridge-dump).
