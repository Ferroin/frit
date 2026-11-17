# Nintendo ROM Formats

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
Filesystem file metadata includes FDS header fields and Nitro extent offsets where applicable.

## Nintendo 3DS decrypted cartridge dump in 3DS/CCI format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.3ds`, `.cci`

## Nintendo 3DS decrypted cartridge dump in ZCCI format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.zcci`

## Nintendo 3DS encrypted distribution archive in CIA format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cia`

Basic identification only, Frit _WILL NOT_ implement support for decrypting encrypted 3DS ROMs.

## Nintendo 3DS encrypted cartridge dump

- **Supported**: No
- **Support Planned**: No
- **File Extensions**: Various

Frit _WILL NOT_ implement support for decrypting encrypted 3DS ROMs.

## Nintendo 64 cartridge dump in Big Endian format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.z64`, `.n64`
- **Format ID**: `nintendo-64-native`

Internal ROM header parsing requires the high byte of the first 32-bit word of the header to be 0x80, requires most header fields to have
recognized values, requires the IPL3 checksum to be valid for the indicated type of CIC chip for the cartridge, and requires the media type
to not indicate that the ROM is a 64DD disk image. ROMs must be an exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename
structure and most header fields are parsed.

## Nintendo 64 cartridge dump in Little Endian format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.n64`
- **Format ID**: `nintendo-64-little-endian`

Internal header parsing requires the first 32-bit word to have the exact value 0x40123780, requires most header fields to have recognized
values, requires the IPL3 checksum to be valid for the indicated type of CIC chip for the cartridge, and requires the media type to not
indicate that the ROM is a 64DD disk image. ROMs must be an exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename structure
and most header fields are parsed.

## Nintendo 64 cartridge dump in Byte Swapped format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.v64`, `.n64`
- **Format ID**: `nintendo-64-byte-swapped`

Internal header parsing requires the first 32-bit word to have the exact value 0x37804012, requires most header fields to have recognized
values, requires the IPL3 checksum to be valid for the indicated type of CIC chip for the cartridge, and requires the media type to not
indicate that the ROM is a 64DD disk image. ROMs must be an exact multiple of four bytes between 1 MiB and 240 MiB in size. Filename structure
and most header fields are parsed.

## Nintendo 64 64DD disk image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.ndd`
- **Format ID**: `nintendo-64-64dd`

Internal ROM header parsing requires the high byte of the first 32-bit word of the header to be 0x80, requires most header fields to have
recognized values, requires the IPL3 checksum to be valid for the indicated type of CIC chip for the cartridge, and requires the media type to
indicate that the ROM is a 64DD disk image. ROMs must be an exact multiple of four bytes between 1 MiB and 64 MiB in size. Filename structure
and most header fields are parsed.

## Nintendo DS decrypted cartridge dump in NDS format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`
- **Format ID**: `nintendo-ds-decrypted`

Internal ROM header parsing requires the unit code to be 0x00 (NDS) or 0x02 (DSi-enhanced NDS), the encryption seed select to be between 0x00
and 0x07, the reserved bytes at offset 0x15 to be zero, the Nintendo logo checksum to be 0xCF56, the header checksum to be correct, and the
ARM9 and ARM7 binaries to be no larger than 0x3BFE00 bytes each. If a DSi extended header is present, its title ID must mark the ROM as a
cartridge rather than a digital title. ROMs must be between 512 bytes and 512 MiB in size, and are expected to fit in the device capacity
given by the header and to be no smaller than the used ROM size given by the header. Filename structure, most header fields (including
those of the DSi extended header if present), and the NitroROM and embedded NitroARC filesystems are parsed.

## Nintendo DS decrypted cartridge dump in NDS format with SuperCard header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`
- **Format ID**: `nintendo-ds-decrypted-supercard`

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four bytes to be 0x2E,
0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the SuperCard header, the ROM is matched and
parsed in the same way as for Nintendo DS cartridge dumps without it, with all size requirements increased by 512 bytes.

## Nintendo DSi decrypted cartridge dump in NDS format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`, `.ndsi`, `.dsi`
- **Format ID**: `nintendo-dsi-decrypted`

