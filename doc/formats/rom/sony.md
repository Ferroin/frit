# Sony ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts.
ISO 9660 entry recording times and flags are parsed.

## `sony_ps1` plugin

### Sony PlayStation disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sony-playstation-1-cue`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

### Sony PlayStation disc image in CloneCD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd`
- **Format ID**: `sony-playstation-1-ccd`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file is not read.

### Sony PlayStation disc image in MDS/MDF format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds`
- **Format ID**: `sony-playstation-1-mds`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported.

### Sony PlayStation disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-1-chd`

Detection requires that track 1 is a Mode 2 data track containing an ISO 9660 filesystem image, which must contain
either a SYSTEM.CNF file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. Filename structure,
SYSTEM.CNF fields, and header fields from the boot executable are parsed.

### Sony PlayStation disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-1-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, which is treated as a Mode
2 data track. Detection requires that it contains an ISO 9660 filesystem image, which must contain either a SYSTEM.CNF
file pointing at a valid PS-X executable or a PS-X executable named PSX.EXE. The same fields as for BIN/CUE images are
parsed. A majority of commercial Sony PlayStation game discs utilized more than one track, and this format cannot
represent them accurately.

### Sony PlayStation disc image in PBP format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, disc table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-1-pbp`

Unencrypted PSISOIMG and PSTITLEIMG archives with up to five bootable PlayStation discs are supported. Stored and
DEFLATE-compressed 2352-byte sectors are decoded using the track table. Audio tracks must share the sector block table
with data tracks. The first disc supplies boot metadata, and subsequent discs expose their data and filesystems in
package order.

## `sony_ps2` plugin

### Sony PlayStation 2 disc image in BIN/CUE format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.cue`
- **Format ID**: `sony-playstation-2-cue`

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

### Sony PlayStation 2 disc image in CloneCD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.ccd`
- **Format ID**: `sony-playstation-2-ccd`

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

The IMG file must be next to the CCD file and have the same name. The SUB file is not read.

### Sony PlayStation 2 disc image in MDS/MDF format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.mds`
- **Format ID**: `sony-playstation-2-mds`

Detection requires that track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem image, which must
contain a SYSTEM.CNF file whose BOOT2 entry points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF
fields are parsed.

The MDF file is the one named in the MDS file. Only MDS version 1 files whose tracks are each stored in a single data
file are supported. Images of DVD-ROMs are supported, with the layer count estimated from the size of track 1.

### Sony PlayStation 2 disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-2-iso`

The image must hold only track 1, as a sequence of 2048-byte sectors without sector headers, up to dual-layer DVD-ROM
capacity. Detection requires that it contains an ISO 9660 filesystem image with a SYSTEM.CNF file whose BOOT2 entry
points at an ELF (`\x7fELF`) executable. Filename structure and SYSTEM.CNF fields are parsed. Layer count is estimated
from size; CD-ROM images in ISO format are reported as single-layer DVD-ROMs.

### Sony PlayStation 2 disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd`

