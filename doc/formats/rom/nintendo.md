# Nintendo ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one
section per plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
Filesystem file metadata includes FDS header fields and Nitro extent offsets where applicable.

## `nintendo_ds` plugin

### Nintendo DS decrypted cartridge dump in NDS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`
- **Format ID**: `nintendo-ds-decrypted`
- **Converts From**: `nintendo-ds-decrypted-rom-weaver-trimmed`, `nintendo-ds-decrypted-supercard`

Internal ROM header parsing requires the unit code to be 0x00 (NDS) or 0x02 (DSi-enhanced NDS), the encryption seed
select to be between 0x00 and 0x07, the reserved bytes at offset 0x15 to be zero, the Nintendo logo checksum to be
0xCF56, the header checksum to be correct, and the ARM9 and ARM7 binaries to be no larger than 0x3BFE00 bytes each. If a
DSi extended header is present, its title ID must mark the ROM as a cartridge rather than a digital title. ROMs must be
between 512 bytes and 512 MiB in size, and are expected to fit in the device capacity given by the header and to be no
smaller than the used ROM size given by the header. Filename structure, most header fields (including those of the DSi
extended header if present), and the NitroROM and embedded NitroARC filesystems are parsed.

A [trimmed ROM](../../user/cli/README.md#trimmed-roms) matches a DAT that lists its full dump, if that has the
size given by the device capacity in the header.

### Nintendo DS decrypted cartridge dump in NDS format trimmed by Rom Weaver

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header, and the footer of Rom Weaver
- **File Extensions**: `.nds`, `.srl`
- **Format ID**: `nintendo-ds-decrypted-rom-weaver-trimmed`
- **Converts From**: `nintendo-ds-decrypted`

A file that ends with a [footer of Rom Weaver](../../user/cli/README.md#trimmed-roms) and otherwise meets the requirements
of the [Nintendo DS decrypted cartridge dump in NDS format](#nintendo-ds-decrypted-cartridge-dump-in-nds-format).
The footer is not part of the ROM: the `trimmed` part holds the data before it, and the `data` part the full dump.

### Nintendo DS decrypted cartridge dump in NDS format with SuperCard header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`
- **Format ID**: `nintendo-ds-decrypted-supercard`
- **Converts From**: None

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four
bytes to be 0x2E, 0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the
SuperCard header, the ROM is matched and parsed in the same way as for Nintendo DS cartridge dumps without it, with all
size requirements increased by 512 bytes.

### Nintendo DSi decrypted cartridge dump in NDS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`, `.ndsi`, `.dsi`
- **Format ID**: `nintendo-dsi-decrypted`
- **Converts From**: `nintendo-dsi-decrypted-rom-weaver-trimmed`, `nintendo-dsi-decrypted-supercard`

Internal ROM header parsing has the same requirements as for Nintendo DS cartridge dumps, except that the unit code must
be 0x03 (DSi exclusive), and the DSi extended header must be present, with a title ID that marks the ROM as a DSi
cartridge. ROMs must be between 4 kiB and 512 MiB in size, and are expected to fit in the device capacity given by the
header and to be no smaller than the used ROM sizes given by the header. Filename structure, most header fields, and the
NitroROM and embedded NitroARC filesystems are parsed.

A [trimmed ROM](../../user/cli/README.md#trimmed-roms) matches a DAT that lists its full dump, if that has the
size given by the device capacity in the header.

### Nintendo DSi decrypted cartridge dump in NDS format trimmed by Rom Weaver

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header, and the footer of Rom Weaver
- **File Extensions**: `.nds`, `.srl`, `.ndsi`, `.dsi`
- **Format ID**: `nintendo-dsi-decrypted-rom-weaver-trimmed`
- **Converts From**: `nintendo-dsi-decrypted`

A file that ends with a [footer of Rom Weaver](../../user/cli/README.md#trimmed-roms) and otherwise meets the requirements
of the [Nintendo DSi decrypted cartridge dump in NDS format](#nintendo-dsi-decrypted-cartridge-dump-in-nds-format).
The footer is not part of the ROM: the `trimmed` part holds the data before it, and the `data` part the full dump.

### Nintendo DSi decrypted cartridge dump in NDS format with SuperCard header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`, `.ndsi`, `.dsi`
- **Format ID**: `nintendo-dsi-decrypted-supercard`
- **Converts From**: None

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four
bytes to be 0x2E, 0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the
SuperCard header, the ROM is matched and parsed in the same way as for Nintendo DSi cartridge dumps without it, with all
size requirements increased by 512 bytes.

### Nintendo DSi decrypted digital title in NDS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`, `.dsi`
- **Format ID**: `nintendo-dsi-digital-decrypted`
- **Converts From**: `nintendo-dsi-digital-decrypted-supercard`

Covers decrypted DSiWare and DSi system titles. Internal ROM header parsing has the same requirements as for Nintendo
DSi cartridge dumps, except that any unit code is accepted, and the title ID file type must not mark the ROM as a
cartridge. ROMs must be between 4 kiB and 512 MiB in size. Filename structure, most header fields, and the NitroROM and
embedded NitroARC filesystems are parsed.

### Nintendo DSi decrypted digital title in NDS format with SuperCard header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo DS NitroARC (NARC)](../filesystem.md#nintendo-ds-nitroarc-narc),
  [Nintendo DS NitroROM](../filesystem.md#nintendo-ds-nitrorom)
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`, `.dsi`
- **Format ID**: `nintendo-dsi-digital-decrypted-supercard`
- **Converts From**: None

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four
bytes to be 0x2E, 0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the
SuperCard header, the ROM is matched and parsed in the same way as for Nintendo DSi digital titles without it, with all
size requirements increased by 512 bytes.

### Nintendo DSi digital distribution archive in TAD format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Decrypted content requires the matching [DSi common key](../../user/CONFIG.md#dsi-common-key).
  Title metadata is available without the key.
- **Supported Filesystems**: [Nintendo Wii/DS WAD and TAD title contents](../filesystem.md#nintendo-wiids-wad-and-tad-title-contents)
- **Verified Against Real Dumps**: No
- **Detection**: Installable archive header and matching DSi title IDs in the ticket and title metadata
- **File Extensions**: `.tad`
- **Format ID**: `nintendo-dsi-tad`
- **Converts From**: None

Parses the title ID, version, and content table, including content IDs, indices, sizes, and SHA-1 digests. The read-only
`fs0` filesystem exposes one decrypted `.app` file per content record, named by its eight-digit hexadecimal ID.
This format covers installable TAD packages. Console-bound DSiWare SD card exports use a separate format.

See the [TAD Delivery Tool parser](https://github.com/rvtr/TDT/blob/master/arm9/src/tad.c) and
[libTWLPy TAD implementation](https://github.com/NinjaCheetah/libTWLPy/blob/main/src/libTWLPy/tad.py).

## `nintendo_fds` plugin

### Nintendo Famicom Disk System disk image in plain QD format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Famicom Disk System](../filesystem.md#nintendo-famicom-disk-system)
- **Verified Against Real Dumps**: No
- **Detection**: Internal disk information block
- **File Extensions**: `.qd`
- **Format ID**: `nintendo-fds-qd`
- **Converts From**: `nintendo-fds`, `nintendo-fds-fwnes`, `nintendo-fds-qd-tnes`

Images must be a whole number of 65,536-byte sides. The disk information block of the first side is parsed, and the
files of every side, including hidden files, are exposed. Block CRCs are checked and the number of bad CRCs is reported.

### Nintendo Famicom Disk System disk image in QD format encapsulated in TNES

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Famicom Disk System](../filesystem.md#nintendo-famicom-disk-system)
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.qd`
- **Format ID**: `nintendo-fds-qd-tnes`
- **Converts From**: None

Images must have a TNES header for mapper 100 followed by an 8 KiB BIOS and whole 65,536-byte QD sides. The TNES header
and the sides are parsed as for plain QD images.

### Nintendo Famicom Disk System disk image in FDS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Famicom Disk System](../filesystem.md#nintendo-famicom-disk-system)
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal disk information block
- **File Extensions**: `.fds`
- **Format ID**: `nintendo-fds`
- **Converts From**: `nintendo-fds-fwnes`, `nintendo-fds-qd`, `nintendo-fds-qd-tnes`

Images consist of whole 65,500-byte sides without block CRCs. The first side starts at offset zero. Its disk information
block is parsed, and the files of every side, including hidden files, are exposed.

### Nintendo Famicom Disk System disk image in FDS format with fwNES header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Famicom Disk System](../filesystem.md#nintendo-famicom-disk-system)
- **Verified Against Real Dumps**: No
- **Detection**: fwNES header and internal disk information block
- **File Extensions**: `.fds`
- **Format ID**: `nintendo-fds-fwnes`
- **Converts From**: `nintendo-fds`, `nintendo-fds-qd`, `nintendo-fds-qd-tnes`

A 16-byte fwNES header precedes one or more whole 65,500-byte FDS sides. The header signature and first disk information
block identify the image. The declared side count is exposed alongside the standard FDS disk metadata and files. The
image also matches DATs that list the disk sides without the header, as `DERIVED`.

## `nintendo_gameboy` plugin

### Nintendo GameBoy cartridge dump (CGB unsupported)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gb`, `.sgb`
- **Format ID**: `nintendo-gameboy-cgb-unsupported`
- **Converts From**: `nintendo-gameboy-gbx`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct. Differentiated
from other GameBoy / GameBoy Color ROMs by the value of the CGB flag in the header not indicating that the game only
supports GameBoy Color hardware or supports enhancements on a GameBoy Color. ROMs must be between 32 kiB and 8 MiB in
size. Filename structure and all internal header fields are parsed.

### Nintendo GameBoy cartridge dump (CGB supported)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gb`, `.gbc`, `.sgb`
- **Format ID**: `nintendo-gameboy-cgb-supported`
- **Converts From**: `nintendo-gameboy-gbx`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct. Differentiated
from other GameBoy / GameBoy Color ROMs by the value of the CGB flag in the header indicating that the game supports
enhancements on a GameBoy Color. ROMs must be between 32 kiB and 8 MiB in size. Filename structure and all internal
header fields are parsed.

### Nintendo GameBoy Color cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gbc`
- **Format ID**: `nintendo-gameboy-color`
- **Converts From**: `nintendo-gameboy-gbx`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct, and the CGB flag
to mark the ROM as only supporting GameBoy Color hardware. ROMs must be between 32 kiB and 8 MiB in size. Filename
structure and all internal header fields are parsed.

### Nintendo Game Boy / Color cartridge dump in GBX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Footer signature, version, and length
- **File Extensions**: `.gb`, `.gbc`, `.gbx`
- **Format ID**: `nintendo-gameboy-gbx`
- **Converts From**: None

A 64-byte GBX version 1 footer follows the cartridge data and ends with the `GBX!` signature. The footer declares the
exact payload length, mapper, RAM size, battery, rumble and timer flags, and mapper-specific data. Detection relies on
the footer and works with nonstandard internal cartridge headers.

[GBX v1.0 specification](https://hhug.me/gbx/1.0).

### Nintendo Game Boy sound rip in GBS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header signature
- **File Extensions**: `.gbs`
- **Format ID**: `nintendo-gameboy-gbs`
- **Converts From**: None

The version 1 header provides track information, title, artist, copyright, entry points, and timer settings.

[gbsplay format reference](https://github.com/mmitch/gbsplay/blob/master/gbsformat.txt).

## `nintendo_gamecube` plugin

GameCube disc images expose the filesystem from the disc’s file table as `fs0`.

### Nintendo GameCube Game Disc image in CISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ciso`
- **Format ID**: `nintendo-gamecube-ciso`
- **Converts From**: None

Reads CISO images, which store the used blocks of the disc after a `CISO` header holding a map of the used blocks;
unused blocks read as zeroes. CISO images do not record the size of the disc, so the data is that of a full GameCube
Game Disc. The disc is validated and parsed as for the ISO format.

### Nintendo GameCube Game Disc image in GCZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.gcz`
- **Format ID**: `nintendo-gamecube-gcz`
- **Converts From**: None

Reads Dolphin's GCZ images, which store the disc in zlib-compressed blocks. The Adler-32 checksum of each block is
checked as it is read. The disc is validated and parsed as for the ISO format.

### Nintendo GameCube Game Disc image in ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `nintendo-gamecube-iso`
- **Converts From**: `nintendo-gamecube-ciso`, `nintendo-gamecube-gcz`, `nintendo-gamecube-isz`,
  `nintendo-gamecube-nkit-gcz`, `nintendo-gamecube-nkit-iso`, `nintendo-gamecube-rvz`, `nintendo-gamecube-tgc`,
  `nintendo-gamecube-wia`

The image must hold the data of the whole disc as a sequence of 2048-byte sectors. Detection requires the GameCube magic
word in the disc header, and that the image contains the disc header, BI2, apploader, and every segment of the boot DOL.
The disc header, BI2 region code, and apploader build date are parsed.

### Nintendo GameCube Game Disc image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported.
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Format ID**: `nintendo-gamecube-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Nintendo GameCube Game Disc image in NKit GCZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: No
- **Detection**: GCZ wrapper, decoded NKit v1 header, and platform disc structure
- **File Extensions**: `.nkit.gcz`
- **Format ID**: `nintendo-gamecube-nkit-gcz`

NKit v1 compacts disc gaps and relocates files. The reader expands the gaps and restores file offsets.
The NKit image is stored in a Dolphin GCZ wrapper.

[NKit v1 format specification](https://wiki.gbatemp.net/wiki/NKit/NKitFormat)

### Nintendo GameCube Game Disc image in NKit ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: No
- **Detection**: NKit v1 header and platform disc structure
- **File Extensions**: `.nkit.iso`
- **Format ID**: `nintendo-gamecube-nkit-iso`

NKit v1 compacts disc gaps and relocates files. The reader expands the gaps and restores file offsets.

[NKit v1 format specification](https://wiki.gbatemp.net/wiki/NKit/NKitFormat)

### Nintendo GameCube Game Disc image in RVZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.rvz`
- **Format ID**: `nintendo-gamecube-rvz`
- **Converts From**: `nintendo-gamecube-ciso`, `nintendo-gamecube-gcz`, `nintendo-gamecube-iso`,
  `nintendo-gamecube-isz`, `nintendo-gamecube-nkit-gcz`, `nintendo-gamecube-nkit-iso`, `nintendo-gamecube-tgc`,
  `nintendo-gamecube-wia`

Reads RVZ-compressed GameCube disc images using the same disc structure validation and header/apploader/DOL parsing as
the ISO format.

### Nintendo GameCube Game Disc image in TGC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: No
- **Detection**: TGC header and embedded GameCube disc structure
- **File Extensions**: `.tgc`
- **Format ID**: `nintendo-gamecube-tgc`

The TGC header maps an embedded GameCube disc image. FRIT adjusts the boot DOL and filesystem
offsets to expose the embedded disc as an ISO stream.

[Dolphin TGC reader](https://github.com/dolphin-emu/dolphin/blob/432b41f93cc77cc261a11fd182c74c21cfbcd149/Source/Core/DiscIO/TGCBlob.cpp)

### Nintendo GameCube Game Disc image in WIA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo GameCube FST](../filesystem.md#nintendo-gamecube-fst)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.wia`
- **Format ID**: `nintendo-gamecube-wia`
- **Converts From**: None

Reads WIA images compressed with any of the methods WIA supports (none, PURGE, bzip2, LZMA, or LZMA2), checking the
SHA-1 hashes of the WIA headers and of PURGE-compressed data. The disc is validated and parsed as for the ISO format.

### Nintendo GameCube / Wii executable in DOL format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: 256-byte big-endian DOL header with valid section offsets, RAM load addresses, and entry point
- **File Extensions**: `.dol`
- **Format ID**: `nintendo-gamecube-dol`
- **Converts From**: None

Parses the 256-byte DOL header, reporting the entry point, BSS address and size, and non-empty section count.

## `nintendo_gba` plugin

### Nintendo GameBoy Advance cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gba`, `.agb`
- **Format ID**: `nintendo-gameboy-advance`
- **Converts From**: `nintendo-gameboy-advance-rom-weaver-trimmed`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct, as well as
requiring that byte 0xb2 within the header has the exact value 0x96 (this is required by the platform’s boot ROM). ROMs
must be between 1 kiB and 64 MiB in size. Filename structure and all internal header fields are parsed.

A [trimmed ROM](../../user/cli/README.md#trimmed-roms) matches a DAT that lists its full dump, whose size
can be any power of two from 64 kiB to 64 MiB.

### Nintendo GameBoy Advance cartridge dump trimmed by Rom Weaver

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header, and the footer of Rom Weaver
- **File Extensions**: `.gba`, `.agb`
- **Format ID**: `nintendo-gameboy-advance-rom-weaver-trimmed`
- **Converts From**: `nintendo-gameboy-advance`

A file that ends with a [footer of Rom Weaver](../../user/cli/README.md#trimmed-roms) and otherwise meets the requirements
of the [Nintendo GameBoy Advance cartridge dump](#nintendo-gameboy-advance-cartridge-dump).
The footer is not part of the ROM: the `trimmed` part holds the data before it, and the `data` part the full dump.

### Nintendo Game Boy Advance sound rip in GSF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and section bounds
- **File Extensions**: `.gsf`, `.gsflib`, `.minigsf`
- **Format ID**: `nintendo-gameboy-advance-gsf`
- **Converts From**: None

Uses Portable Sound Format version byte 0x22. Section sizes and the compressed program CRC are reported. Tags
up to 1 MiB are parsed. Program data remains compressed and library references are reported as tags.

## `nintendo_n3ds` plugin

Recognized filesystems are exposed read-only as `fs0`, `fs1`, and so on, in NCSD partition order, with ExeFS
before RomFS within each partition. ExeFS files are read as stored. FRIT does not verify the RomFS IVFC hashes.

### Nintendo 3DS cartridge dump in CCI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH partitions is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH partition.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: Yes
- **Detection**: NCSD and executable NCCH headers
- **File Extensions**: `.cci`, `.3ds`
- **Format ID**: `nintendo-3ds-cci`
- **Converts From**: `nintendo-3ds-cci-rom-weaver-trimmed`, `nintendo-3ds-zcci`,
  `nintendo-3ds-zcci-rom-weaver-trimmed`

The [NCSD cartridge header](https://www.3dbrew.org/wiki/NCSD) identifies the image and gives the media unit size and
partition extents. The image can be trimmed or padded and contain encrypted or decrypted NCCH partitions. The
`data` part contains the complete cartridge image as stored.

A [trimmed ROM](../../user/cli/README.md#trimmed-roms) matches a DAT that lists its full dump, if that has the
size given by the NCSD header.

### Nintendo 3DS cartridge dump in CCI format trimmed by Rom Weaver

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH partitions is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH partition.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: NCSD and executable NCCH headers, and the footer of Rom Weaver
- **File Extensions**: `.cci`, `.3ds`
- **Format ID**: `nintendo-3ds-cci-rom-weaver-trimmed`
- **Converts From**: `nintendo-3ds-cci`, `nintendo-3ds-zcci`,
  `nintendo-3ds-zcci-rom-weaver-trimmed`

A file that ends with a [footer of Rom Weaver](../../user/cli/README.md#trimmed-roms) and otherwise meets the requirements
of the [Nintendo 3DS cartridge dump in CCI format](#nintendo-3ds-cartridge-dump-in-cci-format).
The footer is not part of the ROM: the `trimmed` part holds the data before it, and the `data` part the full dump.

### Nintendo 3DS cartridge dump in ZCCI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH partitions is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH partition.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: Yes
- **Detection**: Z3DS version 1 header declaring NCSD, seek table, and decoded cartridge headers
- **File Extensions**: `.zcci`, `.z3ds`
- **Format ID**: `nintendo-3ds-zcci`
- **Converts From**: `nintendo-3ds-cci`, `nintendo-3ds-cci-rom-weaver-trimmed`,
  `nintendo-3ds-zcci-rom-weaver-trimmed`

[Azahar's Z3DS wrapper](https://github.com/azahar-emu/azahar/pull/1208) contains a seekable Zstandard stream. The
`data` part exposes the complete decoded cartridge image. Optional wrapper metadata and seek-table checksums are
skipped. Zstandard validates checksums embedded in compressed frames.

A trimmed image in the wrapper matches in the same way as a trimmed CCI file.

### Nintendo 3DS cartridge dump in ZCCI format trimmed by Rom Weaver

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH partitions is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH partition.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Z3DS version 1 header declaring NCSD, seek table, and decoded cartridge headers, and the footer of Rom Weaver
- **File Extensions**: `.zcci`, `.z3ds`
- **Format ID**: `nintendo-3ds-zcci-rom-weaver-trimmed`
- **Converts From**: `nintendo-3ds-cci`, `nintendo-3ds-cci-rom-weaver-trimmed`,
  `nintendo-3ds-zcci`

A file that ends with a [footer of Rom Weaver](../../user/cli/README.md#trimmed-roms) and otherwise meets the requirements
of the [Nintendo 3DS cartridge dump in ZCCI format](#nintendo-3ds-cartridge-dump-in-zcci-format).
The footer is not part of the ROM: the `trimmed` part holds the data before it, and the `data` part the full dump.
The footer is at the end of the uncompressed data, and the `uncompressed` part holds all of this data, including the footer.

### Nintendo 3DS executable content in CXI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH images is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH image.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: NCCH header at offset `0x100` with the executable flag set
- **File Extensions**: `.cxi`, `.app`
- **Format ID**: `nintendo-3ds-cxi`
- **Converts From**: `nintendo-3ds-zcxi`

A standalone executable [NCCH](https://www.3dbrew.org/wiki/NCCH) container. The `data` part contains the complete NCCH
image. Unencrypted images expose their ExeFS and RomFS filesystems as `fs0`, `fs1`, and so on.

### Nintendo 3DS executable content in ZCXI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH images is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH image.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Z3DS version 1 header declaring NCCH, seek table, and decoded NCCH header
- **File Extensions**: `.zcxi`
- **Format ID**: `nintendo-3ds-zcxi`
- **Converts From**: `nintendo-3ds-cxi`

[Azahar's Z3DS wrapper](https://github.com/azahar-emu/azahar/pull/1208) around a standalone executable NCCH (CXI)
image. The `data` part exposes the complete decoded CXI image.

### Nintendo 3DS homebrew executable in 3DSX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires an extended header with a RomFS section.
- **Supported Filesystems**: [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: `3DSX` header signature, header/relocation sizes, segment sizes, and optional extended header
- **File Extensions**: `.3dsx`
- **Format ID**: `nintendo-3ds-3dsx`
- **Converts From**: `nintendo-3ds-z3dsx`

A relocatable [3DSX](https://www.3dbrew.org/wiki/3DSX_Format) homebrew executable. The `data` part contains the
complete executable. When an extended header is present, optional SMDH metadata is exposed as `smdh` and an embedded
RomFS image is exposed as `fs0`.

### Nintendo 3DS homebrew executable in Z3DSX format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Filesystem access requires an extended header with a RomFS section.
- **Supported Filesystems**: [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Z3DS version 1 header declaring 3DSX, seek table, and decoded 3DSX header
- **File Extensions**: `.z3dsx`
- **Format ID**: `nintendo-3ds-z3dsx`
- **Converts From**: `nintendo-3ds-3dsx`

[Azahar's Z3DS wrapper](https://github.com/azahar-emu/azahar/pull/1208) around a 3DSX homebrew executable. The `data`
part exposes the complete decoded 3DSX file.

### Nintendo 3DS distribution archive in CIA format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted CIA content is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires unencrypted NCCH content.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Version 0 CIA header of size `0x2020` with valid 64-byte aligned section extents
- **File Extensions**: `.cia`
- **Format ID**: `nintendo-3ds-cia`
- **Converts From**: `nintendo-3ds-zcia`

A [CTR Importable Archive (CIA)](https://www.3dbrew.org/wiki/CIA). The unencrypted archive sections are exposed as
`header`, `cert`, `ticket`, `tmd`, `content`, and optional `meta`. Decryption of encrypted content is a task for a
future version; when `content` is an unencrypted NCCH, its filesystems are exposed as `fs0`, `fs1`, and so on.

### Nintendo 3DS distribution archive in ZCIA format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted CIA content is not supported and is planned for a future version;
  unencrypted sections are read directly, and filesystem access requires unencrypted NCCH content.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Z3DS version 1 header declaring CIA, seek table, and decoded CIA header
- **File Extensions**: `.zcia`
- **Format ID**: `nintendo-3ds-zcia`
- **Converts From**: `nintendo-3ds-cia`

[Azahar's Z3DS wrapper](https://github.com/azahar-emu/azahar/pull/1208) around a CIA distribution archive. The `data`
part exposes the complete decoded CIA archive. Decryption of encrypted content is planned for a future version.

### Nintendo 3DS application bundle in BCCI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH partitions and CIA content is not supported and is planned for a future
  version; unencrypted sections are read directly, and filesystem access requires an unencrypted NCCH partition in the
  primary CCI image.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Uncompressed TAR archive containing one valid CCI/ZCCI image and zero or more CIA/ZCIA members
- **File Extensions**: `.bcci`
- **Format ID**: `nintendo-3ds-bcci`

An [Azahar application bundle](https://github.com/azahar-emu/azahar/pull/2369) stored as an uncompressed TAR archive
containing one runnable CCI or ZCCI image (exposed as `data`, decoded if Z3DS-wrapped) and optional CIA or ZCIA
members (exposed as `cia0`, `cia1`, and so on).

### Nintendo 3DS application bundle in BCXI format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Decryption of encrypted NCCH images and CIA content is not supported and is planned for a future
  version; unencrypted sections are read directly, and filesystem access requires an unencrypted primary CXI image.
- **Supported Filesystems**: [Nintendo 3DS ExeFS](../filesystem.md#nintendo-3ds-exefs), [Nintendo 3DS RomFS](../filesystem.md#nintendo-3ds-romfs)
- **Verified Against Real Dumps**: No
- **Detection**: Uncompressed TAR archive containing one valid CXI/ZCXI image and zero or more CIA/ZCIA members
- **File Extensions**: `.bcxi`
- **Format ID**: `nintendo-3ds-bcxi`

An [Azahar application bundle](https://github.com/azahar-emu/azahar/pull/2369) stored as an uncompressed TAR archive
containing one runnable CXI or ZCXI image (exposed as `data`, decoded if Z3DS-wrapped) and optional CIA or ZCIA
members (exposed as `cia0`, `cia1`, and so on).

## `nintendo_n64` plugin

### Nintendo 64 cartridge dump in Big Endian format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.z64`, `.n64`
- **Format ID**: `nintendo-64-native`
- **Converts From**: `nintendo-64-byte-swapped`, `nintendo-64-little-endian`

Internal ROM header parsing requires the high byte of the first 32-bit word of the header to be 0x80, requires most
header fields to have recognized values, and requires the media type to not indicate that the ROM is a 64DD disk image.
An IPL3 checksum that is invalid for the indicated type of CIC chip only reduces the match to a partial one. ROMs must
be an exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename structure and most header fields are
parsed.

### Nintendo 64 cartridge dump in Little Endian format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.n64`
- **Format ID**: `nintendo-64-little-endian`
- **Converts From**: `nintendo-64-byte-swapped`, `nintendo-64-native`

Internal header parsing requires the first 32-bit word to have the exact value 0x40123780, requires most header fields
to have recognized values, and requires the media type to not indicate that the ROM is a 64DD disk image. An IPL3
checksum that is invalid for the indicated type of CIC chip only reduces the match to a partial one. ROMs must be an
exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename structure and most header fields are parsed.

### Nintendo 64 cartridge dump in Byte Swapped format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.v64`, `.n64`
- **Format ID**: `nintendo-64-byte-swapped`
- **Converts From**: `nintendo-64-little-endian`, `nintendo-64-native`

Internal header parsing requires the first 32-bit word to have the exact value 0x37804012, requires most header fields
to have recognized values, and requires the media type to not indicate that the ROM is a 64DD disk image. An IPL3
checksum that is invalid for the indicated type of CIC chip only reduces the match to a partial one. ROMs must be an
exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename structure and most header fields are parsed.

### Nintendo 64 64DD disk image

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Images detected only by a legacy cartridge-style header expose no filesystems.
- **Supported Filesystems**: [Nintendo MultiFileSystem (MFS)](../filesystem.md#nintendo-multifilesystem-mfs)
- **Verified Against Real Dumps**: No
- **Detection**: Disk system data and image size, or a legacy cartridge-style header
- **File Extensions**: `.d64`, `.ndd`
- **Format ID**: `nintendo-64-64dd`
- **Converts From**: None

SDK (logical block order), MAME (physical track order), and compact D64 images can expose read-only Nintendo
MultiFileSystem (MFS) volumes. Each formatted area appears as an `fsN` part, with the ROM area first when both are
present. The filesystem exposes nested directories, Shift JIS names, file types, and recorded creation timestamps.
Files flagged as encoded expose their stored bytes and carry an `encoded` metadata flag. See the
[Nintendo MFS specification](https://jrra.zone/n64/doc/64dd/mfs/64dd-fs10.PDF).

Legacy images identified through a cartridge-style header must be between 1 MiB and 64 MiB and aligned to four bytes.
The header must indicate 64DD media. The raw and patched image data are available through the usual ROM parts.

## `nintendo_nes` plugin

### Nintendo Entertainment System / Family Computer raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-raw`
- **Converts From**: `nintendo-entertainment-system-ines`, `nintendo-entertainment-system-nes2.0`,
  `nintendo-entertainment-system-tnes`, `nintendo-entertainment-system-unif`

Heuristics detect dumps whose PRG ROM has a size of a power of two of at least 16 KiB, that the reset vector points at a
valid initial instruction within the last 32 kiB of the PRG ROM, and that the PRG ROM code access the PPU registers.
ROMs must be between 1 kiB and 1 MiB in size. Only filename structure is parsed.

### Nintendo Entertainment System / Family Computer raw cartridge dump with iNES emulator header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: iNES emulator header
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-ines`
- **Converts From**: `nintendo-entertainment-system-tnes`, `nintendo-entertainment-system-unif`

iNES header detection requires the iNES magic number to be present at the correct location. Files must be between 1 KiB
and 1 MiB in size, plus the 16-byte header. Filename structure and most iNES header fields are parsed. NES 2.0 header
matching takes precedence over iNES header matching.

### Nintendo Entertainment System / Family Computer raw cartridge dump with NES 2.0 emulator header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: NES 2.0 emulator header
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-nes2.0`
- **Converts From**: `nintendo-entertainment-system-tnes`, `nintendo-entertainment-system-unif`

NES 2.0 header detection requires the iNES magic number to be present at the correct location. Files must be between 1
KiB and 1 MiB in size, plus the 16-byte header. Filename structure and most NES 2.0 header fields are parsed. NES 2.0
header matching takes precedence over iNES header matching.

### Nintendo Entertainment System / Family Computer cartridge dump in TNES format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: TNES emulator header
- **File Extensions**: `.nes`, `.tnes`
- **Format ID**: `nintendo-entertainment-system-tnes`
- **Converts From**: `nintendo-entertainment-system-raw`

TNES header detection requires the TNES magic number to be present at the start of the file. ROMs must be between 1
kiB + 16 bytes and 1 MiB + 16 bytes in size. Filename structure and all TNES header fields are parsed.

### Nintendo Entertainment System / Family Computer cartridge dump in UNIF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: UNIF header and chunk structure
- **File Extensions**: `.nes`, `.unf`, `.unif`
- **Format ID**: `nintendo-entertainment-system-unif`
- **Converts From**: None

UNIF detection requires the UNIF magic number to be present at the start of the file, the chunk structure to be intact,
a board identifier (`MAPR` chunk) to be present, and at least one PRG ROM chunk to be present. ROMs must be at least 32
bytes plus one chunk header and one byte of chunk data in size. Filename structure and all UNIF chunk data are parsed,
and CRC mismatches and duplicate ROM banks are reported as validation errors.

### NES / Famicom sound rip in NSF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header signature
- **File Extensions**: `.nsf`
- **Format ID**: `nintendo-entertainment-system-nsf`
- **Converts From**: None

Versions 1 and 2 expose track information, text fields, playback addresses and timing, region and expansion
audio flags, banks, and program size. Version 2 metadata after the program is left in the original file.

[NESdev NSF specification](https://www.nesdev.org/wiki/NSF) and [NSF2 specification](https://www.nesdev.org/wiki/NSF2).

### NES / Famicom sound rip in NSFe format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and chunk structure
- **File Extensions**: `.nsfe`
- **Format ID**: `nintendo-entertainment-system-nsfe`
- **Converts From**: None

Requires INFO before DATA and a terminating NEND chunk. FRIT reports track counts, entry points, region and
expansion audio flags, program size, and text from auth and tlbl chunks up to 1 MiB each.

[NESdev NSFe specification](https://www.nesdev.org/wiki/NSFe).

## `nintendo_pokemon_mini` plugin

### Nintendo Pokémon Mini cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.mini`, `.min`
- **Format ID**: `nintendo-pokemon-mini`
- **Converts From**: None

Internal header detection requires the MN, NINTENDO, and 2P magic numbers to show up in the right locations. ROMs must
be between 8656 bytes and 2 MiB in size. Filename structure and most header fields are parsed.

## `nintendo_satellaview` plugin

### Nintendo Satellaview raw memory pack dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal downloaded-content header
- **File Extensions**: `.bs`, `.smc`, `.swc`, `.sfc`
- **Format ID**: `nintendo-satellaview-raw`
- **Converts From**: `nintendo-satellaview-swc`

Blank packs and packs without a recognizable content header are not identified. Only the first valid header is parsed;
embedded downloads are not enumerated. Accepts 32 KiB to 4 MiB in 8 KiB increments. Detection checks the header at
0xFFB0 or 0x7FB0, the map mode and its location, the 0x33 or 0xFF marker, the execution type, and the broadcast date
(including unset or erased dates). Shift-JIS title, maker code, program type, allocation flags, raw boot limits, date,
speed, map mode, execution type, raw version, and stored checksum words are parsed. Unset and erased dates are reported
as unspecified; damaged titles use replacement characters. Checksum words are reported without validation. Data and
bytecode packs do not require valid CPU exception vectors.

### Nintendo Satellaview memory pack dump with SWC copier header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal downloaded-content header and SWC copier header
- **File Extensions**: `.bs`, `.smc`, `.swc`, `.sfc`
- **Format ID**: `nintendo-satellaview-swc`
- **Converts From**: None

Uses the raw format's detection and parsing rules with offsets and size constraints increased by 512 bytes.
The SWC header's magic bytes and reserved padding must match the SNES copier-header layout; its fields are also parsed.

## `nintendo_snes` plugin

### Super Nintendo Entertainment System / Super Famicom cartridge dump with Game Doctor SF copier header

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Single-file linear LoROM and HiROM dumps and standard interleaved HiROM and ExHiROM dumps are supported.
  Split disks and other bank layouts are unsupported.
- **Verified Against Real Dumps**: No
- **Detection**: Game Doctor SF copier signature and internal ROM header
- **File Extensions**: `.gd3`, `.gd7`, `.mgd`
- **Format ID**: `super-nintendo-entertainment-system-gdsf`
- **Converts From**: None

The 512-byte header contains the copier ID and SRAM size code. The internal cartridge header is parsed in cartridge
bank order. Mirroring and padding already present in the dump are preserved.

[Game Doctor header layout](https://wiki.superfamicom.org/game-doctor),
[uCON64 SNES bank ordering](https://raw.githubusercontent.com/mistydemeo/ucon64/master/src/console/snes.c)

### Super Nintendo Entertainment System / Super Famicom cartridge in BML game folder format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: The directory must contain an explicit manifest and a program ROM with a recognizable SNES cartridge
  header. Manifest-defined custom filenames are unsupported.
- **Verified Against Real Dumps**: No
- **Detection**: BML manifest and sibling program ROM with an internal cartridge header
- **File Extensions**: Manifest `.bml`, cartridge sections and firmware `.rom`, optional MSU-1 audio `.pcm`
- **Format ID**: `super-nintendo-entertainment-system-bml`
- **Converts From**: None

Select the game directory, its `manifest.bml`, an archive with a single such manifest, or the manifest's path inside
an archive. FRIT locates `program.rom` in the same directory and includes optional `data.rom`, `expansion.rom`,
coprocessor `*.program.rom` and `*.data.rom`, `msu1.rom`, and `track-*.pcm` siblings. The manifest's game name,
label, region, revision, and board are reported where present.

[higan game folders](https://higan.readthedocs.io/en/v106/concepts/game-folders/),
[bsnes manifests](https://bsnes.readthedocs.io/en/latest/how-to/manifest/)

### Super Nintendo Entertainment System / Super Famicom raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.sfc`, `.smc`, `.swc`, `.fig`
- **Format ID**: `super-nintendo-entertainment-system-raw`
- **Converts From**: `super-nintendo-entertainment-system-gdsf`, `super-nintendo-entertainment-system-swc`

Internal header detection requires the map mode in the header to match the location of the header within the file,
requires the reset vector to point to a location between 0x8000 and 0xFFFE, requires the file size to be at least half
of the ROM size field in the header and no more than 511 bytes larger than it, or else the match is reported as a size
mismatch, and requires the specified ROM and RAM sizes to be no larger than 16 MiB each. ROMs must be between 32 kiB and
16 MiB in size. Filename structure and most header fields are parsed.

### Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header and SWC/SMC copier header.
- **File Extensions**: `.sfc`, `.smc`, `.swc`, `.fig`
- **Format ID**: `super-nintendo-entertainment-system-swc`
- **Converts From**: None

Copier header detection requires all padding bytes and magic numbers to be correct; the ROM size it reports is not
checked. Internal header detection requires the map mode in the header to match the location of the header within the
file, requires the reset vector to point to a location between 0x8000 and 0xFFFE, requires the file size minus the
copier header to be at least half of the ROM size field in the header and no more than 511 bytes larger than it, or else
the match is reported as a size mismatch, and requires the specified ROM and RAM sizes to be no larger than 16 MiB each.
ROMs must be exactly 512 bytes larger than an exact multiple of 8 kiB between 32 kiB and 16 MiB in size. Filename
structure and most header fields are parsed.

### Super NES sound rip in SNSF format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header and section bounds
- **File Extensions**: `.minisnsf`, `.snsf`, `.snsflib`
- **Format ID**: `super-nintendo-entertainment-system-snsf`
- **Converts From**: None

Uses Portable Sound Format version byte 0x23. Section sizes and the compressed program CRC are reported. Tags
up to 1 MiB are parsed. Program data remains compressed and library references are reported as tags.

### Super NES sound rip in SPC format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Header signature and size
- **File Extensions**: `.spc`
- **Format ID**: `super-nintendo-entertainment-system-spc`
- **Converts From**: None

Identifies version 0.30 SPC700 snapshots. FRIT reports CPU registers and the title, game, dumper, and comment
fields shared by the text and binary ID666 layouts. Optional extended metadata remains in the original file.

[SPC format reference](https://github.com/bazz1tv/snestracker/blob/master/doc/SPC_FILE_FORMAT/SPCFormat.txt).

## `nintendo_virtual_boy` plugin

### Nintendo Virtual Boy cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.vb`
- **Format ID**: `nintendo-virtual-boy`
- **Converts From**: None

Header detection requires the reserved bytes of the header, which is found 544 bytes before the end of the ROM, to be
zero, and requires its maker and game codes to consist of printable ASCII characters. ROMs must be no more than 16 MiB
in size, and are expected to be a power of two in size. Filename structure and all internal header fields are parsed.

## `nintendo_wii` plugin

### Nintendo Wii digital distribution archive in WAD format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: The common key selected by the ticket is required to decrypt content: `wii_common_key`,
  `wii_korean_common_key`, or `vwii_common_key` in the `nintendo_wii` plugin configuration for ticket key indices 0, 1,
  and 2 ([details](../../user/CONFIG.md#wii-common-key)). Without it, title metadata, the footer, and banner data can
  still be read, but `fs0` and the decrypted content are unavailable.
- **Supported Filesystems**: [Nintendo Wii/DS WAD and TAD title contents](../filesystem.md#nintendo-wiids-wad-and-tad-title-contents)
- **Verified Against Real Dumps**: Yes
- **Detection**: Installable WAD structure and signed title metadata layout
- **File Extensions**: `.wad`
- **Format ID**: `nintendo-wii-wad`
- **Converts From**: None

Exposes title metadata, including content IDs, indices, types, sizes, and SHA-1 digests. A declared footer is available
as raw bytes. Channel banners can include localized titles. Recognized 64-byte build records expose the build label,
version, and available timestamp and builder. With the common key selected by the ticket, `fs0` provides one decrypted
file per content, named with its eight-digit hexadecimal ID and `.app`.

### Nintendo Wii Optical Disk image in CISO format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: A configured [Wii Common Key](../../user/CONFIG.md#wii-common-key) (`wii_common_key` in the
  `nintendo_wii` plugin configuration) is required to decrypt the encrypted partitions of the disc. Without it, the
  unencrypted disc header and raw disc data remain readable. Partition filesystems (`fsX` parts) require the key
  when the disc header enables encryption.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ciso`
- **Format ID**: `nintendo-wii-ciso`
- **Converts From**: None

Reads CISO images, which store the used blocks of the disc after a `CISO` header holding a map of the used blocks;
unused blocks read as zeroes. CISO images do not record the size of the disc, so the data is that of the smallest
single-layer or dual-layer disc holding every stored block. The disc is validated, and its partitions are decrypted with
the configured Wii Common Key, as for the ISO format.

### Nintendo Wii Optical Disk image in GCZ format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: A configured [Wii Common Key](../../user/CONFIG.md#wii-common-key) (`wii_common_key` in the
  `nintendo_wii` plugin configuration) is required to decrypt the encrypted partitions of the disc. Without it, the
  unencrypted disc header and raw disc data remain readable. Partition filesystems (`fsX` parts) require the key
  when the disc header enables encryption.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.gcz`
- **Format ID**: `nintendo-wii-gcz`
- **Converts From**: None

Reads Dolphin's GCZ images, which store the disc in zlib-compressed blocks. The Adler-32 checksum of each block is
checked as it is read. The disc is validated, and its partitions are decrypted with the configured Wii Common Key, as
for the ISO format.

### Nintendo Wii Optical Disk image in ISO format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: A configured [Wii Common Key](../../user/CONFIG.md#wii-common-key) (`wii_common_key` in the
  `nintendo_wii` plugin configuration) is required to decrypt the encrypted partitions of the disc. Without it, the
  unencrypted disc header and raw disc data remain readable. Partition filesystems (`fsX` parts) require the key
  when the disc header enables encryption.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `nintendo-wii-iso`
- **Converts From**: `nintendo-wii-ciso`, `nintendo-wii-gcz`, `nintendo-wii-isz`, `nintendo-wii-nfs`,
  `nintendo-wii-nkit-gcz`, `nintendo-wii-nkit-iso`, `nintendo-wii-rvz`, `nintendo-wii-wbfs`, `nintendo-wii-wia`

Validation inspects only the unencrypted portions of the disc (Wii magic word, partition table at `0x40000`, and region
setting at `0x4E000`). With a [configured Wii Common Key](../../user/CONFIG.md#wii-common-key), encrypted partitions are
decrypted on the fly to expose their filesystems (`fsX` parts). Existing ROM objects retain their partition access when
the configured key changes; reopen the ROM to apply it. Partitions of discs whose header disables encryption, or hashing
and encryption, are read without the key. RetroAchievements hashing of Wii disc images covers partitions as they are
stored on the disc, so it does not need the key. Across Wii disc image formats, the four-character game code is exposed as
a serial only when it consists of ASCII letters and digits.

### Nintendo Wii Optical Disk image in ISZ format

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: ISZ encryption is unsupported. Wii partition access has the same key requirements as ISO.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Format ID**: `nintendo-wii-isz`
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)
- **Verified Against Real Dumps**: No
- **Detection**: Header and decoded disc structure

UltraISO ISZ wraps the disc image in indexed chunks with zlib, bzip2, stored, or all-zero data.
The decoded image uses the corresponding ISO disc format’s platform checks and metadata.

Open the first segment, either `name.isz`, `name.part01.isz`, or `name.part001.isz`.
FRIT finds the numbered companion files in the same directory or archive.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

### Nintendo Wii Optical Disk image in NFS format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.nfs` image segments and the required `.bin` title key.
- **File Naming**: Number the segments consecutively as `content/hif_NNNNNN.nfs`, starting at `000000`. Place the key
  at `code/htk.bin` under the same parent directory as `content`.
- **ROM Selection**: Supply `content/hif_000000.nfs`. An archive path also works when the archive contains exactly one
  such first segment. FRIT locates the remaining segments and key.
- **Format ID**: `nintendo-wii-nfs`
- **Converts From**: None

FRIT reads NFS images of Wii titles released for the Wii U and exposes their files as `file01` and onwards.
NFS images do not record the
size of the disc, so the data is that of the smallest single-layer or dual-layer disc holding every stored block. NFS
images store the Wii partitions unencrypted, so partition filesystems (`fsX` parts) can be read without the Wii Common
Key. The data differs from that of an ISO image of the same disc.

### Nintendo Wii Optical Disk image in NKit GCZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: GCZ wrapper, decoded NKit v1 header, and platform disc structure
- **File Extensions**: `.nkit.gcz`
- **Format ID**: `nintendo-wii-nkit-gcz`

NKit v1 compacts disc gaps and stores Wii partitions without encryption or sector hashes. FRIT expands the
gaps and exposes the partition filesystems. With the configured Wii common key (`wii_common_key`), conversion can rebuild
sector hashes and encryption for partitions using key index 0. Otherwise, conversion produces an unencrypted disc image.

If the source removed the update partition, the output omits that partition and cannot reproduce the
original disc byte for byte.
The NKit image is stored in a Dolphin GCZ wrapper.

[NKit v1 format specification](https://wiki.gbatemp.net/wiki/NKit/NKitFormat)

### Nintendo Wii Optical Disk image in NKit ISO format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: NKit v1 header and platform disc structure
- **File Extensions**: `.nkit.iso`
- **Format ID**: `nintendo-wii-nkit-iso`

NKit v1 compacts disc gaps and stores Wii partitions without encryption or sector hashes. FRIT expands the
gaps and exposes the partition filesystems. With the configured Wii common key (`wii_common_key`), conversion can rebuild
sector hashes and encryption for partitions using key index 0. Otherwise, conversion produces an unencrypted disc image.

If the source removed the update partition, the output omits that partition and cannot reproduce the
original disc byte for byte.

[NKit v1 format specification](https://wiki.gbatemp.net/wiki/NKit/NKitFormat)

### Nintendo Wii Optical Disk image in RVZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Conditional
- **Conditions**: Partitions stored without being decrypted, as in images converted without a configured Wii Common Key,
  need a configured [Wii Common Key](../../user/CONFIG.md#wii-common-key) (`wii_common_key` in the `nintendo_wii` plugin configuration).
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.rvz`
- **Format ID**: `nintendo-wii-rvz`
- **Converts From**: `nintendo-wii-ciso`, `nintendo-wii-gcz`, `nintendo-wii-iso`, `nintendo-wii-isz`,
  `nintendo-wii-nfs`, `nintendo-wii-nkit-gcz`, `nintendo-wii-nkit-iso`, `nintendo-wii-wbfs`, `nintendo-wii-wia`

Reads RVZ-compressed Wii Optical Disc images, validating the unencrypted disc header, partition table, and region
setting, and exposing partition filesystems (`fsX` parts) from the decrypted partition data stored in the RVZ image.
Partitions stored encrypted are decrypted with the configured `wii_common_key`.

### Nintendo Wii Optical Disk image in WBFS format

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: A configured [Wii Common Key](../../user/CONFIG.md#wii-common-key) (`wii_common_key` in the
  `nintendo_wii` plugin configuration) is required to decrypt the encrypted partitions of the disc. Without it, the
  unencrypted disc header and raw disc data remain readable. Partition filesystems (`fsX` parts) require the key
  when the disc header enables encryption.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.wbfs`, `.wbf1`, `.wbf2`, `.wbf3`, `.wbf4`, `.wbf5`, `.wbf6`, `.wbf7`, `.wbf8`, `.wbf9`
- **Format ID**: `nintendo-wii-wbfs`
- **Converts From**: None

Reads WBFS images holding a single disc. Images may be split into up to ten files: the `.wbfs` file, which holds the
WBFS header, and files with the same name and the extensions `.wbf1` through `.wbf9`, which are found in order until one
is missing. Files found after a missing one, or that lie entirely beyond the end of the image given by the WBFS header,
are ignored with a warning. An image opened from a later file is read from its `.wbfs` file, with a warning. If the
files hold less data than the WBFS header gives, the image is read with a warning, and WBFS sectors not held entirely by
the files are unavailable. WBFS images do not record the size of the disc, so the data is that of the smallest
single-layer or dual-layer disc holding every stored sector. The disc is validated, and its partitions are decrypted
with the configured Wii Common Key, as for the ISO format.

### Nintendo Wii Optical Disk image in WIA format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Partitions stored without being decrypted are not exposed as filesystems.
- **Supported Filesystems**: [Nintendo Wii FST](../filesystem.md#nintendo-wii-fst)
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.wia`
- **Format ID**: `nintendo-wii-wia`
- **Converts From**: None

Reads WIA images compressed with any of the methods WIA supports (none, PURGE, bzip2, LZMA, or LZMA2), checking the
SHA-1 hashes of the WIA headers and of PURGE-compressed data. The disc is validated as for the ISO format, and partition
filesystems (`fsX` parts) use the decrypted partition data stored in the image and can be read without the Wii Common
Key.
