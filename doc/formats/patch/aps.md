# `aps` plugin

These formats are provided by the `aps` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## APS (GBA)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.aps`
- **Generation Flags**: None
- **Format ID**: `aps-gba`

Identified by the `APS1` magic and a size of 12 bytes plus a whole number of 65,544-byte records, each covering a 64 KiB
block. The source must have the source size in the header and match the CRC-16/CCITT-FALSE of every source block, taken
over the part of the block inside the source. The output has the target size in the header: the source, truncated or
extended with zeros, with each block XORed with its record's data. Patch generation requires both the source and target
sizes to fit in a 32-bit unsigned integer.

## APS (N64)

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.aps`
- **Generation Flags**: `n64-specific`, `v64`
- **Format ID**: `aps-n64`

Identified by the `APS10` magic, patch type 0 (simple) or 1 (N64 specific), encoding method 0, an
original image format of 0 or 1 for N64 specific patches, and records that exactly fill the rest of the file. The
destination size is taken to be 4 bytes, as in the xPSapply erratum and RomPatcher.JS, so records start at offset `0x3d`
for simple patches and `0x4e` for N64 specific patches. The output is the source, truncated or extended with zeros to the
destination size, with the records written over it. Records apply to the ROM in the byte order it had when the patch was
made, and are not converted to other byte orders. N64 specific patches only match sources whose cart ID at `0x3c` and
CRC at `0x10` equal those in the patch, compared as stored; simple patches match any source. Parsed data includes the
description, and for N64 specific patches the original image format, cart ID, and CRC.

Patch generation requires the target size to fit in a 32-bit unsigned integer. Setting `n64-specific` writes an N64
specific header and requires the source to be at least `0x3f` bytes long to read the cart ID and CRC; setting `v64`
with it records Doctor V64 (`0`) instead of CD64/Z64/Wc/SP (`1`) as the original image format.
