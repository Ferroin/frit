# Unsupported formats

These formats are recognized as formats FRIT could handle, but are not currently supported. Each entry notes whether
support is planned. `Documentation Required` indicates that the layout needs a usable format description.
`Actual ROMs Required` indicates that representative files are needed to establish or verify detection and parsing.
Entries may link to documentation of the format and list freely licensed sample files in it, each with its license.
Formats are grouped by kind and platform.

## ROM formats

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

#### Acorn BBC Micro / Master / Electron cassette image in CSW format

- **Support Planned**: Yes
- **File Extensions**: `.csw`

Compressed Square Wave pulse-train container starting with the 23-byte `Compressed Square Wave\x1A` signature,
followed by version (`1.01` or `2.00`), sample rate, compression type (`RLE` or `Z-RLE`), polarity flags, and encoded
pulse durations.

[MAME CSW cassette reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/csw_cas.cpp)

### Amstrad CPC / Sinclair ZX Spectrum

#### Amstrad CPC / Sinclair ZX Spectrum sound rip in AY format

- **Support Planned**: Yes
- **File Extensions**: `.ay`

Big-endian sound rip container starting with `ZXAYEMUL` (or `ZXAYAMAD`), followed by file and player versions, relative
16-bit pointers to author and miscellaneous strings, song count and default song indices, and a song table referencing
per-song Z80 memory blocks and playback parameters.

