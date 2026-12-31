# File formats

In the summary tables below, `Detect` means FRIT can identify files in a format, `Read` means it can extract data from
or otherwise process them, and `Write` means it can create them. For ROM formats, `Write` means FRIT can convert ROMs in
some other format to that format; the formats each one can be converted from are listed in its details, and
`Filesystem Access` means filesystems within the ROM can be listed and read.

The tables use these symbols:

- ✅: supported.
- ❌: not supported.
- ✴️: full functionality requires an optional native extension.
- 🔒: full functionality requires keys supplied by the user in the configuration.
- ⚠️: conditionally supported. The functionality needs specific configuration options or other optional packages,
  or only some forms of the format are supported.
- —: not applicable.

For ✴️, 🔒, and ⚠️, the `Conditions` item in the format details describes the requirements and limitations.
In the `Filesystem Access` column, — also applies to formats without an internal filesystem structure.

## Current Generation Support

FRIT **WILL NOT** add support for ROMs for any of the following systems at any point in the foreseeable future:

- Nintendo Switch
- Nintendo Switch 2
- Sony Play Station 4
- Sony Play Station 5
- Xbox One
- Xbox One X/S
- Xbox Series X/S

All of these systems are still new enough that their manufacturers are being aggressive about anything seen
as circumventing their DRM and/or encryption, meaning that implementing support for ROM formats for them is a
significant legal risk. I (obviously) do not want this project shut down, you almost certainly don’t want it
shut down, so don’t bug me about support for these.

## ROM formats

