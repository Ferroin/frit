# Supported file formats

## ROM formats

ROM formats supported by FRIT may be identified either by file extension or by the presence of one or more headers within the file itself. File
extension matching is generally less reliable than header matching. Matching for most formats is limited by file extension regardless of the
identification mechanism.

### Format list

#### Atari VCS/2600 cartridge dump

- Identification: File extension
- Extensions: `.a26`, `.bin`
- Parsed Data: Filename only

#### Atari 5200 cartridge dump

- Identification: File extension
- Extensions: `.a52`, `.bin`
- Parsed Data: Filename only

#### Atari 7800 cartridge dump without header

- Identification: File extension
- Extensions: `.a78`, `.bin`
- Parsed Data: Filename only

#### Atari 7800 cartridge dump with A78 header

- Identification: A78 header
- Extensions: `.a78`, `.bin`
- Parsed Data: Filename, all A78 header fields

#### GCE Vectrex cartridge dump

- Identification: Internal ROM header
- Extensions: `.vec`
- Parsed Data: Filename, all internal ROM header fields

#### GameBoy cartridge dump

- Identification: Internal ROM header
- Extensions: `.gb`, `.gbc`, `.sgb`
- Parsed Data: Filename, most internal ROM header fields

#### GameBoy Advance cartridge dump

- Identification: Internal ROM header
- Extensions: `.gba`, `.agb`
- Parsed Data: Filename, most internal ROM header fields

#### GameBoy Color cartridge dump

- Identification: Internal ROM header
- Extensions: `.gbc`
- Parsed Data: Filename, most internal ROM header fields

#### Nintendo 64 big endian cartridge dump

- Identification: Internal ROM header
- Extensions: `.z64`, `.n64`
- Parsed Data: Filename, most internal ROM header fields

#### Nintendo 64 little endian cartridge dump

- Identification: Internal ROM header
- Extensions: `.n64`
- Parsed Data: Filename, most internal ROM header fields

#### Nintendo 64 byte swapped cartridge dump

- Identification: Internal ROM header
- Extensions: `.v64`, `.n64`
- Parsed Data: Filename, most internal ROM header fields

#### Nintendo 64 64DD disk image

- Identification: Internal ROM header
- Extensions: `.ndd`
- Parsed Data: Filename, most internal ROM header fields

#### Nintendo Entertainment System / Famicom cartridge dump

- Identification: File extension
- Extensions: `.nes`
- Parsed Data: Filename only

#### Nintendo Entertainment System / Famicom cartridge dump with iNES header

- Identification: iNES header
- Extensions: `.nes`
- Parsed Data: Filename, most iNES header fields

#### Nintendo Entertainment System / Famicom cartridge dump with NES 2.0 header

- Identification: NES 2.0 header
- Extensions: `.nes`
- Parsed Data: Filename, most NES 2.0 header fields

#### Pokémon Mini cartridge dump

- Identification: Internal ROM header
- Extensions: `.mini`, `.min`
- Parsed Data: Filename, most internal ROM header fields

#### Sega 32X cartridge dump

- Identification: Internal ROM header
- Extensions: `.32x`
- Parsed Data: Filename, most internal ROM header fields

#### Sega CD / Mega CD boot ROM dump

- Identification: Internal ROM header
- Extensions: `.bin`
- Parsed Data: Filename, most internal ROM header fields

#### Sega Game Gear cartridge dump

- Identification: Internal ROM header
- Extensions: `.gg`, `.rom`, `.bin`
- Parsed Data: Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental
  headers

#### Sega Master System cartridge dump

- Identification: Internal ROM header
- Extensions: `.sms`, `.bms`, `.rom`, `.bin`
- Parsed Data: Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental
  headers

#### Sega Mega Drive / Genesis cartridge dump

- Identification: Internal ROM header
- Extensions: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- Parsed Data: Filename, most internal ROM header fields

#### Sega Pico cartridge dump

- Identification: Internal ROM header
- Extensions: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- Parsed Data: Filename, most internal ROM header fields

#### Sega SG-1000 / SC-3000 cartridge dump

