# Atari ROM formats

## Atari VCS/2600 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a26`, `.bin`
- **Format ID**: `atari-2600`

Heuristics detect unbanked 2 KiB and 4 KiB dumps, and F8, E0, FA, F6, E7, F4, EF, and 3F bank switching (including SuperChip). ROMs must be
between 1 kiB and 64 kiB in size. Only filename structure is parsed.

## Atari 5200 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic
- **File Extensions**: `.a52`, `.bin`
- **Format ID**: `atari-5200`

Heuristics detect 4, 8, 16, and 32 KiB dumps without bank switching. ROMs must be between 1 kiB and 1 MiB in size. Only filename structure is parsed.

## Atari 7800 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-raw`

Heuristics detect dumps of up to 48 KiB without bank switching, and larger dumps with a fixed last bank. ROMs must be between 4 kiB and 1
MiB in size. Only filename structure is parsed.

## Atari 7800 cartridge dumps with A78 emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: A78 header structure
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-a78`

Version 1, 3, and 4 headers are supported. Header magic numbers must be present, and the header version must match a supported version. ROMs
must be between 4 kiB and 1 MiB in size. Filename structure and all A78 header fields are parsed.

## Atari Lynx raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.lyx`
- **Format ID**: `atari-lynx-raw`

Heuristics detect 64, 128, 256, and 512 KiB dumps that appear to start with an encrypted boot loader. ROMs must be no more than 2 MiB in
size. Only filename structure is parsed.

## Atari Lynx cartridge dumps with LYNX emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: LYNX header
- **File Extensions**: `.lnx`
- **Format ID**: `atari-lynx-lnx`

Header magic number must be present. ROMs must be between 65 bytes and 2 MiB + 64 bytes in size. File structure and all LYNX header fields
are parsed.

## Atari Jaguar cartridge dumps in J64 format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: File extension, file size, and absence of JAGR executable header
- **File Extensions**: `.j64`, `.jag`
- **Format ID**: `atari-jaguar-j64`

ROMs must have an even size between 1 MiB and 6 MiB, must not carry a Jaguar Server `JAGR` header, and have their internal boot configuration header at `$800400` parsed.

## Atari Jaguar ROM image in Alpine Board format

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

## Atari Jaguar executable in Jaguar Server format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: GEMDOS `0x601A` stub and `JAGR` magic
- **File Extensions**: `.jag`
- **Format ID**: `atari-jaguar-server`

The 28-byte GEMDOS stub, `JAGR` magic, command, load address, and payload length fields are parsed.

## Atari Jaguar executable in DRI/Alcyon format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: GEMDOS/DRI `0x601A` header without `JAGR` magic
- **File Extensions**: `.abs`
- **Format ID**: `atari-jaguar-dri`

The 28-byte GEMDOS/DRI header is parsed and validated against the file size; files containing a `JAGR` header are rejected.

## Atari Jaguar executable in raw format

- **Supported**: No
- **Support Planned**: No
- **File Extensions**: `.bin`

## Atari Jaguar CD disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with `ATARI APPROVED DATA HEADER` after track 1
- **File Extensions**: `.cue`
- **Format ID**: `atari-jaguar-cd-cue`

Requires at least two audio-type tracks with `ATARI APPROVED DATA HEADER` at the start of a track after track 1.

## Atari Jaguar CD disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Audio-only tracks with `ATARI APPROVED DATA HEADER` after track 1
- **File Extensions**: `.chd`
- **Format ID**: `atari-jaguar-cd-chd`

Requires a CD-ROM CHD image with at least two audio-type tracks and `ATARI APPROVED DATA HEADER` at the start of a track after track 1.

## Atari 8-bit computer cartridge image in CAR format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.car`

Images start with the `CART` signature followed by a cartridge type and checksum.

## Atari 8-bit computer raw cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`, `.bin`

Headerless dumps whose bank switching scheme can only be inferred from size and contents.

## Atari 5200 cartridge image in CAR format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.car`

Images start with the `CART` signature and use the 5200-specific cartridge types.

## Atari 8-bit computer disk image in ATR format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.atr`

Images start with the 0x0296 signature followed by the image size and sector size.

## Atari 8-bit computer disk image in XFD format

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.xfd`

Headerless images that can only be distinguished by size and boot sector contents.

## Atari 8-bit computer disk image in ATX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.atx`

Images start with the `AT8X` signature and record per-sector timing and copy protection data.

## Atari 8-bit computer disk image in DCM format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dcm`

DiskComm archives start with a 0xF9 or 0xFA pass type byte.

## Atari 8-bit computer disk image in PRO format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.pro`

No authoritative description of the APE ProSystem layout or its phantom sector records is available.

## Atari 8-bit computer cassette image in CAS format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cas`

Images start with a `FUJI` chunk followed by `baud` and `data` chunks.

## Atari 8-bit computer executable in XEX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.xex`, `.com`, `.exe`

Executables start with the 0xFFFF binary load signature followed by segment address ranges.

## Atari 8-bit computer tokenized BASIC program

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bas`

Headerless programs that can only be identified heuristically from their table pointers.

## Atari ST cartridge dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.img`, `.stc`

Application and diagnostic cartridges start with the 0xABCDEF42 or 0xFA52235F signature.

## Atari ST disk image in ST format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.st`

Headerless images hold a FAT12 volume described by the boot sector BIOS parameter block.

## Atari ST disk image in MSA format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.msa`

Images start with the 0x0E0F signature followed by the geometry, and tracks may be run-length encoded.

## Atari ST disk image in DIM format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dim`

FastCopy Pro images start with the 0x4242 signature followed by a 32-byte header.

## Atari ST disk image in Pasti STX format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.stx`

Images start with the `RSY\0` signature followed by per-track sector and timing records.

## Atari ST disk image in IPF format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.ipf`, `.ctr`

The Software Preservation Society has not published a complete specification of the IPF and CTRaw formats.

## Atari ST / TT / Falcon hard disk image

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.img`, `.hd`

Raw ACSI, SCSI, and IDE images hold an AHDI or ICD partition table in the root sector, or an MBR.

## Atari ST TOS firmware image

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.img`, `.rom`

Images start with a branch instruction followed by the TOS version, and are 192, 256, or 512 KiB in size.

## Atari ST executable in GEMDOS format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.prg`, `.tos`, `.ttp`, `.app`

Executables start with the 0x601A signature followed by the text, data, BSS, and symbol table sizes.
