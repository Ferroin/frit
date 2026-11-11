# FRIT: Ferroin’s ROM Inspection Tool

FRIT is a cross-platform Python module and command-line tool for working with ROM collections and emulation
tooling. It is intended to supplement a ‘regular’ ROM manager like [igir](https://igir.io/) or
[ROMVault](https://www.romvault.com/), covering a number of functions not commonly found in ROM managers.

FRIT requires Python 3.14 or newer.

FRIT is split into multiple packages that share the `frit` namespace and a single version number:

- [`frit-core`](./packages/frit-core/) provides the `frit.core` Python package, which implements all of the
  functionality of FRIT.
- [`frit-cli`](./packages/frit-cli/) provides the `frit.cli` Python package and the `frit` command-line tool, and
  depends on `frit-core`.
- [`frit-native-archive`](./packages/frit-native-archive/) provides the `frit.native.archive` Python package, an optional
  native extension with libarchive bindings that `frit-core` uses for additional archive format support.
- [`frit-native-zip`](./packages/frit-native-zip/) provides the `frit.native.zip` Python package, an optional native
  extension with the zlib and zstd compressors that `frit-core` uses to write reproducible TorrentZip and RVZSTD archives.
- [`frit-native-chd`](./packages/frit-native-chd/) provides the `frit.native.chd` Python package, an optional native
  extension with libchdr bindings that `frit-core` uses to decompress CHD files faster.

Information about supported file formats can be found [here](./doc/formats/README.md).

## Features

- Minimal dependencies on external tooling. FRIT tries to avoid needing external tools when possible.
- ROM format detection based on file contents.
- Extraction of information encoded in No-Intro, Redump, and TOSEC file names for ROMs.
- Extraction of information in ROM, copier, and emulator headers.
- Calculation of [RetroAchievements](https://retroachievements.org) file hashes.
- Calculation of [libretro](https://www.libretro.com/) database IDs (the value of the `crc32` key in libretro
  playlists).
- Transparent handling of archive files containing a single ROM file.
- Libretro-style archive path handling (such as `archive.zip#rom.bin` to indicate `rom.bin` within `archive.zip`).
- Support for applying patches to ROM files.
- YAML output from CLI information commands and JSON/YAML metadata serialization in the Python API.
- Support for creation, conversion, and verification of some common patch formats.
- Support for softpatching of ROM files, including libretro-style automatic softpatching.

## Planned Features

- Tools for working with libretro playlists.
- JSON output from the CLI tool.
- Linux OCI image and AppImage for easy usage of the CLI tool on any Linux system (including WSL2).
- Command to perform ROM lookups in various databases (libretro, No-Intro, etc.).
