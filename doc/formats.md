# Supported file formats

## ROM formats

ROM formats supported by FRIT may be identified either by file extension or by the presence of one or more headers within the file itself. File
extension matching is generally less reliable than header matching. Matching for most formats is limited by file extension regardless of the
identification mechanism. File extensions are matched without regard to case for ROMs, containers, archive members, and patches.
Formats identified only by file extension never take precedence over formats whose headers match the file, even partially.
Some formats without headers are additionally checked heuristically against common properties of their contents. A heuristic match takes
precedence over a match on file extension alone, but never over a header match. Heuristics may misidentify a file or fail to identify it.
If multiple formats match a given ROM, then the most specific format is automatically preferred (for example, NES 2.0 will always take
precedence over iNES even though all NES 2.0 ROMs can also be parsed as iNES ROMs).

ROM information includes a `filename` entry containing fields parsed from the ROM file name (without its extension) using the
No-Intro, Redump, or TOSEC naming conventions, along with the matched convention in `filename_format`. The entry is empty when the name
matches none of these conventions.

| Format | Identification | Extensions | Tested Against Real Dumps | Parsed Data | Notes |
|:--- |:---:|:---:|:---:|:--- |:--- |
| 3DO Interactive Multiplayer disc image in BIN/CUE format | Opera filesystem volume header in Mode 1 data track 1 | `.cue` | ❌ | Filename, volume header fields |  |
| 3DO Interactive Multiplayer disc image in CHD format | Opera filesystem volume header (as for BIN/CUE) | `.chd` | ✔ | Filename, volume header fields |  |
| Atari VCS/2600 cartridge dump | File extension, heuristics | `.a26`, `.bin` | ✔ | Filename only | Heuristics detect unbanked 2 KiB and 4 KiB dumps, and F8, E0, FA, F6, E7, F4, EF, and 3F bank switching (including SuperChip) |
| Atari 5200 cartridge dump | File extension, heuristics | `.a52`, `.bin` | ❌ | Filename only | Heuristics detect 4, 8, 16, and 32 KiB dumps without bank switching |
| Atari 7800 cartridge dump without header | File extension, heuristics | `.a78`, `.bin` | ✔ | Filename only | Heuristics detect dumps of up to 48 KiB without bank switching, and larger dumps with a fixed last bank |
| Atari 7800 cartridge dump with A78 header | A78 header | `.a78`, `.bin` | ❌ | Filename, all A78 header fields |  |
| Atari Lynx cartridge dump without header | File extension, heuristics | `.lyx` | ✔ | Filename only | Heuristics detect 64, 128, 256, and 512 KiB dumps that start with an encrypted boot loader |
| Atari Lynx cartridge dump with LNX header | LNX header | `.lnx` | ✔ | Filename, all LNX header fields |  |
| GCE Vectrex cartridge dump | Internal ROM header | `.vec` | ✔ | Filename, all internal ROM header fields |  |
| GameBoy cartridge dump | Internal ROM header | `.gb`, `.gbc`, `.sgb` | ✔ | Filename, most internal ROM header fields |  |
| GameBoy Advance cartridge dump | Internal ROM header | `.gba`, `.agb` | ✔ | Filename, most internal ROM header fields |  |
| GameBoy Color cartridge dump | Internal ROM header | `.gbc` | ✔ | Filename, most internal ROM header fields |  |
| NEC PC Engine / TurboGrafx-16 cartridge dump without header | File extension, heuristics | `.pce` | ✔ | Filename only | Heuristics detect dumps whose reset vector points into their first 8 KiB, and whose first 8 KiB holds at least six memory mapping instructions; dumps in the reversed bit order of TurboGrafx-16 cards are not detected |
| NEC PC Engine / TurboGrafx-16 cartridge dump with copier header | File size | `.pce` | ❌ | Filename, copier header fields | The copier header has no required contents, so it is assumed to be present when the file is 512 bytes larger than a whole number of kibibytes |
| NEC PC Engine SuperGrafx cartridge dump without header | File extension, heuristics | `.sgx` | ❌ | Filename only | Heuristics are the same as for PC Engine dumps |
| NEC PC Engine SuperGrafx cartridge dump with copier header | File size | `.sgx` | ❌ | Filename, copier header fields | Identified in the same way as PC Engine dumps with copier headers |
| Nintendo 64 big endian cartridge dump | Internal ROM header | `.z64`, `.n64` | ✔ | Filename, most internal ROM header fields |  |
| Nintendo 64 little endian cartridge dump | Internal ROM header | `.n64` | ❌ | Filename, most internal ROM header fields |  |
| Nintendo 64 byte swapped cartridge dump | Internal ROM header | `.v64`, `.n64` | ❌ | Filename, most internal ROM header fields |  |
| Nintendo 64 64DD disk image | Internal ROM header | `.ndd` | ❌ | Filename, most internal ROM header fields |  |
| Nintendo Entertainment System / Famicom cartridge dump | File extension, heuristics | `.nes` | ❌ | Filename only | Heuristics detect dumps whose PRG ROM has a size of a power of two of at least 16 KiB |
| Nintendo Entertainment System / Famicom cartridge dump with iNES header | iNES header | `.nes` | ❌ | Filename, most iNES header fields |  |
| Nintendo Entertainment System / Famicom cartridge dump with NES 2.0 header | NES 2.0 header | `.nes` | ✔ | Filename, most NES 2.0 header fields |  |
| Pokémon Mini cartridge dump | Internal ROM header | `.mini`, `.min` | ✔ | Filename, most internal ROM header fields |  |
| Sega 32X cartridge dump | Internal ROM header | `.32x` | ✔ | Filename, most internal ROM header fields |  |
| Sega CD / Mega CD disc image in BIN/CUE format | Disc boot structure (Mode 1 data track 1 starting with a `SEGADISCSYSTEM` system ID) | `.cue` | ❌ | Filename, disc serial number, system ID and disc ID fields |  |
| Sega CD / Mega CD disc image in CHD format | Disc boot structure (as for BIN/CUE) | `.chd` | ✔ | Filename, disc serial number, system ID and disc ID fields |  |
| Sega CD / Mega CD boot ROM dump | Internal ROM header | `.bin` | ❌ | Filename, most internal ROM header fields |  |
| Sega Game Gear cartridge dump | Internal ROM header | `.gg`, `.rom`, `.bin` | ✔ | Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental headers |  |
| Sega Master System cartridge dump | Internal ROM header | `.sms`, `.bms`, `.rom`, `.bin` | ✔ | Filename, most internal ROM header fields, most fields from optional SDSC and/or CodeMasters supplemental headers |  |
| Sega Master System BIOS image or early Japanese cartridge dump without a ROM header | File extension, heuristics | `.sms`, `.bms`, `.rom`, `.bin` | ✔ | Filename only | Heuristics detect programs that show at least two traits specific to the Master System in their first 48 KiB |
| Sega Mega Drive / Genesis cartridge dump | Internal ROM header | `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k` | ✔ | Filename, most internal ROM header fields |  |
| Sega Pico cartridge dump | Internal ROM header | `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k` | ❌ | Filename, most internal ROM header fields |  |
| Sega Saturn disc image in BIN/CUE format | Disc boot structure (Mode 1 data track 1 starting with a `SEGA SEGASATURN` system ID) | `.cue` | ❌ | Filename, disc serial number, system ID fields |  |
| Sega Saturn disc image in CHD format | Disc boot structure (as for BIN/CUE) | `.chd` | ✔ | Filename, disc serial number, system ID fields |  |
| Sega SG-1000 / SC-3000 cartridge dump | File extension, heuristics | `.sg`, `.sgd`, `.bin` | ✔ | Filename only | Heuristics detect dumps of up to 48 KiB that show no traits specific to the Master System |
| Sega TMSS boot ROM dump | Internal ROM header | `.bin` | ❌ | Filename, most internal ROM header fields |  |
| Sega TeraDrive cartridge dump | Internal ROM header | `.68k`, `.bin` | ❌ | Filename, most internal ROM header fields |  |
| Sony PlayStation disc image in BIN/CUE format | Disc boot structure (Mode 2 data track 1 with an ISO 9660 filesystem and a PS-X EXE boot executable named by `SYSTEM.CNF` or `PSX.EXE`) | `.cue` | ❌ | Filename, disc serial number, `SYSTEM.CNF` entries, boot executable header |  |
| Sony PlayStation disc image in CHD format | Disc boot structure (as for BIN/CUE) | `.chd` | ✔ | Filename, disc serial number, `SYSTEM.CNF` entries, boot executable header |  |
| Super Nintendo Entertainment System / Super Famicom cartridge dump | Internal ROM header | `.sfc`, `.smc`, `.swc`, `.fig` | ✔ | Filename, most internal ROM header fields |  |
| Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header | Internal ROM header and SWC/SMC header | `.sfc`, `.smc`, `.swc`, `.fig` | ❌ | Filename, most internal ROM header fields, most SWC/SMC header fields |  |