- Identification: File extension
- Extensions: `.sg`, `.sgd`, `.bin`
- Parsed Data: Filename only

#### Sega TMSS boot ROM dump

- Identification: Internal ROM header
- Extensions: `.bin`
- Parsed Data: Filename, most internal ROM header fields

#### Sega TeraDrive cartridge dump

- Identification: Internal ROM header
- Extensions: `.68k`, `.bin`
- Parsed Data: Filename, most internal ROM header fields

#### Super Nintendo Entertainment System / Super Famicom cartridge dump

- Identification: Internal ROM header
- Extensions: `.sfc`, `.smc`, `.swc`, `.fig`
- Parsed Data: Filename, most internal ROM header fields

#### Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header

- Identification: Internal ROM header and SWC/SMC header
- Extensions: `.sfc`, `.smc`, `.swc`, `.fig`
- Parsed Data: Filename, most internal ROM header fields, most SWC/SMC header fields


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

### Format list

#### Bzip2

- File Extensions: `.bz2`
- Read: ✔
- Write: ✔

#### GZip

- File Extensions: `.gz`
- Read: ✔
- Write: ✔

#### RAR

- File Extensions: `.rar`
- Read: ✔
- Write: ❌
- Notes: Requires either libarchive (limited support for only some RAR variants), unrar, or some other tool supported by
  the Python rarfile package. Does not support encrypted RAR files.

#### 7-Zip

- File Extensions: `.7z`
- Read: ✔
- Write: ❌
- Notes: Requires libarchive for full feature support.

#### XZ / LZMA

- File Extensions: `.xz`, `.lzma`
- Read: ✔
- Write: ✔
- Notes: Only XZ format is supported for creation.

#### ZIP / ZIP64

- File Extensions: `.zip`
- Read: ✔
- Write: ✔
- Notes: Does not currently support creating TORRENTZIP or RVZSTD compliant archives.

#### Zstd

- File Extensions: `.zst`, `.zstd`
- Read: ✔
- Write: ✔


## Patch Formats

### Format list

#### BPS

- File Extensions: `.bps`
- Read: ✔
- Write: ✔
- Notes: Generation uses bounded-memory greedy matching with additional seeks and reads. Source matches are sampled for large files.
  Hash collisions may reduce compression. Metadata is empty in generated patches.

#### IPS / IPS32

- File Extensions: `.ips`
- Read: ✔
- Write: ✔
- Notes: Patch generation will autodetect whether IPS32 is required, and use regular IPS if IPS32 is not required.

#### UPS

- File Extensions: `.ups`
- Read: ✔
- Write: ✔


#### VCDIFF / xdelta3

- File Extensions: `.vcd`, `.vcdiff`, `.xdelta`, `.xdelta3`
- Read: ✔
- Write: ✔
- Notes: Supports the RFC 3284 default instruction table, all address modes, source and previous-target segments,
  overlapping copies, custom code tables, and xdelta3 application headers, Adler-32 checksums, and LZMA, DJW, and FGK secondary compression.
  Both RFC 3284 custom-table headers and the lengthless open-vcdiff variant are accepted.
  Custom tables use the default table as their dictionary; nested custom tables are rejected.
  Generation uses sampled greedy matching with bounded indexes and one-MiB target windows, similar to BPS generation.
  Pass `{'xdelta3': True}` to `generate()` or `convert()` to include Adler-32 window checksums; the default emits standard VCDIFF.
  Generation does not use secondary compression. Input positions are restored even if generation fails.
  Reading uses section offsets, bounded transfers, and disk-backed output, secondary sections, and DJW selectors, trading IO for memory.
  Huffman tables and FGK adaptive trees have bounded size; FGK state is retained separately for each section across windows.
  Standard VCDIFF can only verify source segment bounds; checksummed patches additionally validate decoded target windows.
  Sources with the wrong contents can pass `verify()` and fail checksum validation during application.
- References: [RFC 3284](https://www.rfc-editor.org/rfc/rfc3284),
  [xdelta3 decoder](https://github.com/jmacd/xdelta/blob/main/xdelta3/xdelta3-decode.h).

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
