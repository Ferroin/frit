# SNK ROM Formats

## SNK Neo Geo AES cartridge dump in NeoSD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: NeoSD header
- **File Extensions**: `.neo`
- **Format ID**: `snk-neo-geo-aes-neosd`

Requires the `NEO` signature and version 1 in a complete 4 KiB header, followed by a nonempty payload. The combined P, S, M, V1, V2, and C
region sizes must equal the payload size. Parses those sizes, year, numeric genre, screenshot index, NGH number, title, and manufacturer.
Reserved header bytes are unconstrained. Region contents are not validated, and the format does not distinguish AES from MVS cartridges.

## SNK Neo Geo CD disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## SNK Neo Geo CD disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

## SNK Neo Geo Pocket cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ngp`
- **Format ID**: `snk-neo-geo-pocket`

Header detection requires one of the two license texts that commercial cartridges use at the start of the ROM. ROMs must be no more than
4 MiB in size. Filename structure and all internal header fields are parsed, and the entry point is validated to be within the ROM.

Neo Geo Pocket and Neo Geo Pocket Color ROMs share one structure, and dumps of Neo Geo Pocket Color cartridges exist whose header does not
indicate that console. Files with a `.ngp` or `.ngc` extension are therefore told apart by that extension alone, and other files by the
system byte in the header.

## SNK Neo Geo Pocket Color cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.ngc`
- **Format ID**: `snk-neo-geo-pocket-color`

Detected, limited, and parsed in the same way as [Neo Geo Pocket cartridge dumps](#snk-neo-geo-pocket-cartridge-dump).
