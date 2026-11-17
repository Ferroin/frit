# Spectravideo ROM Formats

## Spectravideo SVI-318 / SVI-328 cartridge dump

- **Supported**: No
- **Support Planned**: Actual ROMs Required
- **File Extensions**: `.rom`

Headerless dumps require real ROMs to establish detection heuristics.

## Spectravideo SVI-328 disk image

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.dsk`

Headerless images are 172,032 bytes for single-sided 40-track disks or 346,112 bytes for double-sided 40-track or single-sided 80-track
disks. Side 0 of track 0 holds 18 single density 128-byte sectors, and every other track side holds 17 double density 256-byte sectors. This
layout is taken from the disk image handling in blueMSX (`Src/IoDevice/Disk.c`). The Disk BASIC and CP/M directory layouts are not
described there, and other documentation for them is still required.

## Spectravideo SVI-318 / SVI-328 cassette image in CAS format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.cas`

Blocks are separated by synchronization headers whose exact layout is only described by emulator source code.
