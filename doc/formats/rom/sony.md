# Sony ROM Formats

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
ISO 9660 entry recording times and flags are parsed.

## Sony PlayStation disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sony-playstation-1-cue`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain either a SYSTEM.CNF file
pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure, SYSTEM.CNF fields, and header fields from the
boot executable are parsed.

## Sony PlayStation disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-1-chd`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain either a SYSTEM.CNF file
pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure, SYSTEM.CNF fields, and header fields from the
boot executable are parsed.

## Sony PlayStation disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-1-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode 2 data track.
Detection requires that it contains an ISO 9660 filesystem image, which must contain either a SYSTEM.CNF file pointing at a valid PS-X
executable or a PS-X executable named PSX.EXE. The same fields as for BIN/CUE images are parsed. A majority of
commercial Sony PlayStation game discs utilized more than one track, and this format cannot represent them accurately.

## Sony PlayStation disc image in PBP format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.pbp`

## Sony PlayStation 2 disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sony-playstation-2-cue`

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must contain a SYSTEM.CNF file
whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF fields are parsed.

## Sony PlayStation 2 disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-2-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, up to dual-layer DVD-ROM capacity. Detection
requires that it contains an ISO 9660 filesystem image with a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable.
Filename structure and SYSTEM.CNF fields are parsed. Layer count is estimated from size; CD-ROM images in ISO format are reported as
single-layer DVD-ROMs.

## Sony PlayStation 2 disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd`

DVD-style CHDs up to dual-layer DVD-ROM capacity containing an ISO 9660 filesystem with a SYSTEM.CNF file whose BOOT2 entry points at an ELF
(`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are parsed. Layer count is estimated from decoded size.
Parent CHDs are unsupported.

## Sony PlayStation 2 disc image in CD-style CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd-cd`

CD-style CHDs whose track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem with a SYSTEM.CNF file whose BOOT2 entry
points at an ELF (`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are parsed. Parent CHDs and GD-ROMs are
unsupported.

## Sony PlayStation 3 disc image in ISO format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.iso`

## Sony PlayStation 3 disc dump in JB folder format

- **Supported**: No
- **Support Planned**: Yes

JB folder dumps are a directory tree containing `PS3_GAME/USRDIR/EBOOT.BIN` rather than a single file, and are usually distributed inside an
archive.

## Sony PlayStation 3 package in PKG format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.pkg`

## Sony PlayStation Portable disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-portable-iso`

Game UMD images with 2048-byte sectors and an ISO 9660 filesystem are supported. Detection requires PSP_GAME/PARAM.SFO with category
UG and PSP_GAME/SYSDIR/EBOOT.BIN starting with a PSP encrypted executable or ELF signature. Typed PARAM.SFO entries, including title,
disc ID, and version when present, are parsed. Layer count is estimated from decoded size; trimmed dual-layer discs may appear single-layer.
Images larger than dual-layer UMD capacity and PARAM.SFO files larger than 1 MiB are rejected. UMD Video and UMD Audio are unsupported.

## Sony PlayStation Portable disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd`

DVD-style CHDs containing a game UMD are supported. Detection, parsed fields, size constraints, and layer estimation are the same as for ISO
images. Parent CHDs are unsupported.

## Sony PlayStation Portable disc image in CD-style CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd-cd`

CD-style CHDs containing exactly one Mode 1 data track with a game UMD filesystem are supported. Detection, parsed fields, size constraints,
and layer estimation are the same as for ISO images. Parent CHDs, GD-ROMs, and images with extra tracks are unsupported.

## Sony PlayStation Vita game card image in PSV format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.psv`

## Sony PlayStation Vita game dump in NoNpDrm format

- **Supported**: No
- **Support Planned**: Yes

NoNpDrm dumps are a directory tree named after the title ID rather than a single file, and are usually distributed inside an
archive.

## Sony PlayStation Vita package in VPK format

- **Supported**: No
- **Support Planned**: Yes
- **File Extensions**: `.vpk`
