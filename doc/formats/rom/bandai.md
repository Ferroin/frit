# Bandai ROM Formats

## Bandai WonderSwan cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ws`
- **Format ID**: `bandai-wonderswan`

Header detection requires the last 16 bytes of the ROM to start with a far jump instruction, and requires the bits of the header that
the console itself requires to be zero to be zero. ROMs must be an exact multiple of 64 kiB between 64 kiB and 64 MiB in size. Filename
structure and all internal header fields are parsed.

WonderSwan and WonderSwan Color ROMs share one structure, and commercial WonderSwan Color cartridges exist whose header does not indicate
support for it. Files with a `.ws` or `.wsc` extension are therefore told apart by that extension alone, and other files by the color
support flag in the header.

## Bandai WonderSwan Color cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.wsc`
- **Format ID**: `bandai-wonderswan-color`

Detected, limited, and parsed in the same way as [WonderSwan cartridge dumps](#bandai-wonderswan-cartridge-dump).

## Bandai Sufami Turbo cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal cartridge signature and header location
- **File Extensions**: `.st`, `.sfc`, `.smc`, `.fig`, `.swc`
- **Format ID**: `bandai-sufami-turbo`
- **Format Aliases**: `sufami-turbo`

The compound format detects raw mini-cartridge dumps (`bandai-sufami-turbo-raw`, alias `sufami-turbo-raw`) and dumps preceded by a
512-byte copier header (`bandai-sufami-turbo-copier`, alias `sufami-turbo-copier`). Cartridge data must be a multiple of 128 KiB between
128 KiB and 1 MiB; copier dumps add exactly 512 bytes. Copier data is retained as opaque metadata and need not have a particular signature.

Detection requires the 14-byte `BANDAI SFC-ADX` signature at cartridge offset zero and excludes the `SFC-ADX BACKUP` BIOS identifier at
cartridge offset 0x10. The internal header must occur at file offset zero for raw dumps or 0x200 for copier dumps. The signature also
enables detection with other file extensions. BIOS dumps and combined BIOS/game images are not supported by these cartridge formats.

Filename structure and the 64-byte cartridge header are parsed: Shift-JIS title, entry point and five interrupt vectors, little-endian
24-bit game/series ID, series index, numeric speed and feature bytes, ROM size in 128 KiB units, and SRAM size in 2 KiB units. A declared
ROM size that differs from the payload size produces a size mismatch match and invalid ROM size metadata, without preventing parsing.
Reserved bytes are retained without validation. No SNES cartridge header or checksum is required.

Conversion from the copier format to raw strips exactly the 512-byte prefix. RetroAchievements uses the existing SNES hash, which
omits a copier header; the libretro CRC covers the complete file, including a copier header when present.

Header layout and memory limits follow the [no$sns hardware reference](https://problemkaputt.de/fullsnes.htm#snescartsufamiturboromramheaders).

## Bandai Playdia disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## Bandai Playdia disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`
