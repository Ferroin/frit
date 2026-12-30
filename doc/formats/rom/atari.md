# Atari ROM formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `atari_a2600` plugin

### Atari VCS/2600 raw cartridge dumps

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a26`, `.bin`
- **Format ID**: `atari-2600`
- **Converts From**: None

Heuristics detect unbanked 2 KiB and 4 KiB dumps, and F8, E0, FA, F6, E7, F4, EF, and 3F bank switching (including
SuperChip). ROMs must be between 1 kiB and 64 kiB in size. Only filename structure is parsed.

## `atari_a5200` plugin

### Atari 5200 raw cartridge dumps

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic
- **File Extensions**: `.a52`, `.bin`
- **Format ID**: `atari-5200-raw`
- **Converts From**: `atari-5200-car`

Heuristics detect 4, 8, 16, and 32 KiB dumps without bank switching. ROMs must be between 1 kiB and 1 MiB in size. Only
filename structure is parsed.

### Atari 5200 cartridge dumps with CAR header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CAR header structure
- **File Extensions**: `.car`
- **Format ID**: `atari-5200-car`
- **Converts From**: None

Images start with a 16-byte `CART` header carrying a big-endian Atari 5200 cartridge type ID and 32-bit ROM checksum,
followed by raw ROM data whose size must match the cartridge type. Filename structure and CAR header fields are parsed.

## `atari_a7800` plugin

### Atari 7800 raw cartridge dumps

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-raw`
- **Converts From**: `atari-7800-a78`, `atari-7800-cdf`

Heuristics detect dumps of up to 48 KiB without bank switching, and larger dumps with a fixed last bank. ROMs must be
between 4 kiB and 1 MiB in size. Only filename structure is parsed.

### Atari 7800 cartridge dumps with CDF descriptor

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: ProSystem CDF descriptor structure and presence of referenced files
- **File Extensions**: Descriptor `.cdf`, raw cartridge typically `.bin`, optional audio files with names and extensions
  specified by the descriptor
- **Format ID**: `atari-7800-cdf`
- **Converts From**: None

The `.cdf` descriptor is a text file whose first nonempty line is `ProSystem`, followed by the cartridge type, title,
and relative path to the raw cartridge ROM. An optional `CORETONE` block names a sample bank, an instrument bank, and
zero or more song files. Referenced paths are resolved relative to the descriptor directory. Supply the `.cdf`
descriptor path to select the ROM; FRIT locates the referenced ROM and optional audio files automatically. Cartridge
type, title, and referenced file paths are parsed.

