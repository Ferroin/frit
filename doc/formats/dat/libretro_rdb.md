# `libretro_rdb` plugin

This format is provided by the `libretro_rdb` plugin in the `frit.dat.formats` [plugin module](../../user/PLUGINS.md).

## libretro RDB database

- **Detect Support**: Conditional
- **Read Support**: Conditional
- **Write Support**: No
- **Conditions**: Requires the `msgpack` package from the `libretro` extra of `frit-dat`; without it, the plugin is
  unavailable.
- **Detection**: Magic number
- **File Extensions**: `.rdb`
- **Format ID**: `libretro-rdb`

Databases written by RetroArch's `libretro-db`, as distributed in libretro-database. Detection requires the `RARCHDB\0`
magic number at the start of the file. A file matches fully when both its content and its extension match, and partially
when only its content matches. Each record is one entry with a single file holding its name, size, CRC32, MD5, and SHA-1
hashes, and serial number; the CRC32 is also used as the libretro CRC of the file. Other fields are kept as extra data.
If the entry or file name uses a fallback, the original `name` or `rom_name` field is kept in the extra data. RDB files
are named after the file, and the record count from the metadata, if any, is kept as `count`.
