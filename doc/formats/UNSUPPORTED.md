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

#### Amstrad CPC software package in KCR format

- **Support Planned**: Yes
- **File Extensions**: `.kcr`

A ZIP archive identifies a KCR package through its named members. The specification defines
`disk.dsk`, `snapshot.sna`, `settings.ini`, and `capture.gif` for disk data, startup state, key mappings,
and preview art.

[Libretro core documentation](https://docs.libretro.com/library/crocods/),
[Format documentation](https://github.com/redbug26/crocods-core/wiki/kcr)

#### Amstrad CPC cassette recording in Creative Voice format

- **Support Planned**: Yes
- **File Extensions**: `.voc`

The `Creative Voice File` signature and byte `1A` precede the version and audio block offset.
The length-prefixed blocks describe PCM tape pulses and associated sample rates.

[Libretro core documentation](https://docs.libretro.com/library/caprice32/),
[Format documentation](https://fileformats.org/audio/uncompressed/voc/)

### Apple II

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

#### Apple II floppy image in SimSystem IIE format

- **Support Planned**: Yes
- **File Extensions**: `.iie`

The `SIMSYSTEM_IIE` signature precedes a layout byte. Sector images carry a sector-order table,
while nibble images carry per-track lengths followed by the stored nibble data.

[Libretro core documentation](https://docs.libretro.com/library/applewin/),
[Format documentation](https://github.com/AppleWin/AppleWin/blob/d3c98baeca3d1b79651080fcc0fb8a4528bf0b78/source/DiskImageHelper.cpp)

#### Apple II program in APL format

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.apl`

A little-endian load address and length precede the binary program, optionally padded to a 256-byte
boundary. Representative files are needed to validate detection of this signatureless header.

[Libretro core documentation](https://docs.libretro.com/library/applewin/),
[Format documentation](https://github.com/AppleWin/AppleWin/blob/d3c98baeca3d1b79651080fcc0fb8a4528bf0b78/source/DiskImageHelper.cpp)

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

### Atari 5200

#### Atari 5200 cartridge image in CAR format

- **Support Planned**: Yes
- **File Extensions**: `.car`

Images start with a 16-byte header (`CART` signature, big-endian cartridge type using 5200-specific type IDs, and ROM
checksum) followed by the raw ROM data.

[Atari800 CART format documentation](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/DOC/cart.txt)

### Atari 7800

#### Atari 7800 cartridge image with CDF descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.cdf`, raw cartridge typically `.bin`, optional audio files with names and extensions specified by the descriptor

The first nonempty line is `ProSystem`, followed by cartridge type, title, and the referenced ROM path.
An optional `CORETONE` block names a sample bank, an instrument bank, and any songs, in that order.
Paths are relative to the descriptor directory. FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/prosystem/),
[Format documentation](https://github.com/libretro/prosystem-libretro/blob/8a88014287c7a01cd568067e5a557d0a2b2a051f/core/Cartridge.c#L247)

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

- **Support Planned**: Yes
- **File Extensions**: `.bas`

Headerless Atari BASIC tokenized programs whose internal table pointers (LOMEM, VNTP, VVTP, STMTAB, STARP) are used for
heuristic identification.

Freely licensed samples: [t7.bas](https://raw.githubusercontent.com/atari800/atari800/98cc2dc749867c9c7317a0271ba062a6c797f886/util/atari/t7.bas)
(`GPL-2.0-or-later`, [license](https://github.com/atari800/atari800/blob/98cc2dc749867c9c7317a0271ba062a6c797f886/COPYING))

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

#### Atari Jaguar executable in DRI absolute format

- **Support Planned**: Yes
- **File Extensions**: `.abs`

A big-endian `0x601B` header carries text and data sizes and an absolute load address. The
program starts at that address, with its payload beginning at file offset `0x24`.

[Libretro core documentation](https://docs.libretro.com/library/virtual_jaguar/),
[Format documentation](https://github.com/libretro/virtualjaguar-libretro/blob/cf21e71681b244439e17762811c52b12cd534c64/src/core/file.c)

#### Atari Jaguar executable in COFF format

- **Support Planned**: Yes
- **File Extensions**: `.cof`, `.abs`

The big-endian `0x0150` COFF header precedes text and data sizes plus separate load and entry
addresses. The Jaguar loader reads the combined text and data at offset `0xA8`.

[Libretro core documentation](https://docs.libretro.com/library/virtual_jaguar/),
[Format documentation](https://github.com/libretro/virtualjaguar-libretro/blob/cf21e71681b244439e17762811c52b12cd534c64/src/core/file.c)

#### Atari Jaguar executable with legacy RAM load header

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.abs`, `.prg`

An older `0x601A` executable variant carries an absolute load address at offset `0x1C` and
payload at `0x20`. Representative files are needed to establish positive detection distinct
from standard DRI and Jaguar Server headers.

[Libretro core documentation](https://docs.libretro.com/library/virtual_jaguar/),
[Format documentation](https://github.com/libretro/virtualjaguar-libretro/blob/cf21e71681b244439e17762811c52b12cd534c64/src/core/file.c)

### Atari Lynx

#### Atari Lynx RAM-loadable program in BLL / BS93 format

- **Support Planned**: Yes
- **File Extensions**: `.o`, `.bll`, `.com`

A 10-byte header begins with `80 08` and contains a big-endian load address and total length,
followed by `BS93` at byte 6. The remaining bytes are a RAM-loadable program.

[Libretro Atari Lynx core](https://docs.libretro.com/library/beetle_lynx/),
[Atari Lynx BLL header documentation](https://book.atarilynx.dev/012-uploader.html)

#### Atari Lynx cartridge dump with LNX2 header

- **Support Planned**: Yes
- **File Extensions**: `.lnx`

The `LNX2` signature and version field identify a header with four bank descriptors for ROM,
RAM, or unused banks. The header also carries the title, manufacturer, rotation, and hardware flags.

[Libretro core documentation](https://docs.libretro.com/library/gearlynx/),
[Format documentation](https://github.com/drhelius/Gearlynx/blob/04ce694bf73a79d6e3cfa93f64ba7b31cfc7d6ec/src/media.cpp)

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

- **Support Planned**: Yes
- **File Extensions**: `.ipf`

IPF files start with a 12-byte `CAPS` record followed by a 96-byte `INFO` record whose four big-endian platform fields
include `2` for Atari ST images; `IMGE` records describe each track and `DATA` records hold its block descriptors and
encoded data. The Software Preservation Society has not published a specification, but a third-party description covers
every record type. It does not describe CTRaw (`.ctr`) raw stream files, which are not covered by this entry. No freely
licensed Atari ST IPF samples are available.

[IPF documentation by Jean Louis-Guérin](https://www.kryoflux.com/download/ipf_documentation_v1.6.pdf),
[MAME IPF reader](https://github.com/mamedev/mame/blob/0e882c0f2b4347476bbe35ccb8ca6aec1617cd05/src/lib/formats/ipf_dsk.cpp)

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

Freely licensed samples: [xbiostst.prg][xbiostst-prg]
(`GPL-2.0-or-later`, [license](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/gpl.txt)),
[gmdostst.tos](https://raw.githubusercontent.com/hatari/hatari/96c722839fa4cf6dad87cb90d8b377deec28f0fa/tests/gemdos/gmdostst.tos)
(`GPL-2.0-or-later`, [license](https://github.com/hatari/hatari/blob/96c722839fa4cf6dad87cb90d8b377deec28f0fa/gpl.txt))

#### Atari ST raw floppy capture in CTRaw format

- **Support Planned**: Yes
- **File Extensions**: `.ctr`

A CAPS container with `TRCK` records identifies CTRaw captures. Track data preserves sampled
revolutions and timing alongside the encoded track bitstream.

[Libretro core documentation](https://docs.libretro.com/library/hatarib/),
[Format documentation](https://github.com/simonowen/capsimage/blob/502015b6e117e7c52fd143025856f9b5b242b6d6/src/CAPSImg/DiskImageFactory.cpp)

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

The documented layout stores a 6502 entry point at `0x40` and a data offset at `0x42`. Support needs
a reliable discriminator and a description of the game information block across device models.
No freely licensed GAM sample was found.

[Libretro core documentation](https://docs.libretro.com/library/bbkemu/),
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

### BytePusher

#### BytePusher memory image

- **Support Planned**: Yes
- **File Extensions**: `.bp`, `.bytepusher`

The file initializes VM memory starting at address zero. Extension and a maximum size of 16 MiB provide
identification. The opening bytes hold the initial program counter at offsets `0x02`–`0x04` (big-endian),
the video bank at `0x05`, and the audio page at `0x06`–`0x07` (big-endian).

[BytePusher machine and file format](https://esolangs.org/wiki/BytePusher),
[Obentou memory image loader](https://github.com/yughias/Obentou/blob/a15d618281a26473b7fa3948a2b14a9eb0d67159/src/cores/bytepusher/bytepusher.c)

Freely licensed samples: [Random Pattern](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/roms/RandomPattern.BytePusher) (`GPL-3.0-only`, [license](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/LICENSE)),
[Noise](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/roms/Noise.BytePusher) (`GPL-3.0-only`, [license](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/LICENSE)),
[Snake](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/roms/Snake.BytePusher) (`GPL-3.0-only`, [license](https://github.com/mad4j/rustedbytes-bytepusher-rombuilder/blob/ff98d41127c83334be649be071fcf3c3e49d1564/LICENSE))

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

#### Commodore 1541 GCR disk image in NBZ format

- **Support Planned**: Yes
- **File Extensions**: `.nbz`

A Basic Compression Library LZ77 stream expands to a complete NIB image, whose `MNIB-1541-RAW`
header and track table identify the captured GCR data.

[Libretro core documentation](https://docs.libretro.com/library/vice/),
[Format documentation](https://old-file-viewer.bobpritchett.com/docs/commodore-t64-and-g64-format)

#### Commodore disk file archive in LyNX format

- **Support Planned**: Yes
- **File Extensions**: `.lnx`, `.lyx`

A short Commodore BASIC program precedes a directory describing member names, file types, and block
counts. The concatenated member data uses 254-byte block boundaries.

[Libretro core documentation](https://docs.libretro.com/library/frodo/),
[Format documentation](https://www.infinite-loop.at/Power64/Documentation/Power64-ReadMe/AE-File_Formats.html)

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

#### Fujitsu FM Towns disc image in BIN/CUE format

- **Support Planned**: Yes
- **File Extensions**: `.cue` descriptor, referenced track files (commonly `.bin`, `.wav`, `.aif`/`.aiff`, or `.mp3`), optional
  `.sbi` subchannel file.
- **File Naming**: Track paths are taken from the CUE sheet and resolved relative to it. An optional `.sbi` file
  shares the CUE sheet’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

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
- **File Extensions**: `.toc` descriptor and referenced track files (commonly `.bin`, `.raw`, or `.wav`).
- **File Naming**: Track paths are taken from the TOC and resolved relative to it.
- **ROM Selection**: FRIT has no selection path for this format.

CD-ROM disc images described by a cdrdao TOC file, identified by the FM Towns `IPL4` boot sector signature and ISO 9660
volume structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in CloneCD format

- **Support Planned**: Yes
- **File Extensions**: `.ccd` descriptor, required `.img` track data, and optional `.sub` subchannel data.
- **File Naming**: The `.img` and optional `.sub` share the `.ccd` file’s stem and directory.
- **ROM Selection**: FRIT has no selection path for this format.

CD-ROM disc images in CloneCD format, identified by the FM Towns `IPL4` boot sector signature and ISO 9660 volume
structures.

[MAME FM Towns driver](https://github.com/mamedev/mame/blob/ea0662dec1316990a89ded890d4f6a11bb24797e/src/mame/fujitsu/fmtowns.cpp)

#### Fujitsu FM Towns disc image in MDS/MDF format

- **Support Planned**: Yes
- **File Extensions**: `.mds` descriptor and referenced data files (commonly `.mdf`).
- **File Naming**: Data paths are taken from the MDS descriptor and resolved relative to it. A name like `*.mdf` uses the
  descriptor’s stem.
- **ROM Selection**: FRIT has no selection path for this format.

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

#### Fujitsu FM Towns floppy disk image in HxC MFM format

- **Support Planned**: Yes
- **File Extensions**: `.mfm`

The `HXCMFM` header records tracks, sides, speed, data rate, and the track table offset. Each table
entry identifies a track and side and locates its encoded bitstream.

[Libretro core documentation](https://docs.libretro.com/library/geartowns/),
[Format documentation](https://github.com/jfdelnero/HxCFloppyEmulator/blob/9cf051e8d2fe52f6e3cca9e1ffb5b015dcff9067/libhxcfe/sources/loaders/mfm_loader/mfm_format.h)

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

### IBM PC and compatibles

#### DOSBox Pure configuration overlay in DOSC format

- **Support Planned**: Yes
- **File Extensions**: `.dosc` overlay and corresponding `.dosz` game package.
- **File Naming**: The overlay and game package share a stem.
- **ROM Selection**: FRIT has no selection path for this format.

The overlay is a ZIP archive. It can hold replacement files, binary patches, and
`DOS.YML` settings. Bracketed directory names identify optional launch configurations that apply an additional layer.

[PureDOS DOSZ and DOSC specification](https://github.com/PureDOS/Specs/blob/8833d76c2f532f570bac7f290c6fddd1d5a07a2c/DOSZ-and-DOSC.md#dosc-files)

#### DOSBox Pure game package in DOSZ format

- **Support Planned**: Yes
- **File Extensions**: `.dosz` game package and optional `.dosc` overlay.
- **File Naming**: The overlay and game package share a stem.
- **ROM Selection**: FRIT has no selection path for this format.

A standard ZIP archive identified by the DOSBox Pure `.dosz` extension.

[DOSBox Pure documentation](https://docs.libretro.com/library/dosbox_pure/)

#### IBM PC raw floppy disk image

- **Support Planned**: Yes
- **File Extensions**: `.img`, `.ima`

Headerless 512-byte sector images. Standard PC floppy sizes (160 KiB to 2.88 MiB) and FAT12 boot sector BIOS parameter
blocks provide geometry and filesystem checks.

#### IBM PC virtual hard disk image in QCOW format

- **Support Planned**: Yes
- **File Extensions**: Image `.qcow`, backing image varies by format or has no extension

The `QFI\xfb` magic at byte 0 and big-endian version 1 at byte 4 identify QCOW. Its header gives the virtual disk
size, cluster geometry, and offset of the first-level allocation table. A differencing image records the path
of its backing image. Relative paths are resolved from the differencing image's directory.
FRIT has no selection path for this format.

[Libretro QEMU core](https://docs.libretro.com/library/qemu/),
[libqcow format specification](https://github.com/libyal/libqcow/blob/main/documentation/QEMU%20Copy-On-Write%20file%20format.asciidoc),
[QEMU disk image utility](https://www.qemu.org/docs/master/tools/qemu-img.html)

#### IBM PC virtual hard disk image in QCOW2 format

- **Support Planned**: Yes
- **File Extensions**: Image `.qcow2`, backing image varies by format or has no extension,
  external data file has a variable extension or none

The `QFI\xfb` magic at byte 0 and big-endian version 2 or 3 at byte 4 identify QCOW2. The header describes
virtual size, allocation tables, reference counts, and snapshot metadata. A differencing image records its
backing path. A version 3 image with external data stores the guest data in a separate file, which the image
can name through a header extension or QEMU can receive as a separate option. Relative paths in the image
are resolved from its directory. FRIT has no selection path for this format.

[Libretro QEMU core](https://docs.libretro.com/library/qemu/),
[QEMU QCOW2 specification](https://www.qemu.org/docs/master/interop/qcow2.html),
[QEMU disk image utility](https://www.qemu.org/docs/master/tools/qemu-img.html)

#### IBM PC virtual hard disk image in VHD format

- **Support Planned**: Yes
- **File Extensions**: `.vhd`

Microsoft Virtual Hard Disk images identified by the 512-byte VHD footer (giving disk type, geometry, and checksum);
dynamic and differencing images add a dynamic disk header and block allocation table.

#### MS-DOS batch script

- **Support Planned**: Yes
- **File Extensions**: `.bat`

Plain text shared with other DOS-compatible command processors; detection relies on the extension and text content.

Freely licensed samples: [`BIN/HELP.BAT`, `BIN/SETLANG.BAT`, and `BIN/WELCOME.BAT` in the FreeDOS 1.3 FDHELPER
package](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/base/fdhelper.zip)
(`GPL-2.0-or-later`, stated in `APPINFO/FDHELPER.LSM`)

#### MS-DOS executable in MZ format

- **Support Planned**: Yes
- **File Extensions**: `.exe`

Starts with the `MZ` (or `ZM`) signature followed by page count, relocation table offset and count, header size in
paragraphs, and initial CS:IP and SS:SP registers.

#### MS-DOS program in COM format

- **Support Planned**: Yes
- **File Extensions**: `.com`

Flat, headerless x86 machine code (up to 65,280 bytes) loaded at offset `0x0100`; files with a `.com` extension that
start with `MZ` are EXE programs instead.

Freely licensed samples: [`BIN/MODE.COM` in the FreeDOS 1.3 MODE
package](https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/base/mode.zip) (`GPL-2.0-only`,
stated in `APPINFO/MODE.LSM`)

#### IBM PCjr cartridge dump in JrRipCart JRC format

- **Support Planned**: Yes
- **File Extensions**: `.jrc`

A 512-byte header starts with `PCjr` and gives the little-endian load segment at offset `0x1CE`.
The remaining bytes are the cartridge ROM mapped into that segment.

[Libretro core documentation](https://docs.libretro.com/library/dosbox_pure/),
[Format documentation](https://github.com/libretro/dosbox-pure/blob/e39497e7c2a32c67c26e6598dd14f6d58c384bfd/src/dos/dos_programs.cpp)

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

#### Java ME application with JAD descriptor

- **Support Planned**: Yes
- **File Extensions**: Descriptor `.jad`, application archive `.jar`

A text descriptor stores MIDlet identity fields and references its JAR through `MIDlet-Jar-URL`.
The `MIDlet-Jar-Size` field gives the expected archive size in bytes.

[Libretro core documentation](https://docs.libretro.com/library/squirreljme/),
[Format documentation](https://docs.oracle.com/javame/dev-tools/jme-sdk-3.0-win/html/z400007746934.html)

Freely licensed samples: [Cell Garden JAD/JAR pair](https://github.com/agneay/j2me-100-games/releases/tag/game-100-v1.0.0)
(`MIT`, [license](https://github.com/agneay/j2me-100-games/blob/game-100-v1.0.0/LICENSE))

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

### Microsoft MSX

#### Microsoft MSX compressed floppy disk image in XSA format

- **Support Planned**: Yes
- **File Extensions**: `.xsa`

The `50 43 4B 08` signature is followed by little-endian original and compressed sizes and a
NUL-terminated filename. An LZ77 stream expands to a sector image.

[Libretro core documentation](https://docs.libretro.com/library/openmsx/),
[Format documentation](https://github.com/openMSX/openMSX/blob/412aed44839bba56a9f8cb3eb44498225983a6fd/src/fdc/XSAExtractor.cc)

#### Microsoft MSX cassette recording in WAV format

- **Support Planned**: Yes
- **File Extensions**: `.wav`

A WAV recording carries the MSX cassette signal. The cassette protocol uses frequency-shift keying
with distinct pulse patterns at 1,200 and 2,400 baud and a leader before each block.

[Libretro core documentation](https://docs.libretro.com/library/openmsx/),
[Format documentation](https://map.grauw.nl/resources/system/msxtech.pdf#page=175)

#### Microsoft MSX floppy image in fMSX FDI format

- **Support Planned**: Yes
- **File Extensions**: `.fdi`

The `FDI` signature precedes geometry and offsets for the description and sector data. The track
directory records per-sector geometry, length codes, flags, and offsets.

[Libretro core documentation](https://docs.libretro.com/library/fmsx/),
[Format documentation](https://github.com/libretro/fmsx-libretro/blob/4de11755ce4f196ac1c8a7bb20bb4eccbc87a7d4/EMULib/FDIDisk.c)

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

### Multiple platforms

#### Floppy disk image in DMK format

- **Support Planned**: Yes
- **File Extensions**: `.dmk`, also `.dsk`

A 16-byte header gives write protection, track count, track length, and disk flags. A
128-byte table at the start of each track record identifies ID address marks and their density. The
header fields and file length establish the geometry for MSX and TRS-80-compatible disk images.

[Libretro core documentation](https://docs.libretro.com/library/openmsx/),
[Format documentation](https://github.com/openMSX/openMSX/blob/412aed44839bba56a9f8cb3eb44498225983a6fd/src/fdc/DMKDiskImage.cc)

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

### Nichibutsu My Vision

#### Nichibutsu My Vision cartridge dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.myv`

Headerless raw cartridge ROM dumps; representative dumps are needed to establish size and content detection heuristics.

### Nintendo 3DS

#### Nintendo 3DS encrypted distribution archive in CIA format

- **Support Planned**: Yes
- **File Extensions**: `.cia`

CTR Importable Archive starting with a `0x2020`-byte header giving sizes for the certificate chain, ticket, TMD,
content data, and optional icon/metadata block, each aligned to 64 bytes.

[3dbrew CIA documentation](https://www.3dbrew.org/wiki/CIA)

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

#### Nintendo 3DS compressed homebrew executable in Z3DSX format

- **Support Planned**: Yes
- **File Extensions**: `.z3dsx`

A version 1 `Z3DS` wrapper declares a `3DSX` payload. The header gives the compressed
and original sizes. Optional metadata precedes a seekable Zstandard stream containing the executable.

[Libretro core documentation](https://docs.libretro.com/library/azahar/),
[Format documentation](https://github.com/azahar-emu/azahar/pull/1208)

#### Nintendo 3DS compressed NCCH executable content in ZCXI format

- **Support Planned**: Yes
- **File Extensions**: `.zcxi`

A version 1 `Z3DS` wrapper declares an `NCCH` payload and records its compressed and original sizes.
The seekable Zstandard stream decodes to a standalone executable NCCH image.

[Libretro core documentation](https://docs.libretro.com/library/azahar/),
[Format documentation](https://github.com/azahar-emu/azahar/pull/1208)

#### Nintendo 3DS compressed distribution archive in ZCIA format

- **Support Planned**: Yes
- **File Extensions**: `.zcia`

A version 1 `Z3DS` wrapper declares a CIA payload. Seekable Zstandard frames contain the CIA archive,
which Azahar can use as a dependency in an application bundle.

[Libretro core documentation](https://docs.libretro.com/library/azahar/),
[Format documentation](https://github.com/azahar-emu/azahar/pull/1208)

#### Nintendo 3DS application bundle in BCCI / BCXI format

- **Support Planned**: Yes
- **File Extensions**: `.bcci`, `.bcxi`

An uncompressed TAR contains one runnable CCI or CXI image, respectively, optionally using its
Z3DS wrapper. Additional CIA or ZCIA members supply updates, DLC, or system data.

[Libretro core documentation](https://docs.libretro.com/library/azahar/),
[Format documentation](https://github.com/azahar-emu/azahar/pull/2369)

### Nintendo Game Boy / Color

#### Nintendo Game Boy / Color cartridge dump in GBX format

- **Support Planned**: Yes
- **File Extensions**: `.gbx`, `.gb`, `.gbc`

A `GBX!` signature at the file end follows version and footer-length fields. The version 1 footer
describes the mapper, RAM and ROM sizes, and cartridge hardware flags separately from the payload.

[Libretro core documentation](https://docs.libretro.com/library/mgba/),
[Format documentation](https://hhug.me/gbx/1.0)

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

### Nintendo Super Nintendo Entertainment System / Super Famicom

#### Super Nintendo Entertainment System / Super Famicom cartridge dump with Game Doctor SF copier header

- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.gd3`, `.gd7`, `.mgd`

A 512-byte Game Doctor SF copier header carries a copier identifier and mapping fields. Interleaved
dumps require bank reordering before the cartridge header can be read. Representative dumps are
needed to validate the header variants and distinguish their bank-order cases.

[Libretro core documentation](https://docs.libretro.com/library/snes9x_2010/),
[Format documentation](https://wiki.superfamicom.org/game-doctor)

#### Super Nintendo Entertainment System / Super Famicom cartridge in BML game folder format

- **Support Planned**: Yes
- **File Extensions**: Manifest `.bml`, ROM sections `.rom`, optional audio `.pcm`

A `manifest.bml` describes the cartridge memory map and the accompanying ROM sections. The game
folder can contain `program.rom`, `data.rom`, coprocessor firmware, and optional MSU-1 data and
PCM audio tracks.

[Libretro core documentation](https://docs.libretro.com/library/bsnes2014_accuracy/),
[Format documentation](https://higan.readthedocs.io/en/v104/concepts/game-folders/)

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
- **File Extensions**: Descriptor `.jam`, executable archive `.jar`

A Shift JIS descriptor stores one key and value per line, including application name, main class,
profile and the JAR location. The JAR is named by the package URL or supplied beside the descriptor.
FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/squirreljme/),
[Format documentation](https://www.docomo.ne.jp/english/binary/pdf/service/developer/make/content/iappli/technical_data/doja/jguideforDoJa3_0_E.pdf)

#### NTT DoCoMo i-appli with binary ADF descriptor

- **Support Planned**: Documentation Required
- **File Extensions**: Descriptor `.adf`, application archive `.jar`, optional security and storage data `.sec` and `.sto`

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

### Oric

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

### Palm OS

#### Palm OS web clipping application in PQA format

- **Support Planned**: Yes
- **File Extensions**: `.pqa`

A Palm record database with type `pqa` and creator `clpr` contains web clipping pages. Its
application-information block and record structures describe the pages and their resources.

[Libretro core documentation](https://docs.libretro.com/library/mu/),
[Format documentation](https://jichu4n.github.io/palm-pdb/assets/Palm%20File%20Format%20Specification.pdf#page=35)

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

### Rumbledethumps Picocomputer 6502

#### Rumbledethumps Picocomputer 6502 program in RP6502 format

- **Support Planned**: Yes
- **File Extensions**: `.rp6502`

A shebang containing `rp6502` identifies a file of binary memory chunks and optional named assets.
Text record headers provide destination addresses, byte lengths, and CRC-32 values.

[Libretro core documentation](https://docs.libretro.com/library/rp6502/),
[Format documentation](https://picocomputer.github.io/sdk.html#rom-file-format)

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

### Sega Lindbergh

#### Sega Lindbergh extracted arcade game dump

- **Support Planned**: Actual ROMs Required
- **File Extensions**: Game executable `.elf`, `.exe`, or no extension, with companion files

A 32-bit x86 ELF executable is loaded from the extracted game tree, often under `disk0/elf/`.
Companion assets and libraries retain the dumped paths. Representative dumps are needed to establish
recognition rules for the supported title-specific directory layouts.

[Libretro core documentation](https://docs.libretro.com/library/linuxloader/),
[Format documentation](https://github.com/WizzardSK/linuxloader-libretro/blob/libretro/docs/guide-linux.md)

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

#### Sinclair ZX Spectrum screen dump in SCR format

- **Support Planned**: Yes
- **File Extensions**: `.scr`

A standard screen dump is identified by the extension and exact length of 6,912 bytes. It consists of
6,144 bytes of interleaved bitmap rows followed by 768 bytes of colour attributes in character-cell order.

[Spectrum SCR format reference](https://documentation.help/BASin/format_scr.html),
[Obentou screen loader](https://github.com/yughias/Obentou/blob/a15d618281a26473b7fa3948a2b14a9eb0d67159/src/cores/speccy/loader.c#L163)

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

#### Sinclair ZX81 cassette image in T81 format

- **Support Planned**: Yes
- **File Extensions**: `.t81`

The `EO81` signature is followed by tape blocks with a 32-byte name and 16-byte text length.
Program blocks carry the bytes written to tape, and a silence block records duration without program data.

[Libretro core documentation](https://docs.libretro.com/library/eightyone/),
[Format documentation](https://github.com/leiradel/tape2wav/blob/674fc108d5787227432944753cb8cfcad18f6889/src/t81.c)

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

#### Sony PlayStation executable in PS-X EXE format

- **Support Planned**: Yes
- **File Extensions**: `.exe`, `.ps-exe`, `.psexe`

Starts with the `PS-X EXE` signature in a 2,048-byte header specifying initial PC, GP, destination load address, file
size, stack pointer, and ASCII region marker.

[psx-spx](https://problemkaputt.de/psx-spx.htm)

#### Sony PlayStation compressed disc image in CBN format

- **Support Planned**: Yes
- **File Extensions**: Image `.cbn` or `.cbin`, optional track descriptor `.cue`

The `CISO` header stores expanded length, block size, and offset alignment. An index points to raw
or compressed blocks representing 2,352-byte CD sectors. A CUE descriptor can record track layout
and names its image relative to the descriptor. FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/pcsx_rearmed/),
[Format documentation](https://github.com/libretro/pcsx_rearmed/blob/739260736b4d6ab22921ffd2391762476199c434/libpcsxcore/cdriso.c#L992)

### Sony PlayStation 2

#### Sony PlayStation 2 disc image in ISZ format

- **Support Planned**: Yes
- **File Extensions**: Image or first segment `.isz`, additional segments `.i01`, `.i02`, and subsequent numbered extensions

The `IsZ!` header gives the sector count and geometry, and the chunk table describes stored, zero,
or compressed chunks. Play! reads single-file images. Split images defined by the ISZ specification
use same-stem numbered segments beside the first volume. FRIT has no selection path for this format.

[Libretro core documentation](https://docs.libretro.com/library/play/),
[Format documentation](https://forum.imgburn.com/topic/14260-isz-images-supporting/)

#### Sony PlayStation 2 IOP module in IRX format

- **Support Planned**: Yes
- **File Extensions**: `.irx`

A little-endian MIPS ELF module uses a Sony IOP relocatable executable type. Its `.iopmod` section
records module metadata and entry addresses, and import and export tables describe linked functions.

[Libretro core documentation](https://docs.libretro.com/library/pcee2/),
[Format documentation](https://reverseengineering.wiki/index.php/Format%3AIRX_%28PlayStation_2_IOP_module%29)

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

#### Sony PlayStation Portable executable in ELF format

- **Support Planned**: Yes
- **File Extensions**: `.elf`

Static 32-bit little-endian MIPS (`EM_MIPS`) `ET_EXEC` executable with Allegrex machine flags (`0x00A20000` in Sony and
`pspdev` toolchains, or `0x00840000` in upstream GNU `binutils`), `PT_LOAD` segments in PSP user or kernel RAM
(`0x08800000`–`0x0BFFFFFF` or `0x88000000`–`0x8BFFFFFF`), and a 52-byte `SceModuleInfo` record in
`.rodata.sceModuleInfo` (or at file offset `PT_LOAD[0].p_paddr & 0x7FFFFFFF`) giving module name, version, and
attributes.

[PPSSPP ELF reader](https://github.com/hrydgard/ppsspp/blob/ee4594feff26e6a5c0bc2accfed19e9c5c117083/Core/ELF/ElfReader.cpp),
[PPSSPP module info layout](https://github.com/hrydgard/ppsspp/blob/ee4594feff26e6a5c0bc2accfed19e9c5c117083/Core/HLE/sceKernelModule.h),
[PSPSDK linker script](https://github.com/pspdev/pspsdk/blob/f9f8790beb24e4ceff1eef3359ce9caafdd86954/src/base/linkfile.prx.in),
[pspdev binutils MIPS flags](https://github.com/pspdev/binutils-gdb/blob/1bf9b3f9be9d82cc89374ca916cd4e8e6115dcf8/include/elf/mips.h)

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

### Timex Sinclair 2068

#### Timex Sinclair 2068 / TC2068 Dock cartridge dump

- **Support Planned**: Yes
- **File Extensions**: `.dck`

Starts with a 9-byte Warajevo DCK header (1-byte bank type `0x00` DOCK, `0xFE` EXROM, or `0xFF` HOME followed by eight
page-presence bytes for the 8 KiB banks) followed by the present 8 KiB ROM/RAM pages.

[libspectrum DCK reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/dck.c)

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

#### VM Labs NUON executable in COFF format

- **Support Planned**: Yes
- **File Extensions**: `.cof`, `.run`

The big-endian COFF header starts with `01 20`. Its optional header carries the entry point, and the
section table gives names, load addresses, sizes, and file offsets.

[Libretro core documentation](https://docs.libretro.com/library/nuance/),
[Format documentation](https://github.com/andkrau/NuanceResurrection/blob/95e0e6c8c372dd54a2f61d69f4dd8a799c2e500a/src/coff.cpp)

#### VM Labs NUON executable in BLES format

- **Support Planned**: Yes
- **File Extensions**: `.run`

The `Bles` header identifies a wrapped COFF executable. Version 1 stores the COFF offset as
a big-endian 16-bit field at `0x52`.

[Libretro core documentation](https://docs.libretro.com/library/nuance/),
[Format documentation](https://github.com/andkrau/NuanceResurrection/blob/95e0e6c8c372dd54a2f61d69f4dd8a799c2e500a/src/nuonrom.cpp)

#### VM Labs NUON program image in NUONROM-DISK format

- **Support Planned**: Yes
- **File Extensions**: `.nuon`, `.cd`, `.run`

A `NUONROM-DISK` header identifies an image whose boot entry at `0x40` names
`cd_app.cof` or `nuon.run` and records its offset and length. The boot payload is COFF or BLES.

[Libretro core documentation](https://docs.libretro.com/library/nuance/),
[Format documentation](https://github.com/andkrau/NuanceResurrection/blob/95e0e6c8c372dd54a2f61d69f4dd8a799c2e500a/src/nuonrom.cpp)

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

[xbiostst-prg]:
  https://raw.githubusercontent.com/hatari/hatari/96c722839fa4cf6dad87cb90d8b377deec28f0fa/tests/xbios/xbiostst.prg
[xenia-disc-image-reader]:
  https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/vfs/devices/disc_image_file.cc
[xenia-xex2-header-definitions]:
  https://github.com/xenia-project/xenia/blob/95a5c3ee250f80c3b9d139658649d9ffb6db3eec/src/xenia/kernel/util/xex2_info.h
[euphoric-tap-reader]:
  https://github.com/oric-international/oric-tools/blob/520cd4ba1464656f484df401fbeaa86c4bf1cf4e/euphoric-tools/tape_tools/wav_format/tap2wav.c#L149
[locifm-tap-and-libdemo-tap-in-the-loci-file-manager-release-archive]:
  https://github.com/xahmol/locifilemanager-v2/releases/download/v2.0.1/locifm-v2.0.1-20260622-120327.zip