### Atari 7800 cartridge dumps with A78 emulator header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: A78 header structure
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-a78`
- **Converts From**: None

Version 1, 3, and 4 headers are supported. Header magic numbers must be present, and the header version must match a
supported version. Files must be between 4 KiB and 1 MiB in size, plus the 128-byte header. Filename structure and all A78 header fields are
parsed.

## `atari_a8bit` plugin

### Atari 8-bit computer cartridge image in CAR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CAR header structure
- **File Extensions**: `.car`
- **Format ID**: `atari-8bit-car`
- **Converts From**: None

Images start with a 16-byte `CART` header carrying a big-endian Atari 8-bit cartridge type ID and 32-bit ROM checksum,
followed by the raw cartridge ROM data whose size must match the declared cartridge type.

### Atari 8-bit computer disk image in ATR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: ATR header structure
- **File Extensions**: `.atr`
- **Format ID**: `atari-8bit-atr`
- **Converts From**: `atari-8bit-dcm`

Images start with a 16-byte header beginning with the little-endian `0x0296` signature, followed by the image size in
16-byte paragraphs, sector size (128, 256, or 512 bytes), and flags. The payload size must match the paragraph count.

### Atari 8-bit computer disk image in ATX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: ATX header structure
- **File Extensions**: `.atx`
- **Format ID**: `atari-8bit-atx`
- **Converts From**: None

VAPI disk images start with a 48-byte `AT8X` header specifying version 1, density (single, enhanced, or double), and
track data offsets within the file.

### Atari 8-bit computer disk image in DCM format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DCM header and compressed pass stream structure
- **File Extensions**: `.dcm`
- **Format ID**: `atari-8bit-dcm`
- **Converts From**: None

DiskComm compressed disk archives start with a `0xF9` (multi-file) or `0xFA` (single-file) pass type byte followed by
pass and density flags and compressed sector records.

### Atari 8-bit computer cassette image in CAS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CAS `FUJI` header and chunk stream structure
- **File Extensions**: `.cas`
- **Format ID**: `atari-8bit-cas`
- **Converts From**: None

Chunk-based tape images starting with a `FUJI` header chunk (containing an optional UTF-8 description) followed by
`baud`, `data`, and A8CAS signal chunks (`fsk `, `pwms`, `pwmc`, `pwmd`, `pwml`).

### Atari 8-bit computer executable in XEX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: XEX `0xFFFF` header and load segment framing
- **File Extensions**: `.com`, `.exe`, `.xex`
- **Format ID**: `atari-8bit-xex`
- **Converts From**: None

Binary load executables start with the `0xFFFF` header word followed by one or more load segments with 16-bit
little-endian start and end addresses and optional run (`0x02E0`) and init (`0x02E2`) vectors.

### Atari 8-bit computer tokenized BASIC program

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic Atari BASIC pointer table validation and `.bas` file extension
- **File Extensions**: `.bas`
- **Format ID**: `atari-8bit-bas`
- **Converts From**: None

Headerless Atari BASIC tokenized programs are identified heuristically from their 14-byte pointer table (`LOMEM`,
`VNTP`, `VNTD`, `VVTP`, `STMTAB`, `STMCUR`, `STARP`), requiring valid monotonic table bounds, 8-byte-aligned variable
value entries, and an exact match between `14 + (STARP - VNTP)` and the file size.

## `atari_jaguar` plugin

### Atari Jaguar cartridge dumps in J64 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: File extension, file size, and absence of JAGR executable header
- **File Extensions**: `.j64`, `.jag`
- **Format ID**: `atari-jaguar-j64`
- **Converts From**: None

ROMs must have an even size between 1 MiB and 6 MiB, must not carry a Jaguar Server `JAGR` header, and have their
internal boot configuration header at file offset `0x400` (`$800400`) parsed. Without a valid ROM width and an entry
point between `$800000` and `$DFFFFF` in that header, files only match by extension.

### Atari Jaguar executable in Jaguar Server format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: GEMDOS `0x601A` stub and `JAGR` magic
- **File Extensions**: `.jag`
- **Format ID**: `atari-jaguar-server`
- **Converts From**: None

The 28-byte GEMDOS stub, `JAGR` magic, command, load address, and payload length fields are parsed.

### Atari Jaguar executable in DRI/Alcyon format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: GEMDOS/DRI `0x601A` header without `JAGR` magic
- **File Extensions**: `.abs`
- **Format ID**: `atari-jaguar-dri`
- **Converts From**: None

The 28-byte GEMDOS/DRI header is parsed and validated against the file size; files containing a `JAGR` header are
rejected.

### Atari Jaguar executable in DRI absolute format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: DRI absolute `0x601B` header
- **File Extensions**: `.abs`
- **Format ID**: `atari-jaguar-dri-abs`
- **Converts From**: None

The 36-byte DRI absolute header is parsed, including text size, data size, and load address, and validated against the
file size.

### Atari Jaguar executable in COFF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Big-endian `0x0150` COFF header
- **File Extensions**: `.cof`, `.abs`
- **Format ID**: `atari-jaguar-coff`
- **Converts From**: None

The big-endian COFF file header and optional header are parsed, including text size, data size, entry point, and load
address, and validated against the file size starting from payload offset `0xA8`.

## `atari_jaguarcd` plugin

### Atari Jaguar CD disc image in BIN/CUE format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with the Atari boot signature after track 1
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: Supply the `.cue` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `atari-jaguar-cd-cue`
- **Converts From**: `atari-jaguar-cd-ccd`, `atari-jaguar-cd-cdi`, `atari-jaguar-cd-chd`, `atari-jaguar-cd-mds`,
  `atari-jaguar-cd-nrg`, `atari-jaguar-cd-toc`

Requires at least two tracks, all audio-type, with `ATARI APPROVED DATA HEADER` in the first sector of a track after track 1.
The signature can be stored in either 16-bit byte order.

An SBI file next to the CUE sheet with the same name, if present, holds Q subchannel data for the tracks; only entries
of type 1 are supported.

### Atari Jaguar CD disc image in cdrdao TOC format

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
- **Format ID**: `atari-jaguar-cd-toc`
- **Converts From**: None

FRIT reads the descriptor and its companion files, then checks the track layout and disc contents. See [generic cdrdao
TOC disc images](./fallback.md#generic-cdrdao-toc-disc-images) for descriptor support.

### Atari Jaguar CD disc image in CloneCD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with the Atari boot signature after track 1
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: Supply the `.ccd` path, including its member path when archived. FRIT locates the companion files.
- **Format ID**: `atari-jaguar-cd-ccd`
- **Converts From**: None

Requires at least two tracks, all audio-type, with `ATARI APPROVED DATA HEADER` in the first sector of a track after track 1.
The signature can be stored in either 16-bit byte order.

The IMG file must be next to the CCD file and have the same name. The SUB file, if present, must hold the subchannel
data of every track.

### Atari Jaguar CD disc image in MDS/MDF format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Only MDS version 1 files whose tracks are each stored in a single data file are supported; other MDS
  files are neither detected nor read.
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with the Atari boot signature after track 1
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: Supply the `.mds` path, including its member path when archived. FRIT locates the data files.
- **Format ID**: `atari-jaguar-cd-mds`
- **Converts From**: None

Requires at least two tracks, all audio-type, with `ATARI APPROVED DATA HEADER` in the first sector of a track after track 1.
The signature can be stored in either 16-bit byte order.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Atari Jaguar CD disc image in Nero NRG format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nrg`
- **Format ID**: `atari-jaguar-cd-nrg`
- **Converts From**: None

