# Amstrad ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
CP/M file users and attributes are exposed. CP/M Plus SFCB creation/access and modification timestamps are parsed.

## `amstrad_cpc` plugin

### Amstrad CPC disk image in DSK format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires a track with the AMSDOS data or system sector layout.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm)
- **Verified Against Real Dumps**: No
- **Detection**: Disk header, track structure, and AMSDOS sector layout
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-dsk`
- **Converts From**: None

Images must start with the `MV - CPC` disk information block. Tracks and sectors are parsed. Explicitly opened disks can expose CP/M filesystems
in the AMSDOS data and system formats, the IBM format, and the PCW / Spectrum +3 formats described by the disk
specification in the first sector (or its 173 KiB default), including double-sided disks in either side order and disks
with 16-bit block numbers. AMSDOS and +3DOS file headers are left in file data. Disks in other formats are not parsed.
CP/M Plus disk labels select timestamp mode but are not exposed as files.

### Amstrad CPC disk image in extended DSK format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires a track with the AMSDOS data or system sector layout.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm)
- **Verified Against Real Dumps**: No
- **Detection**: Disk header, track structure, and AMSDOS sector layout
- **File Extensions**: `.dsk`
- **Format ID**: `amstrad-cpc-edsk`
- **Converts From**: None

Images must start with the `EXTENDED CPC DSK File` disk information block. Tracks, including unformatted ones, and
sectors with their recorded sizes are parsed. CP/M filesystems are parsed as for DSK images.

### Amstrad CPC floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Conditions**: Automatic detection requires either the HxC CPC interface mode (`0x06`) or a decoded MFM track with
  the AMSDOS data or system sector layout.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm)
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM\0` header, validated track table, and CPC interface mode or AMSDOS sector layout
- **File Extensions**: `.mfm`
- **Format ID**: `amstrad-cpc-mfm`
- **Converts From**: None

Validates the 19-byte HxC MFM header and track offset table, reporting the track count, side count, and RPM. Decoded
MFM sectors are assembled into CP/M filesystems as for DSK images.

### Amstrad CPC floppy disk image in TeleDisk (TD0) format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Detection, full sector reading, and filesystem access require a single-volume image containing a
  track with the AMSDOS data or system sector layout. Advanced compression (`td`) is supported for images of
  TeleDisk 2.x.
- **Supported Filesystems**: [CP/M](../filesystem.md#cpm)
- **Verified Against Real Dumps**: No
- **Detection**: 12-byte `TD` or `td` header with valid CRC-16 and AMSDOS sector layout
- **File Extensions**: `.td0`
- **Format ID**: `amstrad-cpc-td0`
- **Converts From**: `amstrad-cpc-dsk`, `amstrad-cpc-edsk`, `amstrad-cpc-mfm`

Validates the 12-byte Sydex TeleDisk header and CRC-16, reporting the version, side count, and compression flag.
Decoded sectors from single-volume images are assembled into CP/M filesystems as for DSK images.

Converting from other formats keeps the sectors in the order they are recorded, including those that are deleted or
have a wrong CRC. Names and comments, write protection, and the lengths of gaps are not kept. The
`compression` option selects normal or TeleDisk 2.x advanced compression. Sectors with other errors or
whose size differs from that in their ID, as used by some copy protections, cannot be converted.

### Amstrad CPC cassette image in CDT format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 10-byte `ZXTape!` header
- **File Extensions**: `.cdt`
- **Format ID**: `amstrad-cpc-cdt`
- **Converts From**: None

Parses the 10-byte TZX-based CDT header, reporting the major and minor format version numbers.

FRIT requires a CPC hardware declaration for detection without the `.cdt` extension.

### Amstrad CPC cassette image in CSW format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires a CRC-valid CPC firmware cassette segment. Custom loaders can use other pulse
  encodings.
- **Verified Against Real Dumps**: No
- **Detection**: CSW v1/v2 header and a CPC firmware tape segment
- **File Extensions**: `.csw`
- **Format ID**: `amstrad-cpc-csw`
- **Converts From**: None

FRIT validates the CSW v1 RLE or v2 RLE/Z-RLE header, reporting the format version, sample rate, compression mode,
and initial polarity. It measures the cassette leader and checks the following firmware sync byte and first segment
CRC to identify the platform.

[Amstrad CPC firmware manual, Cassette Manager](https://www.cpcwiki.eu/imgs/5/5d/S968se08.pdf#page=3)

### Amstrad CPC cassette recording in Creative Voice format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires uncompressed 8-bit or 16-bit mono or stereo PCM at 8 kHz or higher, with
  a CRC-valid CPC firmware cassette segment. Custom loaders can use other pulse encodings.
- **Verified Against Real Dumps**: No
- **Detection**: VOC header and a CPC firmware tape segment
- **File Extensions**: `.voc`
- **Format ID**: `amstrad-cpc-voc`
- **Converts From**: None

FRIT reports the VOC version and audio data offset. It measures the cassette leader and checks the following
firmware sync byte and first segment CRC to identify the platform.

[Amstrad CPC firmware manual, Cassette Manager](https://www.cpcwiki.eu/imgs/5/5d/S968se08.pdf#page=3)

### Amstrad CPC snapshot in SNA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 256-byte `MV - SNA` header with valid version, RAM size, and payload length
- **File Extensions**: `.sna`
- **Format ID**: `amstrad-cpc-sna`
- **Converts From**: None

Parses the 256-byte SNA snapshot header, reporting the snapshot version and RAM size in KiB.

### Amstrad CPC software package in KCR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: ZIP archive containing `disk.dsk` or `snapshot.sna`
- **File Extensions**: `.kcr`
- **Format ID**: `amstrad-cpc-kcr`
- **Converts From**: None

Validates the ZIP archive structure and required KCR package members, reporting the sorted member list.

## `amstrad_gx4000` plugin

### Amstrad GX4000 / CPC Plus cartridge image in CPR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.cpr`
- **Format ID**: `amstrad-gx4000-cpr`
- **Converts From**: None

Images must be RIFF files with the `AMS!` form type, at least 20 bytes long. Chunks `cb00` through `cb31` hold the 16
KiB cartridge banks numbered by their two decimal digits; other chunks, such as `fmt `, are ignored. As in MAME, the
bank number of any chunk ID starting with `cb` is computed from its last two characters without checking that they are
digits, chunks whose computed bank number is out of range are ignored and logged at the `INFO` level, and a repeated
bank chunk is copied over the earlier data for its bank as far as it extends and logged at the `INFO` level. The
cartridge ROM is assembled from bank 0 up to the highest bank present, with data not provided by any chunk filled with
zeros and data beyond 16 KiB in a chunk ignored. The banks present are parsed. A RIFF size that does not match the file
is reported as a size mismatch, and truncated chunks and images without bank chunks as partial matches.

[MAME Amstrad Plus cartridge reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/amstrad/amstrad_m.cpp)
