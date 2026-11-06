# Supported file formats

## ROM formats

ROM formats supported by FRIT may be identified either by file extension or by the presence of one or more headers within the file itself. File
extension matching is generally less reliable than header matching. Matching for most formats is limited by file extension regardless of the
identification mechanism.

| Format | Identification | Extensions | Parsed Data |
|:--- |:---:|:---:|:--- |
| Atari VCS/2600 cartridge dump | File extension | `.a26`, `.bin` | Filename only |
| Atari 5200 cartridge dump | File extension | `.a52`, `.bin` | Filename only |
| Atari 7800 cartridge dump without header | File extension | `.a78`, `.bin` | Filename only |
| Atari 7800 cartridge dump with A78 header | A78 header | `.a78`, `.bin` | Filename, all A78 header fields |
| GCE Vectrex cartridge dump | Internal ROM header | `.vec` | Filename, all internal ROM header fields |
| GameBoy cartridge dump | Internal ROM header | `.gb`, `.gbc`, `.sgb` | Filename, most internal ROM header fields |
| GameBoy Advance cartridge dump | Internal ROM header | `.gba`, `.agb` | Filename, most internal ROM header fields |
| GameBoy Color cartridge dump | Internal ROM header | `.gbc` | Filename, most internal ROM header fields |
| Nintendo 64 big endian cartridge dump | Internal ROM header | `.z64`, `.n64` | Filename, most internal ROM header fields |
| Nintendo 64 little endian cartridge dump | Internal ROM header | `.n64` | Filename, most internal ROM header fields |
| Nintendo 64 byte swapped cartridge dump | Internal ROM header | `.v64`, `.n64` | Filename, most internal ROM header fields |
| Nintendo 64 64DD disk image | Internal ROM header | `.ndd` | Filename, most internal ROM header fields |
| Nintendo Entertainment System / Famicom cartridge dump | File extension | `.nes` | Filename only |
| Nintendo Entertainment System / Famicom cartridge dump with iNES header | iNES header | `.nes` | Filename, most iNES header fields |
| Nintendo Entertainment System / Famicom cartridge dump with NES 2.0 header | NES 2.0 header | `.nes` | Filename, most NES 2.0 header fields |
| Pokémon Mini cartridge dump | Internal ROM header | `.mini`, `.min` | Filename, most internal ROM header fields |
| Sega 32X cartridge dump | Internal ROM header | `.32x` | Filename, most internal ROM header fields |
| Sega CD / Mega CD boot ROM dump | Internal ROM header | `.bin` | Filename, most internal ROM header fields |
| Sega Game Gear cartridge dump | Internal ROM header | `.gg`, `.rom`, `.bin` | Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental headers |
| Sega Master System cartridge dump | Internal ROM header | `.sms`, `.bms`, `.rom`, `.bin` | Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental headers |
| Sega Mega Drive / Genesis cartridge dump | Internal ROM header | `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k` | Filename, most internal ROM header fields |
| Sega Pico cartridge dump | Internal ROM header | `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k` | Filename, most internal ROM header fields |
| Sega SG-1000 / SC-3000 cartridge dump | File extension | `.sg`, `.sgd`, `.bin` | Filename only |
| Sega TMSS boot ROM dump | Internal ROM header | `.bin` | Filename, most internal ROM header fields |
| Sega TeraDrive cartridge dump | Internal ROM header | `.68k`, `.bin` | Filename, most internal ROM header fields |
| Super Nintendo Entertainment System / Super Famicom cartridge dump | Internal ROM header | `.sfc`, `.smc`, `.swc`, `.fig` | Filename, most internal ROM header fields |
| Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header | Internal ROM header and SWC/SMC header | `.sfc`, `.smc`, `.swc`, `.fig` | Filename, most internal ROM header fields, most SWC/SMC header fields |

### Planned ROM Formats

The following ROM formats are planned to be supported in the future:

- 3DO disc images in ISO, BIN/CUE, or CHD format
- Arduboy / Arduboy FX game dumps
- Atari Jaguar cartridge dumps and Jaguar Server executables
- Atari Lynx cartridge dumps, with or without headers
- Bandai WonderSwan and WonderSwan Color cartridge dumps
- Coleco ColecoVision cartridge dumps
- Fairchild Channel F cartridge dumps
- FinalBurn Neo / MAME style arcade dumps
- Magnavox Odyssey² cartridge dumps
- Mattel Intellivision cartridge dumps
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

## Container Formats

| Format | File Extensions | Read | Write | Notes |
|:--- |:---:|:---:|:---:|:--- |
| Bzip2 | `.bz2` | ✔ | ✔ | — |
| GZip | `.gz` | ✔ | ✔ | — |
| RAR | `.rar` | ✔ | ❌ | Requires either libarchive (limited support for only some RAR variants), unrar, or some other tool supported by the Python rarfile package. Does not support encrypted RAR files. |
| 7-Zip | `.7z` | ✔ | ❌ | Requires libarchive for full feature support. |
| XZ / LZMA | `.xz`, `.lzma` | ✔ | ✔ | Only XZ format is supported for creation. |
| ZIP / ZIP64 | `.zip` | ✔ | ✔ | Does not currently support creating TORRENTZIP or RVZSTD compliant archives. |
| Zstd | `.zst`, `.zstd` | ✔ | ✔ | — |

## Patch Formats

| Format | File Extensions | Read | Write | Notes |
|:--- |:---:|:---:|:---:|:--- |
| BPS | `.bps` | ✔ | ✔ | Generated patches contain no metadata. |
| IPS / IPS32 | `.ips` | ✔ | ✔ | Patch generation will autodetect whether IPS32 is required, and use regular IPS if IPS32 is not required. |
| UPS | `.ups` | ✔ | ✔ | — |
| VCDIFF / xdelta3 | `.vcd`, `.vcdiff`, `.xdelta`, `.xdelta3` | ✔ | ✔ | Reads VCDIFF and xdelta3 patches, including compressed patches. Creates uncompressed VCDIFF patches without checksums. `frit patch check` cannot confirm source contents; checksummed patches validate output when applied. |

### Planned formats

The following patch formats are planned to be supported in the future:

- BSDiff
- PPF 1.0, 2.0, and 3.0
- RUP / NINJA 2.0
- SSP
- xdelta

## Filesystem and disc utilities

The Python API also provides `CUESheet` for raw track access, `ISO9660Image` for ISO 9660 and Joliet filesystems,
and `UDFImage` for UDF revisions 1.00 through 2.50. These accept caller-owned binary streams; they are not registered
platform ROM formats. UDF sparable partitions are unsupported. See the module docstrings in `frit/rom/` for API limits.
