# SEGA ROM Formats

## Sega 32X cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.32x`
- **Format ID**: `sega-32x`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at least 1 kiB in
size. Filename structure and most header fields that look correct are parsed.

## Sega CD / Mega CD disc images in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc structure
- **File Extensions**: `.cue`
- **Format ID**: `sega-mega-cd-cue`

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with `SEGADATADISC`, are
not bootable and are not detected. Filename structure, as well as basic system ID and disc ID structure, is parsed.

## Sega CD / Mega CD disc images in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-mega-cd-chd`

Detection requires that track 1 is a Mode 1 data track that starts with `SEGADISCSYSTEM`. Data discs, which start with `SEGADATADISC`, are
not bootable and are not detected. Filename structure, as well as basic system ID and disc ID structure, is parsed.

## Sega CD / Mega CD disc images in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sega-mega-cd-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode 1 data
track. Detection requires that it starts with `SEGADISCSYSTEM`. The same fields as for BIN/CUE images are parsed. RetroArch only identifies
ISO images by serial number, which it does not find in ISO images of Mega CD discs, so the libretro ID is reported as unsupported. A majority
of commercial Sega CD / Mega CD game discs utilized additional tracks, and this format cannot represent those discs accurately.

## Sega CD / Mega CD boot firmware image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-mcd-boot`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be exactly 128 kiB in
size. Filename structure and most header fields that look correct are parsed.

## Sega Dreamcast disc image in GDI format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.gdi`
- **Format ID**: `sega-dreamcast-gdi`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000), starting with a
bootstrap including a system ID starting with `SEGA SEGAKATANA`. Filename structure and the fields in the system ID are parsed. MIL-CD
images are not GD-ROM images, and are not supported.

## Sega Dreamcast disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sega-dreamcast-cue`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000), starting with a
bootstrap including a system ID starting with `SEGA SEGAKATANA`. The CUE sheet must mark the start of the high-density area with a remark of
`REM HIGH-DENSITY AREA`, as Redump and chdman do. Filename structure and the fields in the system ID are parsed. MIL-CD images are not
GD-ROM images, and are not supported.

## Sega Dreamcast disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-dreamcast-chd`

Disc structure detection requires that track 3 is a Mode 1 data track at the start of the high-density area (LBA 45000), starting with a
bootstrap including a system ID starting with `SEGA SEGAKATANA`. The CHD file must hold a GD-ROM, as created by `chdman createcd` from a GDI
or Redump CUE image. Filename structure and the fields in the system ID are parsed. MIL-CD images are not GD-ROM images, and are not
supported.

## Sega Game Gear cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal header
- **File Extensions**: `.gg`, `.rom`, `.bin`
- **Format ID**: `sega-game-gear`

Internal header detection requires the header area to start with `TMR SEGA`. Supplementary SDSC and Codemasters headers are also supported. ROMs
must be between 8 kiB and 8 MiB in size. Filename structure and all seemingly valid header fields are parsed.

## Sega Genesis / Mega Drive cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- **Format ID**: `sega-mega-drive`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at least 1 kiB in
size. Filename structure and most header fields that look correct are parsed.

## Sega Master System / Mark III raw cartridge dump with internal header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Internal ROM header
- **File Extensions**: `.sms`, `.bms`, `.rom`, `.bin`
- **Format ID**: `sega-master-system-modern`

Internal header detection requires the header area to start with `TMR SEGA`. Supplementary SDSC and Codemasters headers are also supported. ROMs
must be between 8 kiB and 8 MiB in size. Filename structure and all seemingly valid header fields are parsed. This format almost exclusively
covers ‘export’ games. Japanese Master System and Mark III games almost exclusively lacked the internal header, and are instead covered
by the `sega-master-system-legacy` format. Many commercial releases have bad data in multiple header fields.

## Sega Master System / Mark III raw cartridge dump without internal header

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sms`, `.bms`, `.rom`, `.bin`
- **Format ID**: `sega-master-system-legacy`

Heuristic detection requires that the reset address has a plausible opcode present, that the VDP is accessed, and that it does shows traits
common to Master System code. ROMs must be between 8 kiB and 8 MiB in size. Only filename structure is parsed. This format covers both Japanese
Master System / Mark III dumps that lack the internal header, and Master System BIOS images with embedded games.

## Sega Pico cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.md`, `.mdx`, `.smd`, `.sg`, `.gen`, `.68k`
- **Format ID**: `sega-pico`

Sega Pico ROMs use the same internal header as Genesis / Mega Drive ROMs, and are matched only when the system type field in the header
identifies a Pico ROM. ROMs must be at least 1 kiB in size. Filename structure and most header fields that look correct are parsed.

## Sega Saturn disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sega-saturn-cue`

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID starting with
`SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

## Sega Saturn disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sega-saturn-chd`

Disc structure detection requires that track 1 is a Mode 1 data track starting with an IPL block including a system ID starting with
`SEGA SEGASATURN`. Filename structure and most of the fields in the system ID are parsed.

## Sega Saturn disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sega-saturn-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode 1 data
track. Detection requires that it starts with an IPL block including a system ID starting with `SEGA SEGASATURN`. The same fields as for
BIN/CUE images are parsed. RetroArch only identifies ISO images by serial number, which it does not find in ISO images of Saturn discs, so
the libretro ID is reported as unsupported. A majority of commercial Sega Saturn game discs utilized multiple tracks, and this format cannot
represent those discs accurately.

## Sega SG-1000 / SC-3000 raw cartridge dump

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Heuristic
- **File Extensions**: `.sg`, `.sgd`, `.bin`
- **Format ID**: `sega-sg-1000`

Heuristic detection requires that the reset address has a plausible opcode present, that the VDP is accessed, and that it does not show any
traits common to Master System code. ROMs must be between 8 kiB and 512 kiB in size. Only filename structure is parsed.

## Sega Tera Drive cartridge dump, 68k side

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.68k`
- **Format ID**: `sega-tera-drive-m68k`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at least 1 kiB in
size. Filename structure and most header fields that look correct are parsed.

## Sega Tera Drive cartridge dump, x86 side

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-tera-drive-x86`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be at least 1 kiB in
size. Filename structure and most header fields that look correct are parsed.

## Sega TMSS boot firmware image

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Internal ROM header
- **File Extensions**: `.bin`
- **Format ID**: `sega-tmss`

Internal header detection is ridiculously complicated because even the commercial releases didn’t reliably adhere to it. If you have a
commercial dump of a game that frit does not detect, it’s equally likely that it’s either a bad dump or that you’ve found some other
insane violation of the header structure that I was not previously aware of, so please feel free to open a bug about it. Homebrew ROMs that
frit fails to detect are NOT a bug, and should prompt you to point the developer of the ROM at https://plutiedev.com/rom-header with a request
to fix their ROM header.

ROMs that use this same type of header are differentiated based on the system type field in the header. ROMs must be exactly 2 kiB in
size. Filename structure and most header fields that look correct are parsed.
