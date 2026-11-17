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

Track 0 uses single density 128-byte sectors and the remaining tracks double density 256-byte sectors, but the Disk BASIC and CP/M directory
layouts are not documented in enough detail.

## Spectravideo SVI-318 / SVI-328 cassette image in CAS format

- **Supported**: No
- **Support Planned**: Documentation Required
- **File Extensions**: `.cas`

Blocks are separated by synchronization headers whose exact layout is only described by emulator source code.
