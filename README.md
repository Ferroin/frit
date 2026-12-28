# FRIT: Ferroin’s ROM Indexing Tool

FRIT is a cross-platform Python module, command-line tool, and MCP server for working with ROM collections and emulation tooling. It was
originally intended to supplement a ‘regular’ ROM manager like [igir](https://igir.io/) or [ROMVault](https://www.romvault.com/), covering
an assortment of functionality not commonly found in ROM managers, but has since grown well beyond that original purpose. It now includes
basic ROM manager functionality of its own, which copies ROMs into an organized collection.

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
- Mostly transparent handling of archive files and compressed ROMs. Most things in FRIT that work with files are able to treat archives
  (such as ZIP files) as if they were directories, and transparently handle compressed files, using the system’s native path
  separator (so `foo.zip/bar.txt` would represent a file named `bar.txt` inside a ZIP archive named `foo.zip`). The command-line interface
  also accepts `#` as a separator like libretro does (`foo.zip#bar.txt`).
- Support for creation, conversion, and extraction of a variety of archive and compression formats in ways that they would normally be used for ROMs.
- Support for applying a number of common patch formats to ROM files.
- Support for creation, conversion, and verification of some common patch formats.
- Support for softpatching of ROM files, including libretro-style automatic softpatching.
- Support for parsing of a number of common DAT and database formats, and matching of ROMs against those DATs and databases.
- Support for organizing ROM collections. The [`frit manage`](./doc/user/cli/manage.md) command copies ROMs into a new directory with the names
  from DATs or databases, or sorted by platform without either.
- Support for making DAT files that list the ROMs in a directory, with [`frit dat generate`](./doc/user/cli/dat-generate.md).
- Support for making fixdats, which are DAT files that list only the files that a collection lacks, with
  [`frit dat fixdat`](./doc/user/cli/dat-fixdat.md).
- Support for management of DAT files and databases for matching against. FRIT knows about a number of commonly used DAT collections and ROM
  databases, and has support for fetching/updating them for you so you don't have to manage the files yourself.
- Support for accessing files within embedded filesystems in ROM formats that embed filesystems (it's like ninfs, chdmounter, or fuse-wiiu,
  but for a much wider variety of formats).

See the [list of supported ROM, patch, container, and DAT formats](./doc/formats/README.md) and the
[list of managed databases](./doc/databases/README.md).

## Running FRIT

The recommended way to use FRIT is through uvx:

```bash
uvx run --from 'frit-frontend-cli[all]' frit help
```

Or through pipx:

```bash
pipx run --spec 'frit-frontend-cli[all]' frit help
```

This requires a working Python 3.15 installation, and may require building some native extensions if you're on an exotic CPU architecture.

For those who don’t want to deal with installing Python and uv, standalone builds of FRIT can be downloaded [on the releases
page](https://github.com/Ferroin/frit/releases). These bundle all of FRIT's runtime dependencies including a Python interpreter into a single
executable, so you can just download and run them directly.

FRIT also runs in Docker on Linux AMD64 and ARM64. The same image provides the CLI and the MCP server. See the
[Docker CLI instructions](doc/user/cli/README.md#run-with-docker) and [MCP client setup](doc/user/mcp/README.md#run-with-docker).
Images are available on [Docker Hub](https://hub.docker.com/r/ahferroin7/frit) and [Quay.io](https://quay.io/repository/ahferroin7/frit).

FRIT also provides a standalone MCP server frontend via the `frit-frontend-mcp` package, which avoids some of the overhead of the CLI tool.

If you want to use FRIT from Python, you can usually skip the frontend packages and directly pull in `frit-core`. Note that by default
depending on `frit-core` does not include FRIT's own native extensions, which you probably want in many cases.

## Documentation

### For Users

- [CLI commands](doc/user/cli/README.md)
- [MCP server and tools](doc/user/mcp/README.md)
- [configuration](doc/user/CONFIG.md)
- [plugins](doc/user/PLUGINS.md)
- [supported formats](doc/formats/README.md)
- [managed databases](doc/databases/README.md)

### For Developers

- [Using FRIT as a Python module](doc/DEVELOPERS.md)
- [Plugin development](doc/PLUGIN_DEVELOPMENT.md)
- [Build a standalone executable with PEX](doc/packaging.md)

## Responsible Usage

FRIT and its author do not condone or endorse piracy. Ensure that you have legitimate legal access to any ROMs you are using FRIT to inspect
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

However, we take a slightly more conservative stance as far as actually handling it than Dolphin does. When possible, the encrypted parts of
ROMs are treated as opaque data that is not interacted with unless necessary, and users who want to use FRIT for the purpose of working with
encrypted ROMs must supply their own decryption keys as part of the plugin configuration for the plugins that provide those ROM formats.

## AI Disclosure

Generative AI has been used extensively in the development of this project. If you don't like that then that is perfectly fine, and you have
the option of choosing to not use the project at all. That said, FRIT would likely never have happened without AI usage, and even if it did
it probably wouldn’t have been anywhere near as feature-complete as it is now.