### Planned ROM Formats

The following ROM formats are planned to be supported in the future:

- 3DO disc images in ISO format
- Arduboy / Arduboy FX game dumps
- Atari Jaguar cartridge dumps and Jaguar Server executables
- Bandai WonderSwan and WonderSwan Color cartridge dumps
- Coleco ColecoVision cartridge dumps
- Fairchild Channel F cartridge dumps
- FinalBurn Neo / MAME style arcade dumps
- Magnavox Odyssey² cartridge dumps
- Mattel Intellivision cartridge dumps
- NEC CD-ROM² / TurboGrafx-CD disc images in ISO, BIN/CUE, or CHD format
- Nintendo 3DS cartridge dumps in decrypted 3DS and CCI formats
- Nintendo Entertainment System cartridge dumps in UNIF and TNES formats
- Nintendo Famicom Disk System disk images in FDS and QD formats
- Nintendo GameCube disc images in ISO or RVZ format
- Nintendo DS/DSi cartridge dumps in NDS format
- Nintendo DSi digital distribution archives
- Nintendo Virtual Boy cartridge dumps
- Nintendo Wii disc images in ISO or RVZ format
- Nintendo Wii WAD digital distribution archives
- Sega CD/Mega CD disc images in ISO format
- Sega Dreamcast disc images in GDI, ISO, BIN/CUE, or CHD format
- Sega Saturn disc images in ISO format
- SNK Neo Geo AES cartridge dumps in NeoSD format
- SNK Neo Geo CD disc images in ISO, BIN/CUE, or CHD format
- SNK Neo Geo Pocket and Pocket Color cartridge dumps
- Sony PlayStation 1 disc images in ISO format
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
| RAR | `.rar` | ✔ | ❌ | Requires either frit.native.archive (limited support for only some RAR variants), unrar, or some other tool supported by the Python rarfile package. Does not support encrypted RAR files. |
| 7-Zip | `.7z` | ✔ | ❌ | Requires frit.native.archive for full feature support. |
| XZ / LZMA | `.xz`, `.lzma` | ✔ | ✔ | Only XZ format is supported for creation. |
| ZIP / ZIP64 | `.zip` | ✔ | ✔ | Supports writing TorrentZip and RVZSTD if frit.native.zip is installed, otherwise only supports writing regular ZIP archives. |
| Zstd | `.zst`, `.zstd` | ✔ | ✔ | — |