Filesystem Access describes whether a ROM reader can list and read its supported filesystems. The supported types
are listed in each ROM format’s details and in the [filesystem support table](#filesystem-formats).

ROM formats supported by FRIT may be identified either by file extension or by the presence of one or more headers
within the file itself. File extension matching is generally less reliable than header matching. Matching for most
formats is limited by file extension regardless of the identification mechanism. File extensions are matched without
regard to case for ROMs, containers, archive members, and patches. Formats identified only by file extension never take
precedence over formats whose headers match the file, even partially. Some formats without headers are additionally
checked heuristically against common properties of their contents. A heuristic match takes precedence over a match on
file extension alone, but never over a header match. Heuristics may misidentify a file or fail to identify it. If
multiple formats match a given ROM, then the most specific format is automatically preferred (for example, NES 2.0 will
always take precedence over iNES even though all NES 2.0 ROMs can also be parsed as iNES ROMs).

When an archive is given as a whole instead of a specific file within it, formats whose ROMs may consist of more than
one file (such as CUE sheets with their BIN files) are checked against their primary file, which must be the only file
in the archive that can be one (for most formats, the only file with one of their file extensions; split formats whose
parts share an extension, such as split Xbox CCI images, cannot be checked this way). Every other format is checked
against each file in the archive that may hold a ROM in that format, and the strongest match among them is used. Text
files (`.txt` and `.nfo`), files without an extension, and files with the extension of a supported container or patch
format are skipped unless the format itself uses that extension. Files with an extension that no supported ROM format
uses are always skipped. When an archive is loaded as a specific format, the file that matches that format best is
loaded, preferring the file listed first in the archive if several match equally well.

ROM information includes a `filename` entry listing the fields parsed from the ROM file name (without its extension) by
each of the No-Intro, Redump, and TOSEC naming conventions that it matches, each along with the matched convention in
`filename_format`. The list is empty when the name matches none of these conventions. Only the final extension is
removed, so `Game (USA).nes.gz` is parsed as `Game (USA).nes`.

Details of each format, including how it is identified, the file extensions it is matched by, and the data that is
parsed from it, can be found by following the link for that format in the tables below. Supported formats are documented
in a file per manufacturer under [`rom/`](./rom/), with a section per [plugin](../user/PLUGINS.md), and formats that are not
supported are documented in [UNSUPPORTED.md](./UNSUPPORTED.md#rom-formats). Formats that are not supported have no
verification status.

### Cartridge Dump Formats

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Acorn BBC Micro / Master sideways ROM dump](./UNSUPPORTED.md#acorn-bbc-micro--master-sideways-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Amstrad GX4000 / CPC Plus cartridge image in CPR format](./rom/amstrad.md#amstrad-gx4000--cpc-plus-cartridge-image-in-cpr-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 5200 cartridge dumps with CAR header](./rom/atari.md#atari-5200-cartridge-dumps-with-car-header) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 5200 raw cartridge dumps](./rom/atari.md#atari-5200-raw-cartridge-dumps) | ✅ | ✅ | ✅ | — | ❌ |
| [Atari 7800 cartridge dumps with A78 emulator header](./rom/atari.md#atari-7800-cartridge-dumps-with-a78-emulator-header) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 7800 cartridge dumps with CDF descriptor](./rom/atari.md#atari-7800-cartridge-dumps-with-cdf-descriptor) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 7800 raw cartridge dumps](./rom/atari.md#atari-7800-raw-cartridge-dumps) | ✅ | ✅ | ✅ | — | ✅ |
| [Atari 8-bit computer cartridge image in CAR format](./rom/atari.md#atari-8-bit-computer-cartridge-image-in-car-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 8-bit computer raw cartridge dump](./UNSUPPORTED.md#atari-8-bit-computer-raw-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Atari Jaguar cartridge dumps in J64 format](./rom/atari.md#atari-jaguar-cartridge-dumps-in-j64-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar ROM image in Alpine Board format](./UNSUPPORTED.md#atari-jaguar-rom-image-in-alpine-board-format) | ❌ | ❌ | ❌ | — | — |
| [Atari Lynx cartridge dumps with LNX2 header](./rom/atari.md#atari-lynx-cartridge-dumps-with-lnx2-header) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Lynx cartridge dumps with LYNX emulator header](./rom/atari.md#atari-lynx-cartridge-dumps-with-lynx-emulator-header) | ✅ | ✅ | ❌ | — | ✅ |
| [Atari Lynx raw cartridge dumps](./rom/atari.md#atari-lynx-raw-cartridge-dumps) | ✅ | ✅ | ✅ | — | ✅ |
| [Atari ST cartridge dump in STC format](./rom/atari.md#atari-st-cartridge-dump-in-stc-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari ST raw cartridge dump](./rom/atari.md#atari-st-raw-cartridge-dump) | ✅ | ✅ | ✅ | — | ❌ |
| [Atari VCS/2600 raw cartridge dumps](./rom/atari.md#atari-vcs2600-raw-cartridge-dumps) | ✅ | ✅ | ❌ | — | ✅ |
| [Bandai / Benesse Pocket Challenge V2 cartridge dump](./UNSUPPORTED.md#bandai--benesse-pocket-challenge-v2-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Bandai Sufami Turbo cartridge dump with copier header](./rom/bandai.md#bandai-sufami-turbo-cartridge-dump-with-copier-header) | ✅ | ✅ | ❌ | — | ❌ |
| [Bandai Sufami Turbo raw cartridge dump](./rom/bandai.md#bandai-sufami-turbo-raw-cartridge-dump) | ✅ | ✅ | ✅ | — | ❌ |
| [Bandai Tamagotchi P1 program ROM dump](./UNSUPPORTED.md#bandai-tamagotchi-p1-program-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Bandai WonderSwan cartridge dump](./rom/bandai.md#bandai-wonderswan-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Bandai WonderSwan Color cartridge dump](./rom/bandai.md#bandai-wonderswan-color-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Bit Corporation Gamate cartridge dump](./UNSUPPORTED.md#bit-corporation-gamate-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Casio Loopy cartridge dump with internal header](./UNSUPPORTED.md#casio-loopy-cartridge-dump-with-internal-header) | ❌ | ❌ | ❌ | — | — |
| [Casio Loopy headerless cartridge dump](./UNSUPPORTED.md#casio-loopy-headerless-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Casio PV-1000 cartridge dump](./UNSUPPORTED.md#casio-pv-1000-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Clydeware GameTank raw cartridge dump in GTR format](./UNSUPPORTED.md#clydeware-gametank-raw-cartridge-dump-in-gtr-format) | ❌ | ❌ | ❌ | — | — |
| [Coleco ColecoVision cartridge dump (including MegaCart and banked dumps)](./rom/coleco.md#coleco-colecovision-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Commodore 128 cartridge image in CRT format](./rom/commodore.md#commodore-128-cartridge-image-in-crt-format) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore 128 raw function ROM dump](./rom/commodore.md#commodore-128-raw-function-rom-dump) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore 64 cartridge image in CRT format](./rom/commodore.md#commodore-64-cartridge-image-in-crt-format) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore 64 raw cartridge dump](./rom/commodore.md#commodore-64-raw-cartridge-dump) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore 64 Tapecart flash image in TCRT format](./UNSUPPORTED.md#commodore-64-tapecart-flash-image-in-tcrt-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore 64DTV flash ROM dump](./UNSUPPORTED.md#commodore-64dtv-flash-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Commodore CBM-II cartridge image in CRT format](./rom/commodore.md#commodore-cbm-ii-cartridge-image-in-crt-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore CBM-II raw cartridge dump](./UNSUPPORTED.md#commodore-cbm-ii-raw-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Commodore PET option ROM dump](./UNSUPPORTED.md#commodore-pet-option-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Commodore Plus/4 / C16 cartridge image in CRT format](./rom/commodore.md#commodore-plus4--c16-cartridge-image-in-crt-format) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore Plus/4 / C16 raw cartridge dump](./rom/commodore.md#commodore-plus4--c16-raw-cartridge-dump) | ✅ | ✅ | ⚠️ | — | ❌ |
| [Commodore VIC-20 cartridge image in CRT format](./rom/commodore.md#commodore-vic-20-cartridge-image-in-crt-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore VIC-20 raw cartridge dump](./UNSUPPORTED.md#commodore-vic-20-raw-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Emerson Arcadia 2001 cartridge dump](./rom/emerson.md#emerson-arcadia-2001-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Epoch Cassette Vision formatted two-file cartridge image](./UNSUPPORTED.md#epoch-cassette-vision-formatted-two-file-cartridge-image) | ❌ | ❌ | ❌ | — | — |
| [Epoch Cassette Vision raw two-file cartridge dump](./UNSUPPORTED.md#epoch-cassette-vision-raw-two-file-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Epoch Super Cassette Vision cartridge image in CART format](./UNSUPPORTED.md#epoch-super-cassette-vision-cartridge-image-in-cart-format) | ❌ | ❌ | ❌ | — | — |
| [Epoch Super Cassette Vision raw cartridge dump](./UNSUPPORTED.md#epoch-super-cassette-vision-raw-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Epoch Super Cassette Vision split cartridge dump](./UNSUPPORTED.md#epoch-super-cassette-vision-split-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Fairchild Channel F cartridge dump](./rom/fairchild.md#fairchild-channel-f-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Fairchild Channel F Videocart image](./rom/fairchild.md#fairchild-channel-f-videocart-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Funtech Super A'Can cartridge dump](./UNSUPPORTED.md#funtech-super-acan-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [GamePark GP32 SmartMedia card image](./UNSUPPORTED.md#gamepark-gp32-smartmedia-card-image) | ❌ | ❌ | ❌ | — | — |
| [GCE Vectrex raw cartridge dump](./rom/gce.md#gce-vectrex-raw-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [IBM PCjr cartridge dump in JrRipCart JRC format](./rom/ibm.md#ibm-pcjr-cartridge-dump-in-jrripcart-jrc-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Interton VC 4000 cartridge dump](./rom/interton.md#interton-vc-4000-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Magnavox Odyssey² cartridge dump](./rom/magnavox.md#magnavox-odyssey²-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Mattel Intellivision cartridge dump](./rom/mattel.md#mattel-intellivision-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Mattel Intellivision Cuttle Cart 3 image](./rom/mattel.md#mattel-intellivision-cuttle-cart-3-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Mattel Intellivision Intellicart image](./rom/mattel.md#mattel-intellivision-intellicart-image) | ✅ | ✅ | ❌ | — | ❌ |
| [MSX cartridge dump](./rom/microsoft.md#msx-cartridge-dump) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC PC Engine / TurboGrafx-16 card dump with copier header](./rom/nec.md#nec-pc-engine--turbografx-16-card-dump-with-copier-header) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC PC Engine / TurboGrafx-16 raw card dump](./rom/nec.md#nec-pc-engine--turbografx-16-raw-card-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [NEC SuperGrafx card dump with copier header](./rom/nec.md#nec-supergrafx-card-dump-with-copier-header) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC SuperGrafx raw card dump](./rom/nec.md#nec-supergrafx-raw-card-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [Nichibutsu My Vision cartridge dump](./UNSUPPORTED.md#nichibutsu-my-vision-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Nintendo 3DS cartridge dump in CCI format](./rom/nintendo.md#nintendo-3ds-cartridge-dump-in-cci-format) | ✅ | ⚠️ | ✅ | ⚠️ | ✅ |
| [Nintendo 3DS cartridge dump in CCI format trimmed by Rom Weaver](./rom/nintendo.md#nintendo-3ds-cartridge-dump-in-cci-format-trimmed-by-rom-weaver) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS cartridge dump in ZCCI format](./rom/nintendo.md#nintendo-3ds-cartridge-dump-in-zcci-format) | ✅ | ⚠️ | ✅ | ⚠️ | ✅ |
| [Nintendo 3DS cartridge dump in ZCCI format trimmed by Rom Weaver](./rom/nintendo.md#nintendo-3ds-cartridge-dump-in-zcci-format-trimmed-by-rom-weaver) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 64 cartridge dump in Big Endian format](./rom/nintendo.md#nintendo-64-cartridge-dump-in-big-endian-format) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo 64 cartridge dump in Byte Swapped format](./rom/nintendo.md#nintendo-64-cartridge-dump-in-byte-swapped-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Nintendo 64 cartridge dump in Little Endian format](./rom/nintendo.md#nintendo-64-cartridge-dump-in-little-endian-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Nintendo DS decrypted cartridge dump in NDS format](./rom/nintendo.md#nintendo-ds-decrypted-cartridge-dump-in-nds-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Nintendo DS decrypted cartridge dump in NDS format trimmed by Rom Weaver](./rom/nintendo.md#nintendo-ds-decrypted-cartridge-dump-in-nds-format-trimmed-by-rom-weaver) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo DS decrypted cartridge dump in NDS format with SuperCard header](./rom/nintendo.md#nintendo-ds-decrypted-cartridge-dump-in-nds-format-with-supercard-header) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo DSi decrypted cartridge dump in NDS format](./rom/nintendo.md#nintendo-dsi-decrypted-cartridge-dump-in-nds-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo DSi decrypted cartridge dump in NDS format trimmed by Rom Weaver](./rom/nintendo.md#nintendo-dsi-decrypted-cartridge-dump-in-nds-format-trimmed-by-rom-weaver) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo DSi decrypted cartridge dump in NDS format with SuperCard header](./rom/nintendo.md#nintendo-dsi-decrypted-cartridge-dump-in-nds-format-with-supercard-header) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo Entertainment System / Family Computer cartridge dump in TNES format](./rom/nintendo.md#nintendo-entertainment-system--family-computer-cartridge-dump-in-tnes-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Nintendo Entertainment System / Family Computer cartridge dump in UNIF format](./rom/nintendo.md#nintendo-entertainment-system--family-computer-cartridge-dump-in-unif-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo Entertainment System / Family Computer raw cartridge dump](./rom/nintendo.md#nintendo-entertainment-system--family-computer-raw-cartridge-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo Entertainment System / Family Computer raw cartridge dump with iNES emulator header](./rom/nintendo.md#nintendo-entertainment-system--family-computer-raw-cartridge-dump-with-ines-emulator-header) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo Entertainment System / Family Computer raw cartridge dump with NES 2.0 emulator header](./rom/nintendo.md#nintendo-entertainment-system--family-computer-raw-cartridge-dump-with-nes-20-emulator-header) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo Game Boy / Color cartridge dump in GBX format](./rom/nintendo.md#nintendo-game-boy--color-cartridge-dump-in-gbx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo GameBoy Advance cartridge dump](./rom/nintendo.md#nintendo-gameboy-advance-cartridge-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo GameBoy Advance cartridge dump trimmed by Rom Weaver](./rom/nintendo.md#nintendo-gameboy-advance-cartridge-dump-trimmed-by-rom-weaver) | ✅ | ✅ | ✅ | — | ❌ |
| [Nintendo GameBoy cartridge dump (CGB supported)](./rom/nintendo.md#nintendo-gameboy-cartridge-dump-cgb-supported) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo GameBoy cartridge dump (CGB unsupported)](./rom/nintendo.md#nintendo-gameboy-cartridge-dump-cgb-unsupported) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo GameBoy Color cartridge dump](./rom/nintendo.md#nintendo-gameboy-color-cartridge-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [Nintendo Pokémon Mini cartridge dump](./rom/nintendo.md#nintendo-pokémon-mini-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Nintendo Virtual Boy cartridge dump](./rom/nintendo.md#nintendo-virtual-boy-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Nokia N-Gage MMC card dump](./UNSUPPORTED.md#nokia-n-gage-mmc-card-dump) | ❌ | ❌ | ❌ | — | — |
| [Sega 32X cartridge dump](./rom/sega.md#sega-32x-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega Game Gear cartridge dump](./rom/sega.md#sega-game-gear-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega Genesis / Mega Drive cartridge dump](./rom/sega.md#sega-genesis--mega-drive-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega Master System / Mark III raw cartridge dump with internal header](./rom/sega.md#sega-master-system--mark-iii-raw-cartridge-dump-with-internal-header) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega Master System / Mark III raw cartridge dump without internal header](./rom/sega.md#sega-master-system--mark-iii-raw-cartridge-dump-without-internal-header) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega NAOMI and Atomiswave decrypted cartridge image](./UNSUPPORTED.md#sega-naomi-and-atomiswave-decrypted-cartridge-image) | ❌ | ❌ | ❌ | — | — |
| [Sega NAOMI and Atomiswave decrypted cartridge image with LST descriptor](./UNSUPPORTED.md#sega-naomi-and-atomiswave-decrypted-cartridge-image-with-lst-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Sega Pico cartridge dump](./rom/sega.md#sega-pico-cartridge-dump) | ✅ | ✅ | ❌ | — | ❌ |
| [Sega Saturn bootable ROM cartridge image](./UNSUPPORTED.md#sega-saturn-bootable-rom-cartridge-image) | ❌ | ❌ | ❌ | — | — |
| [Sega SG-1000 / SC-3000 raw cartridge dump](./rom/sega.md#sega-sg-1000--sc-3000-raw-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Sega Tera Drive cartridge dump, 68k side](./rom/sega.md#sega-tera-drive-cartridge-dump-68k-side) | ✅ | ✅ | ❌ | — | ❌ |
| [Sega Tera Drive cartridge dump, x86 side](./rom/sega.md#sega-tera-drive-cartridge-dump-x86-side) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum Interface 2 cartridge dump](./UNSUPPORTED.md#sinclair-zx-spectrum-interface-2-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [SNK Neo Geo AES cartridge dump in NeoSD format](./rom/snk.md#snk-neo-geo-aes-cartridge-dump-in-neosd-format) | ✅ | ✅ | ✅ | — | ❌ |
| [SNK Neo Geo Pocket cartridge dump](./rom/snk.md#snk-neo-geo-pocket-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [SNK Neo Geo Pocket Color cartridge dump](./rom/snk.md#snk-neo-geo-pocket-color-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Sony PlayStation Vita game card image in PSV format](./UNSUPPORTED.md#sony-playstation-vita-game-card-image-in-psv-format) | ❌ | ❌ | ❌ | — | — |
| [Spectravideo SVI-318 / SVI-328 cartridge dump](./UNSUPPORTED.md#spectravideo-svi-318--svi-328-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Super Nintendo Entertainment System / Super Famicom cartridge dump with Game Doctor SF copier header](./rom/nintendo.md#super-nintendo-entertainment-system--super-famicom-cartridge-dump-with-game-doctor-sf-copier-header) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Super Nintendo Entertainment System / Super Famicom cartridge dump with SWC/SMC copier header](./rom/nintendo.md#super-nintendo-entertainment-system--super-famicom-cartridge-dump-with-swcsmc-copier-header) | ✅ | ✅ | ❌ | — | ✅ |
| [Super Nintendo Entertainment System / Super Famicom raw cartridge dump](./rom/nintendo.md#super-nintendo-entertainment-system--super-famicom-raw-cartridge-dump) | ✅ | ✅ | ✅ | — | ✅ |
| [Thomson MO/TO MEMO5 / MEMO7 cartridge dump](./UNSUPPORTED.md#thomson-moto-memo5--memo7-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Tiger Game.com cartridge dump](./UNSUPPORTED.md#tiger-gamecom-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Timex Sinclair 1510 Command Cartridge dump](./UNSUPPORTED.md#timex-sinclair-1510-command-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Timex Sinclair 2068 / TC2068 Dock cartridge dump](./rom/timex.md#timex-sinclair-2068--tc2068-dock-cartridge-dump) | ⚠️ | ✅ | ❌ | — | ❌ |
| [VTech CreatiVision raw cartridge dump](./UNSUPPORTED.md#vtech-creativision-raw-cartridge-dump) | ❌ | ❌ | ❌ | — | — |
| [Watara SuperVision cartridge dump](./rom/watara.md#watara-supervision-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Welback Mega Duck / Cougar Boy cartridge dump](./rom/welback.md#welback-mega-duck--cougar-boy-cartridge-dump) | ✅ | ✅ | ❌ | — | ✅ |

### Optical Media Formats

FRIT detects and reads parent/clone CHDs. Supply the child `.chd` path, including its member path when archived.
Keep its parent `.chd` in the same directory. FRIT matches sibling CHDs by the parent digest in the child’s header
and recognizes the `.chd` extension regardless of case. For a chain of child images, place the whole chain together.
The `Detect` and `Read` columns rate support with all required CHD files present.

FRIT writes only standalone CHDs. The `Write` column for CHD formats describes standalone output.

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [3DO Interactive Multiplayer disc image in BIN/CUE format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [3DO Interactive Multiplayer disc image in cdrdao TOC format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [3DO Interactive Multiplayer disc image in CHD format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [3DO Interactive Multiplayer disc image in CloneCD format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [3DO Interactive Multiplayer disc image in ISO format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [3DO Interactive Multiplayer disc image in ISZ format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [3DO Interactive Multiplayer disc image in MDS/MDF format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [3DO Interactive Multiplayer disc image in Nero NRG format](./rom/threedo.md#3do-interactive-multiplayer-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [3DO Interactive Multiplayer disc image with cooked 2048-byte sectors](./rom/threedo.md#3do-interactive-multiplayer-disc-image-with-cooked-2048-byte-sectors) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Apple Pippin disc image in BIN/CUE format](./UNSUPPORTED.md#apple-pippin-disc-image-in-bincue-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in cdrdao TOC format](./UNSUPPORTED.md#apple-pippin-disc-image-in-cdrdao-toc-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in CHD format](./UNSUPPORTED.md#apple-pippin-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in CloneCD format](./UNSUPPORTED.md#apple-pippin-disc-image-in-clonecd-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in ISO format](./UNSUPPORTED.md#apple-pippin-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in ISZ format](./UNSUPPORTED.md#apple-pippin-disc-image-in-isz-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in MDS/MDF format](./UNSUPPORTED.md#apple-pippin-disc-image-in-mdsmdf-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin disc image in Nero NRG format](./UNSUPPORTED.md#apple-pippin-disc-image-in-nero-nrg-format) | ❌ | ❌ | ❌ | — | — |
| [Atari Jaguar CD disc image in BigPImage format](./UNSUPPORTED.md#atari-jaguar-cd-disc-image-in-bigpimage-format) | ❌ | ❌ | ❌ | — | — |
| [Atari Jaguar CD disc image in BIN/CUE format](./rom/atari.md#atari-jaguar-cd-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Atari Jaguar CD disc image in cdrdao TOC format](./rom/atari.md#atari-jaguar-cd-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Atari Jaguar CD disc image in CHD format](./rom/atari.md#atari-jaguar-cd-disc-image-in-chd-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Atari Jaguar CD disc image in CloneCD format](./rom/atari.md#atari-jaguar-cd-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar CD disc image in DiscJuggler CDI format](./rom/atari.md#atari-jaguar-cd-disc-image-in-discjuggler-cdi-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar CD disc image in MDS/MDF format](./rom/atari.md#atari-jaguar-cd-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Atari Jaguar CD disc image in Nero NRG format](./rom/atari.md#atari-jaguar-cd-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Audio CD Disc Image (BIN/CUE)](./rom/media.md#audio-cd-disc-image-bincue) | ✅ | ✅ | ✅ | — | ❌ |
| [Audio CD Disc Image (cdrdao TOC)](./rom/media.md#audio-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Audio CD Disc Image (CHD)](./rom/media.md#audio-cd-disc-image-chd) | ✅ | ✅ | ✅ | — | ❌ |
| [Audio CD Disc Image (CloneCD)](./rom/media.md#audio-cd-disc-image-clonecd) | ✅ | ✅ | ❌ | — | ❌ |
| [Audio CD Disc Image (MDS/MDF)](./rom/media.md#audio-cd-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Audio CD Disc Image (Nero NRG)](./rom/media.md#audio-cd-disc-image-nero-nrg) | ✅ | ✅ | ❌ | — | ❌ |
| [Bandai Playdia disc image in BIN/CUE format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-bincue-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in cdrdao TOC format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-cdrdao-toc-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in CHD format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in CloneCD format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-clonecd-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in ISO format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in MDS/MDF format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-mdsmdf-format) | ❌ | ❌ | ❌ | — | — |
| [Bandai Playdia disc image in Nero NRG format](./UNSUPPORTED.md#bandai-playdia-disc-image-in-nero-nrg-format) | ❌ | ❌ | ❌ | — | — |
| [BD-Video Disc Image (BIN/CUE)](./rom/media.md#bd-video-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [BD-Video Disc Image (CD-style CHD)](./rom/media.md#bd-video-disc-image-cd-style-chd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [BD-Video Disc Image (cdrdao TOC)](./rom/media.md#bd-video-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [BD-Video Disc Image (CHD)](./rom/media.md#bd-video-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [BD-Video Disc Image (ISO)](./rom/media.md#bd-video-disc-image-iso) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [BD-Video Disc Image (ISZ)](./rom/media.md#bd-video-disc-image-isz) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [CD+EG Disc Image (BIN/CUE)](./rom/media.md#cdeg-disc-image-bincue) | ✅ | ✅ | ✅ | — | ❌ |
| [CD+EG Disc Image (cdrdao TOC)](./rom/media.md#cdeg-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [CD+EG Disc Image (CHD)](./rom/media.md#cdeg-disc-image-chd) | ✅ | ✅ | ✅ | — | ❌ |
| [CD+EG Disc Image (CloneCD)](./rom/media.md#cdeg-disc-image-clonecd) | ✅ | ✅ | ❌ | — | ❌ |
| [CD+EG Disc Image (MDS/MDF)](./rom/media.md#cdeg-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [CD+EG Disc Image (Nero NRG)](./rom/media.md#cdeg-disc-image-nero-nrg) | ✅ | ✅ | ❌ | — | ❌ |
| [CD+G Disc Image (BIN/CUE)](./rom/media.md#cdg-disc-image-bincue) | ✅ | ✅ | ✅ | — | ❌ |
| [CD+G Disc Image (cdrdao TOC)](./rom/media.md#cdg-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [CD+G Disc Image (CHD)](./rom/media.md#cdg-disc-image-chd) | ✅ | ✅ | ✅ | — | ❌ |
| [CD+G Disc Image (CloneCD)](./rom/media.md#cdg-disc-image-clonecd) | ✅ | ✅ | ❌ | — | ❌ |
| [CD+G Disc Image (MDS/MDF)](./rom/media.md#cdg-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [CD+G Disc Image (Nero NRG)](./rom/media.md#cdg-disc-image-nero-nrg) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore Amiga CD32 disc image in BIN/CUE format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-bincue-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in cdrdao TOC format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-cdrdao-toc-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in CHD format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in CloneCD format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-clonecd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in ISO format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in ISZ format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-isz-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in MDS/MDF format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-mdsmdf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga CD32 disc image in Nero NRG format](./UNSUPPORTED.md#commodore-amiga-cd32-disc-image-in-nero-nrg-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in BIN/CUE format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-bincue-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in cdrdao TOC format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-cdrdao-toc-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in CHD format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in CloneCD format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-clonecd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in ISO format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in ISZ format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-isz-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in MDS/MDF format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-mdsmdf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CDTV disc image in Nero NRG format](./UNSUPPORTED.md#commodore-cdtv-disc-image-in-nero-nrg-format) | ❌ | ❌ | ❌ | — | — |
| [DVD Video Disc Image (BIN/CUE)](./rom/media.md#dvd-video-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [DVD Video Disc Image (CD-style CHD)](./rom/media.md#dvd-video-disc-image-cd-style-chd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [DVD Video Disc Image (cdrdao TOC)](./rom/media.md#dvd-video-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [DVD Video Disc Image (CHD)](./rom/media.md#dvd-video-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [DVD Video Disc Image (ISO)](./rom/media.md#dvd-video-disc-image-iso) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [DVD Video Disc Image (ISZ)](./rom/media.md#dvd-video-disc-image-isz) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [DVD Video Disc Image (MDS/MDF)](./rom/media.md#dvd-video-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [DVD Video Disc Image (Nero NRG)](./rom/media.md#dvd-video-disc-image-nero-nrg) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Enhanced CD Disc Image (BIN/CUE)](./rom/media.md#enhanced-cd-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Enhanced CD Disc Image (cdrdao TOC)](./rom/media.md#enhanced-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Enhanced CD Disc Image (CHD)](./rom/media.md#enhanced-cd-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Enhanced CD Disc Image (CloneCD)](./rom/media.md#enhanced-cd-disc-image-clonecd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Enhanced CD Disc Image (MDS/MDF)](./rom/media.md#enhanced-cd-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Enhanced CD Disc Image (Nero NRG)](./rom/media.md#enhanced-cd-disc-image-nero-nrg) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in BIN/CUE format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in cdrdao TOC format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in CHD format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in CloneCD format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in ISO format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in ISZ format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Fujitsu FM Towns disc image in MDS/MDF format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns disc image in Nero NRG format](./rom/fujitsu.md#fujitsu-fm-towns-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Mattel HyperScan disc image](./UNSUPPORTED.md#mattel-hyperscan-disc-image) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox 360 disc image in ISO format](./UNSUPPORTED.md#microsoft-xbox-360-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox 360 disc image in XISO format](./UNSUPPORTED.md#microsoft-xbox-360-disc-image-in-xiso-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox disc image in CCI format](./rom/microsoft.md#microsoft-xbox-disc-image-in-cci-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Microsoft Xbox disc image in CHD format](./UNSUPPORTED.md#microsoft-xbox-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox disc image in ISO format](./rom/microsoft.md#microsoft-xbox-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Microsoft Xbox disc image in XISO format](./rom/microsoft.md#microsoft-xbox-disc-image-in-xiso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in BIN/CUE format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | — | ✅ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in cdrdao TOC format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in CHD format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-chd-format) | ✅ | ✅ | ✅ | — | ✅ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in CloneCD format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in MDS/MDF format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [NEC CD-ROM² / TurboGrafx-CD disc image in Nero NRG format](./rom/nec.md#nec-cd-rom²--turbografx-cd-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC PC-FX disc image in BIN/CUE format](./rom/nec.md#nec-pc-fx-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | — | ❌ |
| [NEC PC-FX disc image in cdrdao TOC format](./rom/nec.md#nec-pc-fx-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [NEC PC-FX disc image in CHD format](./rom/nec.md#nec-pc-fx-disc-image-in-chd-format) | ✅ | ✅ | ✅ | — | ❌ |
| [NEC PC-FX disc image in CloneCD format](./rom/nec.md#nec-pc-fx-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC PC-FX disc image in MDS/MDF format](./rom/nec.md#nec-pc-fx-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [NEC PC-FX disc image in Nero NRG format](./rom/nec.md#nec-pc-fx-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo GameCube Game Disc image in CISO format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-ciso-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo GameCube Game Disc image in GCZ format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-gcz-format) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Nintendo GameCube Game Disc image in ISO format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Nintendo GameCube Game Disc image in ISZ format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Nintendo GameCube Game Disc image in NKit GCZ format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-nkit-gcz-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo GameCube Game Disc image in NKit ISO format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-nkit-iso-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo GameCube Game Disc image in RVZ format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-rvz-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo GameCube Game Disc image in TGC format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-tgc-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo GameCube Game Disc image in WIA format](./rom/nintendo.md#nintendo-gamecube-game-disc-image-in-wia-format) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Nintendo Wii Optical Disk image in CISO format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-ciso-format) | ✅ | 🔒 | ❌ | 🔒 | ❌ |
| [Nintendo Wii Optical Disk image in GCZ format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-gcz-format) | ✅ | 🔒 | ❌ | 🔒 | ✅ |
| [Nintendo Wii Optical Disk image in ISO format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-iso-format) | ✅ | 🔒 | ✅ | 🔒 | ❌ |
| [Nintendo Wii Optical Disk image in ISZ format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Nintendo Wii Optical Disk image in NFS format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-nfs-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo Wii Optical Disk image in NKit GCZ format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-nkit-gcz-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo Wii Optical Disk image in NKit ISO format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-nkit-iso-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo Wii Optical Disk image in RVZ format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-rvz-format) | ✅ | ✅ | ✅ | 🔒 | ❌ |
| [Nintendo Wii Optical Disk image in WBFS format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-wbfs-format) | ✅ | 🔒 | ❌ | 🔒 | ❌ |
| [Nintendo Wii Optical Disk image in WIA format](./rom/nintendo.md#nintendo-wii-optical-disk-image-in-wia-format) | ✅ | ✅ | ❌ | ⚠️ | ✅ |
| [Nintendo Wii U disc image in WUD format](./UNSUPPORTED.md#nintendo-wii-u-disc-image-in-wud-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii U disc image in WUX format](./UNSUPPORTED.md#nintendo-wii-u-disc-image-in-wux-format) | ❌ | ❌ | ❌ | — | — |
| [Philips CD-i disc image in BIN/CUE format](./rom/philips.md#philips-cd-i-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ⚠️ | ❌ |
| [Philips CD-i disc image in cdrdao TOC format](./rom/philips.md#philips-cd-i-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Philips CD-i disc image in CHD format](./rom/philips.md#philips-cd-i-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ⚠️ | ❌ |
| [Philips CD-i disc image in CloneCD format](./rom/philips.md#philips-cd-i-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Philips CD-i disc image in MDS/MDF format](./rom/philips.md#philips-cd-i-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Philips CD-i disc image in Nero NRG format](./rom/philips.md#philips-cd-i-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Photo CD Disc Image (BIN/CUE)](./rom/media.md#photo-cd-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Photo CD Disc Image (cdrdao TOC)](./rom/media.md#photo-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Photo CD Disc Image (CHD)](./rom/media.md#photo-cd-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Photo CD Disc Image (CloneCD)](./rom/media.md#photo-cd-disc-image-clonecd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Photo CD Disc Image (MDS/MDF)](./rom/media.md#photo-cd-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Photo CD Disc Image (Nero NRG)](./rom/media.md#photo-cd-disc-image-nero-nrg) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Pioneer LaserActive Mixed Media Image](./UNSUPPORTED.md#pioneer-laseractive-mixed-media-image) | ❌ | ❌ | ❌ | — | — |
| [Sega CD / Mega CD disc images in BIN/CUE format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega CD / Mega CD disc images in cdrdao TOC format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega CD / Mega CD disc images in CHD format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sega CD / Mega CD disc images in CloneCD format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega CD / Mega CD disc images in ISO format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega CD / Mega CD disc images in ISZ format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sega CD / Mega CD disc images in MDS/MDF format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega CD / Mega CD disc images in Nero NRG format](./rom/sega.md#sega-cd--mega-cd-disc-images-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega CD / Mega CD standalone raw 2352-byte disc image](./rom/sega.md#sega-cd--mega-cd-standalone-raw-2352-byte-disc-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega Dreamcast disc image in BIN/CUE format](./rom/sega.md#sega-dreamcast-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Dreamcast disc image in cdrdao TOC format](./rom/sega.md#sega-dreamcast-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega Dreamcast disc image in CHD format](./rom/sega.md#sega-dreamcast-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sega Dreamcast disc image in DiscJuggler CDI format](./rom/sega.md#sega-dreamcast-disc-image-in-discjuggler-cdi-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega Dreamcast disc image in GDI format](./rom/sega.md#sega-dreamcast-disc-image-in-gdi-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in BIN/CUE format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in cdrdao TOC format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in CHD format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in CloneCD format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in DiscJuggler CDI format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-discjuggler-cdi-format) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Sega Dreamcast MIL-CD disc image in ISO format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in ISZ format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sega Dreamcast MIL-CD disc image in MDS/MDF format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega Dreamcast MIL-CD disc image in Nero NRG format](./rom/sega.md#sega-dreamcast-mil-cd-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega Saturn disc image in BIN/CUE format](./rom/sega.md#sega-saturn-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Saturn disc image in cdrdao TOC format](./rom/sega.md#sega-saturn-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega Saturn disc image in CHD format](./rom/sega.md#sega-saturn-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sega Saturn disc image in CloneCD format](./rom/sega.md#sega-saturn-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sega Saturn disc image in ISO format](./rom/sega.md#sega-saturn-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sega Saturn disc image in ISZ format](./rom/sega.md#sega-saturn-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sega Saturn disc image in MDS/MDF format](./rom/sega.md#sega-saturn-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sega Saturn disc image in Nero NRG format](./rom/sega.md#sega-saturn-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [SNK Neo Geo CD disc image in BIN/CUE format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [SNK Neo Geo CD disc image in cdrdao TOC format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [SNK Neo Geo CD disc image in CHD format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [SNK Neo Geo CD disc image in CloneCD format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [SNK Neo Geo CD disc image in MDS/MDF format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [SNK Neo Geo CD disc image in Nero NRG format](./rom/snk.md#snk-neo-geo-cd-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 block dump in BDV2 format](./rom/sony.md#sony-playstation-2-block-dump-in-bdv2-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Sony PlayStation 2 disc image in BIN/CUE format](./rom/sony.md#sony-playstation-2-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in CD-style CHD format](./rom/sony.md#sony-playstation-2-disc-image-in-cd-style-chd-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in cdrdao TOC format](./rom/sony.md#sony-playstation-2-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in CHD format](./rom/sony.md#sony-playstation-2-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in CISO v2 format](./UNSUPPORTED.md#sony-playstation-2-disc-image-in-ciso-v2-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 2 disc image in CloneCD format](./rom/sony.md#sony-playstation-2-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in CSO format](./rom/sony.md#sony-playstation-2-disc-image-in-cso-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in ISO format](./rom/sony.md#sony-playstation-2-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in ISZ format](./rom/sony.md#sony-playstation-2-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sony PlayStation 2 disc image in MDS/MDF format](./rom/sony.md#sony-playstation-2-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in Nero NRG format](./rom/sony.md#sony-playstation-2-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 disc image in ZSO format](./rom/sony.md#sony-playstation-2-disc-image-in-zso-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 standalone raw 2336-byte disc image](./rom/sony.md#sony-playstation-2-standalone-raw-2336-byte-disc-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 standalone raw 2352-byte disc image](./rom/sony.md#sony-playstation-2-standalone-raw-2352-byte-disc-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 2 standalone raw 2448-byte disc image](./rom/sony.md#sony-playstation-2-standalone-raw-2448-byte-disc-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation 3 disc image in DVD-style CHD format](./UNSUPPORTED.md#sony-playstation-3-disc-image-in-dvd-style-chd-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 disc image in ISO format](./UNSUPPORTED.md#sony-playstation-3-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 disc image in ISZ format](./UNSUPPORTED.md#sony-playstation-3-disc-image-in-isz-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation disc image in BIN/CUE format](./rom/sony.md#sony-playstation-disc-image-in-bincue-format) | ✅ | ✅ | ✅ | ✅ |✅ |
| [Sony PlayStation disc image in CBN format](./rom/sony.md#sony-playstation-disc-image-in-cbn-format) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Sony PlayStation disc image in cdrdao TOC format](./rom/sony.md#sony-playstation-disc-image-in-cdrdao-toc-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sony PlayStation disc image in CHD format](./rom/sony.md#sony-playstation-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sony PlayStation disc image in CloneCD format](./rom/sony.md#sony-playstation-disc-image-in-clonecd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation disc image in Error Code Modeler (ECM) format](./rom/sony.md#sony-playstation-disc-image-in-error-code-modeler-ecm-format) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Sony PlayStation disc image in ISO format](./rom/sony.md#sony-playstation-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation disc image in ISZ format](./rom/sony.md#sony-playstation-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sony PlayStation disc image in MDS/MDF format](./rom/sony.md#sony-playstation-disc-image-in-mdsmdf-format) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Sony PlayStation disc image in Nero NRG format](./rom/sony.md#sony-playstation-disc-image-in-nero-nrg-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation disc image in PBP format](./rom/sony.md#sony-playstation-disc-image-in-pbp-format) | ⚠️ | ⚠️ | ✅ | ✅ | ❌ |
| [Sony PlayStation encrypted disc image in PBP format](./UNSUPPORTED.md#sony-playstation-encrypted-disc-image-in-pbp-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation Portable disc image in CD-style CHD format](./rom/sony.md#sony-playstation-portable-disc-image-in-cd-style-chd-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation Portable disc image in CHD format](./rom/sony.md#sony-playstation-portable-disc-image-in-chd-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sony PlayStation Portable disc image in CISO v2 format](./UNSUPPORTED.md#sony-playstation-portable-disc-image-in-ciso-v2-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation Portable disc image in CSO format](./rom/sony.md#sony-playstation-portable-disc-image-in-cso-format) | ⚠️ | ⚠️ | ❌ | ✅ | ✅ |
| [Sony PlayStation Portable disc image in ISO format](./rom/sony.md#sony-playstation-portable-disc-image-in-iso-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Sony PlayStation Portable disc image in ISZ format](./rom/sony.md#sony-playstation-portable-disc-image-in-isz-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sony PlayStation Portable disc image in NPDRM PBP format](./rom/sony.md#sony-playstation-portable-disc-image-in-npdrm-pbp-format) | 🔒 | 🔒 | ❌ | 🔒 | ❌ |
| [Sony PlayStation Portable disc image in PBP format](./rom/sony.md#sony-playstation-portable-disc-image-in-pbp-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Sony PlayStation Portable disc image in ZSO format](./rom/sony.md#sony-playstation-portable-disc-image-in-zso-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sony PlayStation standalone raw 2352-byte disc image](./rom/sony.md#sony-playstation-standalone-raw-2352-byte-disc-image) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Super Audio CD Disc Image (BIN/CUE)](./rom/media.md#super-audio-cd-disc-image-bincue) | ✅ | ✅ | ✅ | — | ❌ |
| [Super Audio CD Disc Image (CD-style CHD)](./rom/media.md#super-audio-cd-disc-image-cd-style-chd) | ✅ | ✅ | ✅ | — | ❌ |
| [Super Audio CD Disc Image (cdrdao TOC)](./rom/media.md#super-audio-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Super Audio CD Disc Image (CHD)](./rom/media.md#super-audio-cd-disc-image-chd) | ✅ | ✅ | ✅ | — | ❌ |
| [Super Audio CD Disc Image (ISO)](./rom/media.md#super-audio-cd-disc-image-iso) | ✅ | ✅ | ✅ | — | ❌ |
| [Super Audio CD Disc Image (ISZ)](./rom/media.md#super-audio-cd-disc-image-isz) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Super Video CD Disc Image (BIN/CUE)](./rom/media.md#super-video-cd-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Super Video CD Disc Image (cdrdao TOC)](./rom/media.md#super-video-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Super Video CD Disc Image (CHD)](./rom/media.md#super-video-cd-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Super Video CD Disc Image (CloneCD)](./rom/media.md#super-video-cd-disc-image-clonecd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Super Video CD Disc Image (MDS/MDF)](./rom/media.md#super-video-cd-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Super Video CD Disc Image (Nero NRG)](./rom/media.md#super-video-cd-disc-image-nero-nrg) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [UMD Video Disc Image (BIN/CUE)](./rom/media.md#umd-video-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [UMD Video Disc Image (CD-style CHD)](./rom/media.md#umd-video-disc-image-cd-style-chd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [UMD Video Disc Image (cdrdao TOC)](./rom/media.md#umd-video-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [UMD Video Disc Image (CHD)](./rom/media.md#umd-video-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [UMD Video Disc Image (ISO)](./rom/media.md#umd-video-disc-image-iso) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [UMD Video Disc Image (ISZ)](./rom/media.md#umd-video-disc-image-isz) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Video CD Disc Image (BIN/CUE)](./rom/media.md#video-cd-disc-image-bincue) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Video CD Disc Image (cdrdao TOC)](./rom/media.md#video-cd-disc-image-cdrdao-toc) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Video CD Disc Image (CHD)](./rom/media.md#video-cd-disc-image-chd) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Video CD Disc Image (CloneCD)](./rom/media.md#video-cd-disc-image-clonecd) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Video CD Disc Image (MDS/MDF)](./rom/media.md#video-cd-disc-image-mdsmdf) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Video CD Disc Image (Nero NRG)](./rom/media.md#video-cd-disc-image-nero-nrg) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [VM Labs NUON disc image in CHD format](./UNSUPPORTED.md#vm-labs-nuon-disc-image-in-chd-format) | ❌ | ❌ | ❌ | — | — |
| [VM Labs NUON disc image in ISO format](./UNSUPPORTED.md#vm-labs-nuon-disc-image-in-iso-format) | ❌ | ❌ | ❌ | — | — |

### Magnetic Disk Formats

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Acorn BBC Micro / Master ADFS disk image in ADF / ADL / ADM format](./UNSUPPORTED.md#acorn-bbc-micro--master-adfs-disk-image-in-adf--adl--adm-format) | ❌ | ❌ | ❌ | — | — |
| [Acorn BBC Micro / Master double-density disk image in SDD / DDD format](./UNSUPPORTED.md#acorn-bbc-micro--master-double-density-disk-image-in-sdd--ddd-format) | ❌ | ❌ | ❌ | — | — |
| [Acorn BBC Micro / Master double-sided DFS disk image in DSD format](./UNSUPPORTED.md#acorn-bbc-micro--master-double-sided-dfs-disk-image-in-dsd-format) | ❌ | ❌ | ❌ | — | — |
| [Acorn BBC Micro / Master single-sided DFS disk image in SSD format](./UNSUPPORTED.md#acorn-bbc-micro--master-single-sided-dfs-disk-image-in-ssd-format) | ❌ | ❌ | ❌ | — | — |
| [Amstrad CPC disk image in DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-dsk-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Amstrad CPC disk image in extended DSK format](./rom/amstrad.md#amstrad-cpc-disk-image-in-extended-dsk-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Amstrad CPC floppy disk image in HxC MFM format](./rom/amstrad.md#amstrad-cpc-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Amstrad CPC floppy disk image in TeleDisk (TD0) format](./rom/amstrad.md#amstrad-cpc-floppy-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Amstrad PCW disk image in DSK format](./UNSUPPORTED.md#amstrad-pcw-disk-image-in-dsk-format) | ❌ | ❌ | ❌ | — | — |
| [Amstrad PCW disk image in extended DSK format](./UNSUPPORTED.md#amstrad-pcw-disk-image-in-extended-dsk-format) | ❌ | ❌ | ❌ | — | — |
| [Apple II 13-sector DOS disk image](./rom/apple.md#apple-ii-13-sector-dos-disk-image) | ✅ | ✅ | ❌ | ✅ | ✅ |
| [Apple II disk image in Disk Copy 4.2 format](./UNSUPPORTED.md#apple-ii-disk-image-in-disk-copy-42-format) | ❌ | ❌ | ❌ | — | — |
| [Apple II disk image in DOS order](./rom/apple.md#apple-ii-disk-image-in-dos-order) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Apple II disk image in NIB format](./rom/apple.md#apple-ii-disk-image-in-nib-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Apple II disk image in ProDOS order](./rom/apple.md#apple-ii-disk-image-in-prodos-order) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Apple II disk image in WOZ format](./rom/apple.md#apple-ii-disk-image-in-woz-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Apple II floppy image in SimSystem IIE format](./rom/apple.md#apple-ii-floppy-image-in-simsystem-iie-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Apple II flux disk image in A2R format](./UNSUPPORTED.md#apple-ii-flux-disk-image-in-a2r-format) | ❌ | ❌ | ❌ | — | — |
| [Apple II ProDOS hard disk image in HDV format](./rom/apple.md#apple-ii-prodos-hard-disk-image-in-hdv-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Apple II universal disk image in 2IMG format](./rom/apple.md#apple-ii-universal-disk-image-in-2img-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Apple Macintosh disk image in Disk Copy 4.2 format](./UNSUPPORTED.md#apple-macintosh-disk-image-in-disk-copy-42-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Macintosh raw disk image](./UNSUPPORTED.md#apple-macintosh-raw-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Apple Pippin floppy disk image](./UNSUPPORTED.md#apple-pippin-floppy-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Atari 8-bit computer disk image in ATR format](./rom/atari.md#atari-8-bit-computer-disk-image-in-atr-format) | ✅ | ✅ | ✅ | — | ❌ |
| [Atari 8-bit computer disk image in ATX format](./rom/atari.md#atari-8-bit-computer-disk-image-in-atx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 8-bit computer disk image in DCM format](./rom/atari.md#atari-8-bit-computer-disk-image-in-dcm-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 8-bit computer disk image in PRO format](./UNSUPPORTED.md#atari-8-bit-computer-disk-image-in-pro-format) | ❌ | ❌ | ❌ | — | — |
| [Atari 8-bit computer disk image in XFD format](./UNSUPPORTED.md#atari-8-bit-computer-disk-image-in-xfd-format) | ❌ | ❌ | ❌ | — | — |
| [Atari ST / TT / Falcon hard disk image](./rom/atari.md#atari-st--tt--falcon-hard-disk-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Atari ST disk image in DIM format](./rom/atari.md#atari-st-disk-image-in-dim-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Atari ST disk image in IPF format](./rom/atari.md#atari-st-disk-image-in-ipf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari ST disk image in MSA format](./rom/atari.md#atari-st-disk-image-in-msa-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Atari ST disk image in Pasti STX format](./rom/atari.md#atari-st-disk-image-in-pasti-stx-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Atari ST disk image in ST format](./rom/atari.md#atari-st-disk-image-in-st-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Atari ST floppy disk image in HxC MFM format](./rom/atari.md#atari-st-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Atari ST raw floppy capture in CTRaw format](./rom/atari.md#atari-st-raw-floppy-capture-in-ctraw-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Coleco ADAM floppy disk image in DSK format](./UNSUPPORTED.md#coleco-adam-floppy-disk-image-in-dsk-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore 1541 / 2031 / 3040 / 4040 disk image in D64 format](./rom/commodore.md#commodore-1541--2031--3040--4040-disk-image-in-d64-format) | ✅ | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore 1541 flux pulse disk image in P64 format](./rom/commodore.md#commodore-1541-flux-pulse-disk-image-in-p64-format) | ✅ | ✅ | ❌ | ❌ | ❌ |
| [Commodore 1541 GCR disk image in G64 format](./rom/commodore.md#commodore-1541-gcr-disk-image-in-g64-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore 1541 GCR disk image in NBZ format](./rom/commodore.md#commodore-1541-gcr-disk-image-in-nbz-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Commodore 1541 GCR disk image in NIB format](./rom/commodore.md#commodore-1541-gcr-disk-image-in-nib-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Commodore 1571 disk image in D71 format](./rom/commodore.md#commodore-1571-disk-image-in-d71-format) | ✅ | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore 1571 GCR disk image in G71 format](./rom/commodore.md#commodore-1571-gcr-disk-image-in-g71-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore 1581 disk image in D81 format](./rom/commodore.md#commodore-1581-disk-image-in-d81-format) | ✅ | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore 8050 disk image in D80 format](./rom/commodore.md#commodore-8050-disk-image-in-d80-format) | ✅ | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore 8250 / SFD-1001 disk image in D82 format](./rom/commodore.md#commodore-8250--sfd-1001-disk-image-in-d82-format) | ✅ | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore Amiga disk image in ADF format](./UNSUPPORTED.md#commodore-amiga-disk-image-in-adf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga disk image in DMS format](./UNSUPPORTED.md#commodore-amiga-disk-image-in-dms-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga disk image in extended ADF format](./UNSUPPORTED.md#commodore-amiga-disk-image-in-extended-adf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga disk image in FDI format](./UNSUPPORTED.md#commodore-amiga-disk-image-in-fdi-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga disk image in IPF format](./UNSUPPORTED.md#commodore-amiga-disk-image-in-ipf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga floppy disk image in HxC MFM format](./UNSUPPORTED.md#commodore-amiga-floppy-disk-image-in-hxc-mfm-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga flux disk image in SCP format](./UNSUPPORTED.md#commodore-amiga-flux-disk-image-in-scp-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga hard disk image in HDF format](./UNSUPPORTED.md#commodore-amiga-hard-disk-image-in-hdf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore CMD FD-2000 / FD-4000 double density disk image in D1M format](./rom/commodore.md#commodore-cmd-fd-2000--fd-4000-double-density-disk-image-in-d1m-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore CMD FD-2000 / FD-4000 high density disk image in D2M format](./rom/commodore.md#commodore-cmd-fd-2000--fd-4000-high-density-disk-image-in-d2m-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore CMD FD-4000 extra density disk image in D4M format](./rom/commodore.md#commodore-cmd-fd-4000-extra-density-disk-image-in-d4m-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore CMD HD hard disk image in DHD format](./UNSUPPORTED.md#commodore-cmd-hd-hard-disk-image-in-dhd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore disk image in X64 format](./rom/commodore.md#commodore-disk-image-in-x64-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Enterprise 64 / 128 disk image in DSK format](./UNSUPPORTED.md#enterprise-64--128-disk-image-in-dsk-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise 64 / 128 disk image in extended DSK format](./UNSUPPORTED.md#enterprise-64--128-disk-image-in-extended-dsk-format) | ❌ | ❌ | ❌ | — | — |
| [Fujitsu FM Towns disk image in D88 format](./rom/fujitsu.md#fujitsu-fm-towns-disk-image-in-d88-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns disk image in HDM format](./rom/fujitsu.md#fujitsu-fm-towns-disk-image-in-hdm-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Fujitsu FM Towns floppy disk image in HxC MFM format](./rom/fujitsu.md#fujitsu-fm-towns-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Fujitsu FM Towns floppy disk image in TeleDisk (TD0) format](./rom/fujitsu.md#fujitsu-fm-towns-floppy-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Fujitsu FM Towns hard disk image](./rom/fujitsu.md#fujitsu-fm-towns-hard-disk-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Fujitsu FM Towns raw floppy disk image in alternate geometries](./UNSUPPORTED.md#fujitsu-fm-towns-raw-floppy-disk-image-in-alternate-geometries) | ❌ | ❌ | ❌ | — | — |
| [IBM PC floppy disk image in DSK format](./rom/ibm.md#ibm-pc-floppy-disk-image-in-dsk-format) | ⚠️ | ✅ | ✅ | ⚠️ | ❌ |
| [IBM PC floppy disk image in extended DSK format](./rom/ibm.md#ibm-pc-floppy-disk-image-in-extended-dsk-format) | ⚠️ | ✅ | ✅ | ⚠️ | ❌ |
| [IBM PC floppy disk image in HxC MFM format](./rom/ibm.md#ibm-pc-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ✅ | ⚠️ | ❌ |
| [IBM PC floppy disk image in TeleDisk (TD0) format](./rom/ibm.md#ibm-pc-floppy-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ✅ | ⚠️ | ❌ |
| [IBM PC raw floppy disk image](./rom/ibm.md#ibm-pc-raw-floppy-disk-image) | ⚠️ | ✅ | ✅ | ✅ | ❌ |
| [IBM PC raw hard disk image](./rom/ibm.md#ibm-pc-raw-hard-disk-image) | ⚠️ | ✅ | ✅ | ✅ | ❌ |
| [IBM PC virtual hard disk image in QCOW format](./rom/ibm.md#ibm-pc-virtual-hard-disk-image-in-qcow-format) | ✅ | ⚠️ | ❌ | ✅ | ❌ |
| [IBM PC virtual hard disk image in QCOW2 format](./rom/ibm.md#ibm-pc-virtual-hard-disk-image-in-qcow2-format) | ✅ | ⚠️ | ✅ | ✅ | ❌ |
| [IBM PC virtual hard disk image in VHD format](./rom/ibm.md#ibm-pc-virtual-hard-disk-image-in-vhd-format) | ✅ | ⚠️ | ❌ | ✅ | ❌ |
| [MSX compressed floppy disk image in XSA format](./rom/microsoft.md#msx-compressed-floppy-disk-image-in-xsa-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [MSX disk image](./rom/microsoft.md#msx-disk-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [MSX floppy disk image in DMK format](./rom/microsoft.md#msx-floppy-disk-image-in-dmk-format) | ✅ | ✅ | ❌ | — | ❌ |
| [MSX floppy disk image in HxC MFM format](./rom/microsoft.md#msx-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [MSX floppy disk image in TeleDisk (TD0) format](./rom/microsoft.md#msx-floppy-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [MSX floppy image in fMSX FDI format](./rom/microsoft.md#msx-floppy-image-in-fmsx-fdi-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [MSX hard disk image](./rom/microsoft.md#msx-hard-disk-image) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [NEC PC-8000 / PC-8800 disk image in D88 format](./rom/nec.md#nec-pc-8000--pc-8800-disk-image-in-d88-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [NEC PC-8000 / PC-8800 floppy disk image in HxC MFM format](./rom/nec.md#nec-pc-8000--pc-8800-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [NEC PC-8000 / PC-8800 floppy disk image in TeleDisk (TD0) format](./rom/nec.md#nec-pc-8000--pc-8800-floppy-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [NEC PC-9800 / PC-9801 floppy disk image in D88 format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-floppy-disk-image-in-d88-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 floppy disk image in FDD format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-floppy-disk-image-in-fdd-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 floppy disk image in FDI format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-floppy-disk-image-in-fdi-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 floppy disk image in HxC MFM format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-floppy-disk-image-in-hxc-mfm-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 floppy disk image in TeleDisk (TD0) format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-floppy-disk-image-in-teledisk-td0-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 hard disk image in HDI format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-hard-disk-image-in-hdi-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 hard disk image in NHD format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-hard-disk-image-in-nhd-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 hard disk image in THD format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-hard-disk-image-in-thd-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 hard disk image in Virtual98 HDD format](./UNSUPPORTED.md#nec-pc-9800--pc-9801-hard-disk-image-in-virtual98-hdd-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 RaSCSI hard disk image](./UNSUPPORTED.md#nec-pc-9800--pc-9801-rascsi-hard-disk-image) | ❌ | ❌ | ❌ | — | — |
| [NEC PC-9800 / PC-9801 raw floppy disk image](./UNSUPPORTED.md#nec-pc-9800--pc-9801-raw-floppy-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Nintendo 64 64DD disk image](./rom/nintendo.md#nintendo-64-64dd-disk-image) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Nintendo Famicom Disk System disk image in FDS format](./rom/nintendo.md#nintendo-famicom-disk-system-disk-image-in-fds-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Nintendo Famicom Disk System disk image in FDS format with fwNES header](./rom/nintendo.md#nintendo-famicom-disk-system-disk-image-in-fds-format-with-fwnes-header) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo Famicom Disk System disk image in FDSStick packed raw format](./UNSUPPORTED.md#nintendo-famicom-disk-system-disk-image-in-fdsstick-packed-raw-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Famicom Disk System disk image in FDSStick raw timing format](./UNSUPPORTED.md#nintendo-famicom-disk-system-disk-image-in-fdsstick-raw-timing-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Famicom Disk System disk image in MFM bitstream format](./UNSUPPORTED.md#nintendo-famicom-disk-system-disk-image-in-mfm-bitstream-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Famicom Disk System disk image in plain QD format](./rom/nintendo.md#nintendo-famicom-disk-system-disk-image-in-plain-qd-format) | ✅ | ✅ | ✅ | ✅ | ❌ |
| [Nintendo Famicom Disk System disk image in QD format encapsulated in TNES](./rom/nintendo.md#nintendo-famicom-disk-system-disk-image-in-qd-format-encapsulated-in-tnes) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Oberon RISC filesystem-only disk image](./UNSUPPORTED.md#oberon-risc-filesystem-only-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Oberon RISC raw SD card image](./UNSUPPORTED.md#oberon-risc-raw-sd-card-image) | ❌ | ❌ | ❌ | — | — |
| [Sega SF-7000 raw floppy image](./UNSUPPORTED.md#sega-sf-7000-raw-floppy-image) | ❌ | ❌ | ❌ | — | — |
| [Sharp X1 floppy disk image in D88 format](./UNSUPPORTED.md#sharp-x1-floppy-disk-image-in-d88-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X1 floppy disk image in TeleDisk (TD0) format](./UNSUPPORTED.md#sharp-x1-floppy-disk-image-in-teledisk-td0-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X1 raw floppy disk image](./UNSUPPORTED.md#sharp-x1-raw-floppy-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 disk image in D88 format](./UNSUPPORTED.md#sharp-x68000-disk-image-in-d88-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 disk image in DIM format](./UNSUPPORTED.md#sharp-x68000-disk-image-in-dim-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 disk image in XDF / HDM format](./UNSUPPORTED.md#sharp-x68000-disk-image-in-xdf--hdm-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 floppy disk image in HxC MFM format](./UNSUPPORTED.md#sharp-x68000-floppy-disk-image-in-hxc-mfm-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 floppy disk image in TeleDisk (TD0) format](./UNSUPPORTED.md#sharp-x68000-floppy-disk-image-in-teledisk-td0-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 SASI hard disk image in HDF format](./UNSUPPORTED.md#sharp-x68000-sasi-hard-disk-image-in-hdf-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 SCSI hard disk image in HDS format](./UNSUPPORTED.md#sharp-x68000-scsi-hard-disk-image-in-hds-format) | ❌ | ❌ | ❌ | — | — |
| [Sinclair ZX Spectrum +D / DISCiPLE disk image in IMG format](./rom/sinclair.md#sinclair-zx-spectrum-d--disciple-disk-image-in-img-format) | ⚠️ | ✅ | ✅ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum +D / DISCiPLE disk image in MGT format](./rom/sinclair.md#sinclair-zx-spectrum-d--disciple-disk-image-in-mgt-format) | ⚠️ | ✅ | ✅ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in SCL format](./rom/sinclair.md#sinclair-zx-spectrum-beta-128--tr-dos-disk-image-in-scl-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Sinclair ZX Spectrum Beta 128 / TR-DOS disk image in TRD format](./rom/sinclair.md#sinclair-zx-spectrum-beta-128--tr-dos-disk-image-in-trd-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [Sinclair ZX Spectrum Didaktik disk image in D40 format](./rom/sinclair.md#sinclair-zx-spectrum-didaktik-disk-image-in-d40-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum Didaktik disk image in D80 format](./rom/sinclair.md#sinclair-zx-spectrum-didaktik-disk-image-in-d80-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum disk image in FDI format](./rom/sinclair.md#sinclair-zx-spectrum-disk-image-in-fdi-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum disk image in SAD format](./rom/sinclair.md#sinclair-zx-spectrum-disk-image-in-sad-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum disk image in TeleDisk (TD0) format](./rom/sinclair.md#sinclair-zx-spectrum-disk-image-in-teledisk-td0-format) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum disk image in UDI format](./rom/sinclair.md#sinclair-zx-spectrum-disk-image-in-udi-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum floppy disk image in HxC MFM format](./rom/sinclair.md#sinclair-zx-spectrum-floppy-disk-image-in-hxc-mfm-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum IDE hard disk image in HDF format](./rom/sinclair.md#sinclair-zx-spectrum-ide-hard-disk-image-in-hdf-format) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX Spectrum Opus Discovery disk image in OPD format](./rom/sinclair.md#sinclair-zx-spectrum-opus-discovery-disk-image-in-opd-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Spectravideo SVI-328 disk image](./UNSUPPORTED.md#spectravideo-svi-328-disk-image) | ❌ | ❌ | ❌ | — | — |
| [Thomson MO/TO floppy disk archive in SAP format](./UNSUPPORTED.md#thomson-moto-floppy-disk-archive-in-sap-format) | ❌ | ❌ | ❌ | — | — |
| [Thomson MO/TO floppy disk image in FD format](./UNSUPPORTED.md#thomson-moto-floppy-disk-image-in-fd-format) | ❌ | ❌ | ❌ | — | — |

### Tape Formats

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Acorn BBC Micro / Electron cassette image in UEF format](./UNSUPPORTED.md#acorn-bbc-micro--electron-cassette-image-in-uef-format) | ❌ | ❌ | ❌ | — | — |
| [Acorn BBC Micro / Master / Electron cassette image in CSW format](./UNSUPPORTED.md#acorn-bbc-micro--master--electron-cassette-image-in-csw-format) | ❌ | ❌ | ❌ | — | — |
| [Amstrad CPC cassette image in CDT format](./rom/amstrad.md#amstrad-cpc-cassette-image-in-cdt-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Amstrad CPC cassette image in CSW format](./rom/amstrad.md#amstrad-cpc-cassette-image-in-csw-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Amstrad CPC cassette recording in Creative Voice format](./rom/amstrad.md#amstrad-cpc-cassette-recording-in-creative-voice-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Apple II cassette image in ACI format](./UNSUPPORTED.md#apple-ii-cassette-image-in-aci-format) | ❌ | ❌ | ❌ | — | — |
| [Atari 8-bit computer cassette image in CAS format](./rom/atari.md#atari-8-bit-computer-cassette-image-in-cas-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Bandai Terebikko / Mattel See 'N Say Videophone interactive VHS capture](./UNSUPPORTED.md#bandai-terebikko--mattel-see-n-say-videophone-interactive-vhs-capture) | ❌ | ❌ | ❌ | — | — |
| [Coleco ADAM digital data pack image in DDP format](./UNSUPPORTED.md#coleco-adam-digital-data-pack-image-in-ddp-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore 8-bit cassette image in CSW format](./rom/commodore.md#commodore-8-bit-cassette-image-in-csw-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore cassette image in T64 format](./rom/commodore.md#commodore-cassette-image-in-t64-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Commodore raw cassette image in TAP format](./rom/commodore.md#commodore-raw-cassette-image-in-tap-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Connor VideoSmarts interactive VHS capture](./UNSUPPORTED.md#connor-videosmarts-interactive-vhs-capture) | ❌ | ❌ | ❌ | — | — |
| [Elektronika BK cassette program in BIN format](./UNSUPPORTED.md#elektronika-bk-cassette-program-in-bin-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise 64 / 128 cassette recording in WAV format](./UNSUPPORTED.md#enterprise-64--128-cassette-recording-in-wav-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise cassette image in ep128emu TAP format](./UNSUPPORTED.md#enterprise-cassette-image-in-ep128emu-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise cassette image in EPTE TAP format](./UNSUPPORTED.md#enterprise-cassette-image-in-epte-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise cassette image in TAPir TAP format](./UNSUPPORTED.md#enterprise-cassette-image-in-tapir-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Jupiter Cantab Jupiter Ace cassette image in TAP format](./UNSUPPORTED.md#jupiter-cantab-jupiter-ace-cassette-image-in-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Jupiter Cantab Jupiter Ace cassette image in TZX format](./UNSUPPORTED.md#jupiter-cantab-jupiter-ace-cassette-image-in-tzx-format) | ❌ | ❌ | ❌ | — | — |
| [Jupiter Cantab Jupiter Ace cassette recording in WAV format](./UNSUPPORTED.md#jupiter-cantab-jupiter-ace-cassette-recording-in-wav-format) | ❌ | ❌ | ❌ | — | — |
| [MSX cassette image in CAS format](./rom/microsoft.md#msx-cassette-image-in-cas-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [MSX cassette image in CSW format](./rom/microsoft.md#msx-cassette-image-in-csw-format) | ⚠️ | ✅ | ❌ | ✅ | ❌ |
| [MSX cassette recording in WAV format](./rom/microsoft.md#msx-cassette-recording-in-wav-format) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Oric cassette image in CSW format](./UNSUPPORTED.md#oric-cassette-image-in-csw-format) | ❌ | ❌ | ❌ | — | — |
| [Oric cassette image in TAP format](./UNSUPPORTED.md#oric-cassette-image-in-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Philips P2000T cassette image in CAS format](./UNSUPPORTED.md#philips-p2000t-cassette-image-in-cas-format) | ❌ | ❌ | ❌ | — | — |
| [Sharp X1 cassette image in TAP format](./UNSUPPORTED.md#sharp-x1-cassette-image-in-tap-format) | ❌ | ❌ | ❌ | — | — |
| [Sinclair ZX Spectrum cassette image in CSW format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-csw-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in LTP format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-ltp-format) | ⚠️ | ✅ | ✅ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in PZX format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-pzx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in SPC format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-spc-format) | ⚠️ | ✅ | ✅ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in STA format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-sta-format) | ⚠️ | ✅ | ⚠️ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in TAP format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-tap-format) | ⚠️ | ✅ | ⚠️ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in TZX format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-tzx-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in Warajevo TAP format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-warajevo-tap-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum cassette image in Z80Em format](./rom/sinclair.md#sinclair-zx-spectrum-cassette-image-in-z80em-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum Microdrive cartridge image in MDR format](./rom/sinclair.md#sinclair-zx-spectrum-microdrive-cartridge-image-in-mdr-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Sinclair ZX80 / ZX81 cassette image in CSW format](./rom/sinclair.md#sinclair-zx80--zx81-cassette-image-in-csw-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX80 / ZX81 cassette image in TZX format](./rom/sinclair.md#sinclair-zx80--zx81-cassette-image-in-tzx-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX80 program in O format](./rom/sinclair.md#sinclair-zx80-program-in-o-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Sinclair ZX81 cassette image in T81 format](./rom/sinclair.md#sinclair-zx81-cassette-image-in-t81-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX81 program in P format](./rom/sinclair.md#sinclair-zx81-program-in-p-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Sinclair ZX81 program in P81 format](./rom/sinclair.md#sinclair-zx81-program-in-p81-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Spectravideo SVI-318 / SVI-328 cassette image in CAS format](./UNSUPPORTED.md#spectravideo-svi-318--svi-328-cassette-image-in-cas-format) | ❌ | ❌ | ❌ | — | — |
| [Thomson MO/TO cassette image in K7 format](./UNSUPPORTED.md#thomson-moto-cassette-image-in-k7-format) | ❌ | ❌ | ❌ | — | — |
| [Videoton TV Computer cassette program in CAS format](./UNSUPPORTED.md#videoton-tv-computer-cassette-program-in-cas-format) | ❌ | ❌ | ❌ | — | — |
| [Videoton TV Computer cassette recording in WAV format](./UNSUPPORTED.md#videoton-tv-computer-cassette-recording-in-wav-format) | ❌ | ❌ | ❌ | — | — |

### Digital Formats

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Amstrad CPC software package in KCR format](./rom/amstrad.md#amstrad-cpc-software-package-in-kcr-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Apple II program in APL format](./UNSUPPORTED.md#apple-ii-program-in-apl-format) | ❌ | ❌ | ❌ | — | — |
| [Apple Mac OS executable in PEF format](./rom/apple.md#apple-mac-os-executable-in-pef-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Aquaplus P/ECE flash image in PFI format](./UNSUPPORTED.md#aquaplus-pece-flash-image-in-pfi-format) | ❌ | ❌ | ❌ | — | — |
| [Arduboy FX flash cart image](./rom/arduboy.md#arduboy-fx-flash-cart-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Arduboy FX game package](./rom/arduboy.md#arduboy-fx-game-package) | ✅ | ✅ | ❌ | — | ✅ |
| [Arduboy FX program in Intel HEX format](./rom/arduboy.md#arduboy-fx-program-in-intel-hex-format) | ✅ | ✅ | ❌ | — | ✅ |
| [Arduboy game package](./rom/arduboy.md#arduboy-game-package) | ✅ | ✅ | ❌ | — | ❌ |
| [Arduboy program in Intel HEX format](./rom/arduboy.md#arduboy-program-in-intel-hex-format) | ✅ | ✅ | ❌ | — | ✅ |
| [Atari 8-bit computer executable in XEX format](./rom/atari.md#atari-8-bit-computer-executable-in-xex-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari 8-bit computer tokenized BASIC program](./rom/atari.md#atari-8-bit-computer-tokenized-basic-program) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar executable in COFF format](./rom/atari.md#atari-jaguar-executable-in-coff-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar executable in DRI absolute format](./rom/atari.md#atari-jaguar-executable-in-dri-absolute-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar executable in DRI/Alcyon format](./rom/atari.md#atari-jaguar-executable-in-drialcyon-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar executable in Jaguar Server format](./rom/atari.md#atari-jaguar-executable-in-jaguar-server-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari Jaguar executable in raw format](./UNSUPPORTED.md#atari-jaguar-executable-in-raw-format) | ❌ | ❌ | ❌ | — | — |
| [Atari Jaguar executable with legacy RAM load header](./UNSUPPORTED.md#atari-jaguar-executable-with-legacy-ram-load-header) | ❌ | ❌ | ❌ | — | — |
| [Atari Lynx RAM-loadable program in BLL / BS93 format](./rom/atari.md#atari-lynx-ram-loadable-program-in-bll--bs93-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Atari ST executable in GEMDOS format](./rom/atari.md#atari-st-executable-in-gemdos-format) | ✅ | ✅ | ❌ | — | ❌ |
| [BBK electronic dictionary game in GAM format](./UNSUPPORTED.md#bbk-electronic-dictionary-game-in-gam-format) | ❌ | ❌ | ❌ | — | — |
| [Boom Extended DeHackEd patch](./rom/doom.md#boom-extended-dehacked-patch) | ⚠️ | ✅ | ❌ | — | ✅ |
| [BytePusher memory image](./rom/bytepusher.md#bytepusher-memory-image) | ⚠️ | ✅ | ❌ | — | ❌ |
| [ChaiLove game package](./rom/chailove.md#chailove-game-package) | ✅ | ✅ | ❌ | — | ✅ |
| [ChaiLove loose game script](./UNSUPPORTED.md#chailove-loose-game-script) | ❌ | ❌ | ❌ | — | — |
| [CHIP-8 / S-CHIP / XO-CHIP bytecode program](./rom/chip8.md#chip-8--s-chip--xo-chip-bytecode-program) | ✅ | ✅ | ❌ | — | ✅ |
| [Commodore Amiga executable in Hunk format](./rom/commodore.md#commodore-amiga-executable-in-hunk-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore Amiga software package in RP9 format](./UNSUPPORTED.md#commodore-amiga-software-package-in-rp9-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga WHDLoad package in LHA format](./UNSUPPORTED.md#commodore-amiga-whdload-package-in-lha-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore program file in PRG format](./rom/commodore.md#commodore-program-file-in-prg-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Coolbar application in CBE format](./UNSUPPORTED.md#coolbar-application-in-cbe-format) | ❌ | ❌ | ❌ | — | — |
| [DeHackEd patch](./rom/doom.md#dehacked-patch) | ✅ | ✅ | ❌ | — | ✅ |
| [Dingoo A320 application in CCDL format](./UNSUPPORTED.md#dingoo-a320-application-in-ccdl-format) | ❌ | ❌ | ❌ | — | — |
| [DOOM engine mod archive in PK3 format](./rom/doom.md#doom-engine-mod-archive-in-pk3-format) | ✅ | ✅ | ❌ | — | ✅ |
| [DOOM engine WAD archive](./rom/doom.md#doom-engine-wad-archive) | ✅ | ✅ | ❌ | — | ✅ |
| [DOSBox Pure game package in DOSZ format](./rom/dosbox.md#dosbox-pure-game-package-in-dosz-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [Elektor TV Games Computer program in PGM format](./UNSUPPORTED.md#elektor-tv-games-computer-program-in-pgm-format) | ❌ | ❌ | ❌ | — | — |
| [Elektor TV Games Computer program in TVC format](./rom/elektor.md#elektor-tv-games-computer-program-in-tvc-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Enterprise 64 / 128 program in EXOS module format](./UNSUPPORTED.md#enterprise-64--128-program-in-exos-module-format) | ❌ | ❌ | ❌ | — | — |
| [Enterprise compressed program in DTF format](./UNSUPPORTED.md#enterprise-compressed-program-in-dtf-format) | ❌ | ❌ | ❌ | — | — |
| [GamePark GP32 executable in FXE format](./UNSUPPORTED.md#gamepark-gp32-executable-in-fxe-format) | ❌ | ❌ | ❌ | — | — |
| [Gemei A330 application in CCDL format](./UNSUPPORTED.md#gemei-a330-application-in-ccdl-format) | ❌ | ❌ | ❌ | — | — |
| [Handheld electronic game simulator bundle in MGW format](./rom/madrigal.md#handheld-electronic-game-simulator-bundle-in-mgw-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Infocom Z-Machine story file](./UNSUPPORTED.md#infocom-z-machine-story-file) | ❌ | ❌ | ❌ | — | — |
| [Interton VC 4000 program in PGM format](./UNSUPPORTED.md#interton-vc-4000-program-in-pgm-format) | ❌ | ❌ | ❌ | — | — |
| [Interton VC 4000 program in TVC format](./UNSUPPORTED.md#interton-vc-4000-program-in-tvc-format) | ❌ | ❌ | ❌ | — | — |
| [Java ME application archive in JAR format](./rom/j2me.md#java-me-application-archive-in-jar-format) | ✅ | ✅ | ❌ | — | ✅ |
| [Java ME application with JAD descriptor](./rom/j2me.md#java-me-application-with-jad-descriptor) | ⚠️ | ✅ | ❌ | — | ✅ |
| [KDDI ezplus application package in KJX format](./UNSUPPORTED.md#kddi-ezplus-application-package-in-kjx-format) | ❌ | ❌ | ❌ | — | — |
| [LavaX program in LAV format](./UNSUPPORTED.md#lavax-program-in-lav-format) | ❌ | ❌ | ❌ | — | — |
| [LavaX program package in PAC format](./UNSUPPORTED.md#lavax-program-package-in-pac-format) | ❌ | ❌ | ❌ | — | — |
| [LowRes NX program](./rom/lowresnx.md#lowres-nx-program) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Lutro game package](./rom/lutro.md#lutro-game-package) | ✅ | ✅ | ❌ | — | ✅ |
| [MediaTek JRA application package in JRA format](./UNSUPPORTED.md#mediatek-jra-application-package-in-jra-format) | ❌ | ❌ | ❌ | — | — |
| [MediaTek MRE / Vogins VRE application in VXP format](./UNSUPPORTED.md#mediatek-mre--vogins-vre-application-in-vxp-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Windows CE / Windows Mobile / Tiger Gizmondo native ARM executable in PE32 format](./UNSUPPORTED.md#microsoft-windows-ce--windows-mobile--tiger-gizmondo-native-arm-executable-in-pe32-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Windows CE / Windows Mobile installation cabinet with binary manifest](./UNSUPPORTED.md#microsoft-windows-ce--windows-mobile-installation-cabinet-with-binary-manifest) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Windows CE / Windows Mobile installation cabinet with XML manifest](./UNSUPPORTED.md#microsoft-windows-ce--windows-mobile-installation-cabinet-with-xml-manifest) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Windows executable in LE format](./rom/microsoft.md#microsoft-windows-executable-in-le-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Windows executable in LX format](./rom/microsoft.md#microsoft-windows-executable-in-lx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Windows executable in NE format](./rom/microsoft.md#microsoft-windows-executable-in-ne-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Windows executable in PE format](./rom/microsoft.md#microsoft-windows-executable-in-pe-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Windows executable in PE32+ format](./rom/microsoft.md#microsoft-windows-executable-in-pe32-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Xbox 360 executable in XEX format](./UNSUPPORTED.md#microsoft-xbox-360-executable-in-xex-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox 360 game package in STFS format](./UNSUPPORTED.md#microsoft-xbox-360-game-package-in-stfs-format) | ❌ | ❌ | ❌ | — | — |
| [Microsoft Xbox 360 game package in SVOD format](./UNSUPPORTED.md#microsoft-xbox-360-game-package-in-svod-format) | ❌ | ❌ | ❌ | — | — |
| [MicroW8 cartridge in UW8 format](./UNSUPPORTED.md#microw8-cartridge-in-uw8-format) | ❌ | ❌ | ❌ | — | — |
| [MS-DOS batch script](./rom/microsoft.md#ms-dos-batch-script) | ⚠️ | ✅ | ❌ | — | ❌ |
| [MS-DOS executable in MZ format](./rom/microsoft.md#ms-dos-executable-in-mz-format) | ✅ | ✅ | ❌ | — | ❌ |
| [MS-DOS program in COM format](./rom/microsoft.md#ms-dos-program-in-com-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Mythroad application package in MRP format](./UNSUPPORTED.md#mythroad-application-package-in-mrp-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo 3DS application bundle in BCCI format](./rom/nintendo.md#nintendo-3ds-application-bundle-in-bcci-format) | ✅ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Nintendo 3DS application bundle in BCXI format](./rom/nintendo.md#nintendo-3ds-application-bundle-in-bcxi-format) | ✅ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Nintendo 3DS distribution archive in CIA format](./rom/nintendo.md#nintendo-3ds-distribution-archive-in-cia-format) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS distribution archive in ZCIA format](./rom/nintendo.md#nintendo-3ds-distribution-archive-in-zcia-format) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS executable content in CXI format](./rom/nintendo.md#nintendo-3ds-executable-content-in-cxi-format) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS executable content in ZCXI format](./rom/nintendo.md#nintendo-3ds-executable-content-in-zcxi-format) | ✅ | ⚠️ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS executable in ELF format](./UNSUPPORTED.md#nintendo-3ds-executable-in-elf-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo 3DS homebrew executable in 3DSX format](./rom/nintendo.md#nintendo-3ds-homebrew-executable-in-3dsx-format) | ✅ | ✅ | ✅ | ⚠️ | ❌ |
| [Nintendo 3DS homebrew executable in Z3DSX format](./rom/nintendo.md#nintendo-3ds-homebrew-executable-in-z3dsx-format) | ✅ | ✅ | ✅ | ⚠️ | ❌ |
| [Nintendo DSi decrypted digital title in NDS format](./rom/nintendo.md#nintendo-dsi-decrypted-digital-title-in-nds-format) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Nintendo DSi decrypted digital title in NDS format with SuperCard header](./rom/nintendo.md#nintendo-dsi-decrypted-digital-title-in-nds-format-with-supercard-header) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Nintendo DSi digital distribution archive in TAD format](./rom/nintendo.md#nintendo-dsi-digital-distribution-archive-in-tad-format) | ✅ | 🔒 | ❌ | 🔒 | ❌ |
| [Nintendo GameCube / Wii executable in DOL format](./rom/nintendo.md#nintendo-gamecube--wii-executable-in-dol-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo GameCube / Wii executable in ELF format](./UNSUPPORTED.md#nintendo-gamecube--wii-executable-in-elf-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii digital distribution archive in WAD format](./rom/nintendo.md#nintendo-wii-digital-distribution-archive-in-wad-format) | ✅ | 🔒 | ❌ | 🔒 | ✅ |
| [Nintendo Wii U executable in RPX format](./UNSUPPORTED.md#nintendo-wii-u-executable-in-rpx-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii U homebrew bundle in WUHB format](./UNSUPPORTED.md#nintendo-wii-u-homebrew-bundle-in-wuhb-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii U homebrew executable in ELF format](./UNSUPPORTED.md#nintendo-wii-u-homebrew-executable-in-elf-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii U title in NUS package format](./UNSUPPORTED.md#nintendo-wii-u-title-in-nus-package-format) | ❌ | ❌ | ❌ | — | — |
| [Nokia N-Gage 2.0 game package](./UNSUPPORTED.md#nokia-n-gage-20-game-package) | ❌ | ❌ | ❌ | — | — |
| [Nokia N-Gage installation package in SIS format](./UNSUPPORTED.md#nokia-n-gage-installation-package-in-sis-format) | ❌ | ❌ | ❌ | — | — |
| [NTT DoCoMo i-appli with binary ADF descriptor](./UNSUPPORTED.md#ntt-docomo-i-appli-with-binary-adf-descriptor) | ❌ | ❌ | ❌ | — | — |
| [NTT DoCoMo i-appli with text JAM descriptor](./UNSUPPORTED.md#ntt-docomo-i-appli-with-text-jam-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Omicron game cartridge](./UNSUPPORTED.md#omicron-game-cartridge) | ❌ | ❌ | ❌ | — | — |
| [Palm OS record database in PDB format](./rom/palm.md#palm-os-record-database-in-pdb-format) | ✅ | ✅ | ❌ | — | ✅ |
| [Palm OS resource database in PRC format](./rom/palm.md#palm-os-resource-database-in-prc-format) | ✅ | ✅ | ❌ | — | ✅ |
| [Palm OS web clipping application in PQA format](./rom/palm.md#palm-os-web-clipping-application-in-pqa-format) | ✅ | ✅ | ❌ | — | ❌ |
| [PICO-8 cartridge in PNG format](./rom/pico8.md#pico-8-cartridge-in-png-format) | ✅ | ✅ | ❌ | — | ✅ |
| [PICO-8 cartridge in raw format](./rom/pico8.md#pico-8-cartridge-in-raw-format) | ✅ | ✅ | ❌ | — | ❌ |
| [PICO-8 cartridge in text format](./rom/pico8.md#pico-8-cartridge-in-text-format) | ✅ | ✅ | ❌ | — | ✅ |
| [RPG Maker XP / VX / VX Ace game archive in MKXPZ format](./UNSUPPORTED.md#rpg-maker-xp--vx--vx-ace-game-archive-in-mkxpz-format) | ❌ | ❌ | ❌ | — | — |
| [Rumbledethumps Picocomputer 6502 program in RP6502 format](./UNSUPPORTED.md#rumbledethumps-picocomputer-6502-program-in-rp6502-format) | ❌ | ❌ | ❌ | — | — |
| [Sega Dreamcast VMU file in Nexus DCI format](./UNSUPPORTED.md#sega-dreamcast-vmu-file-in-nexus-dci-format) | ❌ | ❌ | ❌ | — | — |
| [Sega Dreamcast VMU file in VMS format](./UNSUPPORTED.md#sega-dreamcast-vmu-file-in-vms-format) | ❌ | ❌ | ❌ | — | — |
| [SnowFish application in SFA format](./UNSUPPORTED.md#snowfish-application-in-sfa-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 2 executable in ELF format](./rom/sony.md#sony-playstation-2-executable-in-elf-format) | ⚠️ | ⚠️ | ❌ | — | ✅ |
| [Sony PlayStation 2 IOP module in IRX format](./rom/sony.md#sony-playstation-2-iop-module-in-irx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation 3 executable with adjacent title metadata](./UNSUPPORTED.md#sony-playstation-3-executable-with-adjacent-title-metadata) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 package in PKG format](./UNSUPPORTED.md#sony-playstation-3-package-in-pkg-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 signed executable in SELF format](./UNSUPPORTED.md#sony-playstation-3-signed-executable-in-self-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 standalone executable in ELF format](./UNSUPPORTED.md#sony-playstation-3-standalone-executable-in-elf-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation executable in PS-X EXE format](./rom/sony.md#sony-playstation-executable-in-ps-x-exe-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation Portable executable in ELF format](./rom/sony.md#sony-playstation-portable-executable-in-elf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation Portable homebrew in EBOOT.PBP format](./rom/sony.md#sony-playstation-portable-homebrew-in-ebootpbp-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation Portable relocatable module in PRX format](./rom/sony.md#sony-playstation-portable-relocatable-module-in-prx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation Vita package in PKG format](./UNSUPPORTED.md#sony-playstation-vita-package-in-pkg-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation Vita package in VPK format](./UNSUPPORTED.md#sony-playstation-vita-package-in-vpk-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PocketStation application in MCS format](./UNSUPPORTED.md#sony-pocketstation-application-in-mcs-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PocketStation application in PSS format](./UNSUPPORTED.md#sony-pocketstation-application-in-pss-format) | ❌ | ❌ | ❌ | — | — |
| [Sunplus Native32 ARGB application in SGM format](./UNSUPPORTED.md#sunplus-native32-argb-application-in-sgm-format) | ❌ | ❌ | ❌ | — | — |
| [Sunplus Native32 YUV application in SMF / SSL format](./UNSUPPORTED.md#sunplus-native32-yuv-application-in-smf--ssl-format) | ❌ | ❌ | ❌ | — | — |
| [Sunplus SPMP8000 / SPCA556 program in NGame1.0 format](./UNSUPPORTED.md#sunplus-spmp8000--spca556-program-in-ngame10-format) | ❌ | ❌ | ❌ | — | — |
| [TI-83 / TI-83 Plus calculator program transfer file](./UNSUPPORTED.md#ti-83--ti-83-plus-calculator-program-transfer-file) | ❌ | ❌ | ❌ | — | — |
| [TI-83 calculator memory backup transfer file](./UNSUPPORTED.md#ti-83-calculator-memory-backup-transfer-file) | ❌ | ❌ | ❌ | — | — |
| [TI-83 calculator variable group transfer file](./UNSUPPORTED.md#ti-83-calculator-variable-group-transfer-file) | ❌ | ❌ | ❌ | — | — |
| [TI-83 Plus calculator variable group transfer file](./UNSUPPORTED.md#ti-83-plus-calculator-variable-group-transfer-file) | ❌ | ❌ | ❌ | — | — |
| [TI-83 Plus flash application transfer file](./UNSUPPORTED.md#ti-83-plus-flash-application-transfer-file) | ❌ | ❌ | ❌ | — | — |
| [TIC-80 cartridge](./rom/tic80.md#tic-80-cartridge) | ⚠️ | ⚠️ | ❌ | — | ✅ |
| [Uzebox game dump](./rom/uzebox.md#uzebox-game-dump) | ⚠️ | ⚠️ | ❌ | — | ✅ |
| [VaporSpec cartridge in VAPORBIN format](./UNSUPPORTED.md#vaporspec-cartridge-in-vaporbin-format) | ❌ | ❌ | ❌ | — | — |
| [Vircon32 virtual console ROM](./rom/vircon32.md#vircon32-virtual-console-rom) | ✅ | ✅ | ❌ | — | ✅ |
| [VM Labs NUON executable in BLES format](./rom/vmlabs.md#vm-labs-nuon-executable-in-bles-format) | ✅ | ✅ | ❌ | — | ❌ |
| [VM Labs NUON executable in COFF format](./rom/vmlabs.md#vm-labs-nuon-executable-in-coff-format) | ✅ | ✅ | ❌ | — | ❌ |
| [VM Labs NUON program image in NUONROM-DISK format](./rom/vmlabs.md#vm-labs-nuon-program-image-in-nuonrom-disk-format) | ✅ | ✅ | ❌ | — | ❌ |
| [WASM-4 game dump](./rom/wasm4.md#wasm-4-game-dump) | ✅ | ✅ | ❌ | — | ✅ |
| [Zeebo zipped BREW application](./UNSUPPORTED.md#zeebo-zipped-brew-application) | ❌ | ❌ | ❌ | — | — |
| [ZMAEE application in APP format](./UNSUPPORTED.md#zmaee-application-in-app-format) | ❌ | ❌ | ❌ | — | — |

### Other Formats

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Amstrad CPC / Sinclair ZX Spectrum sound rip in AY format](./UNSUPPORTED.md#amstrad-cpc--sinclair-zx-spectrum-sound-rip-in-ay-format) | ❌ | ❌ | ❌ | — | — |
| [Amstrad CPC snapshot in SNA format](./rom/amstrad.md#amstrad-cpc-snapshot-in-sna-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Apple II archive and disk image in NuFX (ShrinkIt) format](./UNSUPPORTED.md#apple-ii-archive-and-disk-image-in-nufx-shrinkit-format) | ❌ | ❌ | ❌ | — | — |
| [Arcade ROM set in FinalBurn Neo / MAME format](./rom/arcade.md#arcade-rom-set-in-finalburn-neo--mame-format) | ✅ | ✅ | ✅ | — | ✅ |
| [Atari 8-bit computer sound rip in SAP format](./UNSUPPORTED.md#atari-8-bit-computer-sound-rip-in-sap-format) | ❌ | ❌ | ❌ | — | — |
| [Atari ST HatariB GEMDOS hard disk directory in GEM format](./UNSUPPORTED.md#atari-st-hatarib-gemdos-hard-disk-directory-in-gem-format) | ❌ | ❌ | ❌ | — | — |
| [Atari ST TOS firmware image](./rom/atari.md#atari-st-tos-firmware-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Bandai WonderSwan sound rip in WSR format](./rom/bandai.md#bandai-wonderswan-sound-rip-in-wsr-format) | ✅ | ✅ | ❌ | — | ❌ |
| [BizHawk Multidisk Bundler XML](./rom/bizhawk.md#bizhawk-multidisk-bundler-xml) | ✅ | ✅ | ❌ | — | ❌ |
| [Commodore 8-bit emulator snapshot in VSF format](./UNSUPPORTED.md#commodore-8-bit-emulator-snapshot-in-vsf-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore 8-bit VICE flip list in VFL format](./UNSUPPORTED.md#commodore-8-bit-vice-flip-list-in-vfl-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore 8-bit VICE-libretro command file in CMD format](./UNSUPPORTED.md#commodore-8-bit-vice-libretro-command-file-in-cmd-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga emulator configuration in UAE format](./UNSUPPORTED.md#commodore-amiga-emulator-configuration-in-uae-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga encrypted Kickstart firmware image](./UNSUPPORTED.md#commodore-amiga-encrypted-kickstart-firmware-image) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga Kickstart firmware image](./UNSUPPORTED.md#commodore-amiga-kickstart-firmware-image) | ❌ | ❌ | ❌ | — | — |
| [Commodore Amiga unpacked WHDLoad installation](./UNSUPPORTED.md#commodore-amiga-unpacked-whdload-installation) | ❌ | ❌ | ❌ | — | — |
| [Commodore disk file archive in LyNX format](./UNSUPPORTED.md#commodore-disk-file-archive-in-lynx-format) | ❌ | ❌ | ❌ | — | — |
| [Commodore PC64 file container in P00 / S00 / U00 / R00 format](./UNSUPPORTED.md#commodore-pc64-file-container-in-p00--s00--u00--r00-format) | ❌ | ❌ | ❌ | — | — |
| [DOSBox Pure configuration overlay in DOSC format](./rom/dosbox.md#dosbox-pure-configuration-overlay-in-dosc-format) | ⚠️ | ✅ | ❌ | ⚠️ | ❌ |
| [EasyRPG game launcher descriptor](./UNSUPPORTED.md#easyrpg-game-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Galaksija memory snapshot in GAL format](./UNSUPPORTED.md#galaksija-memory-snapshot-in-gal-format) | ❌ | ❌ | ❌ | — | — |
| [GamePark GP32 firmware dump](./UNSUPPORTED.md#gamepark-gp32-firmware-dump) | ❌ | ❌ | ❌ | — | — |
| [IBM PC / MS-DOS game descriptor in Geardox GDOX format](./UNSUPPORTED.md#ibm-pc--ms-dos-game-descriptor-in-geardox-gdox-format) | ❌ | ❌ | ❌ | — | — |
| [Java ME application descriptor in JAD format](./rom/j2me.md#java-me-application-descriptor-in-jad-format) | ⚠️ | ✅ | ❌ | — | ✅ |
| [Jupiter Cantab Jupiter Ace snapshot in ACE format](./UNSUPPORTED.md#jupiter-cantab-jupiter-ace-snapshot-in-ace-format) | ❌ | ❌ | ❌ | — | — |
| [LaserDisc arcade DirkSimple launcher descriptor](./UNSUPPORTED.md#laserdisc-arcade-dirksimple-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [LaserDisc arcade game in DirkSimple format](./UNSUPPORTED.md#laserdisc-arcade-game-in-dirksimple-format) | ❌ | ❌ | ❌ | — | — |
| [LaserDisc arcade game in Singe 1 format](./UNSUPPORTED.md#laserdisc-arcade-game-in-singe-1-format) | ❌ | ❌ | ❌ | — | — |
| [LaserDisc arcade game in Singe 2 format](./UNSUPPORTED.md#laserdisc-arcade-game-in-singe-2-format) | ❌ | ❌ | ❌ | — | — |
| [LaserDisc arcade ROM and media set with Daphne framefile](./UNSUPPORTED.md#laserdisc-arcade-rom-and-media-set-with-daphne-framefile) | ❌ | ❌ | ❌ | — | — |
| [M3U Playlist](./rom/media.md#m3u-playlist) | ✅ | ✅ | ❌ | — | ✅ |
| [Mednafen Apple II configuration in MAI format](./rom/apple.md#mednafen-apple-ii-configuration-in-mai-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Microsoft Xbox 360 game archive in ZAR format](./UNSUPPORTED.md#microsoft-xbox-360-game-archive-in-zar-format) | ❌ | ❌ | ❌ | — | — |
| [MSX / Sega Master System / Game Gear sound rip in KSS format](./UNSUPPORTED.md#msx--sega-master-system--game-gear-sound-rip-in-kss-format) | ❌ | ❌ | ❌ | — | — |
| [Multi-platform sound rip in VGM format](./UNSUPPORTED.md#multi-platform-sound-rip-in-vgm-format) | ❌ | ❌ | ❌ | — | — |
| [Namco System 246 / 256 arcade game descriptor in ACGAME format](./UNSUPPORTED.md#namco-system-246--256-arcade-game-descriptor-in-acgame-format) | ❌ | ❌ | ❌ | — | — |
| [NEC PC Engine sound rip in HES format](./rom/nec.md#nec-pc-engine-sound-rip-in-hes-format) | ✅ | ✅ | ❌ | — | ❌ |
| [NEC PC-9800 / PC-9801 NP2kai launcher descriptor](./UNSUPPORTED.md#nec-pc-9800--pc-9801-np2kai-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [NES / Famicom sound rip in NSF format](./rom/nintendo.md#nes--famicom-sound-rip-in-nsf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [NES / Famicom sound rip in NSFe format](./rom/nintendo.md#nes--famicom-sound-rip-in-nsfe-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo Game Boy Advance sound rip in GSF format](./rom/nintendo.md#nintendo-game-boy-advance-sound-rip-in-gsf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo Game Boy sound rip in GBS format](./rom/nintendo.md#nintendo-game-boy-sound-rip-in-gbs-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo Satellaview memory pack dump with SWC copier header](./rom/nintendo.md#nintendo-satellaview-memory-pack-dump-with-swc-copier-header) | ✅ | ✅ | ❌ | — | ❌ |
| [Nintendo Satellaview raw memory pack dump](./rom/nintendo.md#nintendo-satellaview-raw-memory-pack-dump) | ✅ | ✅ | ✅ | — | ❌ |
| [Nintendo Wii U game archive in WUA format](./UNSUPPORTED.md#nintendo-wii-u-game-archive-in-wua-format) | ❌ | ❌ | ❌ | — | — |
| [Nintendo Wii U title in Loadiine format](./UNSUPPORTED.md#nintendo-wii-u-title-in-loadiine-format) | ❌ | ❌ | ❌ | — | — |
| [RPG Maker 2000 / 2003 game database in LDB format](./UNSUPPORTED.md#rpg-maker-2000--2003-game-database-in-ldb-format) | ❌ | ❌ | ❌ | — | — |
| [RPG Maker XP / VX / VX Ace project descriptor](./UNSUPPORTED.md#rpg-maker-xp--vx--vx-ace-project-descriptor) | ❌ | ❌ | ❌ | — | — |
| [RVVM virtual machine configuration](./UNSUPPORTED.md#rvvm-virtual-machine-configuration) | ❌ | ❌ | ❌ | — | — |
| [ScummVM game launcher descriptor](./UNSUPPORTED.md#scummvm-game-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Sega CD / Mega CD boot firmware image](./rom/sega.md#sega-cd--mega-cd-boot-firmware-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Sega Dreamcast VMU BIOS ROM dump](./UNSUPPORTED.md#sega-dreamcast-vmu-bios-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Sega Dreamcast VMU file descriptor in VMI format](./UNSUPPORTED.md#sega-dreamcast-vmu-file-descriptor-in-vmi-format) | ❌ | ❌ | ❌ | — | — |
| [Sega Dreamcast VMU flash image](./UNSUPPORTED.md#sega-dreamcast-vmu-flash-image) | ❌ | ❌ | ❌ | — | — |
| [Sega Genesis / Mega Drive sound rip in GYM format](./UNSUPPORTED.md#sega-genesis--mega-drive-sound-rip-in-gym-format) | ❌ | ❌ | ❌ | — | — |
| [Sega Lindbergh extracted arcade game dump](./UNSUPPORTED.md#sega-lindbergh-extracted-arcade-game-dump) | ❌ | ❌ | ❌ | — | — |
| [Sega Lindbergh Linux Loader launcher descriptor](./UNSUPPORTED.md#sega-lindbergh-linux-loader-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Sega Saturn sound rip in SSF format](./rom/sega.md#sega-saturn-sound-rip-in-ssf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sega TMSS boot firmware image](./rom/sega.md#sega-tmss-boot-firmware-image) | ✅ | ✅ | ❌ | — | ❌ |
| [Sharp X1 X Millennium launcher descriptor](./UNSUPPORTED.md#sharp-x1-x-millennium-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Sharp X68000 PX68k launcher descriptor](./UNSUPPORTED.md#sharp-x68000-px68k-launcher-descriptor) | ❌ | ❌ | ❌ | — | — |
| [Sinclair ZX Spectrum input recording in RZX format](./UNSUPPORTED.md#sinclair-zx-spectrum-input-recording-in-rzx-format) | ❌ | ❌ | ❌ | — | — |
| [Sinclair ZX Spectrum multi-load snapshot in SLT format](./rom/sinclair.md#sinclair-zx-spectrum-multi-load-snapshot-in-slt-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum screen dump in SCR format](./rom/sinclair.md#sinclair-zx-spectrum-screen-dump-in-scr-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in SNA format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-sna-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in SNP format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-snp-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in SP format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-sp-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in SZX format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-szx-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in Z80 format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-z80-format) | ⚠️ | ✅ | ❌ | — | ❌ |
| [Sinclair ZX Spectrum snapshot in ZXS format](./rom/sinclair.md#sinclair-zx-spectrum-snapshot-in-zxs-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation 3 disc dump in JB folder format](./UNSUPPORTED.md#sony-playstation-3-disc-dump-in-jb-folder-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation 3 installed title directory](./UNSUPPORTED.md#sony-playstation-3-installed-title-directory) | ❌ | ❌ | ❌ | — | — |
| [Sony PlayStation sound rip in PSF format](./rom/sony.md#sony-playstation-sound-rip-in-psf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Sony PlayStation Vita game dump in NoNpDrm format](./UNSUPPORTED.md#sony-playstation-vita-game-dump-in-nonpdrm-format) | ❌ | ❌ | ❌ | — | — |
| [Sony PocketStation kernel ROM dump](./UNSUPPORTED.md#sony-pocketstation-kernel-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Sony PocketStation memory card image](./UNSUPPORTED.md#sony-pocketstation-memory-card-image) | ❌ | ❌ | ❌ | — | — |
| [Sony PocketStation memory card image in DexDrive GME format](./UNSUPPORTED.md#sony-pocketstation-memory-card-image-in-dexdrive-gme-format) | ❌ | ❌ | ❌ | — | — |
| [SquirrelJME class library container in SQC format](./UNSUPPORTED.md#squirreljme-class-library-container-in-sqc-format) | ❌ | ❌ | ❌ | — | — |
| [Super NES sound rip in SNSF format](./rom/nintendo.md#super-nes-sound-rip-in-snsf-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Super NES sound rip in SPC format](./rom/nintendo.md#super-nes-sound-rip-in-spc-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Super Nintendo Entertainment System / Super Famicom cartridge in BML game folder format](./rom/nintendo.md#super-nintendo-entertainment-system--super-famicom-cartridge-in-bml-game-folder-format) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [TI-83 / TI-83 Plus system ROM dump](./UNSUPPORTED.md#ti-83--ti-83-plus-system-rom-dump) | ❌ | ❌ | ❌ | — | — |
| [Zeebo extracted BREW application](./UNSUPPORTED.md#zeebo-extracted-brew-application) | ❌ | ❌ | ❌ | — | — |

### Fallback Formats

FRIT uses these formats to match unrecognized ROMs and provide as much functionality as it can for them.

| Format | Detect | Read | Write | Filesystem Access | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|:---:|
| [Generic BIN/CUE disc images](./rom/fallback.md#generic-bincue-disc-images) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Generic cdrdao TOC disc images](./rom/fallback.md#generic-cdrdao-toc-disc-images) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Generic CHD images](./rom/fallback.md#generic-chd-images) | ⚠️ | ⚠️ | ⚠️ | ⚠️ | ✅ |
| [Generic CloneCD disc images](./rom/fallback.md#generic-clonecd-disc-images) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Generic COFF executables](./rom/fallback.md#generic-coff-executables) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic CSW cassette images](./rom/fallback.md#generic-csw-cassette-images) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic D88 floppy disk images](./rom/fallback.md#generic-d88-floppy-disk-images) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Generic DSK floppy disk images](./rom/fallback.md#generic-dsk-floppy-disk-images) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Generic ELF executables](./rom/fallback.md#generic-elf-executables) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic extended DSK floppy disk images](./rom/fallback.md#generic-extended-dsk-floppy-disk-images) | ✅ | ✅ | ❌ | ⚠️ | ❌ |
| [Generic HxC MFM floppy disk images](./rom/fallback.md#generic-hxc-mfm-floppy-disk-images) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic ISO 9660 filesystem images](./rom/fallback.md#generic-iso-9660-filesystem-images) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Generic ISZ disc images](./rom/fallback.md#generic-isz-disc-images) | ⚠️ | ⚠️ | ❌ | ⚠️ | ❌ |
| [Generic MDS/MDF disc images](./rom/fallback.md#generic-mdsmdf-disc-images) | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| [Generic Nero NRG disc images](./rom/fallback.md#generic-nero-nrg-disc-images) | ✅ | ✅ | ❌ | ✅ | ❌ |
| [Generic Portable Sound Format](./rom/fallback.md#generic-portable-sound-format) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic TeleDisk (TD0) floppy disk images](./rom/fallback.md#generic-teledisk-td0-floppy-disk-images) | ✅ | ⚠️ | ❌ | — | ❌ |
| [Generic TZX tape dumps](./rom/fallback.md#generic-tzx-tape-dumps) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic UDF filesystem images](./rom/fallback.md#generic-udf-filesystem-images) | ✅ | ✅ | ✅ | ✅ | ✅ |
| [Generic VOC audio files](./rom/fallback.md#generic-voc-audio-files) | ✅ | ✅ | ❌ | — | ❌ |
| [Generic WAV audio files](./rom/fallback.md#generic-wav-audio-files) | ⚠️ | ⚠️ | ❌ | — | ❌ |
| [Unrecognized file](./rom/fallback.md#unrecognized-file) | ⚠️ | ✅ | ❌ | — | ❌ |

## Filesystem Formats

FRIT exposes recognized top-level filesystems as `fs0`, `fs1`, and so on in ROM order. These parts alias existing
filesystem parts. Nested filesystems receive no separate parts. The [ROM filesystem commands](../user/rom-fs.md)
list entries, report metadata, and read file contents.

Detect and Read apply to the filesystem once the ROM reader has supplied its data. A 🔒 rating applies only when
the filesystem requires additional keys of its own. The timestamps column indicates whether FRIT reports any
timestamps from filesystem metadata. A filesystem is marked verified when at least one of those ROM formats is verified.

| Format | Detect | Read | Timestamps from Filesystem Metadata | Verified Against Real Dumps |
|:--- |:---:|:---:|:---:|:---:|
| [3DO Opera](./filesystem.md#3do-opera) | ✅ | ✅ | ❌ | ✅ |
| [Apple DOS 3.2](./filesystem.md#apple-dos-32) | ✅ | ✅ | ❌ | ✅ |
| [Apple DOS 3.3](./filesystem.md#apple-dos-33) | ✅ | ✅ | ❌ | ❌ |
| [Apple ProDOS](./filesystem.md#apple-prodos) | ✅ | ⚠️ | ✅ | ❌ |
| [Commodore DOS](./filesystem.md#commodore-dos) | ✅ | ✅ | ❌ | ❌ |
| [CP/M](./filesystem.md#cpm) | ⚠️ | ⚠️ | ✅ | ❌ |
| [DOSBox Pure ZIP contents](./filesystem.md#dosbox-pure-zip-contents) | ✅ | ⚠️ | ✅ | ❌ |
| [FAT12 and FAT16](./filesystem.md#fat12-and-fat16) | ⚠️ | ⚠️ | ✅ | ❌ |
| [ISO 9660](./filesystem.md#iso-9660) | ✅ | ⚠️ | ✅ | ✅ |
| [ISO 13490](./filesystem.md#iso-13490) | ✅ | ⚠️ | ✅ | ✅ |
| [MSX cassette files](./filesystem.md#msx-cassette-files) | ✅ | ✅ | ❌ | ❌ |
| [Microsoft Xbox XDVDFS](./filesystem.md#microsoft-xbox-xdvdfs) | ⚠️ | ⚠️ | ✅ | ❌ |
| [N88-BASIC (FAT8)](./filesystem.md#n88-basic-fat8) | ⚠️ | ⚠️ | ❌ | ❌ |
| [Nintendo 3DS ExeFS](./filesystem.md#nintendo-3ds-exefs) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo 3DS RomFS](./filesystem.md#nintendo-3ds-romfs) | ⚠️ | ⚠️ | ❌ | ✅ |
| [Nintendo DS NitroARC (NARC)](./filesystem.md#nintendo-ds-nitroarc-narc) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo DS NitroROM](./filesystem.md#nintendo-ds-nitrorom) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo Famicom Disk System](./filesystem.md#nintendo-famicom-disk-system) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo GameCube FST](./filesystem.md#nintendo-gamecube-fst) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo MultiFileSystem (MFS)](./filesystem.md#nintendo-multifilesystem-mfs) | ✅ | ⚠️ | ✅ | ❌ |
| [Nintendo Wii/DS WAD and TAD title contents](./filesystem.md#nintendo-wiids-wad-and-tad-title-contents) | ✅ | ✅ | ❌ | ✅ |
| [Nintendo Wii FST](./filesystem.md#nintendo-wii-fst) | ✅ | ✅ | ❌ | ✅ |
| [Philips CD-RTOS](./filesystem.md#philips-cd-rtos) | ✅ | ⚠️ | ✅ | ❌ |
| [UDF](./filesystem.md#udf) | ⚠️ | ⚠️ | ✅ | ✅ |

## Container Formats

File extensions are matched without regard to case. Some container formats are provided by more than one
implementation, each with its own format ID; the implementation that is used depends on which optional packages are
installed. Self-extracting archives have formats of their own, which are read-only and only match executables that
an archive is found in.

FRIT writes archives as single files. The container table’s `Write` column applies to single-volume output.
Multi-volume and multi-part archives are supported for detection and reading where indicated.

`frit container format detect` reports the container formats a file is detected as, and `frit container info` describes
a container. Commands that detect containers accept `--exclude-container-formats`, which takes a comma-separated list of
container format IDs or aliases that are never used. A file in an excluded format is handled as a plain file, and a path
to a file inside an archive in an excluded format is handled as a path inside a regular file, which does not exist.

Details of each format, including file extensions and limitations, can be found by following the link for that format in
the table below. Each supported format is documented in [`container/`](./container/), in a file named after the plugin
providing it.

| Format | Detect | Read | Write |
|:--- |:---:|:---:|:---:|
| [7-Zip (including multi-volume)](./container/seven_zip.md#7-zip) | ✅ | ⚠️ | ⚠️ |
| [ARJ (including multi-volume)](./container/arj.md#arj) | ✅ | ⚠️ | ❌ |
| [Bzip2](./container/bzip2.md#bzip2) | ✅ | ✅ | ✅ |
| [GZip](./container/gzip.md#gzip) | ✅ | ✅ | ✅ |
| [InstallShield 3 Z archive](./UNSUPPORTED.md#installshield-3-z-archive) | ❌ | ❌ | ❌ |
| [LHA / LZH, LArc, and PMarc](./container/lha.md#lha--lzh-larc-and-pmarc) | ✅ | ⚠️ | ❌ |
| [Microsoft CAB (including multi-volume)](./container/cab.md#microsoft-cab) | ✅ | ✴️ | ❌ |
| [RAR (rarfile, including multi-volume)](./container/rar.md#rar-rarfile) | ✅ | ⚠️ | ❌ |
| [RAR (rars, including multi-volume)](./container/rar.md#rar-rars) | ⚠️ | ⚠️ | ❌ |
| [Self-extracting 7-Zip](./container/seven_zip.md#self-extracting-7-zip) | ⚠️ | ⚠️ | ❌ |
| [Self-extracting ARJ](./container/arj.md#self-extracting-arj) | ✴️ | ⚠️ | ❌ |
| [Self-extracting LHA / LZH, LArc, and PMarc](./container/lha.md#self-extracting-lha--lzh-larc-and-pmarc) | ✴️ | ⚠️ | ❌ |
| [Self-extracting Microsoft CAB](./container/cab.md#self-extracting-microsoft-cab) | ✴️ | ✴️ | ❌ |
| [Self-extracting RAR (rarfile)](./container/rar.md#self-extracting-rar-rarfile) | ⚠️ | ⚠️ | ❌ |
| [Self-extracting RAR (rars)](./container/rar.md#self-extracting-rar-rars) | ⚠️ | ⚠️ | ❌ |
| [Self-extracting ZIP / ZIP64](./container/zip.md#self-extracting-zip--zip64) | ⚠️ | ⚠️ | ❌ |
| [TAR](./container/tar.md#tar) | ✅ | ✅ | ❌ |
| [XAR](./container/xar.md#xar) | ✅ | ⚠️ | ❌ |
| [XZ / LZMA](./container/xz.md#xz--lzma) | ✅ | ✅ | ⚠️ |
| [ZIP / ZIP64 (including multi-volume)](./container/zip.md#zip--zip64) | ✅ | ⚠️ | ✴️ |
| [Zstd](./container/zstd.md#zstd) | ✅ | ✅ | ✅ |

## Patch Formats

File extensions are matched without regard to case.

Details of each format, including file extensions, generation flags, and limitations, can be found by following the link
for that format in the table below. Each supported format is documented in [`patch/`](./patch/), in a file named after
the plugin providing it, and formats that are not supported are documented in
[UNSUPPORTED.md](./UNSUPPORTED.md#patch-formats).

| Format | Detect | Read | Write |
|:--- |:---:|:---:|:---:|
| [APS (GBA)](./patch/aps.md#aps-gba) | ✅ | ✅ | ✅ |
| [APS (N64)](./patch/aps.md#aps-n64) | ✅ | ✅ | ✅ |
| [BPS](./patch/bps.md#bps) | ✅ | ✅ | ✅ |
| [BSDiff](./patch/bsdiff.md#bsdiff) | ✅ | ✅ | ❌ |
| [IPS / IPS32](./patch/ips.md#ips--ips32) | ✅ | ✅ | ✅ |
| [Paper Mario Star Rod patch](./patch/pmsr.md#paper-mario-star-rod-patch) | ✅ | ❌ | ❌ |
| [PPF 1.0](./patch/ppf.md#ppf-10) | ✅ | ✅ | ❌ |
| [PPF 2.0](./patch/ppf.md#ppf-20) | ✅ | ✅ | ❌ |
| [PPF 3.0](./patch/ppf.md#ppf-30) | ✅ | ✅ | ✅ |
| [RUP / NINJA 2.0](./patch/rup.md#rup--ninja-20) | ✅ | ✅ | ❌ |
| [SSP](./UNSUPPORTED.md#ssp) | ❌ | ❌ | ❌ |
| [UPS](./patch/ups.md#ups) | ✅ | ✅ | ✅ |
| [VCDIFF / xdelta3](./patch/vcdiff.md#vcdiff--xdelta3) | ✅ | ✅ | ✅ |
| [xdelta 1](./patch/xdelta1.md#xdelta-1) | ✅ | ⚠️ | ❌ |

### General patch behavior

Generation flags are set with `--flag NAME[=VALUE]` for `frit patch create` and `frit patch convert`, and are listed by
`frit patch format info FORMAT`.

Loaded patches use a temporary copy of the patch data. Default resource limits allow 1 GiB each of patch and decoded
payload, 8 GiB of output, 64 MiB of normalization input, one million records/container chunks, and 1 MiB per metadata
field, and can be changed with the [`limits.patch`](../user/CONFIG.md#limits) configuration options. Patches or sources
exceeding an applicable limit are rejected before unbounded allocation or output.

## DAT Formats

DAT formats are file formats holding databases of known ROMs that ROMs can be matched against. They are handled by
`frit.core.dat`. Managed databases provided by database plugins are documented separately in the
[database catalog](../databases/README.md).
Details of each format, including how it is identified and the data that is parsed from it, can be found by following
the link for that format in the table below. Each supported format is
documented in [`dat/`](./dat/), in a file named after the plugin providing it. Formats marked as internal are written
and read by FRIT itself, and are not intended to be created by other tools.

| Format | Detect | Read | Write |
|:--- |:---:|:---:|:---:|
| [ares BML per-ROM game manifest](./dat/ares_bml.md#ares-bml-per-rom-game-manifest) | ✅ | ✅ | ❌ |
| [ares BML whole-ROM game manifest](./dat/ares_bml.md#ares-bml-whole-rom-game-manifest) | ✅ | ✅ | ❌ |
| [BizHawk game database](./dat/bizhawk_gamedb.md#bizhawk-game-database) | ✅ | ✅ | ❌ |
| [ClrMamePro DAT file](./dat/clrmamepro.md#clrmamepro-dat-file) | ✅ | ✅ | ✅ |
| [DOSCenter DAT file](./dat/doscenter.md#doscenter-dat-file) | ⚠️ | ⚠️ | ❌ |
| [FRIT DAT cache (internal)](./dat/frit_cache.md#frit-dat-cache) | ✅ | ✅ | ✅ |
| [FRIT FDAT](./dat/fdat.md#frit-fdat) | ✅ | ✅ | ✅ |
| [FRIT RetroAchievements snapshot (internal)](./dat/ra_json.md#retroachievements-snapshot) | ✅ | ✅ | ✅ |
| [Hardware Target Game Database and EverDrive SMDB](./dat/smdb.md#hardware-target-game-database-and-everdrive-smdb) | ✅ | ✅ | ❌ |
| [libretro RDB database](./dat/libretro_rdb.md#libretro-rdb-database) | ✅ | ✅ | ❌ |
| [Logiqx XML DAT file](./dat/logiqx.md#logiqx-xml-dat-file) | ✅ | ✅ | ✅ |
| [MAME XML machine list](./dat/mame_listxml.md#mame-xml-machine-list) | ✅ | ✅ | ❌ |
| [openMSX XML software database](./dat/openmsx.md#openmsx-xml-software-database) | ✅ | ✅ | ❌ |

## Filename Parsing Formats

Filename parsing formats extract metadata from ROM names without inspecting file contents. They are provided by
`frit.core.file.naming` and populate the `filename` information reported for a ROM, which holds a separate result for
each naming format the name matches, including its naming format ID in `filename_format`. Parsing uses the ROM path's
final component with its last extension removed. A name that matches no enabled parser has an empty list of results.

Details of each format, including recognized fields and limitations, can be found by following its link in the table
below. Each format is documented in [`naming/`](./naming/), in a file named after the plugin providing it. Naming
conventions can overlap, in which case every matching convention is reported; the order of the results and priority
configuration are described in [Format priorities](../user/CONFIG.md#format-priorities).

| Format | Supported |
|:--- |:---:|
| [No-Intro naming convention](./naming/nointro.md#no-intro-naming-convention) | ✅ |
| [Redump naming convention](./naming/redump.md#redump-naming-convention) | ✅ |
| [TOSEC naming convention](./naming/tosec.md#tosec-naming-convention) | ✅ |
