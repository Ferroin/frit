# ROM filesystem formats

These entries describe the filesystems and file collections exposed by FRIT’s ROM readers. ROM format IDs identify
the readers that expose each filesystem. See the [support table](./README.md#filesystem-formats) for the status
definitions.

## 3DO Opera

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `3do-3do-ccd`, `3do-3do-chd`, `3do-3do-cooked`, `3do-3do-cue`, `3do-3do-iso`, `3do-3do-isz`,
  `3do-3do-mds`, `3do-3do-nrg`, `3do-3do-toc`

Uses the 3DO volume label and directory blocks. Supports interleaved files and alternate block addresses (avatars).

## Apple DOS 3.2

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `apple-ii-d13`

Uses the catalog and track/sector lists of a 13-sector disk in DOS order. Files include whole sectors and any DOS
length or address prefixes. Sparse sectors read as zeros.

## Apple DOS 3.3

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `apple-ii-2img`, `apple-ii-dos-order`, `apple-ii-iie`, `apple-ii-nib`, `apple-ii-prodos-order`, `apple-ii-woz`

Uses the catalog and track/sector lists of a 16-sector disk. Sector images can be reordered from ProDOS order.
Files include whole sectors and any DOS length or address prefixes. Sparse sectors read as zeros.

## Apple ProDOS

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `apple-ii-2img`, `apple-ii-dos-order`, `apple-ii-hdv`, `apple-ii-iie`, `apple-ii-nib`,
  `apple-ii-prodos-order`, `apple-ii-woz`
- **Conditions**: Uses 512-byte blocks in ProDOS order. A 16-sector image can be reordered from DOS order. Extended files expose only
  their data fork. Pascal areas are exposed as files containing all their blocks, and sparse blocks read as zeros.

## Commodore DOS

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `commodore-8bit-d1m`, `commodore-8bit-d2m`, `commodore-8bit-d4m`, `commodore-8bit-d64`,
  `commodore-8bit-d71`, `commodore-8bit-d80`, `commodore-8bit-d81`, `commodore-8bit-d82`, `commodore-8bit-g64`,
  `commodore-8bit-g71`, `commodore-8bit-nbz`, `commodore-8bit-nib`, `commodore-8bit-x64`

Uses the header sector and directory chain of 1541, 1571, 1581, 8050, and 8250 disks, and of the native and 1541, 1571,
and 1581 emulation partitions of CMD FD disks, each of which is a separate filesystem. GCR-encoded images are read
from the sectors decoded from their tracks. Each directory entry in use
becomes a file named after the entry with its file type (`prg`, `seq`, `usr`, `rel`, `del`, or `cbm`) as the extension,
and its data is read from its sector chain. Subdirectories of native partitions become directories named after their
entries. Locked and unclosed files are included and reported as such. REL files expose their data chain without their
side sectors, and 1581 partitions expose their sectors. Files with broken sector chains and subdirectories with broken
headers or directory chains, or that link back to a directory above them, are left out.

## Commodore T64

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `commodore-8bit-t64`

Uses the directory entries of T64 tape images, named after the description in the header. Each used entry becomes a
file named after the entry with its CBM file type (`prg`, `seq`, `usr`, `rel`, `del`, or `cbm`, or `frz` for C64S
session snapshots) as the extension, and its contents are read from the offset in the entry, with the size worked out
from the offsets of the following files as in VICE. PRG files start with the start address from their entry, as on disk.
Files whose contents do not start inside the image after the directory are left out.

## CP/M

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `amstrad-cpc-dsk`, `amstrad-cpc-edsk`, `amstrad-cpc-mfm`, `amstrad-cpc-td0`, `unknown-dsk`, `unknown-edsk`
- **Conditions**: Supports CP/M 2.2 and CP/M Plus on recognized AMSDOS data and system, IBM, and PCW / Spectrum +3 disk geometries.
  File data retains AMSDOS and +3DOS headers. CP/M Plus timestamps come from SFCBs for extent-zero entries.
  Third-party timestamp schemes are unsupported.

## DOSBox Pure ZIP contents

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Conditions**: Member reads require a supported ZIP compression method and an unencrypted member.
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `dosbox-pure-dosc`, `dosbox-pure-dosz`

Reads the stored ZIP directory as a directory tree with seekable file streams and local modification timestamps.
Paths outside the virtual root are omitted.

## FAT12 and FAT16

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `atari-st-dim`, `atari-st-hdd`, `atari-st-mfm`, `atari-st-msa`, `atari-st-st`, `atari-st-stx`, `fujitsu-fm-towns-d88`,
  `fujitsu-fm-towns-hdm`, `fujitsu-fm-towns-td0`, `ibm-pc-dsk`, `ibm-pc-edsk`, `ibm-pc-floppy`, `ibm-pc-hd-raw`, `ibm-pc-mfm`, `ibm-pc-qcow`,
  `ibm-pc-qcow2`, `ibm-pc-td0`, `ibm-pc-vhd`, `microsoft-msx-disk`, `microsoft-msx-fdi`, `microsoft-msx-hdd`, `microsoft-msx-mfm`, `microsoft-msx-td0`,
  `microsoft-msx-xsa`, `unknown-d88`, `unknown-dsk`, `unknown-edsk`
- **Conditions**: Uses the boot sector BIOS parameter block or, for ROM formats that enable fallback, a known geometry selected by
  the FAT media descriptor. Long names are skipped and files are exposed under their 8.3 names. FAT32 and exFAT are
  unsupported.

## ISO 9660

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `fujitsu-fm-towns-ccd`, `fujitsu-fm-towns-chd`, `fujitsu-fm-towns-cue`, `fujitsu-fm-towns-iso`,
  `fujitsu-fm-towns-isz`, `fujitsu-fm-towns-mds`, `fujitsu-fm-towns-nrg`, `fujitsu-fm-towns-toc`, `media-bd-video-chd`,
  `media-bd-video-chd-cd`, `media-bd-video-cue`, `media-bd-video-iso`, `media-bd-video-isz`, `media-bd-video-toc`,
  `media-dvd-video-chd`, `media-dvd-video-chd-cd`, `media-dvd-video-cue`, `media-dvd-video-iso`, `media-dvd-video-isz`,
  `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`, `media-enhanced-cd-ccd`, `media-enhanced-cd-chd`,
  `media-enhanced-cd-cue`, `media-enhanced-cd-mds`, `media-enhanced-cd-nrg`, `media-enhanced-cd-toc`,
  `media-mil-cd-ccd`, `media-mil-cd-cdi`, `media-mil-cd-chd`, `media-mil-cd-cue`, `media-mil-cd-iso`,
  `media-mil-cd-isz`, `media-mil-cd-mds`, `media-mil-cd-nrg`, `media-mil-cd-toc`, `media-pcd-ccd`, `media-pcd-chd`,
  `media-pcd-cue`, `media-pcd-mds`, `media-pcd-nrg`, `media-pcd-toc`, `media-svcd-ccd`, `media-svcd-chd`,
  `media-svcd-cue`, `media-svcd-mds`, `media-svcd-nrg`, `media-svcd-toc`, `media-umd-video-chd`,
  `media-umd-video-chd-cd`, `media-umd-video-cue`, `media-umd-video-iso`, `media-umd-video-isz`, `media-umd-video-toc`,
  `media-vcd-ccd`, `media-vcd-chd`, `media-vcd-cue`, `media-vcd-mds`, `media-vcd-nrg`, `media-vcd-toc`,
  `sega-dreamcast-cdi`, `sega-dreamcast-chd`, `sega-dreamcast-cue`, `sega-dreamcast-gdi`, `sega-dreamcast-toc`,
  `sega-mega-cd-ccd`, `sega-mega-cd-chd`, `sega-mega-cd-cue`, `sega-mega-cd-iso`, `sega-mega-cd-isz`,
  `sega-mega-cd-mds`, `sega-mega-cd-nrg`, `sega-mega-cd-raw`, `sega-mega-cd-toc`, `sega-saturn-ccd`, `sega-saturn-chd`,
  `sega-saturn-cue`, `sega-saturn-iso`, `sega-saturn-isz`, `sega-saturn-mds`, `sega-saturn-nrg`, `sega-saturn-toc`,
  `snk-neo-geo-cd-ccd`, `snk-neo-geo-cd-chd`, `snk-neo-geo-cd-cue`, `snk-neo-geo-cd-mds`, `snk-neo-geo-cd-nrg`,
  `snk-neo-geo-cd-toc`, `sony-playstation-1-cbin`, `sony-playstation-1-ccd`, `sony-playstation-1-chd`,
  `sony-playstation-1-cue`, `sony-playstation-1-ecm`, `sony-playstation-1-iso`, `sony-playstation-1-isz`,
  `sony-playstation-1-mds`, `sony-playstation-1-nrg`, `sony-playstation-1-pbp`, `sony-playstation-1-raw`,
  `sony-playstation-1-toc`, `sony-playstation-2-bdv2`, `sony-playstation-2-ccd`, `sony-playstation-2-chd`,
  `sony-playstation-2-chd-cd`, `sony-playstation-2-cso`, `sony-playstation-2-cue`, `sony-playstation-2-iso`,
  `sony-playstation-2-isz`, `sony-playstation-2-mds`, `sony-playstation-2-nrg`, `sony-playstation-2-raw2336`,
  `sony-playstation-2-raw2352`, `sony-playstation-2-raw2448`, `sony-playstation-2-toc`, `sony-playstation-2-zso`,
  `sony-playstation-portable-chd`, `sony-playstation-portable-chd-cd`, `sony-playstation-portable-cso`,
  `sony-playstation-portable-iso`, `sony-playstation-portable-isz`, `sony-playstation-portable-npdrm`,
  `sony-playstation-portable-pbp`, `sony-playstation-portable-zso`, `unknown-ccd`, `unknown-chd`, `unknown-cue`,
  `unknown-iso9660`, `unknown-isz`, `unknown-mds`, `unknown-nrg`, `unknown-toc`

## ISO 13490

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `media-bd-video-chd`, `media-bd-video-chd-cd`, `media-bd-video-cue`, `media-bd-video-iso`,
  `media-bd-video-isz`, `media-bd-video-toc`, `media-dvd-video-chd`, `media-dvd-video-chd-cd`, `media-dvd-video-cue`,
  `media-dvd-video-iso`, `media-dvd-video-isz`, `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`,
  `media-enhanced-cd-ccd`, `media-enhanced-cd-chd`, `media-enhanced-cd-cue`, `media-enhanced-cd-mds`,
  `media-enhanced-cd-nrg`, `media-enhanced-cd-toc`, `media-mil-cd-ccd`, `media-mil-cd-cdi`, `media-mil-cd-chd`,
  `media-mil-cd-cue`, `media-mil-cd-iso`, `media-mil-cd-isz`, `media-mil-cd-mds`, `media-mil-cd-nrg`,
  `media-mil-cd-toc`, `media-pcd-ccd`, `media-pcd-chd`, `media-pcd-cue`, `media-pcd-mds`, `media-pcd-nrg`,
  `media-pcd-toc`, `media-svcd-ccd`, `media-svcd-chd`, `media-svcd-cue`, `media-svcd-mds`, `media-svcd-nrg`,
  `media-svcd-toc`, `media-umd-video-chd`, `media-umd-video-chd-cd`, `media-umd-video-cue`, `media-umd-video-iso`,
  `media-umd-video-isz`, `media-umd-video-toc`, `media-vcd-ccd`, `media-vcd-chd`, `media-vcd-cue`, `media-vcd-mds`,
  `media-vcd-nrg`, `media-vcd-toc`, `sega-dreamcast-cdi`, `sega-dreamcast-chd`, `sega-dreamcast-cue`,
  `sega-dreamcast-gdi`, `sega-dreamcast-toc`, `sega-mega-cd-ccd`, `sega-mega-cd-chd`, `sega-mega-cd-cue`,
  `sega-mega-cd-iso`, `sega-mega-cd-isz`, `sega-mega-cd-mds`, `sega-mega-cd-nrg`, `sega-mega-cd-raw`,
  `sega-mega-cd-toc`, `sega-saturn-ccd`, `sega-saturn-chd`, `sega-saturn-cue`, `sega-saturn-iso`, `sega-saturn-isz`,
  `sega-saturn-mds`, `sega-saturn-nrg`, `sega-saturn-toc`, `snk-neo-geo-cd-ccd`, `snk-neo-geo-cd-chd`,
  `snk-neo-geo-cd-cue`, `snk-neo-geo-cd-mds`, `snk-neo-geo-cd-nrg`, `snk-neo-geo-cd-toc`, `sony-playstation-1-cbin`,
  `sony-playstation-1-ccd`, `sony-playstation-1-chd`, `sony-playstation-1-cue`, `sony-playstation-1-iso`,
  `sony-playstation-1-isz`, `sony-playstation-1-mds`, `sony-playstation-1-nrg`, `sony-playstation-1-pbp`,
  `sony-playstation-1-raw`, `sony-playstation-1-toc`, `sony-playstation-2-bdv2`, `sony-playstation-2-ccd`,
  `sony-playstation-2-chd`, `sony-playstation-2-chd-cd`, `sony-playstation-2-cso`, `sony-playstation-2-cue`,
  `sony-playstation-2-iso`, `sony-playstation-2-isz`, `sony-playstation-2-mds`, `sony-playstation-2-nrg`,
  `sony-playstation-2-toc`, `sony-playstation-2-zso`, `sony-playstation-portable-chd`,
  `sony-playstation-portable-chd-cd`, `sony-playstation-portable-cso`, `sony-playstation-portable-iso`,
  `sony-playstation-portable-isz`, `sony-playstation-portable-npdrm`, `sony-playstation-portable-pbp`,
  `sony-playstation-portable-zso`, `unknown-ccd`, `unknown-chd`, `unknown-cue`, `unknown-iso9660`, `unknown-isz`, `unknown-mds`,
  `unknown-nrg`, `unknown-toc`
- **Conditions**: Uses the prevailing primary volume descriptor when ECMA-119 descriptors are absent, and reads
  timestamps from directory records. Associated files, extended attributes other than FC and MF, and file sections
  on other volumes are unsupported.

## Microsoft Xbox XDVDFS

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `microsoft-xbox-cci`, `microsoft-xbox-iso`, `microsoft-xbox-xiso`
- **Conditions**: Uses the Xbox media descriptor at sector 32 of the filesystem. The recorded FILETIME comes from the volume header.
  Directory tables larger than 32 MiB are unsupported.

## MSX cassette files

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `microsoft-msx-cas`, `microsoft-msx-csw`, `microsoft-msx-wav`

Uses the aligned CAS block markers and standard binary, BASIC, and ASCII file headers. Other blocks, including
custom loader blocks, appear individually as BLOCK~N entries.

## N88-BASIC (FAT8)

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `nec-pc-88-d88`, `nec-pc-88-mfm`, `nec-pc-88-td0`, `unknown-d88`
- **Conditions**: Supports 1D, 2D, and 2HD layouts with 256-byte sectors. The 1DD and 2DD layouts are unsupported. The filesystem has
  a flat directory.

## Nintendo 3DS ExeFS

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-3ds-bcci`, `nintendo-3ds-bcxi`, `nintendo-3ds-cci`,
  `nintendo-3ds-cci-rom-weaver-trimmed`, `nintendo-3ds-cia`, `nintendo-3ds-cxi`, `nintendo-3ds-zcci`,
  `nintendo-3ds-zcci-rom-weaver-trimmed`, `nintendo-3ds-zcia`, `nintendo-3ds-zcxi`

Uses the ExeFS file table in an unencrypted Nintendo 3DS NCCH partition. Files are returned as stored, including
compressed executable content.

## Nintendo 3DS RomFS

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-3ds-3dsx`, `nintendo-3ds-bcci`, `nintendo-3ds-bcxi`, `nintendo-3ds-cci`,
  `nintendo-3ds-cci-rom-weaver-trimmed`, `nintendo-3ds-cia`, `nintendo-3ds-cxi`, `nintendo-3ds-z3dsx`, `nintendo-3ds-zcci`,
  `nintendo-3ds-zcci-rom-weaver-trimmed`, `nintendo-3ds-zcia`, `nintendo-3ds-zcxi`
- **Conditions**: Supports IVFC RomFS in unencrypted Nintendo 3DS NCCH partitions. The NCCH header must advertise a RomFS section and
  the IVFC and level-3 headers must be readable. Other RomFS layouts are unsupported.

## Nintendo DS NitroARC (NARC)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-ds-decrypted`, `nintendo-ds-decrypted-rom-weaver-trimmed`, `nintendo-ds-decrypted-supercard`,
  `nintendo-dsi-decrypted`, `nintendo-dsi-decrypted-rom-weaver-trimmed`, `nintendo-dsi-decrypted-supercard`,
  `nintendo-dsi-digital-decrypted`, `nintendo-dsi-digital-decrypted-supercard`

Detects NARC archives inside NitroROM or another NitroARC by reading their BTAF, BTNF, and GMIF chunks. An archive
remains readable as a file and can also be traversed as a directory. Nested archives receive no separate ROM parts.

## Nintendo DS NitroROM

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-ds-decrypted`, `nintendo-ds-decrypted-rom-weaver-trimmed`, `nintendo-ds-decrypted-supercard`,
  `nintendo-dsi-decrypted`, `nintendo-dsi-decrypted-rom-weaver-trimmed`, `nintendo-dsi-decrypted-supercard`,
  `nintendo-dsi-digital-decrypted`, `nintendo-dsi-digital-decrypted-supercard`

Uses the ROM header’s filename, allocation, and overlay tables. Overlay files and unreferenced allocations appear
in synthetic directories. Embedded NARC files can be traversed as NitroARC filesystems.

## Nintendo Famicom Disk System

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-fds`, `nintendo-fds-fwnes`, `nintendo-fds-qd`, `nintendo-fds-qd-tnes`

Uses the file headers and data blocks on each disk side. Files expose their PRG, CHR, or VRAM type.

## Nintendo GameCube FST

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-gamecube-ciso`, `nintendo-gamecube-gcz`, `nintendo-gamecube-iso`,
  `nintendo-gamecube-isz`, `nintendo-gamecube-nkit-gcz`, `nintendo-gamecube-nkit-iso`, `nintendo-gamecube-rvz`,
  `nintendo-gamecube-tgc`, `nintendo-gamecube-wia`

Uses the file and directory table referenced by the GameCube disc header. File offsets are in bytes.

## Nintendo MultiFileSystem (MFS)

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `nintendo-64-64dd`
- **Conditions**: Uses formatted ROM and RAM areas on SDK, MAME, and compact D64 disk images. Legacy images detected by a
  cartridge-style header expose no volumes. Encoded files are returned as stored and marked as encoded in their
  metadata.

## Nintendo Wii/DS WAD and TAD title contents

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-dsi-tad`, `nintendo-wii-wad`

Uses the title metadata to present a flat list of decrypted content records as .app files. The ROM’s title
decryption requirements apply. Filesystems inside the content records are opaque.

## Nintendo Wii FST

- **Detect Support**: Yes
- **Read Support**: Yes
- **Timestamps from Filesystem Metadata**: No
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `nintendo-wii-ciso`, `nintendo-wii-gcz`, `nintendo-wii-iso`, `nintendo-wii-isz`,
  `nintendo-wii-nfs`, `nintendo-wii-nkit-gcz`, `nintendo-wii-nkit-iso`, `nintendo-wii-rvz`, `nintendo-wii-wbfs`,
  `nintendo-wii-wia`

Uses the file and directory table referenced by the header of a Wii partition. File offsets are in four-byte words.
The ROM reader supplies the decrypted partition data.

## Philips CD-RTOS

- **Detect Support**: Yes
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: No
- **ROM Format IDs**: `philips-cd-i-ccd`, `philips-cd-i-chd`, `philips-cd-i-cue`, `philips-cd-i-mds`,
  `philips-cd-i-nrg`, `philips-cd-i-toc`
- **Conditions**: The Philips CD-i reader uses the disc label and path table on track 1. With 2048-byte sectors, subheaders are
  absent and only the first 2048 bytes of each Form 2 sector can be read. CD-DA entries appear empty. Interleaved
  real-time files include all channels.

## UDF

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Timestamps from Filesystem Metadata**: Yes
- **Verified Against Real Dumps**: Yes
- **ROM Format IDs**: `media-bd-video-chd`, `media-bd-video-chd-cd`, `media-bd-video-cue`, `media-bd-video-iso`,
  `media-bd-video-isz`, `media-bd-video-toc`, `media-dvd-video-chd`, `media-dvd-video-chd-cd`, `media-dvd-video-cue`,
  `media-dvd-video-iso`, `media-dvd-video-isz`, `media-dvd-video-mds`, `media-dvd-video-nrg`, `media-dvd-video-toc`,
  `media-enhanced-cd-ccd`, `media-enhanced-cd-chd`, `media-enhanced-cd-cue`, `media-enhanced-cd-mds`,
  `media-enhanced-cd-nrg`, `media-enhanced-cd-toc`, `unknown-ccd`, `unknown-chd`, `unknown-cue`, `unknown-isz`,
  `unknown-mds`, `unknown-nrg`, `unknown-toc`, `unknown-udf`
- **Conditions**: Supports revisions 1.00 through 2.50 with physical, virtual (VAT), and metadata partitions. Requires cooked sectors
  and a readable root directory. Sparable partitions and unsupported ICB strategies are rejected. Only the main data
  stream is exposed.
