# FRIT: Ferroin’s ROM Indexing Tool

FRIT is a cross-platform Python module, command-line tool, and MCP server for working with ROM collections and emulation tooling. It is not
currently a ROM manager (though that functionality is planned for a future release). It was originally intended to supplement a ‘regular’
ROM manager like [igir](https://igir.io/) or [ROMVault](https://www.romvault.com/), covering an assortment of functionality not commonly
found in ROM managers, but has since grown well beyond that original purpose.

Unlike most ROM managers and ROM conversion tools, FRIT does detailed structural and heuristic analysis of the ROM files it works with,
which has a couple of interesting benefits:

- The type/platform of a ROM can be identified, usually with a very high degree of confidence, without needing DAT files or a database to
  match against.
- Invalid ROMs that would be rejected by emulators or real hardware can be properly recognized as being invalid.
- Information embedded in the ROM itself can be queried. Depending on the type of ROM this could be nothing at all, or it could be a massive
  amount of metadata.
- Because filesystem structures often need to be inspected to positively identify many ROM formats that embed them, FRIT is generally able
  to process embedded filesystems in full, and thus can list and extract files from them.

The structural analysis is extremely reliable in most cases, with near zero false negatives or false positives. Heuristic matching is somewhat
less reliable, but still pretty good with near zero false negatives and fairly few false positives, with false positives mostly limited to
similar systems.

## Features

- Identification of ROM formats based on structural and heuristic matching.
- Parsing of information from filenames based on No-Intro, Redump, and TOSEC naming conventions.
- Parsing of internal ROM headers and external copier/emulator headers, including extraction of most of the embedded
  data.
- Calculation of [RetroAchievements](https://retroachievements.org) file hashes, and lookups of ROMs on RetroAchievements based on their
  RetroAchievements hash.
- Calculation of [libretro](https://www.libretro.com/) database IDs (the value of the `crc32` key in libretro playlists), and lookups of ROMs
  in the official libretro databases.
- Support for parsing of a number of common DAT and database formats, and matching of ROMs against those DATs and databases.
- Mostly transparent handling of archive files and compressed ROMs, with libretro-style path handling (such as
  `archive.zip#rom.bin` to indicate `rom.bin` within `archive.zip`).
- Support for creation, conversion, and extraction of a variety of archive and compression formats in ways that
  they would normally be used for ROMs.
- Support for applying a number of common patch formats to ROM files.
- Support for creation, conversion, and verification of some common patch formats.
- Support for softpatching of ROM files, including libretro-style automatic softpatching.
- Support for accessing files within embedded filesystems in ROM formats that embed filesystems (it's like ninfs,
  chdmounter, or fuse-wiiu, but for a much wider variety of formats).
- Support for management of DAT files and databases for matching against. FRIT knows about a number of commonly used DAT collections and ROM
  databases, and has support for fetching/updating them for you so you don't have to manage the files yourself.

See the [list of supported ROM, patch, container, and DAT formats](./doc/formats/README.md) and the
[list of managed databases](./doc/databases/README.md).

## Structure

FRIT is split into multiple packages that share the `frit` namespace and a single version number:

- [`frit-core`](./packages/frit-core/) provides the `frit.core` Python package, which implements all of the
  functionality of FRIT.
- [`frit-frontend-cli`](./packages/frit-frontend-cli/) provides the `frit.frontend.cli` Python package and the `frit` command-line tool, and
  depends on `frit-core`, `frit-config`, and `frit-frontend-common`.
- [`frit-frontend-mcp`](./packages/frit-frontend-mcp/) provides the `frit.frontend.mcp` Python package and the `frit-mcp`
  MCP server, and depends on `frit-core`, `frit-config`, and `frit-frontend-common`.
- [`frit-frontend-common`](./packages/frit-frontend-common/) provides the `frit.frontend._common` Python package, which
  holds code shared by the frontends, and depends on `frit-core` and `frit-config`.
- [`frit-config`](./packages/frit-config/) provides the `frit.config` Python package, which handles configuration
  parsing for the command-line and MCP frontends, and depends on `frit-core`.
- [`frit-native-7z`](./packages/frit-native-7z/) provides the optional `frit.native.7z` package for reading and
  writing 7-Zip archives.
- [`frit-native-lhasa`](./packages/frit-native-lhasa/) provides the optional `frit.native.lhasa` package for reading
  LHA/LZH, LArc, and PMarc archives.
- [`frit-native-dolphin`](./packages/frit-native-dolphin/) provides the optional `frit.native.dolphin` package for
  RVZ packing, WIA PURGE decoding, and Wii and NFS sector processing, implemented in Rust.
- [`frit-native-dat`](./packages/frit-native-dat/) provides the optional `frit.native.dat` package for faster XML DAT parsing.
- [`frit-native-ecm`](./packages/frit-native-ecm/) provides the optional `frit.native.ecm` package for faster ECM disc image decoding.
- [`frit-native-struct`](./packages/frit-native-struct/) accelerates byte permutations, BEATS decoding, and compound fields.
- [`frit-native-zip`](./packages/frit-native-zip/) provides the `frit.native.zip` Python package, an optional native
  extension with the zlib and zstd compressors that `frit-core` uses to write reproducible TorrentZip and RVZSTD
  archives.
- [`frit-native-chd`](./packages/frit-native-chd/) provides the `frit.native.chd` Python package, an optional native
  extension that implements CHD compression and decompression in Rust.

FRIT requires Python 3.15 or newer.

## User Documentation

- [CLI commands](doc/user/cli/README.md)
- [MCP server and tools](doc/user/mcp/README.md)
- [configuration](doc/user/CONFIG.md)
- [plugins](doc/user/PLUGINS.md)
- [supported formats](doc/formats/README.md)
- [managed databases](doc/databases/README.md)

## Developer Documentation

- [Plugin development](doc/PLUGIN_DEVELOPMENT.md)
- [Build a standalone executable with PEX](doc/packaging.md).

Documentation for those looking to use FRIT as a Python module is located in the module, class, and function docstrings (and in some cases
in comments in the code).

## Responsible Usage

FRIT and it's author do not condone or endorse piracy. Ensure that you have legitimate legal access to any ROMs you are using FRIT to inspect
or manage. In most cases this means you need to be working with dumps of games that you yourself actually own.

Discussion of piracy, requests for ROMs, or information about where to obtain them (_including any detailed instructions regarding
how to dump them yourself_) in any channels officially related to FRIT **WILL NOT BE TOLERATED**. Any such messages _will_ be removed, and
repeat offenders _will_ be blocked/banned.

### Encrypted ROMs

All major consoles and handhelds from the seventh generation onwards have utilized some level of encryption or other obfuscation-based DRM
for at least some of their software. However, most emulation software for these platforms explicitly requires decrypted ROMs, or possibly
the decryption keys themselves.

Actually dealing with that decryption is a legally complex issue, with overreaching on this being a common reason for emulation projects to
be shut down.

We have essentially the same fundamental stance about this as the Dolphin Emulator does: Decryption (and possible reencryption) of ROMs is
a matter of interoperability and handling of obsolete and/or abandoned software, and thus is generally allowed under most IP laws provided
the user has legal access to the ROMs in the first place.

However, we take a slightly more conservative stance as far as actually handling it than Dolphin does. When possible, encrypted formats are
treated as wholly distinct formats from their decrypted equivalents, and users who want to use frit for the purpose of working with encrypted
ROMs must supply their own decryption keys as part of the plugin configuration for the plugins that provide those ROM formats.

## AI Disclosure

Generative AI has been used extensively in the development of this project. If you don't like that then that is perfectly fine, and you have
the option of choosing to not use the project at all. That said, FRIT would likely never have happened without AI usage, and even if it did
it probably wouldn’t have been anywhere near as feature-complete as it is now.