Detection requires a valid Nero NRG CD image whose tracks match the platform’s required disc structure.
The Nero footer and metadata are excluded from the disc data.

### Atari Jaguar CD disc image in CHD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with the Atari boot signature after track 1
- **File Extensions**: `.chd`
- **Format ID**: `atari-jaguar-cd-chd`
- **Converts From**: `atari-jaguar-cd-ccd`, `atari-jaguar-cd-cdi`, `atari-jaguar-cd-cue`, `atari-jaguar-cd-mds`,
  `atari-jaguar-cd-nrg`, `atari-jaguar-cd-toc`

Requires a CD-ROM CHD image with at least two tracks, all audio-type, and `ATARI APPROVED DATA HEADER` in the first sector of
a track after track 1. The signature can be stored in either 16-bit byte order.

### Atari Jaguar CD disc image in DiscJuggler CDI format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with the Atari boot signature after track 1
- **File Extensions**: `.cdi`
- **Format ID**: `atari-jaguar-cd-cdi`
- **Converts From**: None

Requires a DiscJuggler descriptor and at least two tracks, all audio-type, with `ATARI APPROVED DATA HEADER` in the first sector
of a track after track 1. The signature can be stored in either 16-bit byte order. The descriptor gives the session,
address, and indexes of each track. The initial lead-in remains available in the original image.

## `atari_lynx` plugin

