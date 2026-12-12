# `clrmamepro` plugin

This format is provided by the `clrmamepro` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## ClrMamePro DAT file

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Block structure
- **File Extensions**: `.dat`, `.txt`
- **Format ID**: `clrmamepro-txt`

Text DAT files made of `key ( ... )` blocks, as written by ClrMamePro and by MAME with `-listinfo`, and used by
libretro-database. Detection requires the file to start with a `clrmamepro`, `game`, `machine`, or `resource` block. A
file matches fully when both its content and its extension match, and partially when only its content matches. The
header is read from a `clrmamepro` block that comes before any entries. Entries are read from `game`, `machine`, and
`resource` blocks, including their parent (`cloneof`), serial number, `rom` and `disk` files with any sizes, CRC32, MD5,
SHA-1, and SHA-256 hashes, and dump status, and `sample` values. Other values are kept as extra data, as are blocks
nested in the header or in entries, such as `release`, `video`, or `dipswitch`. Other top-level blocks are ignored.
Quoted values have no escape syntax.