## Patch Formats

| Format | File Extensions | Read | Write | Generation flags | Notes |
|:--- |:---:|:---:|:---:|:---:|:--- |
| BSDiff | `.bsdiff`, `.bdf` | ✔ | ❌ | — | BSDIFF40, including signed source seeks and all three bzip2 streams. No source checksum. |
| BPS | `.bps` | ✔ | ✔ | — | Generated patches contain no metadata. |
| IPS / IPS32 | `.ips` | ✔ | ✔ | `ips32` | Patch generation automatically selects IPS32 when required, or always with `ips32`. Shrinking targets are rejected; truncation extensions are not supported. |
| RUP / NINJA 2.0 | `.rup` | ✔ | ❌ | — | Reversible XOR, size changes, MD5 validation, metadata, multi-file entries, and ROM normalization. |
| UPS | `.ups` | ✔ | ✔ | — | — |
| VCDIFF / xdelta3 | `.vcd`, `.vcdiff`, `.xdelta`, `.xdelta3` | ✔ | ✔ | `xdelta3` | Reads VCDIFF and xdelta3 patches, including compressed patches. Creates uncompressed VCDIFF patches, with per-window Adler-32 checksums when `xdelta3` is set. `frit patch check` cannot confirm source contents; checksummed patches validate output when applied. |

