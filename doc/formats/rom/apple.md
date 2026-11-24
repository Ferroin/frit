# Apple ROM Formats

These formats are provided by plugins in the `frit.core.formats` [plugin module](../../user/PLUGINS.md), with one section per
plugin.

Recognized top-level filesystems are exposed as `fs0`, `fs1`, and so on in ROM order, skipping unrecognized filesystems.
These parts alias existing filesystem parts; nested filesystems receive no separate parts. ProDOS file and directory
creation/modification timestamps and access flags are parsed; DOS 3.3 file types and lock flags are exposed.

## `apple_apple2` plugin

### Apple II disk image in DOS order

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.dsk`, `.do`
- **Format ID**: `apple-ii-dos-order`
- **Converts From**: None

Images must be 35 to 40 whole 16-sector tracks (143,360 to 163,840 bytes). Images are heuristic matches if they hold a
DOS 3.3 catalog chain at least as long as when read in ProDOS order, or a ProDOS volume directory when read in DOS
order. `.dsk` images matching neither order are treated as DOS order. DOS 3.3 and ProDOS filesystems are parsed. DOS 3.3
files include all of their listed sectors.

### Apple II disk image in ProDOS order

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Yes
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (filesystem structures)
- **File Extensions**: `.po`, `.dsk`
- **Format ID**: `apple-ii-prodos-order`
- **Converts From**: None

Images must be a whole number of 512-byte blocks between 143,360 bytes and 65,535 blocks. Images are heuristic matches
if they hold a ProDOS volume directory, or a DOS 3.3 catalog chain that is longer when read in ProDOS order than in DOS
order. The media type is determined from the size. DOS 3.3 and ProDOS filesystems are parsed; only the data fork of
extended ProDOS files is exposed.

### Apple II disk image in NIB format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystems are not available for 13-sector (DOS 3.2) disks.
- **Verified Against Real Dumps**: No
- **Detection**: Heuristic (address field prologue)
- **File Extensions**: `.nib`
- **Format ID**: `apple-ii-nib`
- **Converts From**: None

Images must be 35 to 40 tracks of 6,656 nibbles. Images are heuristic matches if the first track holds a 6-and-2 address
field prologue. 16-sector tracks are decoded and DOS 3.3 and ProDOS filesystems are parsed. 13-sector (DOS 3.2, 5-and-3
encoded) disks are not decoded, so no filesystem is parsed for them.

### Apple II disk image in WOZ format

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Conditional
- **Conditions**: Filesystems are not available for 13-sector (DOS 3.2) disks, 3.5-inch disks, and FLUX chunks.
- **Verified Against Real Dumps**: No
- **Detection**: File header
- **File Extensions**: `.woz`
- **Format ID**: `apple-ii-woz`
- **Converts From**: None

WOZ 1 and WOZ 2 images are identified by their header, and the CRC-32 is validated when present. The INFO and META
chunks are parsed. 16-sector 5.25-inch disks are decoded from the whole tracks in the TMAP chunk, and DOS 3.3 and ProDOS
filesystems are parsed. 13-sector (DOS 3.2) disks, 3.5-inch disks, and FLUX chunks are not decoded, so no filesystem is
parsed for them.
