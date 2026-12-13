# Timex ROM Formats

These formats are provided by the `frit.core.formats` [plugin module](../../user/PLUGINS.md).

## `timex_ts2068` plugin

### Timex Sinclair 2068 / TC2068 Dock cartridge dump

- **Detect Support**: Conditional
- **Read Support**: Yes
- **Write Support**: No
- **Filesystem Access**: Not Applicable
- **Conditions**: Detection requires the `.dck` extension.
- **Verified Against Real Dumps**: No
- **Detection**: File extension, valid bank/page types and payload lengths
- **File Extensions**: `.dck`
- **Format ID**: `timex-ts2068-dck`
- **Converts From**: None

Each 9-byte descriptor identifies a DOCK, EXROM, or HOME bank and eight 8 KiB pages. ROM and initialized RAM pages
are stored in the dump. Absent and empty RAM pages use no file space. FRIT reports the bank and page types.

[libspectrum DCK reader](https://github.com/fuse-emulator/libspectrum/blob/77c003f9b1c9896fbb3ac9c8fa8272146463174c/dck.c)
