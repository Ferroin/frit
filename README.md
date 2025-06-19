# PyRMTK: The Python ROM Management Tool Kit

PyRMTK is a cross-platform Python package for building tools for managing ROM collections, and a command-line interface
using that package to provide some useful tools for those who are managing their collections without a ROM manager.

PyRMTK originated out of my frustration at how disjoint so many of the tools for working with ROM files are. Some
are Windows-only. Some essentially require a full desktop environment even though they aren’t actually doing
anything that needs it. Some are GUI-only. Quite often tools are specific to only one type of ROM. And in some
cases no good tool exists that does something clearly useful (for example, I have found no standalone tool for
cross-checking RetroAchievements hashes for ROM files).

PyRMTK aims to resolve that as much as possible.

## Features

- Zero dependencies on external tooling. Unlike many other ROM managers, pyrmtk does not need external CLI commands
  for any of it’s functionality.
- ROM format autodetection that prioritizes internal structure over file extensions.
- Automatic parsing of file/ROM headers into easily manageable formats.
- Dumping of all computed/parsed ROM info.
- Single-pass computation of commonly used file checksums and hashes (CRC32, MD5, SHA1).
- Calculation of [RetroAchievements](https://retroachievements.org) file hashes.
- Calculation of [libretro](https://www.libretro.com/) database IDs (the value of the `crc32` key in libretro
  playlists).
- Transparent handling of archive files containing a single ROM file.
- Libretro-style archive path handling (such as `archive.zip#rom.bin` to indicate `rom.bin` within `archive.zip`).
- Support for multiple non-archive compression formats for ROM files.
- Support for creating/extracting/converting most supported archive and compression formats.
- Support for converting between intercompatible ROM formats (including stripping copier/emulator headers).
- Support for applying patches to ROM files.
- Support for creation, conversion, and verification of patches.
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

- JSON output from the CLI tool to support easy parsing in other tools.
- Linux OCI image for easy usage of the CLI tool on any Linux system (including WSL2).
- Tools for working with libretro playlists.
- Command to perform ROM lookups in various databses (libretro, No-Intro, etc)

### Planned ROM file type support

- 3DO disc images in ISO, BIN/CUE, or CHD format
- Atari Lynx cartridge dumps, with or without headers
- Atari Jaguar cartridge dumps and Jaguar Server executables
- Bandai WonderSwan and WonderSwan Color cartridge dumps
- Coleco ColecoVision cartridge dumps
- NEC PC Engine / TurboGrafx-16 cartridge dumps
- NEC TurboGrafx-CD disc images in ISO, BIN/CUE, or CHD format
- Nintendo Entertainment System cartridge dumps in UNIF and TNES formats
- Nintendo GameCube disc images in ISO or RVZ format
- Nintendo DS/DSi cartridge dumps in NDS format
- Nintendo Virtual Boy cartridge dumps
- Sega CD/Mega CD disc images in ISO, BIN/CUE, or CHD format
- Sega Saturn disc images in ISO, BIN/CUE, or CHD format
- Sega Dreamcast disc images in GDI, ISO, BIN/CUE, or CHD format
- SNK Neo Geo AES cartridge dumps in NeoSD format
- SNK Neo Geo CD disc images in ISO, BIN/CUE, or CHD format
- SNK Neo Geo Pocket and Pocket Color cartridge dumps
- Sony PlayStation 1 disc images in ISO, BIN/CUE, or CHD format
- Sony PlayStation 2 disc images in ISO, BIN/CUE, or CHD format
- Sony PlayStation Portable disc images in ISO, BIN/CUE, or CHD format

### Planned patch format support

- xdelta/VCDIFF