DVD-style CHDs up to dual-layer DVD-ROM capacity containing an ISO 9660 filesystem with a SYSTEM.CNF file whose BOOT2
entry points at an ELF (`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are parsed. Layer
count is estimated from decoded size. Parent CHDs are unsupported.

### Sony PlayStation 2 disc image in CD-style CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-2-chd-cd`

CD-style CHDs whose track 1 is a Mode 1 or Mode 2 data track containing an ISO 9660 filesystem with a SYSTEM.CNF file
whose BOOT2 entry points at an ELF (`\x7fELF`) executable are supported. Filename structure and SYSTEM.CNF fields are
parsed. Parent CHDs and GD-ROMs are unsupported.

### Sony PlayStation 2 disc image in CSO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: CISO header, block index, and disc structure
- **File Extensions**: `.cso`
- **Format ID**: `sony-playstation-2-cso`

CISO versions 0 and 1 use stored and raw Deflate blocks. Block sizes are powers of two from 2 KiB through 16 MiB. The
decoded image must be a whole number of 2048-byte sectors. Detection, parsed fields, disc capacity, and layer estimation
follow the ISO format. CISO version 2 is unsupported.

### Sony PlayStation 2 disc image in ZSO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: ZISO header, block index, and disc structure
- **File Extensions**: `.zso`
- **Format ID**: `sony-playstation-2-zso`

ZISO versions 0 and 1 use the CSO layout with stored and raw LZ4 blocks. Block size, sector, detection, parsed field,
capacity, and layer estimation constraints follow the CSO format.

## `sony_psp` plugin

### Sony PlayStation Portable disc image in ISO format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.iso`
- **Format ID**: `sony-playstation-portable-iso`

Game UMD images with 2048-byte sectors and an ISO 9660 filesystem are supported. Detection requires PSP_GAME/PARAM.SFO
with category UG and PSP_GAME/SYSDIR/EBOOT.BIN starting with a PSP encrypted executable or ELF signature. Typed
PARAM.SFO entries, including title, disc ID, and version when present, are parsed. Layer count is estimated from decoded
size; trimmed dual-layer discs may appear single-layer. Images larger than dual-layer UMD capacity and PARAM.SFO files
larger than 1 MiB are rejected. UMD Video and UMD Audio are unsupported.

### Sony PlayStation Portable disc image in CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd`

DVD-style CHDs containing a game UMD are supported. Detection, parsed fields, size constraints, and layer estimation are
the same as for ISO images. Parent CHDs are unsupported.

### Sony PlayStation Portable disc image in CD-style CHD format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Disc Structure
- **File Extensions**: `.chd`
- **Format ID**: `sony-playstation-portable-chd-cd`

CD-style CHDs containing exactly one Mode 1 data track with a game UMD filesystem are supported. Detection, parsed
fields, size constraints, and layer estimation are the same as for ISO images. Parent CHDs, GD-ROMs, and images with
extra tracks are unsupported.

### Sony PlayStation Portable disc image in CSO format

- **Supported**: Yes
- **Verified Against Real Dumps**: Yes
- **Detection**: CISO header, block index, and disc structure
- **File Extensions**: `.cso`
- **Format ID**: `sony-playstation-portable-cso`

CISO versions 0 and 1 use stored and raw Deflate blocks. Block sizes are powers of two from 2 KiB through 16 MiB.
Game detection, parsed fields, and disc capacity follow the ISO format.

### Sony PlayStation Portable disc image in ZSO format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: ZISO header, block index, and disc structure
- **File Extensions**: `.zso`
- **Format ID**: `sony-playstation-portable-zso`

ZISO versions 0 and 1 use the CSO layout with stored and raw LZ4 blocks. Block size, game detection, parsed field, and
disc capacity constraints follow the CSO format.

### Sony PlayStation Portable disc image in NPDRM PBP format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: PBP and NPUMDIMG signatures, decrypted header fields, block table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-npdrm`

Fixed-key NPUMDIMG archives with encrypted headers and stored or LZRC-compressed blocks are supported with configured
PSP key material. Game detection, parsed fields, and size constraints follow the ISO format.

### Sony PlayStation Portable disc image in PBP format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, NPUMDIMG block table, and disc structure
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-pbp`

NPUMDIMG archives with plaintext headers and unencrypted blocks are supported. Stored and LZRC-compressed blocks are
decoded. Game detection, parsed fields, size constraints, and layer estimation follow the ISO format.

### Sony PlayStation Portable homebrew in EBOOT.PBP format

- **Supported**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: PBP header, PARAM.SFO, and ELF signature
- **File Extensions**: `.pbp`
- **Format ID**: `sony-playstation-portable-eboot-pbp`

Packages must contain a memory stick game PARAM.SFO and an unencrypted ELF payload in DATA.PSP. Typed PARAM.SFO entries
are parsed and nonempty package sections are exposed by name.