Generation flags are set with `--flag NAME[=VALUE]` for `frit patch create` and `frit patch convert`, and are listed by
`frit patch format info FORMAT`. Creating a patch with the `xdelta3` format alias sets the `xdelta3` flag unless it is given explicitly.

RUP uses the single-stream patch API: each source is matched to an entry by size and MD5, in either direction.
Embedded filenames are exposed as metadata and never opened automatically. Apply a directory patch once per matching file.
Automatic selection rejects ambiguous matches. Use `RUPPatch(path, source, entry=1)` or `entry='relative/name'` to select explicitly;
indices are zero-based, and duplicate entry names require an index.
The reader accepts raw and normalized input for all ten ROM type tags. It normalizes NES/Famicom (iNES, Famtasia, UNIF),
SNES (including 20/24/48-Mbit copier layouts), N64 byte order, Game Boy, SMS/Game Gear, Mega Drive, PC Engine, and Lynx images.
Both SMD byte orders used by NINJA and LibRUP are accepted when MD5 confirms a match.
FDS and raw entries use unmodified bytes. Normalized output retains NES and Lynx headers, UNIF chunks, and SNES NSRT headers;
other copier headers and interleaving are removed, following NINJA. Output MD5 is checked before restoring container headers.
Resizing a preserved NES, Lynx, UNIF, or NSRT container is rejected because RUP does not describe the required metadata changes.
Supply normalized raw ROM data to apply a resizing patch. UNIF bank boundaries are preserved, source bank checksums are validated,
and existing `PCKn`/`CCKn` checksum chunks are updated after patching.
UTF-8 metadata is decoded strictly; system-codepage metadata is exposed losslessly as Latin-1 because RUP does not identify
which system codepage was used. The format’s 2048-byte header follows the original implementation and documented field lengths.

Every patch format copies the patch data into temporary storage owned by the patch object when the patch is loaded, and reads only
that copy afterwards. The patch file is closed, or the read position of a borrowed `open_file()` result is restored, once the copy
is made, so a loaded patch does not depend on the original file. BSDiff and RUP also use bounded transfers and disk-backed output staging.
RUP matches raw sources with streaming MD5. Platform normalization is limited to a configurable input size and uses memory;
normalized data and container metadata stay in memory only within those limits. Patch objects MUST be closed to release their storage.
RUP record `.data` and file `.overflow` properties materialize payload bytes only when explicitly requested; the patch MUST remain open.
A bound patch reader snapshots its output on the first nonempty read. RUP then reads that snapshot without rescanning the source;
`verify(file)` and `apply()` always validate the supplied source again.

Every patch format accepts `limits=PatchLimits(...)`, imported from `frit.core.file.patch`. The patch size limit applies to every format;
the other limits apply to the formats that use the corresponding resource. Defaults allow 1 GiB each of patch and decoded payload,
8 GiB of output, 64 MiB of normalization input, one million records/container chunks, and 1 MiB per metadata field.
Each limit MAY be increased or set to `None` to disable it. Limit violations reject the patch or source before the corresponding
unbounded allocation or output. For example, `PatchLimits(max_output_size=16 << 30)` permits outputs up to 16 GiB.

BSDIFF40 does not record a source checksum or size, so `frit patch check` cannot confirm the source’s contents.

### Planned formats

The following patch formats are planned to be supported in the future:

- PPF 1.0, 2.0, and 3.0
- SSP
- xdelta

## Filesystem and disc utilities

The Python API also provides `CUESheet` for raw track access, `ISO9660Image` for ISO 9660 and Joliet filesystems,
and `UDFImage` for UDF revisions 1.00 through 2.50. These accept caller-owned binary streams; they are not registered
platform ROM formats. UDF sparable partitions are unsupported. See the module docstrings in `frit/rom/` for API limits.
