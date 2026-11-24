# Unsupported formats

These formats are recognized as formats FRIT could handle, but are not currently supported. Each entry notes whether
support is planned. `Documentation Required` indicates that the layout needs a usable format description.
`Actual ROMs Required` indicates that representative files are needed to establish or verify detection and parsing.
Entries may link to documentation of the format and list freely licensed sample files in it, each with its license.
Formats are grouped by kind and platform.

## ROM formats

### 3DO Interactive Multiplayer

#### 3DO Interactive Multiplayer disc image with cooked 2048-byte sectors

- **Support Planned**: Yes
- **File Extensions**: `.iso`, `.bin`

A contiguous stream of 2048-byte Mode 1 user-data sectors. The Opera volume record starts at byte zero with
`01 5A 5A 5A 5A 5A 01` and records the volume label, logical block geometry, and root-directory locations.

[Opera standalone disc reader](https://github.com/libretro/opera-libretro/blob/e01f1dc83e325596b2d09e7f286b0219459433e6/retro_cdimage.c#L677),
[rcheevos cooked ISO and BIN test fixtures](https://github.com/RetroAchievements/rcheevos/blob/094616b0eb2c29140ffc9732d32c2b49ac9d7f8b/test/hash/hash_data.c#L121)

### Acorn BBC Micro / Master / Electron

#### Acorn BBC Micro / Master sideways ROM dump

- **Support Planned**: Yes
- **File Extensions**: `.rom`, `.bin`

Language and service ROMs (up to 16 KiB) carry a type byte at offset `0x06`, a copyright offset at offset `0x07` pointing
to a `\0(C)` string, a binary version byte at offset `0x08`, and a null-terminated title starting at offset `0x09`.

[BeebWiki Paged ROM documentation](https://beebwiki.mdfs.net/Sideways_ROM)

#### Acorn BBC Micro / Master single-sided DFS disk image in SSD format

- **Support Planned**: Yes
- **File Extensions**: `.ssd`

Headerless 256-byte sector images (10 sectors per track); the DFS catalogue in sectors 0 and 1 provides the 12-character
disc title, cycle number, file count, boot option, and total sector count used for heuristic detection.

[BeebWiki Acorn DFS disc format](https://beebwiki.mdfs.net/Acorn_DFS_disc_format), [MDFS DFS filesystem
structure](https://mdfs.net/Docs/Comp/Disk/Format/DFS)

Freely licensed samples: [beeb_memory_tester.ssd](https://raw.githubusercontent.com/tom-seddon/beeb_memory_tester/master/beeb_memory_tester.ssd)
(`GPL-3.0-only`, [license](https://github.com/tom-seddon/beeb_memory_tester/blob/master/COPYING))

#### Acorn BBC Micro / Master double-sided DFS disk image in DSD format

- **Support Planned**: Yes
- **File Extensions**: `.dsd`

Headerless track-interleaved double-sided DFS images (alternating 10-sector tracks for sides 0 and 1); each side carries
a DFS catalogue in its sectors 0 and 1 (side 1 catalogue starts at offset `0x0A00`).

[BeebWiki Acorn DFS disc format](https://beebwiki.mdfs.net/Acorn_DFS_disc_format), [MDFS DFS filesystem
structure](https://mdfs.net/Docs/Comp/Disk/Format/DFS)

#### Acorn BBC Micro / Master ADFS disk image in ADF / ADL / ADM format

- **Support Planned**: Yes
- **File Extensions**: `.adf`, `.adl`, `.adm`, `.ads`

Raw ADFS floppy images (160 KiB S, 320 KiB M, 640 KiB L) with a free space map in sectors 0 and 1 and an old-map root
directory carrying the `Hugo` signature at offset `0x201` and `0x5FA` (or `0x401` on 1024-byte sector large formats).

[MDFS Acorn 8-bit ADFS filesystem structure](https://mdfs.net/Docs/Comp/Disk/Format/ADFS)

#### Acorn BBC Micro / Master double-density disk image in SDD / DDD format

- **Support Planned**: Documentation Required
- **File Extensions**: `.sdd`, `.ddd`

Double-density DFS images (16 or 18 sectors per track) whose catalogue and partition extensions differ across Watford
DDFS, Opus DDOS, and Solidisk DDFS. Complete documentation of the Solidisk chained catalogue layout and representative
freely licensed dumps for all variants are still needed to distinguish and parse them reliably.

[BeebWiki Acorn DFS disc format](https://beebwiki.mdfs.net/Acorn_DFS_disc_format), [MDFS DFS filesystem
structure](https://mdfs.net/Docs/Comp/Disk/Format/DFS)

#### Acorn BBC Micro / Electron cassette image in UEF format

- **Support Planned**: Yes
- **File Extensions**: `.uef`

Chunk-based tape container starting with the 10-byte `UEF File!\0` signature and 2-byte version number, optionally
wrapped in GZip compression (`0x1F 0x8B`), with 2-byte chunk IDs and 4-byte lengths.

[MAME UEF cassette reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/uef_cas.cpp)

### Amstrad CPC

#### Amstrad CPC cassette image in CDT format

- **Support Planned**: Yes
- **File Extensions**: `.cdt`

Uses the TZX v1.20 block structure starting with the `ZXTape!\x1A` signature and 2-byte version number, distinguished
from ZX Spectrum TZX files by extension and CPC firmware tape block timings.

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

#### Amstrad CPC snapshot in SNA format

- **Support Planned**: Yes
- **File Extensions**: `.sna`

Starts with the 8-byte `MV - SNA` signature followed by a 256-byte header holding snapshot version, Z80 registers, Gate
Array, CRTC, PPI, PSG state, and RAM size (64 or 128 KiB), followed by RAM data.

[MAME Amstrad snapshot reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/amstrad/amstrad_m.cpp)

### Amstrad GX4000 / Plus

#### Amstrad GX4000 / Plus cartridge image in CPR format

- **Support Planned**: Yes
- **File Extensions**: `.cpr`

A RIFF container starting with `RIFF`, 4-byte size, and `AMS!` form type, followed by 16 KiB cartridge bank chunks
labeled `cb00`, `cb01`, and so on.

[MAME Amstrad Plus cartridge reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/amstrad/amstrad_m.cpp)

### Apple II

#### Apple II 13-sector DOS disk image in D13 format

- **Support Planned**: Yes
- **File Extensions**: `.d13`

A headerless Apple DOS 3.1/3.2 image with 35 tracks of thirteen 256-byte sectors (116,480 bytes) and a VTOC on track
17, sector 0, distinguishing it from standard 16-sector images.

[CiderPress II Apple DOS notes](https://ciderpress2.com/formatdoc/DOS-notes.html)

#### Apple II ProDOS hard disk image in HDV format

- **Support Planned**: Yes
- **File Extensions**: `.hdv`

A headerless hard disk volume stored as 512-byte blocks in ProDOS order, with the ProDOS volume directory header in
block 2.

[CiderPress II ProDOS notes](https://ciderpress2.com/formatdoc/ProDOS-notes.html)

#### Apple II universal disk image in 2IMG format

- **Support Planned**: Yes
- **File Extensions**: `.2mg`, `.2img`

Starts with the 64-byte `2IMG` header recording creator ID, format (DOS 3.3, ProDOS, or nibble), flags, DOS volume
number, block count, payload offset and size, and optional comment and creator data chunks.

[CiderPress II 2IMG notes](https://ciderpress2.com/formatdoc/TwoIMG-notes.html)

#### Mednafen Apple II configuration in MAI format

- **Support Planned**: Yes
- **File Extensions**: `.mai`

A plain-text descriptor starting with the `MEDNAFEN_SYSTEM_APPLE2` line that specifies the emulated model, RAM,
firmware, and floppy disk image sets.

[Mednafen Apple II documentation](https://mednafen.github.io/documentation/apple2.html)

### Apple Pippin

#### Apple Pippin disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin floppy disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.img`

Known dumps do not match the size of any raw Macintosh floppy disk image, so they are presumed to use a container such
as Disk Copy 4.2. Real dumps are needed to confirm the container format and establish Pippin-specific detection.

### Atari 5200

#### Atari 5200 cartridge image in CAR format

- **Support Planned**: Yes
- **File Extensions**: `.car`

Images start with a 16-byte header (`CART` signature, big-endian cartridge type using 5200-specific type IDs, and ROM
checksum) followed by the raw ROM data.

[Atari800 CART format documentation](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/DOC/cart.txt)

### Atari 8-bit computers

#### Atari 8-bit computer cartridge image in CAR format

- **Support Planned**: Yes
- **File Extensions**: `.car`

Images start with a 16-byte header (`CART` signature, big-endian cartridge type ID, and ROM checksum) followed by the
raw ROM data.

[Atari800 CART format documentation](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/DOC/cart.txt)

#### Atari 8-bit computer raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`, `.bin`

Headerless cartridge dumps whose bank-switching scheme can only be inferred from size and contents. Real dumps across
cartridge types are needed to establish and validate detection heuristics.

[Atari800 CART format documentation](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/DOC/cart.txt)

#### Atari 8-bit computer disk image in ATR format

- **Support Planned**: Yes
- **File Extensions**: `.atr`

Images start with a 16-byte header beginning with the little-endian `0x0296` signature, followed by image size in
paragraphs, sector size (128 or 256 bytes), and flags.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer disk image in XFD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.xfd`

Headerless raw sector images that can only be distinguished from other raw dumps by size and boot sector contents. Real
dumps are needed to validate detection heuristics.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer disk image in ATX format

- **Support Planned**: Yes
- **File Extensions**: `.atx`

VAPI disk images start with the `AT8X` signature and record per-track and per-sector timing, weak bits, and
copy-protection metadata.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer disk image in DCM format

- **Support Planned**: Yes
- **File Extensions**: `.dcm`

DiskComm compressed disk archives start with a `0xF9` or `0xFA` pass type byte followed by density flags and compressed
sector records.

[Atari800 DCM decompressor](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/compfile.c)

#### Atari 8-bit computer disk image in PRO format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.pro`

APE ProSystem images carry a 16-byte header followed by 12-byte sector headers and 128-byte sectors, including phantom
and duplicate sector records. Real `.pro` dumps are needed to verify detection and variant handling across APE versions.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer cassette image in CAS format

- **Support Planned**: Yes
- **File Extensions**: `.cas`

Chunk-based tape images starting with a `FUJI` header chunk (containing an optional UTF-8 description) followed by
`baud`, `data`, and A8CAS signal chunks.

[A8CAS CAS format specification](https://a8cas.sourceforge.net/format-cas.html)

#### Atari 8-bit computer executable in XEX format

- **Support Planned**: Yes
- **File Extensions**: `.xex`, `.com`, `.exe`

Binary load executables start with the `0xFFFF` header word followed by one or more load segments with 16-bit start and
end addresses and optional run/init vectors (`0x02E0` / `0x02E2`).

[Atari800 binary loader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/binload.c)

Freely licensed samples: [colors.xex](https://raw.githubusercontent.com/atari800/atari800/98cc2dc749867c9c7317a0271ba062a6c797f886/util/colors.xex)
(`GPL-2.0-or-later`, [license](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/COPYING)),
[colormix.xex](https://raw.githubusercontent.com/atari800/atari800/98cc2dc749867c9c7317a0271ba062a6c797f886/util/colormix.xex)
(`GPL-2.0-or-later`, [license](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/COPYING))

#### Atari 8-bit computer tokenized BASIC program

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bas`

Headerless Atari BASIC tokenized programs whose internal table pointers (LOMEM, VNTP, VVTP, STMTAB, STARP) are used for
heuristic identification. Representative `.bas` files are needed to validate detection heuristics.

### Atari Jaguar

#### Atari Jaguar ROM image in Alpine Board format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Headerless big-endian development ROM images mapped to `$802000` (rather than `$800000` for retail cartridges). Real
Alpine Board dumps are needed to establish detection heuristics distinguishing them from retail cartridge dumps.

#### Atari Jaguar executable in raw format

- **Support Planned**: No
- **File Extensions**: `.bin`

Some emulators claim support for raw Atari Jaguar executables. In practice, actual runtime support for these is almost
invariably full of holes and does not work for all such files. Because of this, combined with the general difficulty in
reliably identifying them and the fact that there appears to be no consistent structure between different files, FRIT
currently has no plans to support this format.

### Atari ST

#### Atari ST cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.rom`, `.stc`

Application and diagnostic cartridges up to 128 KiB start with the `0xABCDEF42` or `0xFA52235F` signature (`.stc` files
of size `0x20004` prepend a 4-byte dummy header).

[Hatari cartridge loader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/cart.c)

#### Atari ST disk image in ST format

- **Support Planned**: Yes
- **File Extensions**: `.st`

Headerless raw sector images stored in track-interleaved side order holding a FAT12 volume described by the boot sector
BIOS parameter block.

[Atari ST FD Software](https://info-coach.fr/atari/software/FD-Soft.php), [Hatari ST floppy
reader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/floppies/st.c)

#### Atari ST disk image in MSA format

- **Support Planned**: Yes
- **File Extensions**: `.msa`

Magic Shadow Archiver images start with a 10-byte big-endian header (`0x0E0F` signature, sectors per track, sides, start
and end track), followed by tracks optionally compressed with `0xE5` run-length encoding.

[Hatari MSA floppy reader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/floppies/msa.c)

#### Atari ST disk image in DIM format

- **Support Planned**: Yes
- **File Extensions**: `.dim`

FastCopy Pro images start with a 32-byte header beginning with the `0x4242` signature and recording disk geometry and
used sectors.

[Hatari DIM floppy reader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/floppies/dim.c)

#### Atari ST disk image in Pasti STX format

- **Support Planned**: Yes
- **File Extensions**: `.stx`

Images start with the `RSY\0` signature followed by per-track headers, sector records, timing tables, and fuzzy-bit
masks for copy-protected disks.

[Hatari STX floppy reader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/floppies/stx.c)

#### Atari ST disk image in IPF format

- **Support Planned**: Documentation Required
- **File Extensions**: `.ipf`, `.ctr`

The Software Preservation Society has not published a complete specification of the IPF and CTRaw formats, and no freely
licensed Atari ST IPF samples are available.

#### Atari ST / TT / Falcon hard disk image

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.hd`

Raw ACSI, SCSI, and IDE images hold an AHDI or ICD partition table in the root sector, or a standard MBR.

[Hatari hard disk emulation](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/hdc.c)

#### Atari ST TOS firmware image

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.rom`, `.tos`

Images start with a 68000 branch instruction (`0x60xx`) followed by the 16-bit TOS version, base address, date, and
country code, and are typically 192, 256, or 512 KiB in size.

[Hatari TOS loader](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/tos.c)

#### Atari ST executable in GEMDOS format

- **Support Planned**: Yes
- **File Extensions**: `.prg`, `.tos`, `.ttp`, `.app`

Executables start with a 28-byte header beginning with the `0x601A` signature followed by big-endian text, data, BSS, and
symbol table sizes and relocation flags.

[Hatari GEMDOS implementation](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/src/gemdos.c)

Freely licensed samples: [xbiostst.prg](https://raw.githubusercontent.com/hatari/hatari/96c722839fa4cf6dad87cb90d8b377deec28f0fa/tests/xbios/xbiostst.prg)
(`GPL-2.0-or-later`, [license](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/gpl.txt)),
[gmdostst.tos](https://raw.githubusercontent.com/hatari/hatari/96c722839fa4cf6dad87cb90d8b377deec28f0fa/tests/gemdos/gmdostst.tos)
(`GPL-2.0-or-later`, [license](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/gpl.txt))

### Bandai / Benesse Pocket Challenge V2

#### Bandai / Benesse Pocket Challenge V2 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.pc2`

Cartridge ROM dumps built on WonderSwan-derived hardware; real dumps are needed to establish header or content checks
that distinguish them from ordinary WonderSwan cartridges.

### Bandai Playdia

#### Bandai Playdia disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Mode 2 CD-ROM disc images catalogued by Redump; discs are identified by their ISO 9660 volume and Playdia-specific
boot data.

#### Bandai Playdia disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Mode 2 CD-ROM disc images stored in CHD format; discs are identified by their ISO 9660 volume and Playdia-specific
boot data.

#### Bandai Playdia disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

Mode 2 CD-ROM disc images described by a cdrdao TOC file; discs are identified by their ISO 9660 volume and
Playdia-specific boot data.

#### Bandai Playdia disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

Mode 2 CD-ROM disc images in CloneCD format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

#### Bandai Playdia disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

Mode 2 CD-ROM disc images in MDS/MDF format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

#### Bandai Playdia disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Mode 2 CD-ROM disc images in Nero NRG format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

### Commodore 128

#### Commodore 128 cartridge image in CRT format

- **Support Planned**: Yes
- **File Extensions**: `.crt`

VICE cartridge container starting with the 16-byte `C128 CARTRIDGE` signature (space-padded), 64-byte header recording
hardware type, version, and cartridge name, followed by `CHIP` bank packets.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 128 raw function ROM dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

Internal and external function ROMs carry the `CBM` module signature at offset `0x07`.

### Commodore 64

#### Commodore 64 cartridge image in CRT format

- **Support Planned**: Yes
- **File Extensions**: `.crt`

VICE cartridge container starting with the 16-byte `C64 CARTRIDGE` signature (space-padded), 64-byte header recording
hardware type, EXROM/GAME lines, and cartridge name, followed by `CHIP` bank packets.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 64 raw cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

Standard 8 KiB and 16 KiB cartridges carry the `CBM80` autostart signature at offset `0x04`.

### Commodore 64DTV

#### Commodore 64DTV flash ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Raw 2 MiB flash ROM images lack a standard container header. Real dumps are needed to establish detection heuristics.

### Commodore 8-bit computers

#### Commodore 1541 / 2031 / 3040 / 4040 disk image in D64 format

- **Support Planned**: Yes
- **File Extensions**: `.d64`

Headerless sector dump of a 35-track (174,848 bytes) or 40-track (196,608 bytes) single-sided 1541 disk, optionally
with trailing per-sector error bytes; the BAM and directory on track 18 provide the disk name, ID, and DOS version.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 1541 GCR disk image in G64 format

- **Support Planned**: Yes
- **File Extensions**: `.g64`

GCR-encoded track image starting with the `GCR-1541` signature, version byte, track count, maximum track size, and
offset tables for track and speed-zone data.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 1541 flux pulse disk image in P64 format

- **Support Planned**: Yes
- **File Extensions**: `.p64`

NRZI flux-pulse disk image starting with the `P64-1541` signature, version, flags, and chunked half-track pulse
records.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 1541 GCR disk image in NIB format

- **Support Planned**: Yes
- **File Extensions**: `.nib`

A 256-byte header starts with `MNIB-1541-RAW` and records the version, followed at offset `0x10` by pairs of
half-track numbers and density flags. Each pair describes one 8192-byte raw GCR track capture after the header.

[nibtools NIB reader and writer](https://github.com/OpenCBM/nibtools/blob/91344e0ee357780a90ad7fe3a0a0721a2e11f265/fileio.c#L430)

#### Commodore 1571 disk image in D71 format

- **Support Planned**: Yes
- **File Extensions**: `.d71`

Headerless 70-track double-sided 1571 sector dump (349,696 bytes, or 351,062 with error bytes); the BAM on track 18
(and side 2 BAM on track 53) provides the disk name, ID, and double-sided flag.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 1571 GCR disk image in G71 format

- **Support Planned**: Yes
- **File Extensions**: `.g71`

GCR-encoded double-sided 1571 track image starting with the `GCR-1571` signature, version byte, track count, maximum
track size, and track/speed-zone offset tables.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 1581 disk image in D81 format

- **Support Planned**: Yes
- **File Extensions**: `.d81`

Headerless 80-track, 40-sector-per-track 1581 disk image (819,200 bytes, or 822,400 with error bytes); track 40 holds
the header sector, BAM, and root directory.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 8050 disk image in D80 format

- **Support Planned**: Yes
- **File Extensions**: `.d80`

Headerless 77-track single-sided CBM 8050 disk image (533,248 bytes); track 39 holds the disk header and directory, and
tracks 38 hold the BAM.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore 8250 / SFD-1001 disk image in D82 format

- **Support Planned**: Yes
- **File Extensions**: `.d82`

Headerless 154-track double-sided CBM 8250 / SFD-1001 disk image (1,066,496 bytes) with the disk header and directory
on track 39 and BAM across tracks 38 and 39.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore CMD FD-2000 / FD-4000 disk image in D1M / D2M / D4M format

- **Support Planned**: Yes
- **File Extensions**: `.d1m`, `.d2m`, `.d4m`

Headerless sector images of CMD FD-2000/FD-4000 disks (819,200, 1,638,400, or 3,276,800 bytes) with a CMD partition
table in the final track.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore CMD HD hard disk image in DHD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dhd`

Raw SCSI hard disk images lack a fixed header; real images are needed to verify CMD HD partition and HD DOS detection
heuristics.

#### Commodore disk image in X64 format

- **Support Planned**: Yes
- **File Extensions**: `.x64`

Legacy VICE disk container starting with a 64-byte header (`0x43 0x15 0x41 0x64` signature, version, device type, track
count, and description) followed by raw sector data.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore cassette image in T64 format

- **Support Planned**: Yes
- **File Extensions**: `.t64`

Tape container starting with a 64-byte header (`C64 tape image file` or `C64S tape file` signature, version, directory
entry counts, and tape name) followed by 32-byte file records and PRG data.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore raw cassette image in TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Raw pulse-length tape image starting with a 20-byte header (`C64-TAPE-RAW` or `C16-TAPE-RAW` signature, version,
platform, video standard, and payload size) followed by pulse timing bytes.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore program file in PRG format

- **Support Planned**: Yes
- **File Extensions**: `.prg`

Raw Commodore binary consisting of a 2-byte little-endian load address (such as `$0801` for C64 BASIC) followed by
program data.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore PC64 file container in P00 / S00 / U00 / R00 format

- **Support Planned**: Yes
- **File Extensions**: `.p00`, `.s00`, `.u00`, `.r00`

PC64 encapsulated file starting with a 26-byte header (`C64File\0` signature, 16-byte PETSCII filename, and record
size) followed by the raw file payload.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

### Commodore Amiga

#### Commodore Amiga disk image in ADF format

- **Support Planned**: Yes
- **File Extensions**: `.adf`

Headerless 880 KiB (DD) or 1,760 KiB (HD) sector images; AmigaDOS volumes carry the `DOS\0`–`DOS\7` signature and boot
block checksum in the first 1,024 bytes.

[The ADF format FAQ](http://lclevy.free.fr/adflib/adf_info.html)

#### Commodore Amiga disk image in extended ADF format

- **Support Planned**: Yes
- **File Extensions**: `.adf`

Images start with the `UAE-1ADF` or `UAE--ADF` signature followed by track count, track headers, and raw MFM or
AmigaDOS track data.

[WinUAE floppy disk reader](https://github.com/tonioni/WinUAE/blob/ee784914c8d61bb503d137e358b22fcc4758a294/disk.cpp)

#### Commodore Amiga disk image in DMS format

- **Support Planned**: Yes
- **File Extensions**: `.dms`

DiskMasher archives start with the `DMS!` signature followed by a 52-byte header with a 16-bit header CRC, track range,
and packed track blocks.

[WinUAE DMS unpacker](https://github.com/tonioni/WinUAE/blob/ee784914c8d61bb503d137e358b22fcc4758a294/archivers/dms/pfile.cpp)

#### Commodore Amiga disk image in IPF format

- **Support Planned**: Documentation Required
- **File Extensions**: `.ipf`

The Software Preservation Society has not published a complete specification of the IPF format, and no freely licensed
Amiga IPF samples are available.

#### Commodore Amiga disk image in FDI format

- **Support Planned**: Yes
- **File Extensions**: `.fdi`

Disk2FDI images start with the `Formatted Disk Image file` signature followed by creator text, version, track count,
and track descriptors.

[WinUAE FDI reader](https://github.com/tonioni/WinUAE/blob/ee784914c8d61bb503d137e358b22fcc4758a294/fdi2raw.cpp)

#### Commodore Amiga flux disk image in SCP format

- **Support Planned**: Yes
- **File Extensions**: `.scp`

SuperCard Pro images start with the 3-byte `SCP` signature followed by version, disk type (`0x04` Amiga DD or `0x08`
Amiga HD), track range, flags, and track data header offset table.

[SuperCard Pro Image File Specification v2.5](https://www.cbmstuff.com/downloads/scp/scp_image_specs.txt)

#### Commodore Amiga hard disk image in HDF format

- **Support Planned**: Yes
- **File Extensions**: `.hdf`, `.hdz`

Images hold either a Rigid Disk Block, identified by the `RDSK` signature within the first 16 blocks, or a single
partition with an AmigaDOS boot block.

[The ADF format FAQ](http://lclevy.free.fr/adflib/adf_info.html)

#### Commodore Amiga WHDLoad package in LHA format

- **Support Planned**: Yes
- **File Extensions**: `.lha`

Packages are LHA archives holding a WHDLoad slave executable identified by the `WHDLOADS` signature at offset `0x04` of
its first hunk.

[WHDLoad documentation](https://whdload.de/docs/en/dump.html)

#### Commodore Amiga executable in hunk format

- **Support Planned**: Yes
- **File Extensions**: `.exe`

Executables start with the big-endian `0x000003F3` (`HUNK_HEADER`) signature followed by resident library names, hunk
table size, and typed code, data, BSS, and relocation hunks. Amiga executables usually have no file extension.

#### Commodore Amiga Kickstart firmware image

- **Support Planned**: Yes
- **File Extensions**: `.rom`

Images are 256 KiB or 512 KiB, start with `0x1111` or `0x1114`, and end with a 32-bit additive checksum that sums to
`0xFFFFFFFF`.

[WinUAE ROM manager](https://github.com/tonioni/WinUAE/blob/ee784914c8d61bb503d137e358b22fcc4758a294/rommgr.cpp)

#### Commodore Amiga encrypted Kickstart firmware image

- **Support Planned**: No
- **File Extensions**: `.rom`

Images start with the `AMIROMTYPE1` signature and can only be decrypted with a Cloanto key file that must not be
distributed with FRIT.

[WinUAE ROM manager](https://github.com/tonioni/WinUAE/blob/ee784914c8d61bb503d137e358b22fcc4758a294/rommgr.cpp)

### Commodore Amiga CD32

#### Commodore Amiga CD32 disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

### Commodore CBM-II

#### Commodore CBM-II cartridge image in CRT format

- **Support Planned**: Yes
- **File Extensions**: `.crt`

VICE cartridge container starting with the 16-byte `CBM2 CARTRIDGE` signature (space-padded), 64-byte header, and
`CHIP` bank packets.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore CBM-II raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Raw headerless cartridge dumps require real ROMs to establish detection heuristics.

### Commodore CDTV

#### Commodore CDTV disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

### Commodore PET

#### Commodore PET option ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Raw headerless option ROMs require real ROMs to establish detection heuristics.

### Commodore Plus/4 / C16

#### Commodore Plus/4 / C16 cartridge image in CRT format

- **Support Planned**: Yes
- **File Extensions**: `.crt`

VICE cartridge container starting with the 16-byte `PLUS4 CARTRIDGE` signature (space-padded), 64-byte header, and
`CHIP` bank packets.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore Plus/4 / C16 raw cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

264-series cartridges carry the `CBM` module signature at offset `0x07`.

### Commodore VIC-20

#### Commodore VIC-20 cartridge image in CRT format

- **Support Planned**: Yes
- **File Extensions**: `.crt`

VICE cartridge container starting with the 16-byte `VIC20 CARTRIDGE` signature (space-padded), 64-byte header, and
`CHIP` bank packets.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore VIC-20 raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.20`, `.40`, `.60`, `.a0`, `.b0`, `.bin`, `.rom`, `.prg`

Only `$A000` block dumps carry the `A0CBM` autostart signature; other block dumps lack a uniform header and require
real ROMs to establish detection heuristics.

### Elektor TV Games Computer

#### Elektor TV Games Computer program in PGM format

- **Support Planned**: Documentation Required
- **File Extensions**: `.pgm`

Legacy WinArcadia program format for Signetics 2650 systems, deprecated in favor of Intel Hex, AOF, and raw `.bin`
dumps. A complete specification of the `.pgm` binary layout and freely licensed sample files are still needed.

### Epoch Super Cassette Vision

#### Epoch Super Cassette Vision raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`, `.0`

Headerless dumps whose mapper and SRAM presence can only be inferred from size and contents. Real dumps across
cartridge configurations are needed to validate detection heuristics.

#### Epoch Super Cassette Vision cartridge image in CART format

- **Support Planned**: Yes
- **File Extensions**: `.cart`

EmuSCV cartridge container starting with a 32-byte header (`EmuSCV` magic, `0x19 0x84 0x07 0x17` release date tag,
`CART` type tag, version, block count, six 2-byte bank wiring descriptors, and payload CRC32) followed by ROM data.

[Libretro EmuSCV documentation](https://docs.libretro.com/library/emuscv/)

### Fujitsu FM Towns

#### Fujitsu FM Towns disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

CD-ROM disc images identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

CD-ROM disc images in CHD format identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume
structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Single-track ISO disc images identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

CD-ROM disc images described by a cdrdao TOC file, identified by the FM Towns `IPL4` boot sector signature and ISO 9660
volume structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

CD-ROM disc images in CloneCD format, identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume
structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

CD-ROM disc images in MDS/MDF format, identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume
structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

CD-ROM disc images in Nero NRG format, identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume
structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns hard disk image

- **Support Planned**: Yes
- **File Extensions**: `.hdi`, `.h0`, `.h1`, `.h2`, `.h3`

SCSI hard disk images holding an FM Towns partition table and `IPL4` boot sector (raw `.h0`–`.h3` or headered `.hdi`).

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns raw floppy disk image in alternate geometries

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.img`, `.xdf`

Headerless, cylinder-ordered images outside the documented 77-cylinder HDM geometry. Geartowns recognizes
655,360-, 737,280-, 1,310,720-, and 1,474,560-byte images. A Towns boot sector may start with `IPL4`, and a FAT BIOS
parameter block records the sector geometry. Representative Towns dumps of the alternate geometries, including
nonbootable media, are needed to distinguish them from other platforms' raw FAT disks of the same size.

[Geartowns floppy reader](https://github.com/drhelius/Geartowns/blob/f05914f54da3f20c0dc494d855db1591d430fce4/src/drive/floppy_image.cpp#L48),
[Geartowns supported media](https://docs.libretro.com/library/geartowns/)

### GamePark GP32

#### GamePark GP32 SmartMedia card image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.smc`

Raw SmartMedia images including the spare area of each page and trailing data not described by any available
documentation. The SmartMedia logical format specification is not publicly available, and real dumps are needed to
establish the layout.

[MAME GP32 driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/gamepark/gp32.cpp)

#### GamePark GP32 executable in FXE format

- **Support Planned**: Documentation Required
- **File Extensions**: `.fxe`

ARM executable container carrying title, author, icon, and load metadata; a complete specification of the FXE header
layout and freely licensed `.fxe` samples are still needed.

#### GamePark GP32 firmware dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Headerless 512 KiB dumps of the system firmware. Real dumps are needed to establish detection heuristics.

### IBM PC and compatibles

#### DOSBox Pure configuration overlay in DOSC format

- **Support Planned**: Yes
- **File Extensions**: `.dosc`

A ZIP archive paired by basename with a DOSZ game package. It can hold replacement files, binary patches, and
`DOS.YML` settings. Bracketed directory names identify optional launch configurations that apply an additional layer.

[PureDOS DOSZ and DOSC specification](https://github.com/PureDOS/Specs/blob/8833d76c2f532f570bac7f290c6fddd1d5a07a2c/DOSZ-and-DOSC.md#dosc-files)

#### DOSBox Pure game package in DOSZ format

- **Support Planned**: Yes
- **File Extensions**: `.dosz`

A standard ZIP archive identified by the DOSBox Pure `.dosz` extension.

[DOSBox Pure documentation](https://docs.libretro.com/library/dosbox_pure/)

#### IBM PC raw floppy disk image

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.ima`

Headerless 512-byte sector images. Standard PC floppy sizes (160 KiB to 2.88 MiB) and FAT12 boot sector BIOS parameter
blocks provide geometry and filesystem checks.

#### IBM PC virtual hard disk image in VHD format

- **Support Planned**: Yes
- **File Extensions**: `.vhd`

Microsoft Virtual Hard Disk images identified by the 512-byte VHD footer (giving disk type, geometry, and checksum);
dynamic and differencing images add a dynamic disk header and block allocation table.

#### MS-DOS batch script

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bat`

Plain text shared with other DOS-compatible command processors. Real scripts are needed to evaluate useful detection
heuristics.

#### MS-DOS executable in MZ format

- **Support Planned**: Yes
- **File Extensions**: `.exe`

Starts with the `MZ` (or `ZM`) signature followed by page count, relocation table offset and count, header size in
paragraphs, and initial CS:IP and SS:SP registers.

#### MS-DOS program in COM format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.com`

Flat, headerless x86 machine code (up to 65,280 bytes) loaded at offset `0x0100`; representative programs are needed to
evaluate detection heuristics.

### Interton VC 4000

#### Interton VC 4000 program in PGM format

- **Support Planned**: Documentation Required
- **File Extensions**: `.pgm`

Legacy WinArcadia program format for Signetics 2650 systems, deprecated in favor of Intel Hex, AOF, and raw `.bin`
dumps. A complete specification of the `.pgm` layout and freely licensed sample files are still needed.

#### Interton VC 4000 program in TVC format

- **Support Planned**: Documentation Required
- **File Extensions**: `.tvc`

Signetics 2650 cassette binary format starting with byte `0x02` and a big-endian load address; documentation of how VC
4000 `.tvc` files differ from Elektor TV Games Computer `.tvc` files and freely licensed samples are still needed.

### Jupiter Cantab Jupiter Ace

#### Jupiter Cantab Jupiter Ace cassette image in TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Images hold 16-bit little-endian length-prefixed blocks; header blocks are 25 bytes (type `0x00` dictionary or `0x20`
bytes, 10-character name, length, and start address) followed by data blocks with XOR checksums.

[MAME Jupiter Ace TAP reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/ace_tap.cpp)

#### Jupiter Cantab Jupiter Ace cassette image in TZX format

- **Support Planned**: Yes
- **File Extensions**: `.tzx`

Images start with the `ZXTape!\x1A` signature and hold Jupiter Ace header and data blocks using TZX block encoding.

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

#### Jupiter Cantab Jupiter Ace snapshot in ACE format

- **Support Planned**: Yes
- **File Extensions**: `.ace`

Snapshots store RAM from `0x2000` compressed with `0xED` run-length encoding (terminated by `0xED 0x00`) and store Z80
registers and emulator configuration in the `0x2000–0x23FF` shadow block.

[Jupiter Ace ACE snapshot format FAQ](https://www.jupiter-ace.co.uk/faq_ace_format.html)

### Microsoft Xbox 360

#### Microsoft Xbox 360 disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Complete optical disc image including the video and security partitions and an XDVDFS game partition (`MICROSOFT*XBOX*MEDIA`
at sector 32 of the game partition), as catalogued by Redump.

[Xenia disc image reader](https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/vfs/devices/disc_image_file.cc)

#### Microsoft Xbox 360 disc image in XISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Image of only the XDVDFS game partition, identified by the `MICROSOFT*XBOX*MEDIA` magic string at offset `0x10000`
(sector 32) and `0x107EC`.

[Xenia disc image reader](https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/vfs/devices/disc_image_file.cc)

#### Microsoft Xbox 360 game archive in ZAR format

- **Support Planned**: Yes
- **File Extensions**: `.zar`

ZArchive container using 64 KiB Zstandard-compressed blocks and a trailing footer/offset table to package an Xbox 360
disc image or extracted game directory.

[ZArchive format definition](https://github.com/Exzap/ZArchive/blob/965b66c8d67b6b7e30fd63b3b75aa91a99ff303b/include/zarchive/zarchivecommon.h)

#### Microsoft Xbox 360 executable in XEX format

- **Support Planned**: Yes
- **File Extensions**: `.xex`

Native Xbox 360 executable starting with the big-endian `XEX2` signature, module flags, PE and security info offsets,
and optional headers (including the Execution ID `0x00040006` carrying Title ID, Media ID, and region flags).

[Xenia XEX2 header definitions](https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/kernel/util/xex2_info.h)

### NEC PC-9800 / PC-9801

#### NEC PC-9800 / PC-9801 floppy disk image in D88 format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.d88`, `.d98`

Starts with a 32-byte header (16-byte disk name, flags, media type, disk size) and track offset table. Because the
D88 container is shared with PC-88, Sharp X1, and X68000, actual PC-98 disks are needed to validate platform
identification.

[PC-98 D88 format documentation](https://www.pc98.org/project/doc/d88.html)

#### NEC PC-9800 / PC-9801 floppy disk image in FDD format

- **Support Planned**: Yes
- **File Extensions**: `.fdd`

Virtual98 floppy image starting with a fixed `0xC3FC`-byte header (`VFD1.00` magic, 128-byte comment, write-protect
flag, and 4,160 12-byte sector map entries supporting repeated-byte sectors).

[Virtual98 FDD format documentation](https://www.pc98.org/project/doc/fdd.html)

#### NEC PC-9800 / PC-9801 floppy disk image in FDI format

- **Support Planned**: Yes
- **File Extensions**: `.fdi`

Anex86 floppy container starting with a 32-byte (typically 4,096-byte padded) header giving the FDD type, header size,
data size, and uniform CHS geometry.

[Anex86 HDI / FDI format documentation](https://www.pc98.org/project/doc/hdi.html)

#### NEC PC-9800 / PC-9801 hard disk image in HDI format

- **Support Planned**: Yes
- **File Extensions**: `.hdi`

Anex86 hard disk container using the same header layout as FDI (header size, data size, bytes per sector, sectors per
track, heads, and cylinders) followed by CHS sector data.

[Anex86 HDI / FDI format documentation](https://www.pc98.org/project/doc/hdi.html)

#### NEC PC-9800 / PC-9801 hard disk image in NHD format

- **Support Planned**: Yes
- **File Extensions**: `.nhd`

T98-Next hard disk image starting with the `T98HDDIMAGE.R0` signature, comment field, header size, and CHS geometry
followed by raw sector data.

[T98-Next NHD format documentation](https://www.pc98.org/project/doc/nhd.html)

#### NEC PC-9800 / PC-9801 hard disk image in THD format

- **Support Planned**: Yes
- **File Extensions**: `.thd`

Legacy T98 hard disk image starting with a 256-byte header recording the cylinder count with fixed remaining geometry
(8 heads, 33 sectors per track, 256 bytes per sector).

#### NEC PC-9800 / PC-9801 raw floppy disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.2hd`, `.dup`, `.xdf`

Headerless raw sector images shared across PC-98 and other Japanese PCs. Actual PC-98 disks are needed to validate
geometry and platform checks.

[PC-98 disk image layout and extension notes](https://github.com/o-p-a/fdimageid)

### Nichibutsu My Vision

#### Nichibutsu My Vision cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.myv`

Headerless raw cartridge ROM dumps; representative dumps are needed to establish size and content detection heuristics.

### Nintendo 3DS

#### Nintendo 3DS decrypted cartridge dump in 3DS/CCI format

- **Support Planned**: Yes
- **File Extensions**: `.3ds`, `.cci`

NCSD container identified by the `NCSD` magic at offset `0x100`, partition table for up to eight decrypted NCCH
partitions, and card info header.

[3dbrew NCSD documentation](https://www.3dbrew.org/wiki/NCSD)

#### Nintendo 3DS decrypted cartridge dump in ZCCI format

- **Support Planned**: Yes
- **File Extensions**: `.zcci`

Zstandard-compressed CCI container wrapping an NCSD cartridge image.

[3dbrew NCSD documentation](https://www.3dbrew.org/wiki/NCSD)

#### Nintendo 3DS encrypted distribution archive in CIA format

- **Support Planned**: Yes
- **File Extensions**: `.cia`

CTR Importable Archive starting with a `0x2020`-byte header giving sizes for the certificate chain, ticket, TMD,
content data, and optional icon/metadata block, each aligned to 64 bytes.

[3dbrew CIA documentation](https://www.3dbrew.org/wiki/CIA)

#### Nintendo 3DS encrypted cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.3ds`, `.cci`

NCSD cartridge image (`NCSD` magic at offset `0x100`) whose NCCH partitions remain encrypted; header metadata and
partition layout are readable without decryption keys.

[3dbrew NCSD documentation](https://www.3dbrew.org/wiki/NCSD)

#### Nintendo 3DS executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`, `.axf`

Standard 32-bit little-endian ARM ELF executable. Representative 3DS builds are needed to validate a 3DS-specific
detector beyond the shared ARM ELF header.

#### Nintendo 3DS homebrew executable in 3DSX format

- **Support Planned**: Yes
- **File Extensions**: `.3dsx`

Relocatable homebrew executable starting with the `3DSX` signature, header/relocation sizes, format version, segment
sizes (code, rodata, data, BSS), and optional extended header pointing to SMDH metadata and RomFS.

[3dbrew 3DSX format documentation](https://www.3dbrew.org/wiki/3DSX_Format)

#### Nintendo 3DS standalone NCCH executable content in CXI format

- **Support Planned**: Yes
- **File Extensions**: `.cxi`, `.app`

Standalone NCCH container identified by the `NCCH` magic at offset `0x100`, giving content size, partition ID, product
code, and offsets for ExHeader, ExeFS, and RomFS.

[3dbrew NCCH documentation](https://www.3dbrew.org/wiki/NCCH)

### Nintendo DSi

#### Nintendo DSi digital distribution archive in TAD format

- **Support Planned**: Yes
- **File Extensions**: `.tad`

DSiWare installable package with a 32-byte header (`Is` type) followed by 64-byte-aligned certificate chain, CRL,
ticket, TMD, encrypted SRL/NDS content, and footer.

[GBATEK documentation](https://problemkaputt.de/gbatek.htm)

### Nintendo GameCube

#### Nintendo GameCube embedded disc image in TGC format

- **Support Planned**: Yes
- **File Extensions**: `.tgc`

Starts with a big-endian header (`0xAE0F38A2` magic, header size, FST offset/size, and DOL offset) mapping an embedded
GameCube disc image and its shifted filesystem table.

[Dolphin TGC reader](https://github.com/dolphin-emu/dolphin/blob/432b41f93cc77cc261a11fd182c74c21cfbcd149/Source/Core/DiscIO/TGCBlob.cpp)

### Nintendo GameCube / Wii

#### Nintendo GameCube / Wii disc image in NKit format

- **Support Planned**: Yes
- **File Extensions**: `.nkit.iso`, `.nkit.gcz`

NKit v1 modifies the disc header at offset `0x200` (`NKIT` magic, version, original CRC32, and source length) and
compacts junk data; some Wii discs require separate recovery data to restore omitted update partitions.

[NKit format specification](https://wiki.gbatemp.net/wiki/NKit/NKitFormat)

#### Nintendo GameCube / Wii executable in DOL format

- **Support Planned**: Yes
- **File Extensions**: `.dol`

Starts with a 256-byte big-endian header specifying file offsets, load addresses, and sizes for up to 7 text and 11
data sections (32-byte aligned), plus BSS address/size and entry point.

[WiiBrew DOL specification](https://wiibrew.org/wiki/DOL)

#### Nintendo GameCube / Wii executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`

Standard 32-bit big-endian PowerPC ELF executable. Representative builds are needed to validate platform detection
beyond the shared PowerPC ELF header.

### Nintendo Wii U

#### Nintendo Wii U disc image in WUD format

- **Support Planned**: Yes
- **File Extensions**: `.wud`

Raw, uncompressed 1:1 sector-by-sector image of an encrypted Wii U optical disc (25,025,314,816 bytes) carrying the
`WUP-` product code in its disc header.

#### Nintendo Wii U disc image in WUX format

- **Support Planned**: Yes
- **File Extensions**: `.wux`

Deduplicated sector image of an encrypted Wii U optical disc starting with the `WUX0` magic, sector size, uncompressed
size, and sector lookup table.

#### Nintendo Wii U game archive in WUA format

- **Support Planned**: Yes
- **File Extensions**: `.wua`

ZArchive container using 64 KiB Zstandard-compressed blocks to combine decrypted Wii U base game, update, and DLC
contents into a single file.

[ZArchive format definition](https://github.com/Exzap/ZArchive/blob/965b66c8d67b6b7e30fd63b3b75aa91a99ff303b/include/zarchive/zarchivecommon.h)

#### Nintendo Wii U homebrew bundle in WUHB format

- **Support Planned**: Yes
- **File Extensions**: `.wuhb`

RomFS-based Wii U Homebrew Bundle packaging an RPX executable with metadata, icons, and assets in a single container.

[Cemu WUHB reader](https://github.com/cemu-project/Cemu/blob/2f49c079da1d50b85cea0ed99aedda58846b3523/src/Cafe/Filesystem/WUHB/WUHBReader.cpp)

#### Nintendo Wii U executable in RPX format

- **Support Planned**: Yes
- **File Extensions**: `.rpx`

ELF-derived big-endian PowerPC executable (`0xFE01` OS ABI / `0xCAFE` machine-specific header flags) with Wii U section
types and zlib-compressed sections.

[WiiUBrew RPX documentation](https://wiiubrew.org/wiki/RPX)

### Nokia N-Gage

#### Nokia N-Gage MMC card dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Raw MultiMediaCard images holding a FAT filesystem with the game under `System/Apps`. Some games check the card ID,
which a filesystem-level dump does not record. Real dumps are needed to establish identification of the game within the
card.

#### Nokia N-Gage installation package in SIS format

- **Support Planned**: Yes
- **File Extensions**: `.sis`

Symbian OS (EPOC release 6) installation package whose UID header (`0x10000419` at offset `0x08`) gives the application
UID, version, language count, and file records.

#### Nokia N-Gage 2.0 game package

- **Support Planned**: Documentation Required
- **File Extensions**: `.n-gage`

Renamed ZIP packages installed through the N-Gage 2.0 client on S60 3rd Edition devices; a complete specification of
the internal manifest, signature, and asset layout and freely licensed samples are still needed.

### Oric

#### Oric cassette image in TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Each block starts with at least three `0x16` sync bytes and `0x24`, followed by a nine-byte header and a
NUL-terminated filename. The header records the type, auto-run flags, and big-endian start and inclusive end addresses
that determine the payload length. An image can hold multiple blocks.

[Oricutron tape reader](https://github.com/pete-gordon/oricutron/blob/002279fce9fa756d1d63cdc40ae97939eb7de7ed/tape.c#L146),
[Euphoric TAP reader](https://github.com/oric-international/oric-tools/blob/520cd4ba1464656f484df401fbeaa86c4bf1cf4e/euphoric-tools/tape_tools/wav_format/tap2wav.c#L149)

Freely licensed samples: [`locifm.tap` and `libdemo.tap` in the LOCI File Manager release archive](https://github.com/xahmol/locifilemanager-v2/releases/download/v2.0.1/locifm-v2.0.1-20260622-120327.zip)
(`GPL-3.0-only`, [license grant](https://github.com/xahmol/locifilemanager-v2/blob/v2.0.1/README.md#license))

### Philips CD-i

#### Philips CD-i disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Green Book Mode 2 Form 1/2 CD-i disc images identified by the `CD-I` / `CD-RTOS` volume descriptor header at sector
16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

#### Philips CD-i disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Green Book CD-i disc images stored in CHD format, identified by the `CD-I` / `CD-RTOS` volume descriptor header at
sector 16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

#### Philips CD-i disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc`

Green Book CD-i disc images described by a cdrdao TOC file, identified by the `CD-I` / `CD-RTOS` volume descriptor
header at sector 16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

#### Philips CD-i disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd`

Green Book CD-i disc images in CloneCD format, identified by the `CD-I` / `CD-RTOS` volume descriptor header at sector
16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

#### Philips CD-i disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds`

Green Book CD-i disc images in MDS/MDF format, identified by the `CD-I` / `CD-RTOS` volume descriptor header at sector
16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

#### Philips CD-i disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Green Book CD-i disc images in Nero NRG format, identified by the `CD-I` / `CD-RTOS` volume descriptor header at sector
16.

[MAME Philips CD-i driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/philips/cdi.cpp)

### Pioneer LaserActive

#### Pioneer LaserActive Mixed Media Image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.mmi`

Images bundle digital game data and analog media for Mega LD and LD-ROM². Real dumps of both variants are needed to
verify the stream and side layouts.

[ares LaserActive support](https://ares-emu.net/news/ares-v147-released)

### RPG Maker 2000 / 2003

#### EasyRPG game launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: `.easyrpg`

EasyRPG Player marker file used to launch an RPG Maker 2000 or 2003 project from its directory.

[Libretro EasyRPG documentation](https://docs.libretro.com/library/easyrpg/)

#### RPG Maker 2000 / 2003 game database in LDB format

- **Support Planned**: Yes
- **File Extensions**: `.ldb`

LCF binary database starting with a length-prefixed `LcfDataBase` header string followed by chunked project database
records.

[EasyRPG liblcf LDB reader](https://github.com/EasyRPG/liblcf/blob/6854310c3432e553fd4ae672ce861899c80c3bd0/src/ldb_reader.cpp)

### ScummVM

#### ScummVM game launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: `.scummvm`

Plain-text launcher file containing a ScummVM game target identifier used to launch a game directory.

[Libretro ScummVM documentation](https://docs.libretro.com/library/scummvm/)

### Sega CD / Mega CD

#### Sega CD / Mega CD standalone raw 2352-byte disc image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.iso`

A descriptorless Mode 1 data track with 2352-byte sectors. The first sector has the CD sync pattern at byte zero,
mode byte `0x01` at `0x0F`, and `SEGADISCSYSTEM` at `0x10`. Its user data contains the disc header, including the
product code and region information.

[Genesis Plus GX raw disc reader](https://github.com/libretro/Genesis-Plus-GX/blob/099c962e7374eb84cae9bba180c9e0e49e767b40/core/cd_hw/cdd.c#L616)

### Sega Dreamcast VMU

#### Sega Dreamcast VMU file in VMS format

- **Support Planned**: Yes
- **File Extensions**: `.vms`

A file extracted from the VMU, with a header giving its VMS and Dreamcast file manager descriptions, creating
application, icon count/palette/bitmaps, CRC, and data length. Game files place the header at offset `0x200` after the
interrupt vectors; whether a file is a game is recorded only in a VMI descriptor or directory entry.

[Dreamcast Programming VMS File Header](https://mc.pp.se/dc/vms/fileheader.html)

#### Sega Dreamcast VMU file descriptor in VMI format

- **Support Planned**: Yes
- **File Extensions**: `.vmi`

A 108-byte little-endian descriptor for a companion VMS file, starting with a 4-byte checksum (resource name bitwise
AND with `SEGA`) and giving description, copyright, creation timestamp, resource name, VMS filename, game/protect flags,
and size.

[Dreamcast Programming VMI File Format](https://mc.pp.se/dc/vms/vmi.html)

#### Sega Dreamcast VMU file in Nexus DCI format

- **Support Planned**: Yes
- **File Extensions**: `.dci`

A 32-byte VMU directory entry followed by the file data, stored with each 32-bit word byte-reversed.

[Dreamcast Programming VMS Flashrom](https://mc.pp.se/dc/vms/flashmem.html)

#### Sega Dreamcast VMU flash image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.vmu`

A raw 128 KiB (256 × 512-byte blocks) image of the VMU flash memory, whose root block (block 255) gives the format date
and the locations of the FAT (block 254) and directory (blocks 241–253).

[Dreamcast Programming VMS Flashrom](https://mc.pp.se/dc/vms/flashmem.html)

#### Sega Dreamcast VMU BIOS ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Headerless 64 KiB dumps of the VMU mask ROM. Real dumps are needed to establish detection heuristics.

### Sega Saturn

#### Sega Saturn bootable ROM cartridge image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.ss`

Mednafen loads raw bootable cartridge images up to 48 MiB. Actual dumps are needed to establish detection rules.

[Mednafen Saturn documentation](https://mednafen.github.io/documentation/ss.html)

### Sharp X1

#### Sharp X1 cassette image in TAP format

- **Support Planned**: Documentation Required
- **File Extensions**: `.tap`

The legacy header stores only a 4-byte little-endian sample rate, while the newer `TAPE` header stores a 17-byte title,
write-protect flag, format flags, sample rate, bit count, and position. The speed-limited sampling mode (bit 0 of offset
`0x1B`) still needs documentation, and no freely licensed samples are available.

[MAME Sharp X1 TAP reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/x1_tap.cpp)

#### Sharp X1 floppy disk image in D88 format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.d88`

Uses the shared D88 container header and track offset table. Actual Sharp X1 disks are needed to validate platform
identification.

[PC-98 D88 format documentation](https://www.pc98.org/project/doc/d88.html)

#### Sharp X1 raw floppy disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.2d`, `.2hd`, `.dx1`, `.tfd`

X Millennium uses the same raw-sector reader for these extensions. Representative disks are needed to validate
geometry and distinguish X1 images from similarly named formats on other systems.

[X Millennium floppy loader](https://github.com/r-type/xmil-libretro/blob/b07506c0cae31d260db28cb079148857d6ca2e93/fdd/fddfile.c)

### Sharp X68000

#### Sharp X68000 disk image in XDF / HDM format

- **Support Planned**: Yes
- **File Extensions**: `.xdf`, `.hdm`, `.2hd`

Headerless 1,232 KiB (1,261,568 bytes; 77 tracks × 2 sides × 8 sectors × 1,024 bytes) images holding a Human68k FAT12
volume.

[PC-98 / X68000 DIM and XDF notes](https://www.pc98.org/project/doc/dim.html)

#### Sharp X68000 disk image in DIM format

- **Support Planned**: Yes
- **File Extensions**: `.dim`

Images carry a 256-byte header starting with a media type byte, 160 sector-present bytes, and the `DIFC HEADER`
signature (space-padded to 13 bytes) at offset `0xAB`, followed by CHS sector data at offset `0x100`.

[PC-98 / X68000 DIM format documentation](https://www.pc98.org/project/doc/dim.html)

#### Sharp X68000 disk image in D88 format

- **Support Planned**: Yes
- **File Extensions**: `.d88`, `.88d`

Images carry the D88 32-byte header (disk name, media type, disk size) and track offset table.

[PC-98 D88 format documentation](https://www.pc98.org/project/doc/d88.html)

#### Sharp X68000 SASI hard disk image in HDF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.hdf`

Headerless SASI hard disk images holding a Human68k partition table; real images are needed to confirm partition layout
and detection heuristics.

#### Sharp X68000 SCSI hard disk image in HDS format

- **Support Planned**: Yes
- **File Extensions**: `.hds`

Images start with the `X68SCSI1` signature followed by the Human68k partition table.

### Sinclair ZX Spectrum

ZX Spectrum +3 disk images in DSK and extended DSK formats are shared with the Amstrad CPC and are documented under
[Amstrad CPC disk image in DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-dsk-format) and
[Amstrad CPC disk image in extended DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-extended-dsk-format).

#### Sinclair ZX Spectrum Interface 2 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Raw 16 KiB headerless ROMs mapped at `$0000-$3FFF` require real ROMs to establish detection heuristics.

#### Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in SCL format

- **Support Planned**: Yes
- **File Extensions**: `.scl`

TR-DOS file container starting with the 8-byte `SINCLAIR` signature, 1-byte file count, 14-byte TR-DOS file headers,
sector data, and a trailing 32-bit additive checksum.

#### Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in TRD format

- **Support Planned**: Yes
- **File Extensions**: `.trd`

Headerless raw sector dump of a TR-DOS disk (16 × 256-byte sectors per track); sector 8 of track 0 holds the TR-DOS
volume descriptor with the `0x10` ID byte at offset `0xE7` and disk type at `0xE3`.

[MAME TR-DOS disk reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/trd_dsk.cpp)

#### Sinclair ZX Spectrum +D / DISCiPLE disk image in MGT / IMG format

- **Support Planned**: Yes
- **File Extensions**: `.mgt`, `.img`

Headerless 800 KiB raw disk image (80 tracks, 2 sides, 10 × 512-byte sectors per track) for Miles Gordon Technology
+D and DISCiPLE interfaces, storing interleaved tracks (`.mgt`) or sequential sides (`.img`).

#### Sinclair ZX Spectrum Opus Discovery disk image in OPD format

- **Support Planned**: Yes
- **File Extensions**: `.opd`, `.opu`

Headerless raw disk image (40 tracks, 18 × 256-byte sectors per track; 184,320 or 368,640 bytes) for the Opus Discovery
interface.

[MAME Opus Discovery disk reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/opd_dsk.cpp)

#### Sinclair ZX Spectrum Didaktik disk image in D40 / D80 format

- **Support Planned**: Yes
- **File Extensions**: `.d40`, `.d80`

Headerless 360 KiB (40-track) or 720 KiB (80-track) sector images for the Didaktik D40/D80 MDOS floppy system.

#### Sinclair ZX Spectrum disk image in FDI format

- **Support Planned**: Yes
- **File Extensions**: `.fdi`

Formatted Disk Image starting with the 3-byte `FDI` signature, write-protect flag, cylinder/head counts, text
description offset, data offset, and per-track sector headers.

#### Sinclair ZX Spectrum disk image in UDI format

- **Support Planned**: Yes
- **File Extensions**: `.udi`

Ultra Disk Image starting with the 4-byte `UDI!` signature, file size, version, cylinder/head counts, raw track
bitstreams, and a trailing CRC32.

#### Sinclair ZX Spectrum disk image in SAD format

- **Support Planned**: Yes
- **File Extensions**: `.sad`

SAM Coupé / Spectrum Disk image starting with the 8-byte `Aley's disk backup` signature (truncated to `Aley's d`),
followed by sides, tracks, sectors per track, and sector size divided by 64.

#### Sinclair ZX Spectrum disk image in TeleDisk (TD0) format

- **Support Planned**: Yes
- **File Extensions**: `.td0`

Sydex TeleDisk archive starting with `TD` (normal) or `td` (LZSS-compressed), followed by a 12-byte header with version,
density, drive type, CRC16, optional comment block, and track/sector records.

[MAME TeleDisk reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/td0_dsk.cpp)

#### Sinclair ZX Spectrum IDE hard disk image in HDF format

- **Support Planned**: Yes
- **File Extensions**: `.hdf`

Ramsoft IDE hard disk container starting with the `RS-IDE\x1A` signature, version (`0x10` or `0x11`), halved-sector
flag, data offset, and ATA IDENTIFY DEVICE block.

[libspectrum IDE HDF reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/ide.c)

Freely licensed samples: [file.hdf](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/file.hdf)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum Microdrive cartridge image in MDR format

- **Support Planned**: Yes
- **File Extensions**: `.mdr`

Raw Microdrive cartridge image (typically 137,923 bytes: 254 × 543-byte sector records with header, record descriptor,
512-byte payload, and checksums, plus 1 trailing write-protect byte).

[libspectrum Microdrive reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/microdrive.c)

#### Sinclair ZX Spectrum cassette image in TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Sequence of 16-bit little-endian length-prefixed tape blocks, each containing a flag byte (`0x00` header or `0xFF`
data), payload, and XOR checksum byte.

[World of Spectrum file formats reference](https://worldofspectrum.org/faq/reference/formats.htm), [libspectrum TAP
reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/tap.c)

Freely licensed samples: [fuse-rom-recording.tap](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/fuse-rom-recording.tap)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum cassette image in Warajevo TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Warajevo linked-list tape container with a 12-byte header (first/last block offsets and EOF marker) and doubly-linked
block records.

[libspectrum Warajevo TAP reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/warajevo_read.c)

#### Sinclair ZX Spectrum cassette image in TZX format

- **Support Planned**: Yes
- **File Extensions**: `.tzx`

Starts with the `ZXTape!\x1A` signature and 2-byte version number, followed by typed timing, tone, pulse, data, and
archive metadata blocks.

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

Freely licensed samples: [jump.tzx](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/jump.tzx)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum cassette image in PZX format

- **Support Planned**: Yes
- **File Extensions**: `.pzx`

Chunked pulse-level tape container starting with the `PZXT` header block followed by pulse, data, pause, browse, and
stop blocks.

[libspectrum PZX reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/pzx_read.c)

Freely licensed samples: [fuse-rom-recording.pzx](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/fuse-rom-recording.pzx)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum cassette image in CSW format

- **Support Planned**: Yes
- **File Extensions**: `.csw`

Compressed Square Wave tape image starting with the 23-byte `Compressed Square Wave\x1A` signature, version (`1.x` or
`2.x`), sample rate, compression type (RLE or Z-RLE), and pulse-length stream.

[MAME CSW reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/csw_cas.cpp)

Freely licensed samples: [empty.csw](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/empty.csw)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum cassette image in SPC format

- **Support Planned**: Yes
- **File Extensions**: `.spc`

TAP-derived tape format where each 16-bit block length excludes the flag and parity bytes (so actual block length is
stored length plus 2).

[libspectrum TAP/SPC/STA/LTP reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/tap.c)

#### Sinclair ZX Spectrum cassette image in STA format

- **Support Planned**: Yes
- **File Extensions**: `.sta`

TAP-derived tape format where each 16-bit block length excludes the flag and parity bytes and the trailing parity byte
is omitted from the file.

[libspectrum TAP/SPC/STA/LTP reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/tap.c)

#### Sinclair ZX Spectrum cassette image in LTP format

- **Support Planned**: Yes
- **File Extensions**: `.ltp`

TAP-derived tape format where each 16-bit block length excludes the flag and parity bytes while retaining the parity
byte on disk.

[libspectrum TAP/SPC/STA/LTP reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/tap.c)

#### Sinclair ZX Spectrum cassette image in Z80Em format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Z80Em tape format carrying a 64-byte header with the `Z80Em` identifier followed by tape block records.

[libspectrum tape reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/tape.c)

#### Sinclair ZX Spectrum snapshot in SNA format

- **Support Planned**: Yes
- **File Extensions**: `.sna`

Fixed-size snapshot (49,179 bytes for 48K, or 131,103 / 147,487 bytes for 128K) starting with a 27-byte Z80 register
header followed by 48 KiB of RAM (and optional 128K PC, paging port, and extra RAM banks).

[World of Spectrum file formats reference](https://worldofspectrum.org/faq/reference/formats.htm)

#### Sinclair ZX Spectrum snapshot in Z80 format

- **Support Planned**: Yes
- **File Extensions**: `.z80`

Versions 1, 2, and 3 snapshots starting with a 30-byte Z80 register header (version 2/3 set PC to `0x0000` followed by
an extended header length of 23, 54, or 55 bytes) and optionally `0xED 0xED` RLE-compressed RAM pages.

[World of Spectrum file formats reference](https://worldofspectrum.org/faq/reference/formats.htm)

Freely licensed samples: [empty.z80](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/empty.z80)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum snapshot in SZX format

- **Support Planned**: Yes
- **File Extensions**: `.szx`

Chunk-based ZX-State snapshot starting with the `ZXST` signature, major/minor version, machine ID, and flags, followed
by 4-character chunk blocks (`CRTR`, `Z80R`, `SPCR`, `RAMP`, and peripheral state).

[libspectrum SZX reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/szx.c)

Freely licensed samples: [empty.szx](https://raw.githubusercontent.com/fuse-emulator/libspectrum/77c003f9b1c9896fbb3ac9c8fa8272146463174c/test/empty.szx)
(`GPL-2.0-or-later`, [license](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/COPYING))

#### Sinclair ZX Spectrum multi-load snapshot in SLT format

- **Support Planned**: Yes
- **File Extensions**: `.slt`

Version 2+ Z80 snapshot followed by three null bytes, the `SLT` signature, a level directory table, and appended level
data blocks.

[World of Spectrum file formats reference](https://worldofspectrum.org/faq/reference/formats.htm)

#### Sinclair ZX Spectrum snapshot in SP format

- **Support Planned**: Yes
- **File Extensions**: `.sp`

Starts with a 38-byte header beginning with the `SP` signature, program length, start address, and Z80 registers,
followed by uncompressed RAM (typically 48 KiB).

[World of Spectrum file formats reference](https://worldofspectrum.org/faq/reference/formats.htm)

#### Sinclair ZX Spectrum snapshot in SNP format

- **Support Planned**: Yes
- **File Extensions**: `.snp`

48K snapshot consisting of 48 KiB (`0xC000` bytes) of raw RAM followed by a 31-byte trailer storing Z80 registers and
ULA border state (49,183 bytes total).

[libspectrum SNP reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/snp.c)

#### Sinclair ZX Spectrum snapshot in ZXS format

- **Support Planned**: Yes
- **File Extensions**: `.zxs`

RIFF-based zx32 snapshot container with `SNAP` form type and typed chunks (`fmt `, `rZ80`, `ram0`–`ram7`, and hardware
state).

[libspectrum ZXS reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/zxs.c)

### Sinclair ZX80 / ZX81

#### Sinclair ZX80 program in O format

- **Support Planned**: Yes
- **File Extensions**: `.o`, `.80`

Headerless dumps of memory from `0x4000`; the system variables provide pointers that are used for heuristic detection.

[MAME ZX80 / ZX81 program reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

#### Sinclair ZX81 program in P format

- **Support Planned**: Yes
- **File Extensions**: `.p`, `.81`

Headerless dumps of memory from `0x4009`; the system variables provide pointers that are used for heuristic detection.
Also used by the TS1000, TS1500, Lambda 8300, and Ringo R470.

[MAME ZX80 / ZX81 program reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

#### Sinclair ZX81 program in P81 format

- **Support Planned**: Yes
- **File Extensions**: `.p81`

P format programs prefixed by the program name in the ZX81 character set, terminated by a byte with bit 7 set.

[MAME ZX80 / ZX81 program reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/zx81_p.cpp)

#### Sinclair ZX80 / ZX81 cassette image in TZX format

- **Support Planned**: Yes
- **File Extensions**: `.tzx`

Images start with the `ZXTape!\x1A` signature and hold ZX81 program blocks (block `0x19` or `0x35`).

[TZX v1.20 specification](https://worldofspectrum.net/TZXformat.html)

### Sony PlayStation

#### Sony PlayStation executable in PS-X EXE format

- **Support Planned**: Yes
- **File Extensions**: `.exe`, `.ps-exe`, `.psexe`

Starts with the `PS-X EXE` signature in a 2,048-byte header specifying initial PC, GP, destination load address, file
size, stack pointer, and ASCII region marker.

[psx-spx](https://problemkaputt.de/psx-spx.htm)

#### Sony PlayStation standalone raw 2352-byte disc image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.img`, `.iso`

A descriptorless data track with 2352-byte sectors. The CD sync pattern and mode byte identify raw Mode 1 or Mode 2
sectors. The ISO 9660 root identifies PlayStation content through `SYSTEM.CNF` and its `BOOT` executable, or through
a `PSX.EXE` boot file when `SYSTEM.CNF` is absent.

[DuckStation single-file track reader](https://github.com/stenzek/duckstation/blob/0403d3c45a33c7a7e2b3d5c27db364e6c2e08da0/src/util/cd_image_cue.cpp#L879),
[PlayStation disc image documentation](https://psx-spx.consoledev.net/dev/ps1/cdr/cdromfileformats/diskimages/)

### Sony PlayStation 2

#### Sony PlayStation 2 block dump in BDV2 format

- **Support Planned**: Yes
- **File Extensions**: `.dump`

A sparse PCSX2 disc capture starts with `BDV2`, then little-endian 32-bit block size, logical block count, and
block offset. Each record contains a 32-bit logical sector number and one block of recorded data. Disc metadata is
available when the dump includes the corresponding filesystem sectors.

[PCSX2 BDV2 reader](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/BlockdumpFileReader.cpp#L30),
[PCSX2 BDV2 writer](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/OutputIsoFile.cpp#L58)

#### Sony PlayStation 2 executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`

Standard 32-bit little-endian MIPS ELF executable; representative builds are needed to validate PS2-specific checks
beyond the shared MIPS ELF header.

#### Sony PlayStation 2 standalone raw 2336-byte disc image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`

A descriptorless Mode 2 CD image that omits the 16-byte sync and address header from each raw sector. The XA
subheader remains. ISO 9660 structures at the resulting sector offsets and an ELF named by `SYSTEM.CNF`'s `BOOT2`
entry identify a PlayStation 2 data disc.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272),
[CD sector layouts](https://psx-spx.consoledev.net/dev/ps1/cdr/cdromfileformats/diskimages/)

#### Sony PlayStation 2 standalone raw 2352-byte disc image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`

A descriptorless CD image with full 2352-byte sectors, including the CD sync, address, mode, and error-control
fields where defined by the mode. The expected ISO 9660 structures and an ELF named by `SYSTEM.CNF`'s `BOOT2` entry
identify a PlayStation 2 data disc. PCSX2 also probes a leading pregap when locating the volume.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272),
[ECMA-130 CD-ROM standard](https://ecma-international.org/publications-and-standards/standards/ecma-130/)

#### Sony PlayStation 2 standalone raw 2448-byte disc image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.img`, `.iso`, `.mdf`

A descriptorless CD image with 96 bytes of subchannel data appended to every 2352-byte raw sector. The sync and
mode bytes, the ISO 9660 structures read at the 2448-byte stride, and a `SYSTEM.CNF` `BOOT2` entry naming a valid ELF
identify a PlayStation 2 data disc. PCSX2 also probes a leading pregap.

[PCSX2 sector detection](https://github.com/PCSX2/pcsx2/blob/v2.8.2/pcsx2/CDVD/InputIsoFile.cpp#L272),
[CD sector and subchannel layouts](https://psx-spx.consoledev.net/dev/ps1/cdr/cdromfileformats/diskimages/)

### Sony PlayStation 3

#### Sony PlayStation 3 disc image in DVD-style CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

A CHD produced from a PlayStation 3 disc ISO with 2048-byte logical sectors and DVD metadata. The uncompressed
filesystem contains `PS3_DISC.SFB` and `PS3_GAME/PARAM.SFO`, which provide disc and title identification.

[MAME CHD creation reference](https://docs.mamedev.org/tools/chdman.html#createdvd),
[ps3netsrv-go CHD reader](https://github.com/xakep666/ps3netsrv-go/blob/c4e1014e0a9111d0e6a1d96719df192b4a067f65/pkg/fs/chd/opener.go),
[PS3 disc conversion examples](https://github.com/xakep666/ps3netsrv-go/issues/40)

#### Sony PlayStation 3 disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Blu-ray ISO 9660/UDF disc image carrying `PS3_DISC.SFB` and `PS3_GAME/PARAM.SFO` in its root directory (with an
encryption region table in sector 0 on Redump encrypted dumps).

#### Sony PlayStation 3 disc dump in JB folder format

- **Support Planned**: Yes

JB folder dumps are a decrypted directory tree containing `PS3_DISC.SFB` and `PS3_GAME/USRDIR/EBOOT.BIN` rather than a
single file, and are usually distributed inside an archive.

#### Sony PlayStation 3 executable with adjacent title metadata

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.sfo`

A flat layout pairs `EBOOT.BIN` with an adjacent `PARAM.SFO`. The SFO starts with `\x00PSF` and supplies fields
such as title, title ID, and category. A representative flat PS3 dump is needed to validate PS3 executable detection
and distinguish this layout from arbitrary pairs that use those filenames.

[rcheevos PlayStation 3 file layout](https://github.com/RetroAchievements/rcheevos/blob/v12.5.0/src/rhash/hash_disc.c#L1104),
[PARAM.SFO layout and fields](https://playstationdev.wiki/ps3/PARAM.SFO)

#### Sony PlayStation 3 installed title directory

- **Support Planned**: Yes

An unpacked title directory has `PARAM.SFO` at its root and `USRDIR/EBOOT.BIN` below it. The SFO magic and metadata,
including title ID and category, identify the installed title. The corresponding disc layout places these files in
`PS3_GAME` and includes `PS3_DISC.SFB` at the disc root.

[PlayStation 3 directory layouts and PARAM.SFO fields](https://playstationdev.wiki/ps3/PARAM.SFO),
[rcheevos installed title reader](https://github.com/RetroAchievements/rcheevos/blob/v12.5.0/src/rhash/hash_disc.c#L1104)

#### Sony PlayStation 3 package in PKG format

- **Support Planned**: Yes
- **File Extensions**: `.pkg`

Digital distribution container starting with the `\x7FPKG` magic, revision/type fields, metadata table offset, 48-byte
Content ID, and AES-CTR-encrypted content.

[PSDevWiki PKG files documentation](https://www.psdevwiki.com/ps3/PKG_files)

### Sony PlayStation Portable

#### Sony PlayStation Portable executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`

Standard 32-bit little-endian MIPS ELF executable; representative builds are needed to distinguish PSP executables from
other MIPS ELF files.

#### Sony PlayStation Portable relocatable module in PRX format

- **Support Planned**: Yes
- **File Extensions**: `.prx`

Relocatable ELF modules using PSP-specific ELF types (`0xFFA0`) and relocation data; encrypted/packaged modules carry a
`~PSP` header.

[PPSSPP PRX decrypter](https://github.com/hrydgard/ppsspp/blob/cdf563b85c42c275ec2835a0883f48d63a9c9406/Core/ELF/PrxDecrypter.cpp)

### Sony PlayStation Vita

#### Sony PlayStation Vita game card image in PSV format

- **Support Planned**: Yes
- **File Extensions**: `.psv`

Game card dump container starting with the `PSV\0` signature, version, flags, SHA-256 hash, image offset, and embedded
exFAT/FAT game card data.

#### Sony PlayStation Vita game dump in NoNpDrm format

- **Support Planned**: Yes

NoNpDrm dumps are a directory tree named after the title ID (holding `eboot.bin`, `sce_sys/param.sfo`, and
`sce_sys/package/work.bin`) rather than a single file, and are usually distributed inside an archive.

#### Sony PlayStation Vita package in VPK format

- **Support Planned**: Yes
- **File Extensions**: `.vpk`

Standard ZIP archive packaging a PlayStation Vita homebrew `eboot.bin`, `sce_sys/param.sfo`, and application assets.

### Sony PocketStation

#### Sony PocketStation application in MCS format

- **Support Planned**: Yes
- **File Extensions**: `.mcs`

A single PlayStation memory card save whose title frame carries the `MCX0` or `MCX1` PocketStation identifier, followed
by the header describing the executable, its icons, and its entry point.

[psx-spx](https://problemkaputt.de/psx-spx.htm)

#### Sony PocketStation memory card image

- **Support Planned**: Yes
- **File Extensions**: `.mcr`, `.mcd`, `.mc`

A raw 128 KiB PlayStation memory card image, identified by the `MC` header frame and directory frames. PocketStation
applications are identified within it by their save headers.

[psx-spx](https://problemkaputt.de/psx-spx.htm)

#### Sony PocketStation kernel ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Headerless 16 KiB dumps of the built-in kernel. Real dumps are needed to establish detection heuristics.

### Spectravideo SVI-318 / SVI-328

#### Spectravideo SVI-318 / SVI-328 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Headerless dumps require real ROMs to establish detection heuristics.

#### Spectravideo SVI-328 disk image

- **Support Planned**: Documentation Required
- **File Extensions**: `.dsk`

Headerless images are 172,032 bytes for single-sided 40-track disks or 346,112 bytes for double-sided 40-track or
single-sided 80-track disks. Side 0 of track 0 holds 18 single-density 128-byte sectors, and every other track side
holds 17 double-density 256-byte sectors. The Disk BASIC and CP/M directory layouts and freely licensed sample images
are still required.

#### Spectravideo SVI-318 / SVI-328 cassette image in CAS format

- **Support Planned**: Yes
- **File Extensions**: `.cas`

Blocks are delimited by a 17-byte synchronization header consisting of sixteen `0x55` bytes followed by `0x7F`.

[MAME Spectravideo CAS reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/svi_cas.cpp)

### Texas Instruments TI-83 / TI-83 Plus

#### TI-83 / TI-83 Plus calculator program transfer file

- **Support Planned**: Yes
- **File Extensions**: `.83p`, `.8xp`

Starts with a 55-byte header (`**TI83**` or `**TI83F*` signature, `0x1A 0x0A 0x00`, 42-byte comment, and 2-byte data
length), typed variable entries with 8-character names, and a trailing 16-bit checksum.

[TI-83+ Link Protocol Guide](https://merthsoft.com/linkguide/ti83+/fformat.html)

#### TI-83 / TI-83 Plus system ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Representative raw dumps are needed to distinguish calculator models and revisions.

#### TI-83 calculator memory backup transfer file

- **Support Planned**: Yes
- **File Extensions**: `.83b`

Uses the 55-byte `**TI83**` link header followed by calculator memory backup blocks and a trailing 16-bit checksum.

[TI-83+ Link Protocol Guide](https://merthsoft.com/linkguide/ti83+/fformat.html)

#### TI-83 calculator variable group transfer file

- **Support Planned**: Yes
- **File Extensions**: `.83g`

Uses the 55-byte `**TI83**` link header followed by multiple typed variable entries and a trailing 16-bit checksum.

[TI-83+ Link Protocol Guide](https://merthsoft.com/linkguide/ti83+/fformat.html)

### Thomson MO/TO

#### Thomson MO/TO cassette image in K7 format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.k7`

Representative MO and TO tapes are needed to check their different block layouts and validate detection.

[Theodore supported formats](https://github.com/Zlika/theodore)

#### Thomson MO/TO floppy disk archive in SAP format

- **Support Planned**: Yes
- **File Extensions**: `.sap`

Starts with a 66-byte header (`\x01SYSTEME D'ARCHIVAGE PUKALL S.A.P. (c) Alexandre PUKALL Avril 1998`) followed by
XOR-encoded sector records with CRC16 checksums.

[Theodore SAP disk reader](https://github.com/Zlika/theodore/blob/4d469ce0f71ee046ceb78cdbf8e9f18364aaa918/src/sap.c)

#### Thomson MO/TO floppy disk image in FD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.fd`

Raw sector dumps (typically 320 or 640 KiB) need representative images to verify geometry and distinguish Thomson media
from other raw disks.

[Theodore supported formats](https://github.com/Zlika/theodore)

#### Thomson MO/TO MEMO5 / MEMO7 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.m5`, `.m7`, `.rom`

Real dumps are needed to distinguish cartridge mappings when the filename does not identify the target model.

[Theodore supported formats](https://github.com/Zlika/theodore)

### Tiger Game.com

#### Tiger Game.com cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.tgc`, `.bin`

The `TigerDMGC` cartridge string identifies the image, and the header gives the entry bank and the icon location.

[Game.com cartridge documentation](https://github.com/simontime/gcdocs/blob/main/cart.md)

### Timex Sinclair 1000 / 1500

#### Timex Sinclair 1510 Command Cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`, `.bin`

Headerless dumps require real ROMs to establish detection heuristics.

### Timex Sinclair 2068

#### Timex Sinclair 2068 / TC2068 Dock cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.dck`

Starts with a 9-byte Warajevo DCK header (1-byte bank type `0x00` DOCK, `0xFE` EXROM, or `0xFF` HOME followed by eight
page-presence bytes for the 8 KiB banks) followed by the present 8 KiB ROM/RAM pages.

[libspectrum DCK reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/dck.c)

### Zeebo

#### Zeebo extracted BREW application

- **Support Planned**: Documentation Required
- **File Extensions**: `.mod`, `.mif`

An extracted game pairs `mod/<id>/<name>.mod` with `mif/<id>.mif` and may include companion resources or extension
modules. The MIF starts with little-endian `0x0011` and has a section table with application class IDs. Retail
modules have `BREW` at offset `0x08` and ARM code after a 64-byte header. Headerless modules have no documented
Zeebo-specific identifier, and fields at `0x14`–`0x3F` in the retail header are still unconfirmed. No freely licensed
sample was found.

[Zeebo developer guide](https://www.tripleoxygen.net/files/devices/zeebo/doc/ZeeboDeveloperGuide0.97.pdf),
[Zeebx Core module parser](https://github.com/ZeebxTeam/zeebx-core/blob/196fde92aea1eecbaa8e6cc743768c5a9d28744a/src/formats/modfile.rs),
[Zeebx Core manifest parser](https://github.com/ZeebxTeam/zeebx-core/blob/196fde92aea1eecbaa8e6cc743768c5a9d28744a/src/formats/miffile.rs),
[rcheevos module and manifest pairing](https://github.com/RetroAchievements/rcheevos/pull/564)

#### Zeebo zipped BREW application

- **Support Planned**: Documentation Required
- **File Extensions**: `.zip`

A ZIP archive holds the extracted game's `mod/<id>/<name>.mod` and `mif/<id>.mif` files, optionally inside a
common enclosing directory. ZIP member paths and matching IDs identify the module and manifest pair. Reliable
detection of archives containing headerless modules needs the same Zeebo-specific identifier as the extracted layout.
No freely licensed sample archive was found.

[Zeebx archive reader](https://github.com/ZeebxTeam/zeebx-emu/blob/b51116beccfd7eac79483adf25fde0e35aa60c6a/src/loader/archive.rs),
[rcheevos archive member pairing](https://github.com/RetroAchievements/rcheevos/pull/564)

## Patch formats

### Sega Saturn

#### SSP

- **Read Support**: No
- **Write Support**: No
- **Support Planned**: No

SSP (Sega Saturn Patcher) is a proprietary, undocumented format used by the closed-source Sega Saturn Patcher tool.
Rather than operating on a single flat binary stream, SSP packages disc-level modifications—such as ISO 9660 file
replacements, multi-track layout handling, and disc rebuilding—that are incompatible with how FRIT handles patches.
