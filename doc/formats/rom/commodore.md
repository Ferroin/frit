# Commodore ROM Formats

## Commodore 64 cartridge image in CRT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.crt`

## Commodore 64 raw cartridge dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

Standard 8 KiB and 16 KiB cartridges carry the `CBM80` autostart signature at offset 4.

## Commodore 64DTV flash ROM dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`

Raw 2 MiB flash ROM images lack a standard container header.

## Commodore 128 cartridge image in CRT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.crt`

## Commodore 128 raw function ROM dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

Internal and external function ROMs carry the `CBM` module signature at offset 7.

## Commodore VIC-20 cartridge image in CRT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.crt`

## Commodore VIC-20 raw cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.20`, `.40`, `.60`, `.a0`, `.b0`, `.bin`, `.rom`, `.prg`

Only `$A000` block dumps carry the `A0CBM` autostart signature; other block dumps lack a uniform header.

## Commodore Plus/4 / C16 cartridge image in CRT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.crt`

## Commodore Plus/4 / C16 raw cartridge dump

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.bin`, `.rom`

264-series cartridges carry the `CBM` module signature at offset 7.

## Commodore CBM-II cartridge image in CRT format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.crt`

## Commodore CBM-II raw cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Raw headerless cartridge dumps require real ROMs to establish detection heuristics.

## Commodore PET option ROM dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.bin`, `.rom`

Raw headerless option ROMs require real ROMs to establish detection heuristics.

## Commodore 1541 / 2031 / 3040 / 4040 disk image in D64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d64`

## Commodore 1541 GCR disk image in G64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.g64`

## Commodore 1541 flux pulse disk image in P64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.p64`

## Commodore 1571 disk image in D71 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d71`

## Commodore 1571 GCR disk image in G71 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.g71`

## Commodore 1581 disk image in D81 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d81`

## Commodore 8050 disk image in D80 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d80`

## Commodore 8250 / SFD-1001 disk image in D82 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d82`

## Commodore CMD FD-2000 / FD-4000 disk image in D1M / D2M / D4M format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.d1m`, `.d2m`, `.d4m`

## Commodore CMD HD hard disk image in DHD format

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.dhd`

Raw SCSI hard disk images lack a fixed header; real images are needed to verify CMD HD partition and HD DOS detection heuristics.

## Commodore disk image in X64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.x64`

## Commodore cassette image in T64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.t64`

## Commodore raw cassette image in TAP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.tap`

## Commodore program file in PRG format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.prg`

## Commodore PC64 file container in P00 / S00 / U00 / R00 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.p00`, `.s00`, `.u00`, `.r00`

## Commodore Amiga disk image in ADF format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.adf`

Headerless 880 KiB or 1760 KiB images; AmigaDOS volumes carry the `DOS` signature in the boot block.

## Commodore Amiga disk image in extended ADF format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.adf`

Images start with the `UAE-1ADF` or `UAE--ADF` signature followed by a track table.

## Commodore Amiga disk image in DMS format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.dms`

DiskMasher archives start with the `DMS!` signature followed by a header with a CRC.

## Commodore Amiga disk image in IPF format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.ipf`

The Software Preservation Society has not published a complete specification of the IPF format.

## Commodore Amiga disk image in FDI format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.fdi`

Disk2FDI images start with the `Formatted Disk Image file` signature.

## Commodore Amiga flux disk image in SCP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.scp`

SuperCard Pro images start with the `SCP` signature followed by the disk type and track offsets.

## Commodore Amiga hard disk image in HDF format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.hdf`, `.hdz`

Images hold either a Rigid Disk Block, identified by the `RDSK` signature, or a single partition with an AmigaDOS boot block.

## Commodore Amiga CD32 disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Discs are identified by the `CD32.TM` trademark file in the root directory.

## Commodore Amiga CD32 disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CD32.TM` trademark file in the root directory.

## Commodore Amiga CD32 disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CD32.TM` trademark file in the root directory.

## Commodore CDTV disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`, `.bin`

Discs are identified by the `CDTV.TM` trademark file in the root directory.

## Commodore CDTV disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

Discs are identified by the `CDTV.TM` trademark file in the root directory.

## Commodore CDTV disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`

Discs are identified by the `CDTV.TM` trademark file in the root directory.

## Commodore Amiga WHDLoad package in LHA format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.lha`

Packages are LHA archives holding a WHDLoad slave, identified by the `WHDLOADS` signature at offset 4 of its first hunk.

## Commodore Amiga executable in hunk format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.exe`

Executables start with the 0x000003F3 `HUNK_HEADER` signature. Amiga executables usually have no file extension.

## Commodore Amiga Kickstart firmware image

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.rom`

Images are 256 KiB or 512 KiB, start with 0x1111 or 0x1114, and end with a checksum that sums to 0xFFFFFFFF.

## Commodore Amiga encrypted Kickstart firmware image

- **Supported**: No
- **Support Planned**: No
- **File Extensions**: `.rom`

Images start with the `AMIROMTYPE1` signature and can only be decrypted with a key file that must not be distributed with frit.
