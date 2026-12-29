# `libretro_rdb` plugin

This format is provided by the `libretro_rdb` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## libretro RDB database

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Magic number
- **File Extensions**: `.rdb`
- **Format ID**: `libretro-rdb`

Databases written by RetroArch's `libretro-db`, as distributed in libretro-database. Detection requires the `RARCHDB\0`
magic number at the start of the file. A file matches fully when both its content and its extension match, and partially
when only its content matches. Each record is one entry with a single file holding its name, size, CRC32, MD5, and SHA-1
hashes, and serial number. The CRC32 and the serial number are also recorded as the `libretro_crc` and `libretro_serial`
of the file, and the libretro ID of a ROM matches either of them. Other fields are kept as extra data. If the entry or
file name uses a fallback, the original `name` or `rom_name` field is kept in the extra data. RDB files are named after
the file, and the record count from the metadata, if any, is kept as `count`.