### Atari Lynx raw cartridge dumps

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.lyx`
- **Format ID**: `atari-lynx-raw`
- **Converts From**: `atari-lynx-lnx`, `atari-lynx-lnx2`

Heuristics detect 64, 128, 256, and 512 KiB dumps that appear to start with an encrypted boot loader. ROMs must be no
more than 2 MiB in size. Only filename structure is parsed.

### Atari Lynx cartridge dumps with LYNX emulator header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: LYNX header
- **File Extensions**: `.lnx`
- **Format ID**: `atari-lynx-lnx`
- **Converts From**: None

Header magic number must be present. ROMs must be between 65 bytes and 2 MiB + 64 bytes in size. File structure and all
LYNX header fields are parsed.

### Atari Lynx cartridge dumps with LNX2 header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: LNX2 header
- **File Extensions**: `.lnx`
- **Format ID**: `atari-lynx-lnx2`
- **Converts From**: None

Images start with a 64-byte `LNX2` header carrying version 1, four bank descriptors, cartridge name, manufacturer,
rotation, and hardware flags. ROMs must be between 65 bytes and 2 MiB + 64 bytes in size. Filename structure and LNX2
header fields are parsed.

### Atari Lynx RAM-loadable program in BLL / BS93 format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 10-byte `80 08` / `BS93` header
- **File Extensions**: `.bll`, `.com`, `.o`
- **Format ID**: `atari-lynx-bll`
- **Converts From**: None

Programs start with a 10-byte header beginning with `0x80 0x08`, a big-endian 16-bit load address and length, and the
`BS93` signature at offset `0x06`, followed by the RAM-loadable payload. Filename structure and BLL header fields are
parsed.

## `atari_st` plugin

### Atari ST / TT / Falcon hard disk image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 512-byte sector alignment and valid AHDI, ICD, or Atari ST DOS MBR partition table in the root sector
- **File Extensions**: `.acsi`, `.ahd`, `.hd`, `.ide`, `.img`, `.scsi`, `.shd`
- **Format ID**: `atari-st-hdd`
- **Converts From**: None

Raw ACSI, SCSI, and IDE hard disk images (including 16-bit byte-swapped IDE images) holding an AHDI or ICD partition
table, or a DOS MBR with Atari ST boot evidence (`0x1234` root-sector checksum or 68000 `0x60` branch with a FAT
partition). Filename structure, partition scheme, byte-swapped flag, and partition count are parsed.

### Atari ST cartridge dump in STC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Exact `0x20004` byte size and 4-byte cartridge signature (`0xABCDEF42` or `0xFA52235F`) at offset `0x04`
- **File Extensions**: `.stc`
- **Format ID**: `atari-st-cart-stc`
- **Converts From**: None

128 KiB application (`0xABCDEF42`) and diagnostic (`0xFA52235F`) cartridge ROM dumps preceded by a 4-byte dummy header.
Filename structure and cartridge type are parsed.

### Atari ST disk image in DIM format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 32-byte `0x4242` (`BB`) FastCopy Pro header and validated sector/cluster payload
- **File Extensions**: `.dim`
- **Format ID**: `atari-st-dim`
- **Converts From**: None

FastCopy Pro floppy disk images with a 32-byte header recording geometry, track range, density, used-sectors-only flag,
and BPB, followed by either full track-interleaved sectors or used FAT12/FAT16 clusters. Filename structure, geometry,
track range, density, and used-sectors-only flag are parsed.

### Atari ST disk image in IPF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CAPS container with `INFO` record tagged for Atari ST (platform `2`) and `IMGE` records
- **File Extensions**: `.ipf`
- **Format ID**: `atari-st-ipf`
- **Converts From**: None

SPS Interchangeable Preservation Format floppy disk images validated across all CAPS record and DATA payload CRC-32
checksums. Filename structure, encoder, release, revision, cylinder count, side count, track count, and disk number are
parsed.

### Atari ST disk image in MSA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 10-byte `0x0E0F` MSA header and validated track blocks
- **File Extensions**: `.msa`
- **Format ID**: `atari-st-msa`
- **Converts From**: `atari-st-st`

Magic Shadow Archiver floppy disk images with big-endian `0x0E0F` signature, geometry header, and raw or `0xE5`
run-length encoded tracks. Filename structure, sectors per track, sides, starting track, and ending track are parsed.

### Atari ST disk image in Pasti STX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: 16-byte `RSY\0` version 3 header and validated track blocks
- **File Extensions**: `.stx`
- **Format ID**: `atari-st-stx`
- **Converts From**: None

Pasti STX floppy disk images with a 16-byte `RSY\0` header (version 3, revision 0 or 2) followed by per-track headers,
optional sector blocks, fuzzy-bit masks, and track data. Filename structure, version, imaging tool, track count, and
revision are parsed.

### Atari ST disk image in ST format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (512-byte sector alignment with valid FAT BPB or `0x1234` boot sector checksum)
- **File Extensions**: `.st`
- **Format ID**: `atari-st-st`
- **Converts From**: `atari-st-dim`, `atari-st-msa`

Headerless raw 512-byte sector floppy disk images stored in track-interleaved side order, between 4.5 KiB and 4 MiB in
size. Filename structure is parsed.

### Atari ST executable in GEMDOS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 28-byte GEMDOS `0x601A` header without `JAGR` signature
- **File Extensions**: `.app`, `.prg`, `.tos`, `.ttp`
- **Format ID**: `atari-st-gemdos`
- **Converts From**: None

Executables start with a 28-byte big-endian `0x601A` header giving text, data, BSS, and symbol table sizes, program
flags, and relocation flag, validated against the file size. Files carrying an Atari Jaguar Server `JAGR` signature at
offset `0x1C` are rejected. Filename structure and GEMDOS header fields are parsed.

### Atari ST floppy disk image in HxC MFM format

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [FAT12 and FAT16](../filesystem.md#fat12-and-fat16)
- **Conditions**: Detection requires an Atari ST HxC interface mode (`0x02` or `0x03`) or an Atari ST boot sector
  (`0x1234` checksum or 68000 `0x60` branch with 512-byte FAT BPB) in decoded track 0, side 0, sector 1; other Atari ST
  MFM images fall back to the generic HxC MFM format.
- **Verified Against Real Dumps**: No
- **Detection**: 19-byte `HXCMFM` header, validated track table, and Atari ST interface mode or boot sector
- **File Extensions**: `.mfm`
- **Format ID**: `atari-st-mfm`
- **Converts From**: None

Parses the HxC MFM header and track table, reporting track count, side count, and rotational speed in RPM.

### Atari ST raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 4-byte cartridge signature (`0xABCDEF42` or `0xFA52235F`)
- **File Extensions**: `.img`, `.rom`
- **Format ID**: `atari-st-cart-raw`
- **Converts From**: `atari-st-cart-stc`

Application (`0xABCDEF42`) and diagnostic (`0xFA52235F`) cartridge ROM dumps between 40 bytes and 128 KiB in size.
Filename structure and cartridge type are parsed.

### Atari ST raw floppy capture in CTRaw format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: CAPS container with `INFO` record tagged for Atari ST (platform `2`) and `TRCK` records
- **File Extensions**: `.ctr`
- **Format ID**: `atari-st-ctr`
- **Converts From**: None

CAPS CTRaw raw floppy captures validated across all CAPS record and DATA payload CRC-32 checksums. Filename structure,
encoder, release, revision, cylinder count, side count, track count, and disk number are parsed.

### Atari ST TOS firmware image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 48-byte TOS `OSHEADER` structure
- **File Extensions**: `.img`, `.rom`, `.tos`
- **Format ID**: `atari-st-tos`
- **Converts From**: None

Images between 16 KiB and 1 MiB starting with a 68000 short branch (`0x60xx`, excluding `0x601A`), a valid TOS version,
and a ROM base address of `0x00FC0000` (up to 224 KiB) or `0x00E00000` (or a 16 KiB TOS 0.00 boot ROM). Filename
structure, TOS version, base address, build date, country code, video standard, and EmuTOS flag are parsed.
