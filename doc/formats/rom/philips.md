# Philips ROM formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

The CD-i filesystem of track 1 is exposed as `fs0` when its Path Table and root directory can be read. File data is read
raw: Form 1 sectors contribute 2048 bytes and Form 2 sectors 2324 bytes, including every channel of real-time files, and
interleaved files are read in their recorded interleave. Owner, attributes, file number, hidden flag, interleave, and
creation time are parsed. CD-DA files are listed without data.

## `philips_cdi` plugin

### Philips CD-i disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Tracks stored with 2048-byte sectors hold no subheaders, so only the first 2048 bytes of their Form 2
  sectors are readable from the filesystem.
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.cue`
- **Format ID**: `philips-cd-i-cue`
- **Converts From**: `philips-cd-i-ccd`, `philips-cd-i-chd`, `philips-cd-i-mds`, `philips-cd-i-nrg`, `philips-cd-i-toc`

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Philips CD-i disc image in cdrdao TOC format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: cdrdao TOC files with FIFO inputs, compressed audio, or Mode 0 tracks are not supported. Tracks stored
  with 2048-byte sectors hold no subheaders, so only the first 2048 bytes of their Form 2 sectors are readable from the
  filesystem.
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.toc`
- **Format ID**: `philips-cd-i-toc`
- **Converts From**: None

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.

See [generic cdrdao TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Philips CD-i disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.ccd`
- **Format ID**: `philips-cd-i-ccd`
- **Converts From**: None

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Philips CD-i disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read. Tracks stored with 2048-byte sectors hold no subheaders, so only the first 2048
  bytes of their Form 2 sectors are readable from the filesystem.
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.mds`
- **Format ID**: `philips-cd-i-mds`
- **Converts From**: None

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.

The MDF file is the one named in the MDS file.

### Philips CD-i disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Tracks stored with 2048-byte sectors hold no subheaders, so only the first 2048 bytes of their Form 2
  sectors are readable from the filesystem.
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.nrg`
- **Format ID**: `philips-cd-i-nrg`
- **Converts From**: None

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.

The Nero footer and metadata are excluded from the disc data.

### Philips CD-i disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Tracks stored with 2048-byte sectors hold no subheaders, so only the first 2048 bytes of their
  Form 2 sectors are readable from the filesystem.
- **Supported Filesystems**: [CD-RTOS](../filesystem.md#cd-rtos)
- **Verified Against Real Dumps**: No
- **Detection**: Disc label
- **File Extensions**: `.chd`
- **Format ID**: `philips-cd-i-chd`
- **Converts From**: `philips-cd-i-ccd`, `philips-cd-i-cue`, `philips-cd-i-mds`, `philips-cd-i-nrg`, `philips-cd-i-toc`

Requires a CD-i Disc Label at block 16 of track 1, which must be a Mode 2 data track: a File Structure Volume
Descriptor with record type 1 or 2, the `CD-I` standard ID with a trailing space, version 1, and the `CD-RTOS` system
identifier. The volume identifier and the path of the application run at mount are parsed.