Internal ROM header parsing has the same requirements as for Nintendo DS cartridge dumps, except that the unit code must be 0x03 (DSi
exclusive), and the DSi extended header must be present, with a title ID that marks the ROM as a DSi cartridge. ROMs must be between 4 kiB
and 512 MiB in size, and are expected to fit in the device capacity given by the header and to be no smaller than the used ROM sizes given
by the header. Filename structure, most header fields, and the NitroROM and embedded NitroARC filesystems are parsed.

## Nintendo DSi decrypted cartridge dump in NDS format with SuperCard header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`, `.ndsi`, `.dsi`
- **Format ID**: `nintendo-dsi-decrypted-supercard`

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four bytes to be 0x2E,
0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the SuperCard header, the ROM is matched and
parsed in the same way as for Nintendo DSi cartridge dumps without it, with all size requirements increased by 512 bytes.

## Nintendo DSi decrypted digital title in NDS format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.nds`, `.srl`, `.dsi`
- **Format ID**: `nintendo-dsi-digital-decrypted`

Covers decrypted DSiWare and DSi system titles. Internal ROM header parsing has the same requirements as for Nintendo DSi cartridge dumps,
except that any unit code is accepted, and the title ID file type must not mark the ROM as a cartridge. ROMs must be between 4 kiB and
512 MiB in size. Filename structure, most header fields, and the NitroROM and embedded NitroARC filesystems are parsed.

## Nintendo DSi decrypted digital title in NDS format with SuperCard header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header and SuperCard header
- **File Extensions**: `.nds`, `.srl`, `.dsi`
- **Format ID**: `nintendo-dsi-digital-decrypted-supercard`

The SuperCard header is a 512-byte header added by the SuperCard flash cartridge. Its detection requires the first four bytes to be 0x2E,
0x00, 0x00, 0xEA and the four bytes at offset 0xB0 to be 0x44, 0x46, 0x96, 0x00. Following the SuperCard header, the ROM is matched and
parsed in the same way as for Nintendo DSi digital titles without it, with all size requirements increased by 512 bytes.

## Nintendo DSi digital distribution archive in TAD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tad`

## Nintendo Entertainment System / Family Computer raw cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-raw`

Heuristics detect dumps whose PRG ROM has a size of a power of two of at least 16 KiB, that the reset vector points at a valid initial
instruction within the last 32 kiB of the PRG ROM, and that the PRG ROM code access the PPU registers. ROMs must be between 1 kiB and 1 MiB
in size. Only filename structure is parsed.

## Nintendo Entertainment System / Family Computer raw cartridge dump with iNES emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: iNES emulator header
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-ines`

iNES header detection requires the iNES magic number to be present at the correct location. ROMs must be between 1 kiB and 1 MiB in size. Filename
structure and most iNES header fields are parsed. NES 2.0 header matching takes precedence over iNES header matching.

## Nintendo Entertainment System / Family Computer raw cartridge dump with NES 2.0 emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: NES 2.0 emulator header
- **File Extensions**: `.nes`
- **Format ID**: `nintendo-entertainment-system-nes2.0`

NES 2.0 header detection requires the iNES magic number to be present at the correct location. ROMs must be between 1 kiB and 1 MiB in
size. Filename structure and most NES 2.0 header fields are parsed. NES 2.0 header matching takes precedence over iNES header matching.

## Nintendo Entertainment System / Family Computer cartridge dump in TNES format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: TNES emulator header
- **File Extensions**: `.nes`, `.tnes`
- **Format ID**: `nintendo-entertainment-system-tnes`

TNES header detection requires the TNES magic number to be present at the start of the file. ROMs must be between 1 kiB + 16 bytes and
1 MiB + 16 bytes in size. Filename structure and all TNES header fields are parsed.

## Nintendo Entertainment System / Family Computer cartridge dump in UNIF format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: UNIF header and chunk structure
- **File Extensions**: `.nes`, `.unf`, `.unif`
- **Format ID**: `nintendo-entertainment-system-unif`

UNIF detection requires the UNIF magic number to be present at the start of the file, the chunk structure to be intact, a board identifier
(`MAPR` chunk) to be present, and at least one PRG ROM chunk to be present. ROMs must be at least 32 bytes plus one chunk header and one byte
of chunk data in size. Filename structure and all UNIF chunk data are parsed, and CRC mismatches and duplicate ROM banks are reported as
validation errors.

## Nintendo Famicom Disk System disk image in plain QD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal disk information block
- **File Extensions**: `.qd`
- **Format ID**: `nintendo-fds-qd`

Images must be a whole number of 65,536-byte sides. The disk information block of the first side is parsed, and the files of every side,
including hidden files, are exposed. Block CRCs are checked and the number of bad CRCs is reported.

## Nintendo Famicom Disk System disk image in QD format encapsulated in TNES

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.qd`
- **Format ID**: `nintendo-fds-qd-tnes`

