# `aps` plugin

These formats are provided by the `aps` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## APS (GBA)

- **Detect Support**: Yes
- **Read Support**: No
- **Write Support**: No
- **File Extensions**: `.aps`
- **Generation Flags**: None
- **Format ID**: `aps-gba`

Detection only. Identified by the `APS1` magic and a size of 12 bytes plus a whole number of 65,544-byte records, each
covering a 64 KiB block. Patches in this format cannot be inspected or applied; convert them with RomPatcher.JS instead.

## APS (N64)

- **Detect Support**: Yes
- **Read Support**: No
- **Write Support**: No
- **File Extensions**: `.aps`
- **Generation Flags**: None
- **Format ID**: `aps-n64`

Detection only. Identified by the `APS10` magic, patch type 0 (simple) or 1 (N64 specific), encoding method 0, an
original image format of 0 or 1 for N64 specific patches, and records that exactly fill the rest of the file. The
destination size is taken to be 4 bytes, as in the xPSapply erratum and RomPatcher.JS, so records start at offset `0x3d`
for simple patches and `0x4e` for N64 specific patches. Applying these patches depends on the byte order of the ROM in a
way that cannot be inferred from the patch, so they cannot be inspected or applied; convert them with RomPatcher.JS
instead.
