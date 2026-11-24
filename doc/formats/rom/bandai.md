# Bandai ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

## `bandai_sufami_turbo` plugin

### Bandai Sufami Turbo raw cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal cartridge signature and header location
- **File Extensions**: `.st`, `.sfc`, `.smc`, `.fig`, `.swc`
- **Format ID**: `bandai-sufami-turbo-raw`
- **Converts From**: `bandai-sufami-turbo-copier`

Cartridge data must be a multiple of 128 KiB between 128 KiB and 1 MiB. Detection requires the 14-byte `BANDAI SFC-ADX`
signature at file offset zero and excludes the `SFC-ADX BACKUP` BIOS identifier at offset 0x10. The signature also
enables detection with other file extensions. BIOS dumps and combined BIOS/game images are not supported. No SNES
cartridge header or checksum is required.

Filename structure and the 64-byte cartridge header are parsed: Shift-JIS title, entry point and interrupt vectors,
game/series ID, series index, speed and feature bytes, ROM size, and SRAM size. A declared ROM size that differs from
the payload size is reported as invalid without preventing parsing. Reserved bytes are retained without validation.

### Bandai Sufami Turbo cartridge dump with copier header

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Internal cartridge signature and header location
- **File Extensions**: `.st`, `.sfc`, `.smc`, `.fig`, `.swc`
- **Format ID**: `bandai-sufami-turbo-copier`
- **Converts From**: None

Detected, limited, and parsed as [raw cartridge dumps](#bandai-sufami-turbo-raw-cartridge-dump), with a 512-byte copier
header added to all sizes and offsets. Copier data is retained as opaque metadata and need not have a particular
signature.

## `bandai_wonderswan` plugin

### Bandai WonderSwan cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ws`
- **Format ID**: `bandai-wonderswan`
- **Converts From**: None

Header detection requires the last 16 bytes of the ROM to start with a far jump instruction, and requires the bits of
the header that the console itself requires to be zero to be zero. ROMs must be an exact multiple of 64 kiB between 64
kiB and 64 MiB in size. Filename structure and all internal header fields are parsed.

WonderSwan and WonderSwan Color ROMs share one structure, and commercial WonderSwan Color cartridges exist whose header
does not indicate support for it. Files with a `.ws` or `.wsc` extension are therefore told apart by that extension
alone, and other files by the color support flag in the header.

### Bandai WonderSwan Color cartridge dump

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.wsc`
- **Format ID**: `bandai-wonderswan-color`
- **Converts From**: None

Detected, limited, and parsed in the same way as [WonderSwan cartridge dumps](#bandai-wonderswan-cartridge-dump).

### Bandai WonderSwan sound rip in WSR format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Verified Against Real Dumps**: No
- **Detection**: Footer signature
- **File Extensions**: `.wsr`
- **Format ID**: `bandai-wonderswan-wsr`
- **Converts From**: None

The last 32 bytes start with the WSR footer signature. FRIT reports the initial track and program size.

[Mednafen WonderSwan reader](https://github.com/libretro-mirrors/mednafen-git/blob/master/src/wswan/main.cpp).