Images must have a TNES header for mapper 100 followed by an 8 KiB BIOS and whole 65,536-byte QD sides. The TNES header and the sides are parsed
as for plain QD images.

## Nintendo Famicom Disk System disk image in FDS format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal disk information block
- **File Extensions**: `.fds`
- **Format ID**: `nintendo-fds`

The fwNES header is optional. Sides are 65,500 bytes without block CRCs. The disk information block of the first side is parsed, and the files of
every side, including hidden files, are exposed.

## Nintendo GameBoy cartridge dump (CGB unsupported)

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gb`, `.sgb`
- **Format ID**: `nintendo-gameboy-cgb-unsupported`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct. Differentiated from other GameBoy /
GameBoy Color ROMs by the value of the CGB flag in the header not indicating that the game only supports GameBoy Color hardware or supports
enhancements on a GameBoy Color. ROMs must be between 32 kiB and 8 MiB in size. Filename structure and all internal header fields are parsed.

## Nintendo GameBoy cartridge dump (CGB supported)

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gb`, `.sgb`
- **Format ID**: `nintendo-gameboy-cgb-supported`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct. Differentiated from other GameBoy /
GameBoy Color ROMs by the value of the CGB flag in the header indicating that the game supports enhancements on a GameBoy Color. ROMs must
be between 32 kiB and 8 MiB in size. Filename structure and all internal header fields are parsed.

## Nintendo GameBoy Color cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gbc`
- **Format ID**: `nintendo-gameboy-color`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct, and the CGB flag to mark the ROM as
only supporting GameBoy Color hardware. ROMs must be between 32 kiB and 8 MiB in size. Filename structure and all internal header fields
are parsed.

## Nintendo GameBoy Advance cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.gba`, `.agb`
- **Format ID**: `nintendo-gameboy-advance`

Internal ROM header parsing requires the embedded Nintendo logo and the header checksum to be correct, as well as requiring that byte
0xb2 within the header has the exact value 0x96 (this is required by the platform’s boot ROM). ROMs must be between 1 kiB and 64 MiB in
size. Filename structure and all internal header fields are parsed.

## Nintendo GameCube Game Disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `nintendo-gamecube-iso`

The image must hold the data of the whole disc as a sequence of 2048-byte sectors. Detection requires the GameCube magic word in the disc
header, and that the image contains the disc header, BI2, apploader, and every segment of the boot DOL. The disc header, BI2 region code,
and apploader build date are parsed.

## Nintendo GameCube Game Disc image in RVZ format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.rvz`
- **Format ID**: `nintendo-gamecube-rvz`

Reads RVZ-compressed GameCube disc images using the same disc structure validation and header/apploader/DOL parsing as the ISO format.

## Nintendo Pokémon Mini cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.mini`, `.min`
- **Format ID**: `nintendo-pokemon-mini`

Internal header detection requires the MN, NINTENDO, and 2P magic numbers to show up in the right locations. ROMs must be between 8655 bytes
and 2 MiB in size. Filename structure and most header fields are parsed.

## Nintendo Satellaview raw memory pack dump

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal downloaded-content header
- **File Extensions**: `.bs`, `.smc`, `.swc`, `.sfc`
- **Format ID**: `nintendo-satellaview-raw`

