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

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.st`

## Bandai Playdia disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## Bandai Playdia disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

## Bandai Playdia disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`
