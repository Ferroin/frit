# Atari ROM formats

## Atari VCS/2600 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a26`, `.bin`
- **Format ID**: `atari-2600`

Heuristics detect unbanked 2 KiB and 4 KiB dumps, and F8, E0, FA, F6, E7, F4, EF, and 3F bank switching (including SuperChip). ROMs must be
between 1 kiB and 64 kiB in size. Only filename structure is parsed.

## Atari 5200 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic
- **File Extensions**: `.a52`, `.bin`
- **Format ID**: `atari-5200`

Heuristics detect 4, 8, 16, and 32 KiB dumps without bank switching. ROMs must be between 1 kiB and 1 MiB in size. Only filename structure is parsed.

## Atari 7800 raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-raw`

Heuristics detect dumps of up to 48 KiB without bank switching, and larger dumps with a fixed last bank. ROMs must be between 4 kiB and 1
MiB in size. Only filename structure is parsed.

## Atari 7800 cartridge dumps with A78 emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: A78 header structure
- **File Extensions**: `.a78`, `.bin`
- **Format ID**: `atari-7800-a78`

Version 1, 3, and 4 headers are supported. Header magic numbers must be present, and the header version must match a supported version. ROMs
must be between 4 kiB and 1 MiB in size. Filename structure and all A78 header fields are are parsed.

## Atari Lynx raw cartridge dumps

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.lyx`
- **Format ID**: `atari-lynx-lyx`

Heuristics detect 64, 128, 256, and 512 KiB dumps that appear to start with an encrypted boot loader. ROMs must be no more than 2 MiB in
size. Only filename structure is parsed.

## Atari Lynx cartridge dumps with LYNX emulator header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: LYNX header
- **File Extensions**: `.lnx`
- **Format ID**: `atari-lynx-lnx`

Header magic number must be present. ROMs must be between 65 bytes and 2 MiB + 64 bytes in size. File structure and all LYNX header fields
are parsed.

## Atari Jaguar cartridge dumps in J64 format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.j64`, `.jag`

## Atari Jaguar ROM image in Alpine Board format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.rom`

## Atari Jaguar executable in Jaguar Server format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.jag`

## Atari Jaguar executable in DRI/Alcyon format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.abs`

## Atari Jaguar executable in raw format

- **Supported**: No
- **Support Planned**: No
- **File Extensions**: `.bin`

## Atari Jaguar CD disc image in BIN/CUE format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.cue`

## Atari Jaguar CD disc image in CHD format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.chd`

## Atari Jaguar CD disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`
