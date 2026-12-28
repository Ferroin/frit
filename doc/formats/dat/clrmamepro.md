# `clrmamepro` plugin

This format is provided by the `clrmamepro` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## ClrMamePro DAT file

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Detection**: Block structure
- **File Extensions**: `.dat`, `.txt`
- **Format ID**: `clrmamepro-txt`
- **Converts From**: `ares-bml-per-rom`, `ares-bml-whole-rom`, `bizhawk-gamedb`, `clrmamepro-txt`, `doscenter`, `fdat`,
  `htgdb-smdb`, `libretro-rdb`, `logiqx-xml`, `mame-listxml`, `openmsx-xml`

Text DAT files made of `key ( ... )` blocks, as written by ClrMamePro and by MAME with `-listinfo`, and used by
libretro-database. Detection requires the file to start with a `clrmamepro`, `game`, `machine`, or `resource` block. A
file matches fully when both its content and its extension match, and partially when only its content matches. The
header is read from a `clrmamepro` block that comes before any entries. Entries are read from `game`, `machine`, and
`resource` blocks, including their parent (`cloneof`), serial number, `rom` and `disk` files with any sizes, CRC32, MD5,
SHA-1, and SHA-256 hashes, and dump status, and `sample` values. Other values are kept as extra data, as are blocks
nested in the header or in entries, such as `release`, `video`, or `dipswitch`. Other top-level blocks are ignored.
Quoted values have no escape syntax.

A file whose hashes are all made of the letter `x`, repeated to the length of the hash, with a size of `-`, or of `0` next to
at least one such hash, is a placeholder, and is read as a file whose size and hashes are not recorded.
A CUE or GDI sheet that is listed as a good file without a size and hashes is written as such a placeholder, with a size of
`-`, and a value for each of these hashes that any file in the DAT has. FRIT 0.3.0 and older cannot read these files.

Files are written as UTF-8 text, with values in the order SabreTools writes them. Values other than sizes and hashes are
quoted, and double quotes in values are replaced with two single quotes, as SabreTools does. Only the first `serial`
value of an entry is read back as its serial number.

For `disk` items, FRIT matches the recorded SHA-1 to the overall SHA-1 in the header of a stored CHD. A complete
match that uses a CHD header is `DERIVED`. This checks only the header, so a damaged CHD can match.
Use `frit rom verify` to check the data of a CHD FRIT can decode.