Blank packs and packs without a recognizable content header are not identified. Only the first valid header is parsed; embedded
downloads are not enumerated. Accepts 32 KiB to 4 MiB in 8 KiB increments. Detection checks the header at 0xFFB0 or 0x7FB0, the map mode and its
location,
the 0x33 or 0xFF marker, the execution type, and the broadcast date (including unset or erased dates).
Shift-JIS title, maker code, program type, allocation flags, raw boot limits, date, speed, map mode, execution type, raw version,
and stored checksum words are parsed. Unset and erased dates are reported as unspecified; damaged titles use replacement characters.
Checksum words are reported without validation. Data and bytecode packs do not require valid CPU exception vectors.

## Nintendo Satellaview memory pack dump with SWC copier header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal downloaded-content header and SWC copier header
- **File Extensions**: `.bs`, `.smc`, `.swc`, `.sfc`
- **Format ID**: `nintendo-satellaview-swc`

Uses the raw format's detection and parsing rules with offsets and size constraints increased by 512 bytes.
The SWC header's magic bytes and reserved padding must match the SNES copier-header layout; its fields are also parsed.

## Nintendo Virtual Boy cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.vb`
- **Format ID**: `nintendo-virtual-boy`

Header detection requires the reserved bytes of the header, which is found 544 bytes before the end of the ROM, to be zero, and requires
its maker and game codes to consist of printable ASCII characters. ROMs must be no more than 16 MiB in size, and are expected to be a
power of two in size. Filename structure and all internal header fields are parsed.

## Nintendo Wii Optical Disk image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `nintendo-wii-iso`

Validation inspects only the unencrypted portions of the disc (Wii magic word, partition table at `0x40000`, and region setting at `0x4E000`).
If a Wii Common Key is provided via `frit.core.formats.nintendo.wii.set_wii_common_key()`, encrypted partitions are decrypted on the fly to expose
their filesystems (`fsX` parts) and compute the RetroAchievements hash; otherwise the RetroAchievements hash reports `Requires Encryption Key`.

## Nintendo Wii Optical Disk image in RVZ format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.rvz`
- **Format ID**: `nintendo-wii-rvz`

Reads RVZ-compressed Wii Optical Disc images, validating the unencrypted disc header, partition table, and region setting, and exposing
partition filesystems (`fsX` parts) and RetroAchievements hashing from the decrypted partition data stored in the RVZ image.

## Nintendo Wii digital distribution archive in WAD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.wad`

## Nintendo Wii U disc image in WUD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.wud`

This is a raw, uncompressed 1:1 sector-by-sector image of an encrypted Wii U optical disc.

## Nintendo Wii U disc image in WUX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.wux`

This is a compressed image of an encrypted Wii U optical disc, omitting unused sectors.

## Nintendo Wii U game archive in WUA format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.wua`

This is a ZArchive-compressed container combining decrypted Wii U base game, update, and DLC contents into a single file.

## Nintendo Wii U homebrew bundle in WUHB format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.wuhb`

This is a Wii U Homebrew Bundle packaging a homebrew executable with its metadata and assets into a single file.

## Super Nintendo Entertainment System / Super Famicom raw cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.sfc`, `.smc`, `.swc`, `.fig`
- **Format ID**: `super-nintendo-entertainment-system-raw`

Internal header detection requires the map mode in the header to match the location of the header within the file, requires the reset vector
to point to a location between 0x8000 and 0xFFFE, requires the ROM size field in the header to be greater than or equal to the actual file
size, and requires the specified ROM and RAM sizes to be no larger than 16 MiB each. ROMs must be between 32 kiB and 16 MiB in size. Filename
structure and most header fields are parsed.

## Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header and SWC/SMC copier header.
- **File Extensions**: `.sfc`, `.smc`, `.swc`, `.fig`
- **Format ID**: `super-nintendo-entertainment-system-swc`

Copier header detection requires the reported ROM size to be correct, and requires all padding bytes and magic numbers to be correct. Internal
header detection requires the map mode in the header to match the location of the header within the file, requires the reset vector to point
to a location between 0x8000 and 0xFFFE, requires the ROM size field in the header to be greater than or equal to the actual file size minus
the copier header, and requires the specified ROM and RAM sizes to be no larger than 16 MiB each. ROMs must be exactly 512 bytes larger than
an exact multiple of 8 kiB between 32 kiB and 16 MiB in size. Filename structure and most header fields are parsed.