[AY File Format specification](https://vgmrips.net/wiki/AY_File_Format),
[Game Music Emu](https://github.com/libgme/game-music-emu),
[Libretro Game Music Emu documentation](https://docs.libretro.com/library/gme/)

### Amstrad PCW

#### Amstrad PCW disk image in DSK format

- **Support Planned**: Yes
- **File Extensions**: `.dsk`

Standard CPCEMU DSK image starting with the 256-byte `MV - CPC` disk information block and fixed-size tracks,
identified for Amstrad PCW by the 16-byte PCW disk specification in Track 0, Side 0, Sector 1 (format `0x00`, `0x03`, or
`0xE5`-filled 173 KiB default) and, on bootable disks, a boot sector checksum of `0xFF`.

[Amstrad CP/M disc formats](https://www.seasip.info/Cpm/amsform.html),
[Libretro ZEsarPCW documentation](https://docs.libretro.com/library/zesarpcw/)

#### Amstrad PCW disk image in extended DSK format

- **Support Planned**: Yes
- **File Extensions**: `.dsk`

Extended CPCEMU DSK image starting with the 256-byte `EXTENDED CPC DSK File` disk information block with per-track size
tables and per-sector recorded lengths, identified for Amstrad PCW by the Track 0, Side 0, Sector 1 disk specification
and `0xFF` boot sector checksum as for standard DSK images.

[Amstrad CP/M disc formats](https://www.seasip.info/Cpm/amsform.html),
[Libretro ZEsarPCW documentation](https://docs.libretro.com/library/zesarpcw/)

### Apple II

#### Apple II program in APL format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.apl`

A little-endian load address and length precede the binary program, optionally padded to a 256-byte
boundary. Representative files are needed to validate detection of this signatureless header.

[Libretro core documentation](https://docs.libretro.com/library/applewin/),
[Format documentation](https://github.com/AppleWin/AppleWin/blob/d3c98baeca3d1b79651080fcc0fb8a4528bf0b78/source/DiskImageHelper.cpp)

#### Apple II flux disk image in A2R format

- **Support Planned**: Yes
- **File Extensions**: `.a2r`

Chunk-based raw magnetic flux capture starting with the 8-byte signature `A2R2` or `A2R3` followed by
`0xFF 0x0A 0x0D 0x0A` and little-endian tagged chunks. The `INFO` chunk records disk type, write-protection, and creator
metadata, `META` holds key-value tags, and `STRM` (v2) or `RWCP`/`SLVD` (v3) hold flux transition timings.

[Applesauce A2R 3.x Disk Image Reference](https://applesaucefdc.com/a2r/),
[Applesauce A2R 2.x Disk Image Reference](https://applesaucefdc.com/a2r2-reference/)

#### Apple II cassette image in ACI format

- **Support Planned**: Documentation Required
- **File Extensions**: `.aci`

Digital cassette tape image format loaded by POM2 alongside `.wav` recordings without a documented magic header. A
specification of the exact `.aci` binary container layout and representative freely licensed `.aci` samples are needed
to establish detection and parsing.

[POM2 Apple II emulator](https://github.com/habib256/pom2),
[Libretro POM2 documentation](https://docs.libretro.com/library/pom2/)

#### Apple II archive and disk image in NuFX (ShrinkIt) format

- **Support Planned**: Yes
- **File Extensions**: `.shk`, `.sdk`, `.bxy`, `.sea`

NuFX (ShrinkIt) archive starting with a 48-byte `NuFile` master header carrying a CRC, record count, timestamps,
version, and master EOF, followed by `NuFx` record headers and compressed file or disk-image (`.sdk`) threads. `.bxy`
prepends a 128-byte Binary II header (`0x0A 0x47 0x4C`, `0x02` at offset `0x12`), and `.sea` prepends a self-extracting
executable stub before the `NuFile` header.

[CiderPress II NuFX Format Notes](https://ciderpress2.com/formatdoc/NuFX-notes.html),
[CiderPress II Binary II Format Notes](https://ciderpress2.com/formatdoc/BinaryII-notes.html)

#### Apple II disk image in Disk Copy 4.2 format

- **Support Planned**: Yes
- **File Extensions**: `.dc`, `.dc42`, `.image`

Uses the same 84-byte Disk Copy 4.2 header as Macintosh images (Pascal disk name, big-endian data and tag sizes,
checksums, encoding, and `0x0100` magic at offset `0x52`), followed by sector data and optional tags. Apple II images
are distinguished by format byte `0x24` (800 KiB Apple II GCR) or by a ProDOS or Apple DOS filesystem in the payload
when format byte `0x22` is used.

[CiderPress II Disk Copy Format Notes](https://ciderpress2.com/formatdoc/DiskCopy-notes.html),
[Libretro POM2 documentation](https://docs.libretro.com/library/pom2/)

### Apple Macintosh

#### Apple Macintosh raw disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dsk`, `.img`, `.hvf`

Headerless images store a linear stream of disk sectors and can contain MFS or HFS volumes.
Representative floppy and larger volume images are needed to validate filesystem and geometry checks.
Blank images are published, but a free redistribution license was not established.

[Libretro core documentation](https://docs.libretro.com/library/minivmac/),
[Format documentation](https://minivmac.github.io/gryphel-mirror/c/minivmac/hardware.html)

#### Apple Macintosh disk image in Disk Copy 4.2 format

- **Support Planned**: Yes
- **File Extensions**: `.dsk`, `.img`, `.image`, `.dc`, `.dc42`

An 84-byte header includes a Pascal disk name, big-endian data and tag sizes, checksums, and the disk encoding.
The private word at offset `0x52` and the declared sizes identify the image. Sector data and optional tags follow.

[Libretro core documentation](https://docs.libretro.com/library/minivmac/),
[Format documentation](https://ciderpress2.com/formatdoc/DiskCopy-notes.html)

### Apple Pippin

#### Apple Pippin disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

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

#### Apple Pippin disc image in ISZ format

- **Support Planned**: Yes
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)

The `IsZ!` header identifies the compressed image. Chunks use zlib, bzip2, stored, or all-zero data.
Platform identification uses the decoded ISO image. FRIT has no selection path for this format.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

#### Apple Pippin disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `PippinAuthenticationFile` file in the root directory of the HFS volume, which lies within
an Apple Partition Map.

#### Apple Pippin disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: FRIT has no selection path for this format.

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

The only catalogued dump, MAME's 351,232-byte Atmark Adapter-A disk, matches neither a raw 400K, 800K, or 1440K
Macintosh floppy image nor a Disk Copy 4.2 image (an 84-byte header followed by 512-byte sectors and optional 12-byte
tags). Real dumps are needed to identify the container format and establish Pippin-specific detection.

[MAME Pippin floppy software list](https://github.com/mamedev/mame/blob/954def46685cd0276671138fbd032036b1a771fb/hash/pippin_flop.xml)

### Aquaplus P/ECE

#### Aquaplus P/ECE flash image in PFI format

- **Support Planned**: Yes
- **File Extensions**: `.pfi`

The `1IFP` signature at byte 0 identifies the little-endian PFI1 header. A 32-bit offset at byte 4 locates the
flash payload after the system information block. The payload contains the kernel and PFFS application storage
in a 512 KiB or 2 MiB flash layout.

[Libretro piece-emu core](https://docs.libretro.com/library/piece/),
[piemu PFI specification](https://github.com/autch/piemu#readme),
[piece-emu PFI writer](https://github.com/autch/piece-emu/blob/7396eafbacb71ff30ee3ddfe9d22177d9bbbfc94/src/tools/mkpfi.c)

### Atari 8-bit computers

#### Atari 8-bit computer raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`, `.bin`

Headerless cartridge dumps whose bank-switching scheme can only be inferred from size and contents. Real dumps across
cartridge types are needed to establish and validate detection heuristics.

[Atari800 CART format documentation](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/DOC/cart.txt)

#### Atari 8-bit computer disk image in XFD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.xfd`

Headerless raw sector images that can only be distinguished from other raw dumps by size and boot sector contents. Real
dumps are needed to validate detection heuristics.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer disk image in PRO format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.pro`

APE ProSystem images carry a 16-byte header followed by 12-byte sector headers and 128-byte sectors, including phantom
and duplicate sector records. Real `.pro` dumps are needed to verify detection and variant handling across APE versions.

[Atari800 SIO disk reader](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/src/sio.c)

#### Atari 8-bit computer sound rip in SAP format

- **Support Planned**: Yes
- **File Extensions**: `.sap`

Atari 8-bit POKEY sound rip beginning with a `SAP` header line followed by ASCII metadata tags (`AUTHOR`, `NAME`,
`DATE`, `TYPE`, `INIT`, `PLAY`, `SONGS`, `DEFSONG`, `FASTPLAY`, `STEREO`, `TIME`) and a 6502 binary payload.

[SAP file format specification](https://asap.sourceforge.net/sap.html),
[Game Music Emu](https://github.com/libgme/game-music-emu),
[Libretro Game Music Emu documentation](https://docs.libretro.com/library/gme/)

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

#### Atari Jaguar executable with legacy RAM load header

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.abs`, `.prg`

An older `0x601A` executable variant carries an absolute load address at offset `0x1C` and
payload at `0x20`. Representative files are needed to establish positive detection distinct
from standard DRI and Jaguar Server headers.

[Libretro core documentation](https://docs.libretro.com/library/virtual_jaguar/),
[Format documentation](https://github.com/libretro/virtualjaguar-libretro/blob/cf21e71681b244439e17762811c52b12cd534c64/src/core/file.c)

### Atari Jaguar CD

#### Atari Jaguar CD disc image in BigPImage format

- **Support Planned**: Documentation Required
- **File Extensions**: `.bigpimg`

Proprietary single-file compressed disc image format created and loaded by the closed-source BigPEmu emulator. A
specification or source-level description of the file header, table of contents, sector storage, and compression layout
is required, along with representative `.bigpimg` samples to verify detection and parsing.

[BigPEmu User Manual](https://www.richwhitehouse.com/jaguar/index.php?content=userman#bigpimg),
[BigPEmu FAQ](https://www.richwhitehouse.com/jaguar/index.php?content=faq#q_nochuds)

### Atari ST

#### Atari ST HatariB GEMDOS hard disk directory in GEM format

- **Support Planned**: Yes
- **File Extensions**: Marker `.gem` and adjacent directory sharing the `.gem` file's base name

HatariB uses an empty or dummy `.gem` marker file next to a host directory of the same base name to mount that
directory as an emulated GEMDOS hard drive. Detection relies on the `.gem` extension and the matching sibling directory;
FRIT has no selection path for this format.

[HatariB repository](https://github.com/bbbradsmith/hatariB)

### Bandai / Benesse Pocket Challenge V2

#### Bandai / Benesse Pocket Challenge V2 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.pc2`

Cartridge ROM dumps built on WonderSwan-derived hardware that carry the standard 16-byte WonderSwan footer; no Pocket
Challenge V2 identifier in it is documented. Real dumps are needed to establish header or content checks that
distinguish them from ordinary WonderSwan cartridges.

[WSdev ROM header documentation](https://ws.nesdev.org/wiki/ROM_header)

### Bandai Playdia

#### Bandai Playdia disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Mode 2 CD-ROM disc images catalogued by Redump; discs are identified by their ISO 9660 volume and Playdia-specific
boot data.

#### Bandai Playdia disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Mode 2 CD-ROM disc images stored in CHD format; discs are identified by their ISO 9660 volume and Playdia-specific
boot data.

#### Bandai Playdia disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: FRIT has no selection path for this format.

Mode 2 CD-ROM disc images described by a cdrdao TOC file; discs are identified by their ISO 9660 volume and
Playdia-specific boot data.

#### Bandai Playdia disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Mode 2 CD-ROM disc images in CloneCD format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

#### Bandai Playdia disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: FRIT has no selection path for this format.

Mode 2 CD-ROM disc images in MDS/MDF format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

#### Bandai Playdia disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Mode 2 CD-ROM disc images in Nero NRG format; discs are identified by their ISO 9660 volume and Playdia-specific boot
data.

#### Bandai Playdia disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Single-track Playdia CD-ROM disc image accepted by PlaydiaEmu alongside BIN/CUE, holding an ISO 9660 volume and
Playdia-specific CD-XA and boot data.

[PlaydiaEmu repository](https://github.com/AloysHF/PlaydiaEmu),
[Libretro PlaydiaEmu documentation](https://docs.libretro.com/library/playdiaemu/)

### Bandai Tamagotchi P1

#### Bandai Tamagotchi P1 program ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.b`, `.bin`, `.rom`

A 12,288-byte program image stores 6,144 instructions as big-endian 16-bit words with 12 bits
used per word. A representative licensed dump is needed to confirm detection from the padded
words and distinguish other images of the same size.

[Libretro core documentation](https://docs.libretro.com/library/tamalibretro/),
[Format documentation](https://github.com/celerizer/tamalibretro/blob/ea8dd612eaab375a04f976149dc693cb5d208b27/main.c)

### Bandai Terebikko / Mattel See 'N Say Videophone

#### Bandai Terebikko / Mattel See 'N Say Videophone interactive VHS capture

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.avi`, `.m4v`, `.mkv`, `.mov`, `.mp4`, `.mpeg`, `.mpg`, `.ogv`, `.webm`

The decoded audio carries pulse packets on a roughly 7–9 kHz carrier. Packet framing and timing identify
the protocol and yield call and question events, including answer codes. Representative captures from both
systems with intact control audio are needed to validate detection thresholds and distinguish valid packets
from ordinary soundtrack tones.

[TerebikkoEmu control-tone reader](https://github.com/gameblabla/TerebikkoEmu/blob/e63fd0f44976e3a82a57a5b32c2fc0710be67ff9/src/core/tb_decode.c)

### BBK Electronic Dictionary

#### BBK electronic dictionary game in GAM format

- **Support Planned**: Documentation Required
- **File Extensions**: `.gam`

The documented layout stores a 6502 entry point at `0x40` and a data offset at `0x42`, and is also used by BBK Longman
4980 / 4988 dictionaries. Support needs a reliable discriminator and a description of the game information block across
device models. No freely licensed GAM sample was found.

[Libretro BBKEmu core documentation](https://docs.libretro.com/library/bbkemu/),
[Libretro GAM4980 core documentation](https://docs.libretro.com/library/gam4980/),
[Format documentation](https://github.com/AloysHF/BBKEmu/blob/4debb45c12ced0fc65da5229a1ee96f7a5fec5e8/docs/Game-File-Formats.md)

### Bit Corporation Gamate

#### Bit Corporation Gamate cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`

Raw cartridge images carry `COPYRIGHT BIT CORPORATION` at offset `0x05` in the standard header.
The header includes a little-endian checksum and jump entries. Obentou checks for repeated headers at
32 KiB boundaries to identify its 4-in-1 banking variant.

[Obentou cartridge reader](https://github.com/yughias/Obentou/blob/a15d618281a26473b7fa3948a2b14a9eb0d67159/src/cores/gamate/gamate.c),
[cc65 Gamate cartridge header](https://github.com/cc65/cc65/blob/02647328e9d19ca765c3b209f619b0320335f2f0/libsrc/gamate/header.s),
[cc65 checksum writer](https://github.com/cc65/cc65/blob/02647328e9d19ca765c3b209f619b0320335f2f0/util/gamate/gamate-fixcart.c),
[MAME Gamate software list](https://github.com/mamedev/mame/blob/master/hash/gamate.xml)

### Casio Loopy

#### Casio Loopy cartridge dump with internal header

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.loopy`

The big-endian header begins at offset zero with pointers into the cartridge window at `0x0E000000`.
Its first two pointers bound the payload covered by the 32-bit sum of 16-bit words at `0x08`.
The SRAM bounds at `0x10` and `0x14` describe the save area.

[Loopy cartridge layout](https://github.com/kasamikona/Loopy-Tools/blob/6909981c145d13d6981e5a13c69ea7b0b7be93b6/Documentation/ROM%20Structure.md),
[LoopyMSE cartridge loader](https://github.com/LoopyMSE/LoopyMSE/blob/ad685455b025d819d275edc84e659950458bd06a/src/sdl/main.cpp),
[No-Intro Loopy dump notes](https://wiki.no-intro.org/index.php?title=Casio_-_Loopy)

#### Casio Loopy headerless cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.loopy`

The 1 MiB addon image retains the cartridge mapping and normal code entry at offset `0x480`.
The original image can be identified by its published No-Intro hash.

[Loopy cartridge layout](https://github.com/kasamikona/Loopy-Tools/blob/6909981c145d13d6981e5a13c69ea7b0b7be93b6/Documentation/ROM%20Structure.md),
[No-Intro Loopy dump notes](https://wiki.no-intro.org/index.php?title=Casio_-_Loopy)

### Casio PV-1000

#### Casio PV-1000 cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.pv`, `.rom`

A headerless Z80 memory image starts at address zero and includes 32-byte character tile patterns.
Obentou selects `.pv` by extension and `.bin` by the 8 or 16 KiB commercial sizes. z88dk also
produces 32 KiB homebrew images, so detection needs extension or known hashes for ambiguous sizes.

[Obentou cartridge reader](https://github.com/yughias/Obentou/blob/a15d618281a26473b7fa3948a2b14a9eb0d67159/src/cores/pv1000/pv1000.c),
[Casio PV-1000 memory and tile layout](https://yughias.github.io/pages/pv-1000/documentation/docs.html),
[z88dk PV-1000 target](https://github-wiki-see.page/m/z88dk/z88dk/wiki/Platform---Casio-PV1000)

Freely licensed samples: [PVong 0.1](https://github.com/joffb/pvong/releases/download/0.1/pvong.bin) (`MIT`, [license](https://github.com/joffb/pvong/blob/a8d044bf3b39122159cf3f174696dea900edf37e/LICENSE.md))

### ChaiLove

#### ChaiLove loose game script

- **Support Planned**: Yes
- **File Extensions**: Entry script `.chai` (conventionally `main.chai`) and optional companion asset files in the same directory

Plain-text ChaiScript game entry script defining ChaiLove callbacks (`load`, `update`, `draw`) and optionally
referencing loose companion assets in the same directory mounted via PhysicsFS. Detection relies on the `.chai`
extension and ChaiLove API structure; FRIT has no selection path for this format.

[Libretro ChaiLove documentation](https://docs.libretro.com/library/chailove/),
[libretro-chailove repository](https://github.com/libretro/libretro-chailove)

### Clydeware GameTank

#### Clydeware GameTank raw cartridge dump in GTR format

- **Support Planned**: Yes
- **File Extensions**: `.gtr`

Headerless cartridge images have documented 8 KiB, 32 KiB, and 2 MiB layouts. Size determines the cartridge mapping,
and the 65C02 vectors at the end of the image can help validate a candidate. The format has no title field.

[Libretro GameTank core](https://docs.libretro.com/library/gametank/),
[GameTank Emulator cartridge mappings](https://github.com/clydeshaffer/GameTankEmulator#how-to-use),
[GameTank SDK](https://github.com/dwbrite/gametank-sdk)

Freely licensed samples: [Draw a pixel tutorial](https://raw.githubusercontent.com/clydeshaffer/GameTankEmulator/fe1fff3b3e9c8cd4e294e622bd571ac41e5b40f5/asm/Tutorial/00_draw_a_pixel.gtr)
(`MIT`, [license](https://github.com/clydeshaffer/GameTankEmulator/blob/fe1fff3b3e9c8cd4e294e622bd571ac41e5b40f5/LICENSE))

### Coleco ADAM

#### Coleco ADAM digital data pack image in DDP format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.ddp`

Gearcoleco reads a headerless 256 KiB pack as sequential 1 KiB blocks. Physical media use center-
or right-directory layouts. Representative images of both layouts are needed to verify reliable recognition
and directory placement. No freely licensed pack image was found.

[Libretro core documentation](https://docs.libretro.com/library/gearcoleco/),
[Format documentation](https://github.com/drhelius/Gearcoleco/blob/c6412a616329fbf01cc5229d7f88db0a04993bb6/src/AdamMedia.cpp)

#### Coleco ADAM floppy disk image in DSK format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dsk`

Gearcoleco reads 160 or 320 KiB sector dumps with 512-byte sectors in an eight-sector interleave.
Representative formatted disks are needed to validate detection against other raw images of the same sizes.
No freely licensed disk image was found.

[Libretro core documentation](https://docs.libretro.com/library/gearcoleco/),
[Format documentation](https://github.com/drhelius/Gearcoleco/blob/c6412a616329fbf01cc5229d7f88db0a04993bb6/src/AdamMedia.cpp)

### Commodore 64DTV

#### Commodore 64DTV flash ROM dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Raw 2 MiB flash ROM images lack a standard container header. Real dumps are needed to establish detection heuristics.

### Commodore 8-bit computers

#### Commodore CMD HD hard disk image in DHD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dhd`

Raw SCSI hard disk images lack a fixed header; real images are needed to verify CMD HD partition and HD DOS detection
heuristics.

#### Commodore PC64 file container in P00 / S00 / U00 / R00 format

- **Support Planned**: Yes
- **File Extensions**: `.p00`, `.s00`, `.u00`, `.r00`

PC64 encapsulated file starting with a 26-byte header (`C64File\0` signature, 16-byte PETSCII filename, and record
size) followed by the raw file payload.

[VICE file formats specification](https://vice-emu.sourceforge.io/vice_17.html)

#### Commodore disk file archive in LyNX format

- **Support Planned**: Yes
- **File Extensions**: `.lnx`, `.lyx`

A short Commodore BASIC program precedes a directory describing member names, file types, and block
counts. The concatenated member data uses 254-byte block boundaries.

[Libretro core documentation](https://docs.libretro.com/library/frodo/),
[Format documentation](https://www.infinite-loop.at/Power64/Documentation/Power64-ReadMe/AE-File_Formats.html)

#### Commodore 64 Tapecart flash image in TCRT format

- **Support Planned**: Yes
- **File Extensions**: `.tcrt`

Little-endian Tapecart flash image starting with the 16-byte `tapecartImage\r\n\x1a` signature and 2-byte version
(`1`), followed by flags at offset `0x28`, an optional 175-byte initial loader, a 4-byte flash length (up to 2 MiB),
and the SPI flash payload.

[Tapecart TCRT Format specification](https://github.com/ikorb/tapecart/blob/master/doc/TCRT%20Format.md),
[Libretro VICE documentation](https://docs.libretro.com/library/vice/)

#### Commodore 8-bit VICE flip list in VFL format

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.vfl` and referenced disk images (such as `.d64`, `.g64`, `.d71`, `.d81`)

Plain-text VICE multi-disk playlist beginning with `# Vice fliplist file` (or `; Vice fliplist file`), followed by
`UNIT <n>` directives and one disk image path per line resolved relative to the descriptor or as absolute paths. FRIT
has no selection path for this format.

[VICE Emulator Documentation](https://vice-emu.sourceforge.io/),
[Libretro VICE documentation](https://docs.libretro.com/library/vice/)

#### Commodore 8-bit emulator snapshot in VSF format

- **Support Planned**: Yes
- **File Extensions**: `.vsf`

Binary VICE machine snapshot starting with the 19-byte `VICE Snapshot File\x1a` signature, major and minor format
version bytes, a 16-byte null-padded machine name (such as `C64`, `VIC20`, `C128`, `PET`, or `CBM-II`), a
`VICE Version\x1a` header, and versioned hardware state modules.

[VICE File Formats Specification](https://vice-emu.sourceforge.io/vice_17.html),
[Libretro VICE documentation](https://docs.libretro.com/library/vice/)

#### Commodore 8-bit VICE-libretro command file in CMD format

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.cmd` and referenced media images

Plain-text command-line option file loaded by `vice-libretro` containing VICE flags and paths to disk, tape, or
cartridge images without a fixed signature. Detection relies on the `.cmd` extension and recognized VICE flags; FRIT
has no selection path for this format.

[libretro/vice-libretro](https://github.com/libretro/vice-libretro),
[Libretro VICE documentation](https://docs.libretro.com/library/vice/)

### Commodore Amiga

#### Commodore Amiga floppy disk image in HxC MFM format

- **Support Planned**: Yes
- **File Extensions**: `.mfm`

HxC Floppy Emulator MFM bitstream container starting with the 7-byte `HXCMFM\0` signature, followed by little-endian
track count, side count, RPM, bitrate, interface type, a track list offset, and per-track MFM bitstream data.

[MAME HxC MFM disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/hxcmfm_dsk.cpp)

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

- **Support Planned**: Yes
- **File Extensions**: `.ipf`

IPF files start with a 12-byte `CAPS` record followed by a 96-byte `INFO` record whose four big-endian platform fields
include `1` for Amiga images; `IMGE` records describe each track and `DATA` records hold its block descriptors and
encoded data. The Software Preservation Society has not published a specification, but a third-party description covers
every record type. No freely licensed Amiga IPF samples are available.

[IPF documentation by Jean Louis-Guérin](https://www.kryoflux.com/download/ipf_documentation_v1.6.pdf),
[MAME IPF reader](https://github.com/mamedev/mame/blob/0e882c0f2b4347476bbe35ccb8ca6aec1617cd05/src/lib/formats/ipf_dsk.cpp)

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

#### Commodore Amiga software package in RP9 format

- **Support Planned**: Yes
- **File Extensions**: `.rp9`

A ZIP package is identified by its `rp9-manifest.xml` member. The manifest describes title metadata,
emulation requirements, and packaged media such as floppy and hard disk images.

[Libretro core documentation](https://docs.libretro.com/library/amiberry/),
[Format documentation](https://www.amigaforever.com/kb/15-122)

#### Commodore Amiga unpacked WHDLoad installation

- **Support Planned**: Yes
- **File Extensions**: Loader `.slave`, optional Workbench icon `.info`, game data files

An unpacked installation groups the WHDLoad loader with its game data. The loader carries the
`WHDLOADS` signature in its code hunk. An optional Workbench icon associates a loader through
its `SLAVE` tool type.

[Libretro core documentation](https://docs.libretro.com/library/puae/),
[Format documentation](https://www.whdload.de/docs/en/howto.html)

#### Commodore Amiga emulator configuration in UAE format

- **Support Planned**: Yes
- **File Extensions**: `.uae`

Plain-text `key=value` configuration file (with `#` comments) used by WinUAE, PUAE, and Amiberry to specify Amiga
hardware parameters, Kickstart ROMs (`kickstart_rom_file`), floppy and hard disk paths (`floppy0`, `hardfile`), and UI
metadata (`description`). Detection relies on the `.uae` extension and recognized UAE option keys.

[libretro/libretro-uae](https://github.com/libretro/libretro-uae),
[Amiberry repository](https://github.com/BlitterStudio/amiberry)

### Commodore Amiga CD32

#### Commodore Amiga CD32 disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in ISZ format

- **Support Planned**: Yes
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)

The `IsZ!` header identifies the compressed image. Chunks use zlib, bzip2, stored, or all-zero data.
Platform identification uses the decoded ISO image. FRIT has no selection path for this format.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

#### Commodore Amiga CD32 disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore Amiga CD32 disc image in Nero NRG format

- **Support Planned**: Yes
- **File Extensions**: `.nrg`

Discs are identified by the `CD32.TM` trademark file in the root directory of the ISO 9660 volume.

### Commodore CBM-II

#### Commodore CBM-II raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Raw headerless cartridge dumps require real ROMs to establish detection heuristics.

### Commodore CDTV

#### Commodore CDTV disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in ISZ format

- **Support Planned**: Yes
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)

The `IsZ!` header identifies the compressed image. Chunks use zlib, bzip2, stored, or all-zero data.
Platform identification uses the decoded ISO image. FRIT has no selection path for this format.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

#### Commodore CDTV disc image in cdrdao TOC format

- **Support Planned**: Yes
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

Discs are identified by the `CDTV.TM` trademark file in the root directory of the ISO 9660 volume.

#### Commodore CDTV disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: FRIT has no selection path for this format.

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

### Commodore VIC-20

#### Commodore VIC-20 raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.20`, `.40`, `.60`, `.a0`, `.b0`, `.bin`, `.rom`, `.prg`

Only `$A000` block dumps carry the `A0CBM` autostart signature; other block dumps lack a uniform header and require
real ROMs to establish detection heuristics.

### Connor VideoSmarts

#### Connor VideoSmarts interactive VHS capture

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.avi`, `.m4v`, `.mkv`, `.mov`, `.mp4`, `.mpeg`, `.mpg`, `.ogv`, `.webm`

Audio on 8 and 9 kHz carriers encodes repeated four-bit answer words, with two answer bits between
start and stop marks. The decoder also handles an optional trailing burst and extended stop mark.
Captures covering both carriers and trailing-mark variants are needed to validate identification and timing.

[TerebikkoEmu VideoSmarts tone reader](https://github.com/gameblabla/TerebikkoEmu/blob/e63fd0f44976e3a82a57a5b32c2fc0710be67ff9/src/core/tb_decode.c#L289)

### Coolbar

#### Coolbar application in CBE format

- **Support Planned**: Documentation Required
- **File Extensions**: `.cbe`

CBE applications package ARM or Thumb executables and named resources in sections separated by eight
`FE` bytes. Documentation is needed for reliable outer-section detection across the installed-package
and byte-order variants. No freely licensed CBE sample was found.

[Libretro Coolbar core](https://docs.libretro.com/library/coolbaremu/),
[CoolbarEmu file format notes](https://github.com/AloysHF/CoolbarEmu/blob/6e715af40bbb8c3710186f843e11173cb2b61460/docs/Game-File-Formats.md)

### Dingoo A320

#### Dingoo A320 application in CCDL format

- **Support Planned**: Yes
- **File Extensions**: `.app`

A `CCDL` header starts a package with import and export descriptors and a `RAWD` descriptor at
`0x60`. The RAWD metadata identifies the MIPS32 program and supplies its entry point and size.

[Libretro core documentation](https://docs.libretro.com/library/dingooemu/),
[Format documentation](https://github.com/AloysHF/DingooEmu/blob/1992af8c08b48fffa42ea3f65e5610b6655580b3/crates/dingooemu-core/src/package.rs)

### Elektor TV Games Computer

#### Elektor TV Games Computer program in PGM format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.pgm`

Headerless memory image of 2,308 to 8,192 bytes in which each file offset is the matching address: byte `0x00` is
`0x00`, bytes `0x01`–`0x02` hold a big-endian execution address within the file, program data occupies
`0x08C0`–`0x15FF`, and files longer than `0x1FC0` bytes also carry PVI register values at `0x1F50`–`0x1FAF`. Detection
rests on these weak constraints, and real `.pgm` files are needed to validate it; WinArcadia has dropped the format and
no freely licensed samples were found.

[MAME TV Games Computer quickload](https://github.com/mamedev/mame/blob/774a180df2b6ef9c53e48337792256817c50f768/src/mame/interton/vc4000.cpp)

### Elektronika BK

#### Elektronika BK cassette program in BIN format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Little-endian 16-bit load address and payload length precede the program bytes. The emulator
generates the tape name and block checksum while streaming the file. Representative files are
needed to establish how reliably the header distinguishes this format from other BIN files.

[Libretro core documentation](https://docs.libretro.com/library/bk/),
[Format documentation](https://github.com/libretro/bk-emulator/blob/92042a753289cedf05e7e6bd8e75849f83e48966/tape.c)

### Enterprise 64 / 128

#### Enterprise cassette image in ep128emu TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

The signature `02 75 CD 72 1C 44 51 26` starts a 4 KiB header with the sample rate, bit depth,
and cue positions. Packed PCM samples follow the header.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://github.com/libretro/ep128emu-core/blob/6af5d03de220e6effcd0ffcd99e0fb8e8c77cc9e/src/tape.cpp)

#### Enterprise cassette image in EPTE TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

A 512-byte header stores little-endian chunk offsets and an `ENTERPRISE 128K TAPE FILE` identification
field at byte 128. The offsets locate the tape chunks following the header.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://github.com/libretro/ep128emu-core/blob/6af5d03de220e6effcd0ffcd99e0fb8e8c77cc9e/src/tape.cpp)

#### Enterprise cassette image in TAPir TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

A 512-byte offset table is followed by a chunk beginning with `00 6A`. Header offsets locate the
first blocks in tape files. Further blocks are found using their embedded lengths.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://github.com/libretro/ep128emu-core/blob/6af5d03de220e6effcd0ffcd99e0fb8e8c77cc9e/src/tape.cpp)

#### Enterprise compressed program in DTF format

- **Support Planned**: Documentation Required
- **File Extensions**: `.dtf`

ZozoTools loads this compressed Enterprise content. Support needs a description of reliable file
identification, compressed block framing, and the supported compression variants. No freely licensed
DTF sample was found.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://www.ep128.hu/Ep_Emulator_eng.htm)

#### Enterprise 64 / 128 program in EXOS module format

- **Support Planned**: Yes
- **File Extensions**: `.bas`, `.com`, `.trn`, `.128`, or no extension

A file contains one or more modules. Each starts with a 16-byte header with a zero first byte and
the module type in the second byte. Its type-specific fields describe the payload, such as a machine-code
program or tokenized IS-BASIC program.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://ep128.hu/Ep_Konyv/Exos.htm)

#### Enterprise 64 / 128 cassette recording in WAV format

- **Support Planned**: Yes
- **File Extensions**: `.wav`

Mono PCM audio records pulse-width encoded cassette data. The EXOS cassette protocol defines two
transfer speeds, lead-in and sync pulses, and checksummed blocks.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://ep128.hu/Ep_Konyv/Exos.htm)

#### Enterprise 64 / 128 disk image in DSK format

- **Support Planned**: Yes
- **File Extensions**: `.dsk`

CPCEMU DSK container starting with a 256-byte Disk Information Block (`MV - CPC` signature) giving track and side counts
and a fixed track size, followed by 256-byte `Track-Info\r\n` headers with sector descriptors and raw sector data.

[MAME DSK disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/dsk_dsk.cpp)

#### Enterprise 64 / 128 disk image in extended DSK format

- **Support Planned**: Yes
- **File Extensions**: `.dsk`

Extended CPCEMU DSK container starting with a 256-byte Disk Information Block (`EXTENDED CPC DSK File\r\nDisk-Info\r\n`
signature) with a per-track size table, followed by `Track-Info\r\n` headers recording per-sector data lengths and raw
sector data.

[MAME DSK disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/dsk_dsk.cpp)

### Epoch Cassette Vision

#### Epoch Cassette Vision raw two-file cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: Code image `.bin777`, pattern image `.ptn777`, optional bundle `.zip`

The code file is 0xF00 bytes of sequential big-endian instruction words. The pattern file contains
either 0x4D0 bytes of packed character patterns or 0x340 bytes with the formatted pattern header.
Real paired dumps are needed to validate detection of the headerless layout. No freely licensed pair was found.

The code and pattern images share a basename when stored beside each other. A ZIP bundle may contain one
file of each role without matching basenames. FRIT has no selection path for this format.

[Libretro Epoch Cassette Vision core](https://docs.libretro.com/library/pd777/),
[PD777 ROM structure reader](https://github.com/mittonk/PD777/blob/13910d1cf8b139b7560fc61f7a2e0f6c95e407e5/source/core/romSetup.cpp)

#### Epoch Cassette Vision formatted two-file cartridge image

- **Support Planned**: Yes
- **File Extensions**: Code image `.bin777`, pattern image `.ptn777`, optional bundle `.zip`

The code file starts with `_CassetteVision_000` followed by an ASCII version digit.
Versions 0 and 1 store controller mappings and a title before address and instruction pairs at offset 0x100.
The pattern image stores character graphics using either the packed raw layout or the formatted
`*CassetteVision*0000` layout.

The files share a basename when stored beside each other. A ZIP bundle may contain one file of each role
without matching basenames. FRIT has no selection path for this format.

[Libretro Epoch Cassette Vision core](https://docs.libretro.com/library/pd777/),
[PD777 ROM structure reader](https://github.com/mittonk/PD777/blob/13910d1cf8b139b7560fc61f7a2e0f6c95e407e5/source/core/romSetup.cpp)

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

#### Epoch Super Cassette Vision split cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: First part `.0`, additional parts `.1`, `.2`, and `.3`

The first part is selected as content. The other parts are numbered in cartridge order and share the first
part’s stem and directory. Representative sets are needed to verify valid combinations and bank mapping.

[Libretro core documentation](https://docs.libretro.com/library/emuscv/),
[Format documentation](https://abdess.github.io/retrobios/emulators/emuscv/)

### Fujitsu FM Towns

#### Fujitsu FM Towns raw floppy disk image in alternate geometries

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.img`, `.xdf`

Headerless, cylinder-ordered images outside the documented 77-cylinder HDM geometry. Geartowns recognizes
655,360-, 737,280-, 1,310,720-, and 1,474,560-byte images. A Towns boot sector may start with `IPL4`, and a FAT BIOS
parameter block records the sector geometry. Representative Towns dumps of the alternate geometries, including
nonbootable media, are needed to distinguish them from other platforms' raw FAT disks of the same size.

[Geartowns floppy reader](https://github.com/drhelius/Geartowns/blob/f05914f54da3f20c0dc494d855db1591d430fce4/src/drive/floppy_image.cpp#L48),
[Geartowns supported media](https://docs.libretro.com/library/geartowns/)

### Funtech Super A'Can

#### Funtech Super A'Can cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Headerless raw binary cartridge mask-ROM dump mapped into the Motorola 68000 address space (512 KiB to 4 MiB) with no
internal title or checksum header. Representative dumps are needed to determine whether 68000 vector table values or
cartridge layout cues can heuristically distinguish Super A'Can images from other raw 68000 binaries; no freely
licensed samples were found.

[Super A'Can emulator notes](https://github.com/splash5/superacan-notes),
[Libretro FunACan documentation](https://docs.libretro.com/library/funacan/)

### Galaksija

#### Galaksija memory snapshot in GAL format

- **Support Planned**: Documentation Required
- **File Extensions**: `.gal`

Memory snapshot format loaded by Galaksija emulators and the `galaksija` libretro core (typically a 6,144-byte RAM dump
starting at `0x2800`, distinct from `.gtp` tape images). Authoritative documentation of the exact snapshot layout and
any register-header variants across emulators, along with representative freely licensed `.gal` samples, is required
to establish reliable detection.

[Libretro Galaksija documentation](https://docs.libretro.com/library/galaksija/)

### GamePark GP32

#### GamePark GP32 SmartMedia card image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.smc`

Raw SmartMedia images including the spare area of each page and trailing data not described by any available
documentation. The SmartMedia logical format specification is not publicly available, and real dumps are needed to
establish the layout.

[MAME GP32 driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/gamepark/gp32.cpp)

#### GamePark GP32 executable in FXE format

- **Support Planned**: Yes
- **File Extensions**: `.fxe`

Little-endian ARM executable container starting with `fxe` and a space (`66 78 65 20`), followed by the total file size,
a 1,108-byte (`0x454`) info block size, a 32-byte title at `0x0C`, a 32-byte author at `0x2C`, 16 reserved bytes, and a
32×32 8-bit icon at `0x5C`. The payload size and key length at `0x45C` and `0x460` precede the key, and the payload is
XORed with the key after each key byte is inverted. No freely licensed `.fxe` samples were found.

[b2fxec FXE header writer](https://github.com/devkitPro/gp32-tools/blob/2b34c7ad75597a680df244e250568b4b2aaae2b6/src/b2fxec/headers.h),
[UnFxe FXE parser](https://github.com/devkitPro/gp32-tools/blob/2b34c7ad75597a680df244e250568b4b2aaae2b6/src/b2fxec/unfxe.cpp)

#### GamePark GP32 firmware dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Headerless 512 KiB dumps of the system firmware. Real dumps are needed to establish detection heuristics.

### Gemei A330

#### Gemei A330 application in CCDL format

- **Support Planned**: Yes
- **File Extensions**: `.cc`, `.c2s`, `.c3s`

The `CCDL` package uses `RAWD` metadata to identify an ARM32 program and its ABI. Its import and
export descriptors, load address, and entry point describe the executable for the target firmware.

[Libretro core documentation](https://docs.libretro.com/library/dingooemu/),
[Format documentation](https://github.com/AloysHF/DingooEmu/blob/1992af8c08b48fffa42ea3f65e5610b6655580b3/crates/dingooemu-core/src/package.rs)

### IBM PC / MS-DOS

#### IBM PC / MS-DOS game descriptor in Geardox GDOX format

- **Support Planned**: Documentation Required
- **File Extensions**: `.gdox`

Text-based game descriptor and configuration file used by Geardox to specify machine profiles, execution targets, and
disk setup for an MS-DOS or Windows game directory. A complete specification of the file syntax, supported keys, and
reliable detection rules is required, along with freely licensed sample `.gdox` files.

[Geardox repository](https://github.com/drhelius/Geardox),
[Libretro Geardox documentation](https://docs.libretro.com/library/geardox/)

### Infocom Z-Machine

#### Infocom Z-Machine story file

- **Support Planned**: Yes
- **File Extensions**: `.z1`, `.z2`, `.z3`, `.z4`, `.z5`, `.z6`, `.z7`, `.z8`, `.dat`

Big-endian 64-byte header beginning with the Z-Machine version (`1`–`8`) at offset `0x00`, followed by the release
number (`0x02`), memory-map and table pointers (`0x04`–`0x0F`, `0x18`), a 6-byte ASCII `YYMMDD` serial code
(`0x12`–`0x17`), scaled file length (`0x1A`–`0x1B`), and a 16-bit checksum (`0x1C`–`0x1D`). `.dat` is an older Infocom
extension for the same raw story file layout.

[Z-Machine Standards Document 1.1](https://inform-fiction.org/zmachine/standards/z1point1/sect11.html),
[Libretro MojoZork documentation](https://docs.libretro.com/library/mojozork/)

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

### Java ME

#### SquirrelJME class library container in SQC format

- **Support Planned**: Documentation Required
- **File Extensions**: `.sqc`

SquirrelJME class library container bundling compiled runtime suites for the SquirrelJME virtual machine. Complete
documentation of the binary container header and suite directory layout from SquirrelJME's NanoCoat loader is required
to establish detection and parsing.

[SquirrelJME repository](https://github.com/SquirrelJME/SquirrelJME),
[Libretro SquirrelJME documentation](https://docs.libretro.com/library/squirreljme/)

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

#### Jupiter Cantab Jupiter Ace cassette recording in WAV format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.wav`

A RIFF/WAVE file carries the recorded pilot, sync and bit pulses of a Jupiter Ace cassette.
Recognizing the pulse timings and validating Ace header and data blocks can recover the filename, load address,
length and payload. A reference recording is needed to check pulse tolerances against real tape noise.

[Jupiter Ace tape signal timings](https://www.jupiter-ace.co.uk/doc_AceTapeFormat.html),
[Obentou audio tape reader](https://github.com/yughias/Obentou/blob/a15d618281a26473b7fa3948a2b14a9eb0d67159/src/cores/jace/tape.c),
[z88dk Jupiter Ace WAV output](https://www.z88dk.org/wiki/doku.php?id=platform:jupiterace)

#### Jupiter Cantab Jupiter Ace snapshot in ACE format

- **Support Planned**: Yes
- **File Extensions**: `.ace`

Snapshots store RAM from `0x2000` compressed with `0xED` run-length encoding (terminated by `0xED 0x00`) and store Z80
registers and emulator configuration in the `0x2000–0x23FF` shadow block.

[Jupiter Ace ACE snapshot format FAQ](https://www.jupiter-ace.co.uk/faq_ace_format.html)

### KDDI ezplus

#### KDDI ezplus application package in KJX format

- **Support Planned**: Yes
- **File Extensions**: `.kjx`

The `KJX` signature precedes length-prefixed filename fields and a 16-bit big-endian descriptor length.
The descriptor supplies application metadata, and the remaining bytes form the JAR payload.

[Libretro core documentation](https://docs.libretro.com/library/freej2me_plus/),
[Format documentation](https://github.com/TASEmulators/freej2me-plus/blob/54e98397413a51a158e0494337109a6add79d962/src/org/recompile/mobile/MobilePlatform.java#L684)

### LaserDisc arcade

#### LaserDisc arcade ROM and media set with Daphne framefile

- **Support Planned**: Yes
- **File Extensions**: Framefile `.txt`, ROM archive `.zip`, video `.m2v`, audio `.ogg`, optional frame index `.dat` and options `.commands`

The framefile names the media directory on its first line, followed by starting frame numbers and video
filenames. HypseusHW uses `framefile/<game>.txt` and `roms/<game>.zip` under a shared root. Audio and
frame indexes use the video stem, and the core can generate an index when needed.
FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/hypseushw/),
[Format documentation](https://github.com/Reznnate/hypseushw#how-to-set-up-your-games)

#### LaserDisc arcade game in Singe 1 format

- **Support Planned**: Yes
- **File Extensions**: Launch descriptor `.bat` or framefile `.txt`, script `.singe`, video `.m2v`, audio `.ogg`, optional index `.dat`

The batch file names the Singe script and framefile, which maps frame numbers to video filename paths.
When a framefile is selected, HypseusHW looks for a same-stem batch file beside the framefile directory.
External script assets keep their original relative paths and file extensions.
FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/hypseushw/),
[Format documentation](https://github.com/Reznnate/hypseushw#how-to-set-up-your-games)

#### LaserDisc arcade game in Singe 2 format

- **Support Planned**: Yes
- **File Extensions**: Launch descriptor `.bat`, script `.singe`, video `.mp4`, `.m4v`, or `.mkv`, optional framefile `.txt`

The batch file identifies the Singe script and video. The video provides both frames and audio, and
the script refers to companion assets by their original relative paths. The core can find a same-stem
batch file from a framefile. FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/hypseushw/),
[Format documentation](https://github.com/Reznnate/hypseushw#how-to-set-up-your-games)

#### LaserDisc arcade game in DirkSimple format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: Video `.ogv`, engine Lua scripts `.lua` under `data/games/<game>/`

Ogg Theora/Vorbis video file (`OggS` container) whose filename stem selects a companion Lua game script (`game.lua`) in
DirkSimple's data directory. Representative game setups are needed to determine reliable detection rules distinguishing
DirkSimple media from generic Ogg Theora videos. FRIT has no selection path for this format.

[DirkSimple repository](https://github.com/icculus/DirkSimple),
[Libretro DirkSimple documentation](https://docs.libretro.com/library/dirksimple/)

#### LaserDisc arcade DirkSimple launcher descriptor

- **Support Planned**: Documentation Required
- **File Extensions**: `.dirksimple`

Content extension accepted by the DirkSimple libretro core alongside `.ogv`. Complete documentation of the file syntax,
supported directives, and referenced media layout from the DirkSimple libretro loader is required, along with
representative freely licensed samples.

[DirkSimple repository](https://github.com/icculus/DirkSimple),
[Libretro DirkSimple documentation](https://docs.libretro.com/library/dirksimple/)

### LavaX

#### LavaX program in LAV format

- **Support Planned**: Yes
- **File Extensions**: `.lav`

A 16-byte header starts with `4C 41 56 12`. It records capabilities and display dimensions before
the bytecode, including flags for address width and color depth.

[Libretro LavaX core](https://docs.libretro.com/library/lavaxemu/),
[LavaXEmu LAV format notes](https://github.com/AloysHF/LavaXEmu/blob/eb6934d20096f4deb91e6c334d34be6430dc627e/docs/lavax-format.md)

#### LavaX program package in PAC format

- **Support Planned**: Yes
- **File Extensions**: `.pac`

The `50 41 43 20` signature starts an archive with a little-endian entry count at offset 16. Each entry
has a 64-byte header with its length and GBK path followed by its data. The first LAV entry is the program.

[Libretro LavaX core](https://docs.libretro.com/library/lavaxemu/),
[LavaXEmu PAC reader](https://github.com/AloysHF/LavaXEmu/blob/eb6934d20096f4deb91e6c334d34be6430dc627e/crates/lavaxemu-core/src/package.rs)

### Mattel HyperScan

#### Mattel HyperScan disc image

- **Support Planned**: Yes
- **File Extensions**: Data track `.bin`, optional track descriptor `.cue`, optional package `.zip`

A Mode 1 track stores 2,352-byte sectors and contains ISO 9660 and UDF volume descriptors.
The track can stand alone or be identified by a single-track cue sheet. A ZIP package contains
the cue sheet and its referenced track.

[Libretro core documentation](https://docs.libretro.com/library/hyperscanemu/),
[Format documentation](https://github.com/AloysHF/HyperScanEmu/blob/3e2b8cef5821159531551f97da3cea86f2fefeb4/docs/Game-File-Formats.md)

### MediaTek JRA

#### MediaTek JRA application package in JRA format

- **Support Planned**: Documentation Required
- **File Extensions**: `.jra`

Application package for the MediaTek feature-phone JRA runtime bundling manifests, ARMv5/Thumb executable modules, and
binary resources (`.bin`, `.eda`) in an archive container. Complete documentation of the container signatures, manifest
format, and entry structure across packed and embedded variants, plus representative freely licensed `.jra` samples, is
required.

[JraEmu repository](https://github.com/AloysHF/JraEmu),
[Libretro JraEmu documentation](https://docs.libretro.com/library/jraemu/)

### MediaTek MRE / Vogins VRE

#### MediaTek MRE / Vogins VRE application in VXP format

- **Support Planned**: Documentation Required
- **File Extensions**: `.vxp`

ARMv5TE application binary for MediaTek MRE and Vogins VRE feature phones, occurring in ELF-based, flat, and
zlib/LZMA1-compressed layouts with MRE metadata tags. Complete documentation of the header, tag trailer, and
compression layouts across VRE and MRE versions is required to distinguish `.vxp` files reliably from generic ELF or
raw binaries.

[VxpEmu repository](https://github.com/AloysHF/VxpEmu),
[mre-makefile repository](https://github.com/gtrxAC/mre-makefile),
[Libretro VxpEmu documentation](https://docs.libretro.com/library/vxpemu/)

### Microsoft Windows CE / Windows Mobile

#### Microsoft Windows CE / Windows Mobile installation cabinet with binary manifest

- **Support Planned**: Yes
- **File Extensions**: `.cab`

A Microsoft Cabinet (`MSCF` at offset zero) carries a `.000` member with an `MSCE` header.
The binary tables describe the application name, destination filenames and directories, shortcuts,
registry entries, and platform requirements.

[Windows CE installation cabinet specification](https://files.rsdn.org/10117/wince_cab_format.html),
[PocketHLE installation cabinet reader](https://github.com/j92580498-max/PocketHLE/blob/25d13039d8f0ad3755b441215745a53e382edb1b/crates/pocket-cab/src/lib.rs)

#### Microsoft Windows CE / Windows Mobile installation cabinet with XML manifest

- **Support Planned**: Yes
- **File Extensions**: `.cab`

A Microsoft Cabinet (`MSCF` at offset zero) carries a `_setup.xml` provisioning manifest with
installation characteristics under `wap-provisioningdoc`. The manifest describes the application name, installation directory,
member-to-destination filename mappings, shortcuts, and registry values.

[PocketHLE installation cabinet reader](https://github.com/j92580498-max/PocketHLE/blob/25d13039d8f0ad3755b441215745a53e382edb1b/crates/pocket-cab/src/lib.rs),
[Windows Mobile provisioning example](https://forum.ppcgeeks.com/windows-mobile-software/28124-tutorial-making-cabs-without-wince-cab-manager.html)

### Microsoft Windows CE / Windows Mobile / Tiger Gizmondo

#### Microsoft Windows CE / Windows Mobile / Tiger Gizmondo native ARM executable in PE32 format

- **Support Planned**: Yes
- **File Extensions**: `.dll`, `.exe`

The DOS header points from offset `0x3C` to the `PE\0\0` signature. PE32 optional-header magic
`0x10B`, Windows CE GUI subsystem `9`, and ARM-family machine codes identify native device images.
Headers describe sections, entry point, imports, and resources. The PE layout is shared across these devices.

[Microsoft PE specification](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format),
[PocketHLE PE reader](https://github.com/j92580498-max/PocketHLE/blob/25d13039d8f0ad3755b441215745a53e382edb1b/crates/pocket-pe/src/lib.rs)

Freely licensed samples: [ScummVM 1.5.0 ARM package, scummvm.exe](https://downloads.scummvm.org/frs/scummvm/1.5.0/scummvm-1.5.0-wince.zip) (`GPL-2.0-or-later`, [license](https://raw.githubusercontent.com/scummvm/scummvm/v1.5.0/base/main.cpp))

### Microsoft Xbox

#### Microsoft Xbox disc image in CHD format

- **Support Planned**: Yes
- **File Extensions**: `.chd`

Standalone DVD-style CHD (2,048-byte logical sectors, created with `chdman createdvd`) wrapping either a full Xbox ISO
(XDVDFS game partition at offset `0x18300000`) or an XISO (game partition at offset `0`), supported by `hakuX-lr`.
Detection and certificate parsing follow the existing Xbox ISO and XISO formats via `default.xbe` (`XBEH`).

[hakuX-lr repository](https://github.com/portare-ch/hakuX-lr),
[Libretro hakuX documentation](https://docs.libretro.com/library/hakux/),
[MAME chdman documentation](https://docs.mamedev.org/tools/chdman.html#createdvd)

### Microsoft Xbox 360

#### Microsoft Xbox 360 disc image in ISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Complete optical disc image including the video and security partitions and an XDVDFS game partition (`MICROSOFT*XBOX*MEDIA`
at sector 32 of the game partition), as catalogued by Redump.

[Xenia disc image reader][xenia-disc-image-reader]

#### Microsoft Xbox 360 disc image in XISO format

- **Support Planned**: Yes
- **File Extensions**: `.iso`

Image of only the XDVDFS game partition, identified by the `MICROSOFT*XBOX*MEDIA` magic string at offset `0x10000`
(sector 32) and `0x107EC`.

[Xenia disc image reader][xenia-disc-image-reader]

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

[Xenia XEX2 header definitions][xenia-xex2-header-definitions]

#### Microsoft Xbox 360 game package in STFS format

- **Support Planned**: Yes
- **File Extensions**: `.xcp` or no extension

The signed XContent header begins with `CON `, `LIVE`, or `PIRS`. Its volume type identifies STFS.
A file table and 4 KiB data blocks are interleaved with integrity tables. The content type distinguishes
game packages from profiles and saves.

[Libretro core documentation](https://docs.libretro.com/library/xenia_edge/),
[Format documentation](https://reverseengineering.wiki/index.php/Format%3ASTFS_%28Xbox_360_package%29)

#### Microsoft Xbox 360 game package in SVOD format

- **Support Planned**: Yes
- **File Extensions**: XContent header `.xcp` or no extension, optional numbered `DataNNNN` files

The XContent header identifies the SVOD volume type and the number of data files. For split Games on Demand
titles, the sibling directory named after the header with a `.data` suffix holds numbered fragments.
Their hash tables and data blocks reconstruct the game filesystem.

[Libretro core documentation](https://docs.libretro.com/library/xenia_edge/),
[Format documentation](https://reverseengineering.wiki/index.php/Format%3ASTFS_%28Xbox_360_package%29)

### MicroW8

#### MicroW8 cartridge in UW8 format

- **Support Planned**: Yes
- **File Extensions**: `.uw8`

Byte `0x00` selects the format version: `0x00` is an uncompressed standard WebAssembly binary module (starting with
`\0asm`), while `0x01` is a size-coded packed module with the 8-byte WebAssembly header stripped and omitted sections
supplied from MicroW8's base module template.

[MicroW8 documentation](https://exoticorn.github.io/microw8/),
[MicroW8 repository](https://github.com/exoticorn/microw8),
[Libretro MicroW8 documentation](https://docs.libretro.com/library/microw8/)

### MSX / Sega Master System / Game Gear

#### MSX / Sega Master System / Game Gear sound rip in KSS format

- **Support Planned**: Yes
- **File Extensions**: `.kss`

Little-endian Z80 sound rip starting with `KSCC` (16-byte standard header) or `KSSX` (extended header with extra size
byte at `0x0E`). The header records load, init, and play addresses, data length, bank configuration, and sound chip
flags before the Z80 payload and optional banks.

[KSS File Format specification](https://vgmrips.net/wiki/KSS_File_Format),
[Game Music Emu](https://github.com/libgme/game-music-emu),
[Libretro Game Music Emu documentation](https://docs.libretro.com/library/gme/)

### Multiple platforms

#### Multi-platform sound rip in VGM format

- **Support Planned**: Yes
- **File Extensions**: `.vgm`

Little-endian sample-accurate sound chip register log starting with `Vgm `, EOF offset, BCD version (up to 1.71), sound
chip clock rates, sample and loop counts, and a relative offset to an optional UTF-16 GD3 metadata block, followed by a
command stream ending at `0x66`.

[VGM Specification](https://vgmrips.net/wiki/VGM_Specification),
[Game Music Emu](https://github.com/libgme/game-music-emu),
[Libretro Game Music Emu documentation](https://docs.libretro.com/library/gme/)

### Mythroad

#### Mythroad application package in MRP format

- **Support Planned**: Yes
- **File Extensions**: `.mrp`

Package starting with a 240-byte (or extended) header marked by the 4-byte `MRPG` signature at offset `0x00`,
little-endian file-list, total, and header lengths (`0x04`–`0x0F`), GB2312 internal and display names (`0x10`–`0x33`),
authorization string, app ID, version, and flags (`0x34`–`0x4F`), followed by metadata, a file table, and
GZIP-compressed bytecode (`.mr`) and ARM `.ext` payloads.

[mrpbuilder repository](https://github.com/vmrp/mrpbuilder),
[MrpEmu repository](https://github.com/AloysHF/MrpEmu),
[Libretro MrpEmu documentation](https://docs.libretro.com/library/mrpemu/)

### Namco System 246 / 256

#### Namco System 246 / 256 arcade game descriptor in ACGAME format

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.acgame`, executable `.elf`, security dongle `.bin` or `.ps2`, media image
  (`.chd`, `.img`, `.iso`), optional memory card and SRAM `.bin`

INI-formatted manifest used by PCEE2 and PCSX2 arcade builds with `[game]` (`name`, `gameid`, `platform`) and `[data]`
(`elf`, `dongle`, `mediasrc`, `media`, optional `card`, `sram`) keys linking a Namco System 246/256 game's component
files. FRIT has no selection path for this format.

[pcee2-libretro repository](https://github.com/WizzardSK/pcee2-libretro)

### NEC PC-9800 / PC-9801

#### NEC PC-9800 / PC-9801 floppy disk image in HxC MFM format

- **Support Planned**: Yes
- **File Extensions**: `.mfm`

HxC Floppy Emulator MFM bitstream container starting with the 7-byte `HXCMFM\0` signature, followed by little-endian
track count, side count, RPM, bitrate, interface type, a track list offset, and per-track MFM bitstream data.

[MAME HxC MFM disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/hxcmfm_dsk.cpp)

#### NEC PC-9800 / PC-9801 floppy disk image in TeleDisk (TD0) format

- **Support Planned**: Yes
- **File Extensions**: `.td0`

Sydex TeleDisk container starting with a 12-byte header (`TD` for normal or `td` for LZSS-compressed images) with
version, drive type, stepping, side count, and a 16-bit header CRC, followed by an optional comment block and
track/sector records.

[MAME TeleDisk (TD0) disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/td0_dsk.cpp)

#### NEC PC-9800 / PC-9801 floppy disk image in D88 format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.d88`, `.d98`, `.88d`, `.98d`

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
- **File Extensions**: `.2hd`, `.dup`, `.tfd`, `.xdf`

Headerless raw sector images shared across PC-98 and other Japanese PCs. Actual PC-98 disks are needed to validate
geometry and platform checks.

[PC-98 disk image layout and extension notes](https://github.com/o-p-a/fdimageid)

#### NEC PC-9800 / PC-9801 hard disk image in Virtual98 HDD format

- **Support Planned**: Yes
- **File Extensions**: `.hdd`

A Virtual98 header begins with `VHD1.00` and describes the cylinders, heads, sector size,
and sector count. The raw sector data follows.

[Libretro core documentation](https://docs.libretro.com/library/neko_project_ii_kai/),
[Format documentation](https://github.com/AZO234/NP2kai/blob/5939e0c6d5985c4c08fc70f289a83290e5d3e6f7/fdd/sxsihdd.c)

#### NEC PC-9800 / PC-9801 RaSCSI hard disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.hdn`

A headerless SCSI disk image uses 512-byte sectors and eight surfaces, with 25 or 32 sectors per
track according to controller configuration. Representative images are needed to confirm
detectable geometry and partition cues.

[Libretro core documentation](https://docs.libretro.com/library/neko_project_ii_kai/),
[Format documentation](https://github.com/AZO234/NP2kai/blob/5939e0c6d5985c4c08fc70f289a83290e5d3e6f7/fdd/sxsihdd.c)

#### NEC PC-9800 / PC-9801 NP2kai launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.cmd`, referenced floppy, hard disk, and CD-ROM images

Plain-text UTF-8 command-line script starting with `np2kai` (or listing image paths directly) followed by quoted or
unquoted paths to floppy, hard disk, and CD-ROM images resolved relative to the descriptor or as absolute paths, which
NP2kai mounts by extension. FRIT has no selection path for this format.

[NP2kai repository](https://github.com/AZO234/NP2kai),
[Libretro Neko Project II Kai documentation](https://docs.libretro.com/library/neko_project_ii_kai/)

### Nichibutsu My Vision

#### Nichibutsu My Vision cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.myv`

Headerless raw cartridge ROM dumps; representative dumps are needed to establish size and content detection heuristics.

### Nintendo 3DS

#### Nintendo 3DS executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`, `.axf`

32-bit little-endian ARM (`EM_ARM`) `ET_EXEC` executable providing entry point and `PT_LOAD` segments: `devkitARM`
`.elf` builds link three `0x1000`-aligned segments (`RX`, `R`, `RW`) at `0x00100000` (or `0x14000000`), while CTR SDK
`.axf` builds set `0x80000000` (`PF_ARM_PI`) on code/data segments and append a read-only `.module_id` segment. Real
3DS `.elf` and `.axf` builds are needed to validate heuristic detection without false positives on other ARM32 ELFs.

[3dbrew ARM11 userland memory layout](https://www.3dbrew.org/wiki/Memory_layout#ARM11_User-land_memory_regions),
[makerom code builder](https://github.com/jakcron/Project_CTR/blob/d52c2b0e788c2d085763d7c5dcc4b2edd9ffb7d8/makerom/src/code.c),
[devkitARM 3DS linker script](https://github.com/devkitPro/devkitarm-crtls/blob/1c0c10257c44bbb5a433453bb6bba91582825492/3dsx.ld),
[Azahar ELF loader](https://github.com/azahar-emu/azahar/blob/fd4c9abd98345dbefff9cef07aadaf61ee1f683d/src/core/loader/elf.cpp)

### Nintendo Famicom Disk System

#### Nintendo Famicom Disk System disk image in FDSStick packed raw format

- **Support Planned**: Yes
- **File Extensions**: `.raw03`

Headerless, one side per file, with four two-bit pulse classes packed per byte. Probe both packing orders and the
documented pulse encodings for a gap and sync followed by the `*NINTENDO-HVC*` disk information block and a valid CRC.
Decoded blocks provide the game code, manufacturer, disk and side numbers, file names and lengths, and stored CRCs.

[fdstoolkit packed capture reader and writer](https://github.com/gufranco/fdstoolkit/blob/7be711b97dbec38beafe9cade0bd4d9de88f2525/src/fdstoolkit/codecs/raw.py),
[NESdev disk layout](https://www.nesdev.org/wiki/FDS_disk_format)

Freely licensed samples:
[Calibration side hardware capture](https://raw.githubusercontent.com/gufranco/fdstoolkit/7be711b97dbec38beafe9cade0bd4d9de88f2525/tests/fixtures/fdsstick/calibration-side.raw03)
and [synthetic captures with a weak block](https://raw.githubusercontent.com/gufranco/fdstoolkit/7be711b97dbec38beafe9cade0bd4d9de88f2525/tests/fixtures/captures/weak-block.zip)
(both `MIT`, [license](https://github.com/gufranco/fdstoolkit/blob/7be711b97dbec38beafe9cade0bd4d9de88f2525/LICENSE)).

#### Nintendo Famicom Disk System disk image in FDSStick raw timing format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.raw`

Headerless, one side per file, with one timing count per pulse. Probe candidate size and timing distributions, then
decode through the gap and sync to a CRC-valid disk information block. Decoded blocks supply the same disk metadata and
file records as packed raw captures. Representative older FDSStick exports are needed to validate timing tolerances
and detection against other headerless `.raw` captures, including Quick Disk Copier RAW.

[fdstoolkit pulse timing importer](https://github.com/gufranco/fdstoolkit/blob/7be711b97dbec38beafe9cade0bd4d9de88f2525/src/fdstoolkit/drive/imported.py),
[FDSStick dumping guide](https://dumping.guide/other/nintendo/fds),
[NESdev disk layout](https://www.nesdev.org/wiki/FDS_disk_format)

#### Nintendo Famicom Disk System disk image in MFM bitstream format

- **Support Planned**: Documentation Required
- **File Extensions**: `.mfm`

The FDSloadersaver converter exports an intermediate MFM bitstream for a single side. Once decoded, the FDS gap, sync,
disk information block, and CRC provide candidate detection evidence, and disk and file blocks provide metadata.
The on-file framing, bit order and packing, and end-of-side padding need documentation or a readable reference
implementation. No representative export or freely licensed sample was found.

[FDSloadersaver converter documentation](https://kitahei88.blog.fc2.com/blog-entry-114.html),
[NESdev disk layout](https://www.nesdev.org/wiki/FDS_disk_format)

### Nintendo GameCube / Wii

#### Nintendo GameCube / Wii executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`

32-bit big-endian PowerPC (`EM_PPC`) `ET_EXEC` executable (`e_flags` `0`) giving only entry point and `PT_LOAD`
segments in MEM1 (`0x80003100`–`0x817FFFFF`) or Wii `.stub`/MEM2 (`0x00003400`, `0x90000000`–`0x93FFFFFF`), with no
Nintendo header signature or title metadata. Representative Wii and official SDK `.elf` builds are needed to validate
PowerPC platform detection and Dolphin's `mfspr HID4` Wii-vs-GameCube heuristic.

[WiiBrew ELF documentation](https://wiibrew.org/wiki/ELF),
[WiiBrew memory map](https://wiibrew.org/wiki/Memory_map),
[Dolphin ELF reader](https://github.com/dolphin-emu/dolphin/blob/0318069674bbd7971f0db434fe1f7bd9f1c5750e/Source/Core/Boot/ElfReader.cpp),
[devkitPPC Wii linker script](https://github.com/devkitPro/devkitppc-crtls/blob/11ee160d81704ddf695ed58012f1376768ccb8fc/rvl.ld)

Freely licensed samples:
[`DOL/swiss_r2174.elf` in Swiss v0.7.0](https://github.com/emukidid/swiss-gc/releases/download/v0.7.0/swiss_r2174.tar.xz)
(`GPL-2.0-only`, [license](https://github.com/emukidid/swiss-gc/blob/v0.7.0/LICENSE))

### Nintendo Wii U

#### Nintendo Wii U disc image in WUD format

- **Support Planned**: Yes
- **File Extensions**: `.wud`, `.iso`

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

#### Nintendo Wii U title in Loadiine format

- **Support Planned**: Yes
- **File Extensions**: Executable `.rpx`, optional libraries `.rpl`, metadata `.xml`, and content files

An unpacked title stores the launch executable under `code/`, game assets under `content/`,
and title metadata in `meta/meta.xml`. Detect the title by associating these sibling directories
with the selected executable.

[Libretro core documentation](https://docs.libretro.com/library/cemu/),
[Format documentation](https://www.gamebrew.org/wiki/Loadiine_Wii_U)

#### Nintendo Wii U title in NUS package format

- **Support Planned**: Yes
- **File Extensions**: Metadata `.tmd`, ticket `.tik`, payload `.app`, hashes `.h3`, optional certificate `.cert`

A title metadata file identifies the title and enumerates contents by ID, type, length, and digest.
The corresponding numbered content files and hashes share a directory with the ticket.

[Libretro core documentation](https://docs.libretro.com/library/cemu/),
[Format documentation](https://github.com/libretro/parallel-gx2)

#### Nintendo Wii U homebrew executable in ELF format

- **Support Planned**: Yes
- **File Extensions**: `.elf`

A big-endian PowerPC ELF32 executable carries the entry point and section table. Wii U homebrew can
be recognized using its load addresses and platform-specific metadata.

[Libretro core documentation](https://docs.libretro.com/library/cemu/),
[Format documentation](https://github.com/cemu-project/Cemu/blob/fa7a265e0370d7d740917b1b5a23bae7978133c4/src/Cafe/OS/RPL/elf.cpp)

Freely licensed samples: [Wii U Homebrew Launcher v1.5](https://github.com/dimok789/homebrew_launcher/releases/download/v1.5/homebrew_launcher.v1.5.zip)
(`GPL-3.0-only`, [license](https://github.com/dimok789/homebrew_launcher/blob/v1.5/LICENSE))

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

### NTT DoCoMo i-appli

#### NTT DoCoMo i-appli with text JAM descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.jam`, executable archive `.jar`, optional scratchpad data `.sp` and `.sp0`–`.sp9`

A Shift JIS descriptor stores one key and value per line, including application name, main class,
profile and the JAR location. The JAR is named by the package URL or supplied beside the descriptor.
FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/squirreljme/),
[Format documentation](https://www.docomo.ne.jp/english/binary/pdf/service/developer/make/content/iappli/technical_data/doja/jguideforDoJa3_0_E.pdf)

#### NTT DoCoMo i-appli with binary ADF descriptor

- **Support Planned**: Documentation Required
- **File Extensions**: Descriptor `.adf`, application archive `.jar`, optional security and storage data `.sec`, `.sto`, `.sp`, and `.sp0`–`.sp9`

The binary descriptor stores metadata offsets and lengths, including the main class and package URL.
Support needs reliable identification, an authoritative application-name offset, and confirmation
of companion file naming and associations across device revisions. No freely licensed sample was found.
FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/squirreljme/),
[Format documentation](https://github.com/SquirrelJME/SquirrelJME/blob/5fd091f1690e6e1b9455177fd40d0fb0e092f600/modules/cldc-compact/src/main/java/cc/squirreljme/jvm/launch/__AdfUtils__.java)

### Oberon RISC

#### Oberon RISC raw SD card image

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.dsk`

A full card image maps 512-byte sectors directly, with the Oberon filesystem root directory at
sector `0x80002`. The root directory begins with the little-endian value `0x9B1EA38D`.

[Libretro core documentation](https://docs.libretro.com/library/oberon/),
[Format documentation](https://github.com/pdewacht/oberon-risc-emu/blob/26c8ac5737c71811803c87ad51f1f0d6e62e71fe/src/disk.c)

Freely licensed samples: [Project Oberon SD card image (ZIP)](https://www.projectoberon.net/zip/RISCimg.zip)
(Project Oberon license, [license](https://www.projectoberon.net/wirth/ProjectOberon/license.txt))

#### Oberon RISC filesystem-only disk image

- **Support Planned**: Yes
- **File Extensions**: `.dsk`

A filesystem-only image begins directly with the root directory marker `8D A3 1E 9B`. The emulator
maps the first stored 512-byte sector to sector `0x80002` of a full card image.

[Libretro core documentation](https://docs.libretro.com/library/oberon/),
[Format documentation](https://github.com/pdewacht/oberon-risc-emu/blob/26c8ac5737c71811803c87ad51f1f0d6e62e71fe/src/disk.c)

### Omicron

#### Omicron game cartridge

- **Support Planned**: Documentation Required
- **File Extensions**: `.omicron`

Java/libGDX fantasy console cartridge built by `omicron-player` as a ZIP/JAR-based package of game classes, properties,
and numbered assets. Complete documentation of the required archive entries and manifest or properties keys is required
to distinguish `.omicron` cartridges from ordinary ZIP and JAR archives.

[Omicron repository](https://github.com/msx80/Omicron),
[Libretro Omicron documentation](https://docs.libretro.com/library/omicron/)

### Oric

#### Oric cassette image in CSW format

- **Support Planned**: Yes
- **File Extensions**: `.csw`

Compressed Square Wave pulse-train container starting with the 23-byte `Compressed Square Wave\x1A` signature,
followed by version (`1.01` or `2.00`), sample rate, compression type (`RLE` or `Z-RLE`), polarity flags, and encoded
pulse durations.

[MAME CSW cassette reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/csw_cas.cpp)

#### Oric cassette image in TAP format

- **Support Planned**: Yes
- **File Extensions**: `.tap`

Each block starts with at least three `0x16` sync bytes and `0x24`, followed by a nine-byte header and a
NUL-terminated filename. The header records the type, auto-run flags, and big-endian start and inclusive end addresses
that determine the payload length. An image can hold multiple blocks.

[Oricutron tape reader](https://github.com/pete-gordon/oricutron/blob/002279fce9fa756d1d63cdc40ae97939eb7de7ed/tape.c#L146),
[Euphoric TAP reader][euphoric-tap-reader]

Freely licensed samples: [`locifm.tap` and `libdemo.tap` in the LOCI File Manager release archive][locifm-tap-and-libdemo-tap-in-the-loci-file-manager-release-archive]
(`GPL-3.0-only`, [license grant](https://github.com/xahmol/locifilemanager-v2/blob/v2.0.1/README.md#license))

### Philips P2000T

#### Philips P2000T cassette image in CAS format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.cas`

Images are sequences of 1,280-byte records with a 256-byte header and 1,024-byte data area.
The 32 cassette header bytes begin 48 bytes into each record. Representative cassette images are
needed to validate recognition of header fields across single-program and multi-program media.
No freely licensed cassette image was found.

[Libretro core documentation](https://docs.libretro.com/library/m2000/),
[Format documentation](https://github.com/p2000t/M2000/blob/dd0e04b12526e79ffd4dec27ba8969f36a627e9d/src/P2000.c)

### Pioneer LaserActive

#### Pioneer LaserActive Mixed Media Image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.mmi`

ZIP archives whose `MediaInfo.json` manifest gives the title, catalog ID, region, and system, and lists each disc side
with its sequence, volume, and side numbers and the streams that hold its digital data and analog audio and video. ares
accepts the `MegaLD`, `LD`, `MegaCD`, and `CD` system values but does not handle LD-ROM² images. Real dumps of both
variants are needed to establish the system value and stream layout used for LD-ROM² discs.

[ares LaserActive support](https://ares-emu.net/news/ares-v147-released),
[ares MMI reader](https://github.com/ares-emulator/ares/blob/6b8a58cf4eb86be37a97551d87d4fc9284a92d17/nall/nall/decode/mmi.hpp),
[ares Mega LD loader](https://github.com/ares-emulator/ares/blob/6b8a58cf4eb86be37a97551d87d4fc9284a92d17/mia/medium/mega-ld.cpp)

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

### RPG Maker XP / VX / VX Ace

#### RPG Maker XP / VX / VX Ace project descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.rxproj`, `.rvproj`, or `.rvproj2`, companion `Game.ini`, and `Data/` (`.rxdata`, `.rvdata`, or `.rvdata2`)

Single-line plain-text project marker file containing the engine version string (`RPGXP`, `RPGVX`, or `RPGVXAce`
followed by a version number) that anchors an RPG Maker XP, VX, or VX Ace game directory. FRIT has no selection path
for this format.

[mkxp-z repository](https://github.com/mkxp-z/mkxp-z),
[Libretro mkxp-z documentation](https://docs.libretro.com/library/mkxp-z/)

#### RPG Maker XP / VX / VX Ace game archive in MKXPZ format

- **Support Planned**: Yes
- **File Extensions**: `.mkxpz`

Standard ZIP or 7-Zip archive renamed to `.mkxpz` for `mkxp-z` containing an RPG Maker XP, VX, or VX Ace game directory
(`Game.ini`, `Data/`, `Graphics/`, and optional project descriptor).

[mkxp-z repository](https://github.com/mkxp-z/mkxp-z),
[Libretro mkxp-z documentation](https://docs.libretro.com/library/mkxp-z/)

### Rumbledethumps Picocomputer 6502

#### Rumbledethumps Picocomputer 6502 program in RP6502 format

- **Support Planned**: Yes
- **File Extensions**: `.rp6502`

A shebang containing `rp6502` identifies a file of binary memory chunks and optional named assets.
Text record headers provide destination addresses, byte lengths, and CRC-32 values.

[Libretro core documentation](https://docs.libretro.com/library/rp6502/),
[Format documentation](https://picocomputer.github.io/sdk.html#rom-file-format)

### RVVM

#### RVVM virtual machine configuration

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.rvvm`, referenced firmware, kernel, and disk image files (commonly `.img` or `.bin`)

Line-oriented plain-text configuration file for the RVVM RISC-V virtual machine specifying options such as `rv64`,
`rv32`, `mem=`, `smp=`, `cmdline=`, and relative paths for `bootrom=`, `kernel=`, and `nvme=` drive images. FRIT has no
selection path for this format.

[RVVM repository](https://github.com/LekKit/RVVM),
[Libretro RVVM documentation](https://docs.libretro.com/library/rvvm/)

### ScummVM

#### ScummVM game launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: `.scummvm`

Plain-text launcher file containing a ScummVM game target identifier used to launch a game directory.

[Libretro ScummVM documentation](https://docs.libretro.com/library/scummvm/)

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
- **File Extensions**: `.vmi` descriptor and `.vms` data.
- **File Naming**: The descriptor records the companion’s resource name.
- **ROM Selection**: FRIT has no selection path for this format.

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

### Sega Genesis / Mega Drive

#### Sega Genesis / Mega Drive sound rip in GYM format

- **Support Planned**: Yes
- **File Extensions**: `.gym`

Logged Yamaha YM2612 and SN76489 register-write stream with an optional 428-byte `GYMX` header carrying song, game,
publisher, emulator, dumper, comment, loop start, and optional zlib-packed stream metadata. Headerless files begin
directly with command bytes (`0x00`–`0x03`).

[GYM File Format specification](https://vgmrips.net/wiki/GYM_File_Format),
[Game Music Emu](https://github.com/libgme/game-music-emu),
[Libretro Game Music Emu documentation](https://docs.libretro.com/library/gme/)

### Sega Lindbergh

#### Sega Lindbergh extracted arcade game dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: Game executable `.elf`, `.exe`, or no extension, with companion files

A 32-bit x86 ELF executable is loaded from the extracted game tree, often under `disk0/elf/`.
Companion assets and libraries retain the dumped paths. Representative dumps are needed to establish
recognition rules for the supported title-specific directory layouts.

[Libretro core documentation](https://docs.libretro.com/library/linuxloader/),
[Format documentation](https://github.com/WizzardSK/linuxloader-libretro/blob/libretro/docs/guide-linux.md)

#### Sega Lindbergh Linux Loader launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.lindbergh`, referenced game executable (`.elf`, `.exe`, or extensionless) and companion files

Plain-text launcher file used by `linuxloader-libretro` containing the relative or absolute path to an extracted Sega
Lindbergh game executable. FRIT has no selection path for this format.

[linuxloader-libretro repository](https://github.com/WizzardSK/linuxloader-libretro),
[Libretro Linux Loader documentation](https://docs.libretro.com/library/linuxloader/)

### Sega NAOMI / Atomiswave

#### Sega NAOMI and Atomiswave decrypted cartridge image

- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.dat`

A linear decrypted ROM contains the boot header at the start of its cartridge address space.
The board name identifies the hardware family and the header can supply a game title.

[Libretro Sega NAOMI / Atomiswave core](https://docs.libretro.com/library/flycast/),
[Flycast decrypted cartridge loader](https://github.com/flyinghead/flycast/blob/3ca60892cc2d852cec41a49f9398ec0cf22ed15b/core/hw/naomi/naomi_cart.cpp)

#### Sega NAOMI and Atomiswave decrypted cartridge image with LST descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.lst`, ROM data commonly `.bin` or `.dat` with filenames given by the descriptor

The text descriptor starts with a display name. Following records give a quoted ROM filename and
hexadecimal address and size, separated by commas. Relative ROM paths are resolved beside the descriptor
and the loaded pieces form a decrypted cartridge address space. FRIT has no selection path for this format.

[Libretro Sega NAOMI / Atomiswave core](https://docs.libretro.com/library/flycast/),
[Flycast LST reader](https://github.com/flyinghead/flycast/blob/3ca60892cc2d852cec41a49f9398ec0cf22ed15b/core/hw/naomi/naomi_cart.cpp)

### Sega Saturn

#### Sega Saturn bootable ROM cartridge image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.ss`

Mednafen loads raw bootable cartridge images up to 48 MiB and accepts any file with this extension; it uses a Saturn
system ID (starting with `SEGA SEGASATURN` and followed by the standard security code) at the start of the image only to
select the region, so images need not carry one. Actual dumps are needed to establish detection rules.

[Mednafen Saturn documentation](https://mednafen.github.io/documentation/ss.html),
[Mednafen Saturn loader](https://github.com/libretro-mirrors/mednafen-git/blob/f0ee9d595db68ad5247ba5ac6a8367fdced9c3fc/src/ss/ss.cpp#L1618)

### Sega SF-7000

#### Sega SF-7000 raw floppy image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.sf7`

A headerless 163,840-byte dump stores 640 sectors of 256 bytes each in the standard Sega Disk BASIC
geometry. Representative images are needed to verify filesystem cues for detecting this disk layout.

[Libretro core documentation](https://docs.libretro.com/library/bluemsx/),
[Format documentation](https://www.smspower.org/forums/20446-TransitioningSF7000DumpsToUseSf7DskFormatInsteadOfSf7)

### Sharp X1

#### Sharp X1 floppy disk image in TeleDisk (TD0) format

- **Support Planned**: Yes
- **File Extensions**: `.td0`

Sydex TeleDisk container starting with a 12-byte header (`TD` for normal or `td` for LZSS-compressed images) with
version, drive type, stepping, side count, and a 16-bit header CRC, followed by an optional comment block and
track/sector records.

[MAME TeleDisk (TD0) disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/td0_dsk.cpp)

#### Sharp X1 cassette image in TAP format

- **Support Planned**: Documentation Required
- **File Extensions**: `.tap`

The legacy header stores only a 4-byte little-endian sample rate, while the newer `TAPE` header stores a 17-byte title,
write-protect flag, format flags, sample rate, bit count, and position. Bit 0 of offset `0x1B` selects a speed-limited
sampling mode whose effect on the sample data is undocumented; MAME's reader ignores it and accepts only 8,000 Hz
images. No freely licensed samples are available.

[MAME Sharp X1 TAP reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/x1_tap.cpp)

#### Sharp X1 floppy disk image in D88 format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.d88`, `.88d`

Uses the shared D88 container header and track offset table. Actual Sharp X1 disks are needed to validate platform
identification.

[PC-98 D88 format documentation](https://www.pc98.org/project/doc/d88.html)

#### Sharp X1 raw floppy disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.2d`, `.2hd`, `.dup`, `.dx1`, `.hdm`, `.tfd`, `.xdf`

X Millennium uses the same raw-sector reader for these extensions. Representative disks are needed to validate
geometry and distinguish X1 images from similarly named formats on other systems.

[X Millennium floppy loader](https://github.com/r-type/xmil-libretro/blob/b07506c0cae31d260db28cb079148857d6ca2e93/fdd/fddfile.c)

#### Sharp X1 X Millennium launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.cmd`, referenced floppy disk images

Plain-text command-line launcher script used by the X Millennium libretro core to mount multiple floppy disk images on
startup by listing their paths. FRIT has no selection path for this format.

[xmil-libretro repository](https://github.com/r-type/xmil-libretro),
[Libretro X Millennium documentation](https://docs.libretro.com/library/xmil/)

### Sharp X68000

#### Sharp X68000 floppy disk image in HxC MFM format

- **Support Planned**: Yes
- **File Extensions**: `.mfm`

HxC Floppy Emulator MFM bitstream container starting with the 7-byte `HXCMFM\0` signature, followed by little-endian
track count, side count, RPM, bitrate, interface type, a track list offset, and per-track MFM bitstream data.

[MAME HxC MFM disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/hxcmfm_dsk.cpp)

#### Sharp X68000 floppy disk image in TeleDisk (TD0) format

- **Support Planned**: Yes
- **File Extensions**: `.td0`

Sydex TeleDisk container starting with a 12-byte header (`TD` for normal or `td` for LZSS-compressed images) with
version, drive type, stepping, side count, and a 16-bit header CRC, followed by an optional comment block and
track/sector records.

[MAME TeleDisk (TD0) disk image reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/td0_dsk.cpp)

#### Sharp X68000 disk image in XDF / HDM format

- **Support Planned**: Yes
- **File Extensions**: `.xdf`, `.hdm`, `.2hd`, `.dup`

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

#### Sharp X68000 PX68k launcher descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.cmd`, referenced floppy disk images

Plain-text command-line script starting with `px68k` followed by quoted absolute or relative paths to floppy disk
images to mount into FDD0 and FDD1 at startup. FRIT has no selection path for this format.

[px68k-libretro repository](https://github.com/libretro/px68k-libretro),
[Libretro PX68k documentation](https://docs.libretro.com/library/px68k/)

### Sinclair ZX Spectrum

ZX Spectrum +3 disk images in DSK and extended DSK formats are shared with the Amstrad CPC and are documented under
[Amstrad CPC disk image in DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-dsk-format) and
[Amstrad CPC disk image in extended DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-extended-dsk-format).

#### Sinclair ZX Spectrum Interface 2 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Raw 16 KiB headerless ROMs mapped at `$0000-$3FFF` require real ROMs to establish detection heuristics.

#### Sinclair ZX Spectrum input recording in RZX format

- **Support Planned**: Yes
- **File Extensions**: `.rzx`

Block-structured input recording starting with a 10-byte header (`RZX!` signature, major and minor version bytes, and
4-byte little-endian flags) followed by typed blocks including creator metadata (`0x10`), embedded or external
snapshots (`0x30`), frame instruction-fetch and port-input logs (`0x80`), and optional digital signatures.

[Libretro Fuse documentation](https://docs.libretro.com/library/fuse/)

### SnowFish

#### SnowFish application in SFA format

- **Support Planned**: Yes
- **File Extensions**: Application `.app`, optional resource container `.app`, `.pak`, or `.res`

The `SFA\x19` and `TFA\x19` signatures identify applications with a header containing code and BSS
sizes and a relocation count. Optional resource companions are kept beside the application in their original
layout, with resource containers including `*Res*.app` and files named by their resource role.
FRIT has no selection path for this format.

[Libretro SnowFish core](https://docs.libretro.com/library/snowfishemu/),
[SnowFishEmu file format specification](https://github.com/AloysHF/SnowFishEmu/blob/24f7d5c0928b4cbbe9d3d0683c4f0c800eab2ed5/docs/Game-File-Formats.md)

### Sony PlayStation

#### Sony PlayStation encrypted disc image in PBP format

- **Support Planned**: No
- **File Extensions**: `.pbp`

PlayStation Store releases of PlayStation games for the PSP, PS3, and PS Vita, whose `PSISOIMG0000` disc data is
encrypted with PGD (marked by `\0PGD` at offset 0x400 of the disc data). Decrypting them requires console-specific keys.

[PSP Development Wiki: PBP](https://www.psdevwiki.com/psp/PBP)

### Sony PlayStation 2

#### Sony PlayStation 2 disc image in CISO v2 format

- **Support Planned**: Yes
- **File Extensions**: `.cso`

Uses the same 24-byte `CISO` header as CISO v1 with version byte `2` at offset `0x14`, followed by `(total_blocks + 1)`
32-bit block offsets. Unlike CISO v1, uncompressed blocks are identified by stored size (`>= block_size`), and bit 31 of
compressed block index entries selects raw LZ4 (`1`) or raw DEFLATE (`0`) per block.

[maxcso repository](https://github.com/unknownbrackets/maxcso),
[PCSX2 CsoFileReader](https://github.com/PCSX2/pcsx2/blob/master/pcsx2/CDVD/CsoFileReader.cpp)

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

#### Sony PlayStation 3 disc image in ISZ format

- **Support Planned**: Yes
- **File Extensions**: `.isz` (first segment), `.i01`, `.i02`, … or numbered `.isz` (continuations)

The `IsZ!` header identifies the compressed image. Chunks use zlib, bzip2, stored, or all-zero data.
Platform identification uses the decoded ISO image. FRIT has no selection path for this format.

[EZB Systems ISZ specification](https://www.ezbsystems.com/isz/iszspec.txt), [libMirage ISZ reader](https://github.com/cdemu/cdemu/blob/master/libmirage/filters/filter-isz/filter-stream.c)

#### Sony PlayStation 3 disc dump in JB folder format

- **Support Planned**: Yes
- **File Extensions**: Required disc and boot files include `.sfb`, `.sfo`, and `.bin`. Game files vary.
- **File Naming**: Keep `PS3_DISC.SFB` at the root, `PARAM.SFO` under `PS3_GAME`, and `EBOOT.BIN` under `PS3_GAME/USRDIR`.
- **ROM Selection**: FRIT has no selection path for this format.

JB folder dumps are a decrypted directory tree containing `PS3_DISC.SFB` and `PS3_GAME/USRDIR/EBOOT.BIN` rather than a
single file, and are usually distributed inside an archive.

#### Sony PlayStation 3 executable with adjacent title metadata

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin` executable and `.sfo` title metadata.
- **File Naming**: Keep `EBOOT.BIN` and `PARAM.SFO` in the same directory.
- **ROM Selection**: FRIT has no selection path for this format.

A flat layout pairs `EBOOT.BIN` with an adjacent `PARAM.SFO`. The SFO starts with `\x00PSF` and supplies fields
such as title, title ID, and category. A representative flat PS3 dump is needed to validate PS3 executable detection
and distinguish this layout from arbitrary pairs that use those filenames.

[rcheevos PlayStation 3 file layout](https://github.com/RetroAchievements/rcheevos/blob/v12.5.0/src/rhash/hash_disc.c#L1104),
[PARAM.SFO layout and fields](https://playstationdev.wiki/ps3/PARAM.SFO)

#### Sony PlayStation 3 installed title directory

- **Support Planned**: Yes
- **File Extensions**: `.sfo` title metadata and `.bin` executable. Other title files vary.
- **File Naming**: Keep `PARAM.SFO` at the title root and `EBOOT.BIN` under `USRDIR`.
- **ROM Selection**: FRIT has no selection path for this format.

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

#### Sony PlayStation 3 signed executable in SELF format

- **Support Planned**: Yes
- **File Extensions**: `.self`, `.bin`

A big-endian `SCE` header with a trailing zero byte precedes executable metadata and an ELF64
header. Segment records identify the stored regions, which may be compressed or encrypted.

[Libretro core documentation](https://docs.libretro.com/library/rpcs3/),
[Format documentation](https://playstationdev.wiki/ps3/SELF_-_SPRX)

#### Sony PlayStation 3 standalone executable in ELF format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.elf`

An unwrapped big-endian PowerPC64 ELF contains the entry point and executable segments.
Representative files are needed to establish PlayStation 3 ABI and segment cues that
distinguish these programs from other PowerPC64 ELF executables.

[Libretro core documentation](https://docs.libretro.com/library/rpcs3/),
[Format documentation](https://playstationdev.wiki/ps3/SELF_-_SPRX)

### Sony PlayStation Portable

#### Sony PlayStation Portable disc image in CISO v2 format

- **Support Planned**: Yes
- **File Extensions**: `.cso`

Uses the same 24-byte `CISO` header as CISO v1 with version byte `2` at offset `0x14`, followed by `(total_blocks + 1)`
32-bit block offsets. Unlike CISO v1, uncompressed blocks are identified by stored size (`>= block_size`), and bit 31 of
compressed block index entries selects raw LZ4 (`1`) or raw DEFLATE (`0`) per block.

[maxcso repository](https://github.com/unknownbrackets/maxcso),
[PPSSPP BlockDevices](https://github.com/hrydgard/ppsspp/blob/master/Core/FileSystems/BlockDevices.cpp)

### Sony PlayStation Vita

#### Sony PlayStation Vita game card image in PSV format

- **Support Planned**: Yes
- **File Extensions**: `.psv`

Game card dump container starting with the `PSV\0` signature, version, flags, SHA-256 hash, image offset, and embedded
exFAT/FAT game card data.

#### Sony PlayStation Vita game dump in NoNpDrm format

- **Support Planned**: Yes
- **File Extensions**: Required files include `.bin` and `.sfo`. Game files vary.
- **File Naming**: Name the root after the title ID and preserve the internal paths below.
- **ROM Selection**: FRIT has no selection path for this format.

NoNpDrm dumps are a directory tree named after the title ID (holding `eboot.bin`, `sce_sys/param.sfo`, and
`sce_sys/package/work.bin`) rather than a single file, and are usually distributed inside an archive.

#### Sony PlayStation Vita package in VPK format

- **Support Planned**: Yes
- **File Extensions**: `.vpk`

Standard ZIP archive packaging a PlayStation Vita homebrew `eboot.bin`, `sce_sys/param.sfo`, and application assets.

#### Sony PlayStation Vita package in PKG format

- **Support Planned**: Yes
- **File Extensions**: `.pkg`

The `7F 50 4B 47` signature precedes a big-endian package header with a content ID and offsets.
Vita package metadata distinguishes Vita applications, updates, and DLC. The item table and files are
in the encrypted data region.

[Libretro core documentation](https://docs.libretro.com/library/vita3k/),
[Format documentation](https://playstationdev.wiki/ps3/PKG_files)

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

#### Sony PocketStation memory card image in DexDrive GME format

- **Support Planned**: Yes
- **File Extensions**: `.gme`

InterAct DexDrive PlayStation memory card container (134,976 bytes total) starting with a 3,904-byte (`0xF40`) header
identified by the 12-byte ASCII signature `123-456-STD\0` at offset `0x00`, followed by a raw 128 KiB PlayStation
memory card image holding PocketStation applications.

[psx-spx](https://problemkaputt.de/psx-spx.htm),
[Pokket repository](https://github.com/mentalfoundry/Pokket),
[Libretro PokketStation documentation](https://docs.libretro.com/library/pokketstation/)

#### Sony PocketStation application in PSS format

- **Support Planned**: Documentation Required
- **File Extensions**: `.pss`

Single-application PocketStation save format loaded by Pokket alongside `.mcs` to boot an individual application
through the PocketStation BIOS. Its exact header and byte layout (and whether it differs from `.mcs` or raw save block
data) require verification from Pokket's loader source, and no freely licensed samples were found.

[Pokket repository](https://github.com/mentalfoundry/Pokket),
[Libretro PokketStation documentation](https://docs.libretro.com/library/pokketstation/)

### Spectravideo SVI-318 / SVI-328

#### Spectravideo SVI-318 / SVI-328 cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Headerless dumps require real ROMs to establish detection heuristics.

#### Spectravideo SVI-328 disk image

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dsk`

Headerless images are 172,032 bytes for single-sided 40-track disks or 346,112 bytes for double-sided 40-track or
single-sided 80-track disks. Side 0 of track 0 holds 18 single-density 128-byte sectors, and every other track side
holds 17 double-density 256-byte sectors. Disk BASIC keeps 16-byte directory entries in sectors 1–13 of track 20, disk
attributes and the boot command in sector 14, and three copies of a one-byte-per-track allocation table in sectors
15–17, which marks tracks 0–2 and 20 as `0xFE`. Double-sided CP/M disks use 2 KiB allocation blocks with 64 directory
entries after three reserved tracks. The single-sided CP/M layout is undocumented, and no freely licensed sample images
were found, so real images are needed to validate detection.

[Spectravideo disk formats by Hans Magnusson](https://samdal.com/svdiskformat.htm)

#### Spectravideo SVI-318 / SVI-328 cassette image in CAS format

- **Support Planned**: Yes
- **File Extensions**: `.cas`

Blocks are delimited by a 17-byte synchronization header consisting of sixteen `0x55` bytes followed by `0x7F`.

[MAME Spectravideo CAS reader](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/lib/formats/svi_cas.cpp)

### Sunplus Native32

#### Sunplus Native32 ARGB application in SGM format

- **Support Planned**: Yes
- **File Extensions**: `.sgm`

The file begins with the `ARGB` marker and Gamemaker generator string. The ARGB variant stores
its game content in one file, using ARGB1555 images and an encrypted resource-table header.

[Libretro Sunplus Native32 core](https://docs.libretro.com/library/native32emu/),
[Native32Emu game format specification](https://github.com/jiangxincode/Native32Emu/blob/e00e2e9ec31d556b9e11ef8b26cef8f056761305/docs/Game-File-Formats.md)

#### Sunplus Native32 YUV application in SMF / SSL format

- **Support Planned**: Yes
- **File Extensions**: Application or launcher `.smf` or `.ssl`, additional scenes `.ssl`, optional metadata `.dat` and video `.mpg`

The `_YUV` marker and Gamemaker generator string follow any SWFT thumbnail. The encrypted header
indexes script, image, and sound resources. The SMF and SSL scene files share the same binary layout.

Standalone titles consist of one application file. Multi-file titles use a launcher or entry scene and
load additional scenes or videos from the paths stored in the application. Optional INFO metadata can
use the same basename as the launcher. FRIT has no selection path for this format.

[Libretro Sunplus Native32 core](https://docs.libretro.com/library/native32emu/),
[Native32Emu game format specification](https://github.com/jiangxincode/Native32Emu/blob/e00e2e9ec31d556b9e11ef8b26cef8f056761305/docs/Game-File-Formats.md)

### Sunplus SPMP8000 / SPCA556

#### Sunplus SPMP8000 / SPCA556 program in NGame1.0 format

- **Support Planned**: Yes
- **File Extensions**: `.bin`

The 128-byte header begins with `NGame1.0` and records a chip identifier, game title, version,
and code size. The executable payload is encrypted and may be compressed.

[Libretro Sunplus SPMP8000 / SPCA556 core](https://docs.libretro.com/library/spmp8000emu/),
[SPMP8000Emu NGame1.0 specification](https://github.com/jiangxincode/SPMP8000Emu/blob/92bdddc41e1fcd5a5dc4ebbe63a4ecbd4cff9d24/docs/Game-File-Formats.md)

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

#### TI-83 Plus flash application transfer file

- **Support Planned**: Yes
- **File Extensions**: `.8xk`

The `**TIFL**` header gives the application name, revision, device and data types, and data length.
An application record carries the flash payload and can follow a license record.

[Libretro core documentation](https://docs.libretro.com/library/numero/),
[Format documentation](https://debrouxl.github.io/tilp-linkguide/ti83%2B/fformat.html)

#### TI-83 Plus calculator variable group transfer file

- **Support Planned**: Yes
- **File Extensions**: `.8xg`

The `**TI83F*` variable-file header encloses multiple typed variable entries. Entries carry
names and lengths, and the file ends with a checksum over the variable data.

[Libretro core documentation](https://docs.libretro.com/library/numero/),
[Format documentation](https://debrouxl.github.io/tilp-linkguide/ti83%2B/fformat.html)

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

### VaporSpec

#### VaporSpec cartridge in VAPORBIN format

- **Support Planned**: Documentation Required
- **File Extensions**: `.vaporbin`

Self-contained cartridge bundle for the VaporSpec fantasy console holding compiled bytecode and optional ROM asset
data. Complete documentation of the binary header, magic signature (if any), and section layout from `minkcv/vm` is
required to establish detection and parsing.

[VaporSpec repository](https://github.com/minkcv/vm),
[Libretro VaporSpec documentation](https://docs.libretro.com/library/vaporspec/)

### Videoton TV Computer

#### Videoton TV Computer cassette program in CAS format

- **Support Planned**: Documentation Required
- **File Extensions**: `.cas`

A decoded cassette program stores header fields and program bytes. Support needs a verified signature,
header field offsets and lengths, and rules for the supported program variants. No freely licensed
sample was found.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://github.com/hightower70/tvc-tape)

#### Videoton TV Computer cassette recording in WAV format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.tvcwav`, `.wav`

PCM audio records the frequency-modulated cassette signal. The `.tvcwav` suffix selects Videoton
mode in ep128emu. Representative recordings are needed to verify how to identify Videoton tape
pulses in an otherwise generic WAV file.

[Libretro core documentation](https://docs.libretro.com/library/ep128emu/),
[Format documentation](https://github.com/hightower70/tvc-tape)

### VM Labs NUON

#### VM Labs NUON disc image in ISO format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.iso`, `.img`

Raw 2,048-byte sector optical disc image containing an ISO 9660 or ISO 9660/UDF bridge filesystem holding NUON boot
files (`NUON.CD`, `nuon.run`, or `cd_app.cof`). Representative retail and homebrew disc images are needed to establish
reliable NUON disc detection distinct from generic DVD-Video or ISO 9660 images.

[NuanceResurrection repository](https://github.com/andkrau/NuanceResurrection),
[Libretro Nuance documentation](https://docs.libretro.com/library/nuance/)

#### VM Labs NUON disc image in CHD format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.chd`

CHD container wrapping a VM Labs NUON optical disc image loaded by Nuance via `libchdr`. Representative retail and
homebrew disc images are needed to establish reliable NUON filesystem detection after decoding.

[NuanceResurrection repository](https://github.com/andkrau/NuanceResurrection),
[Libretro Nuance documentation](https://docs.libretro.com/library/nuance/)

### VTech CreatiVision

#### VTech CreatiVision raw cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Headerless 4, 8, 12, or 18 KiB cartridge data is mapped by size. The 18 KiB variant combines
two 8 KiB banks and one 2 KiB bank in three known orders. Representative dumps are needed to
verify platform detection and the 18 KiB bank-order heuristics.

[Libretro core documentation](https://docs.libretro.com/library/jollycv/),
[Format documentation](https://github.com/libretro/jollycv/blob/2790d59c7194d29e83f8603ffd7e9da17f11575e/src/jcv_crvision.c)

### Zeebo

#### Zeebo extracted BREW application

- **Support Planned**: Documentation Required
- **File Extensions**: `.mod` module and `.mif` manifest. Optional resources and extension modules vary.
- **File Naming**: Use the same application ID in `mod/<id>/<name>.mod` and `mif/<id>.mif`.
- **ROM Selection**: FRIT has no selection path for this format.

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

### ZMAEE

#### ZMAEE application in APP format

- **Support Planned**: Documentation Required
- **File Extensions**: `.app`

Native ARMv4T/ARMv5TE application binary for the ZMAEE feature-phone and smartwatch runtime, typically stored in
per-application directories with companion resources. Complete documentation of the binary header, entry-point and
relocation structure, and companion file layout is required to distinguish ZMAEE `.app` files from other `.app`
formats, and no freely licensed sample was found.

[ZmaeeEmu repository](https://github.com/AloysHF/ZmaeeEmu),
[Libretro ZmaeeEmu documentation](https://docs.libretro.com/library/zmaeeemu/)

## Patch formats

### Sega Saturn

#### SSP

- **Support Planned**: No
- **File Extensions**: `.ssp`

SSP (Sega Saturn Patcher) is a proprietary, undocumented format used by the closed-source Sega Saturn Patcher tool.
Rather than operating on a single flat binary stream, SSP packages disc-level modifications—such as ISO 9660 file
replacements, multi-track layout handling, and disc rebuilding—that are incompatible with how FRIT handles patches.

## Container formats

### Multiple platforms

#### InstallShield 3 Z archive

- **Support Planned**: Yes
- **File Extensions**: `.z`

The archive starts with `13 5D 65 8C 3A 01 02 00`. The header gives member and directory counts,
and the directory and file records supply names, sizes, and data offsets for stored or PKWARE DCL
Implode members. PocketHLE reads this archive as `data.z` inside desktop installers.

[unshieldv3 format notes](https://github.com/wfr/unshieldv3),
[InstallShield archive layouts](https://old-file-viewer.bobpritchett.com/docs/installshield-setup-archives),
[PocketHLE desktop installer reader](https://github.com/j92580498-max/PocketHLE/blob/25d13039d8f0ad3755b441215745a53e382edb1b/frontends/pocket-cli/src/archive.rs)

Freely licensed samples: [unshield demo archive](https://github.com/agrif/unshield/blob/118bc362b576f68ac4fad59237585aa8cc541bc9/src/examples/demo.z)
(`MIT`, [license](https://github.com/agrif/unshield/blob/118bc362b576f68ac4fad59237585aa8cc541bc9/LICENSE))

[xenia-disc-image-reader]:
  https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/vfs/devices/disc_image_file.cc
[xenia-xex2-header-definitions]:
  https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/kernel/util/xex2_info.h
[euphoric-tap-reader]:
  https://github.com/oric-international/oric-tools/blob/520cd4ba1464656f484df401fbeaa86c4bf1cf4e/euphoric-tools/tape_tools/wav_format/tap2wav.c#L149
[locifm-tap-and-libdemo-tap-in-the-loci-file-manager-release-archive]:
  https://github.com/xahmol/locifilemanager-v2/releases/download/v2.0.1/locifm-v2.0.1-20260622-120327.zip
