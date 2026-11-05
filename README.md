# FRIT: Ferroin’s ROM Inspection Tool

FRIT is a cross-platform Python module and command-line tool for working with ROM collections and emulation
tooling. It is intended to supplement a ‘regular’ ROM manager like [igir](https://igir.io/) or
[ROMVault](https://www.romvault.com/), covering a number of functions not commonly found in ROM managers.

FRIT requires Python 3.14 or newer.

## Features

- Minimal dependencies on external tooling. FRIT tries to avoid needing external tools when possible.
- ROM format detection based on file contents.
- Extraction of information in ROM, copier, and emulator headers.
- Calculation of [RetroAchievements](https://retroachievements.org) file hashes.
- Calculation of [libretro](https://www.libretro.com/) database IDs (the value of the `crc32` key in libretro
  playlists).
- Transparent handling of archive files containing a single ROM file.
- Libretro-style archive path handling (such as `archive.zip#rom.bin` to indicate `rom.bin` within `archive.zip`).
- Support for applying patches to ROM files.
- Support for creation, conversion, and verification of some common patch formats.
- Support for softpatching of ROM files, including libretro-style automatic softpatching.

### Supported ROM file types

- Atari VCS/2600/5200 cartridge dumps
- Atari 7800 cartridge dumps, with or without the A78 file header
- GCE Vectrex cartridge dumps
- Nintendo Entertainment System cartridge dumps in iNES, NES 2.0, and raw formats
- Nintendo Game Boy, Game Boy Color, and Game Boy Advance cartridge dumps
- Nintendo Pokémon Mini cartridge dumps
- Nintendo SNES cartridge dumps in SMC, SFC, FIG, and SWC formats, with or without SWC copier headers
- Nintendo 64 cartridge dumps, in native, little endian, and byte swapped formats
- Nintendo 64DD disk images
- Sega SG-1000 / SC-3000 cartridge dumps
- Sega Master System cartridge dumps
- Sega GameGear cartridge dumps
- Sega Mega Drive/Genesis/Pico/Nomad cartridge dumps
- Sega 32X cartridge dumps

### Supported archive and file compression types

- ZIP/ZIP64 archives: Read, Write
- 7-Zip archives (using libarchive): Read only
- RAR archives (original and v5, using libarchive): Read only
- GZip compressed ROM files: Read, Write
- BZip2 compressed ROM files: Read, Write
- XZ compressed ROM files: Read, Write
- Zstd compressed ROM files: Read, Write

### Supported patch file formats

- IPS (both ‘classic’ and IPS32): Verify, Apply, Create
- UPS: Verify, Apply, Create
- BPS: Verify, Apply

## Planned Features

- Extraction of information encoded in No-Intro, ReDump, and TOSEC file names for ROMs.
- Tools for working with libretro playlists.
- JSON and YAML output from the CLI tool to support easy parsing in other tools.
- Linux OCI image for easy usage of the CLI tool on any Linux system (including WSL2).
- Command to perform ROM lookups in various databses (libretro, No-Intro, etc)

### Planned ROM file type support

- 3DO disc images in ISO, BIN/CUE, or CHD format
- Arduboy / Arduboy FX game dumps
- Atari Jaguar cartridge dumps and Jaguar Server executables
- Atari Lynx cartridge dumps, with or without headers
- Bandai WonderSwan and WonderSwan Color cartridge dumps
- Coleco ColecoVision cartridge dumps
- Fairchild Channel F cartridge dumps
- FinalBurn Neo / MAME style arcade dumps
- Magnavox Odyssey² cartridge dumps
- Matel IntelliVision cartridge dumps
- NEC CD-ROM² / TurboGrafx-CD disc images in ISO, BIN/CUE, or CHD format
- NEC PC Engine / TurboGrafx-16 cartridge dumps
- Nintendo 3DS cartridge dumps in decrypted 3DS and CCI formats
- Nintendo Entertainment System cartridge dumps in UNIF and TNES formats
- Nintendo Famicom Disk System disk images in FDS and QD formats
- Nintendo GameCube disc images in ISO or RVZ format
- Nintendo DS/DSi cartridge dumps in NDS format
- Nintendo DSi digital distribution archives
- Nintendo Virtual Boy cartridge dumps
- Nintendo Wii disc images in ISO or RVZ format
- Nintendo Wii WAD digital distribution archives
- Sega CD/Mega CD disc images in ISO, BIN/CUE, or CHD format
- Sega Dreamcast disc images in GDI, ISO, BIN/CUE, or CHD format
- Sega Saturn disc images in ISO, BIN/CUE, or CHD format
- SNK Neo Geo AES cartridge dumps in NeoSD format
- SNK Neo Geo CD disc images in ISO, BIN/CUE, or CHD format
- SNK Neo Geo Pocket and Pocket Color cartridge dumps
- Sony PlayStation 1 disc images in ISO, BIN/CUE, or CHD format
- Sony PlayStation 2 disc images in ISO, BIN/CUE, or CHD format
- Sony PlayStation Portable disc images in ISO, BIN/CUE, or CHD format
- Uzebox cartridge dumps
- WASM-4 game dumps
- Wattara SuperVision cartridge dumps

### Planned patch format support

- xdelta/VCDIFF
