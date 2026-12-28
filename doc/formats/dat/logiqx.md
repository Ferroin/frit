# `logiqx` plugin

This format is provided by the `logiqx` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## Logiqx XML DAT file

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Detection**: Root element
- **File Extensions**: `.dat`, `.xml`
- **Format ID**: `logiqx-xml`
- **Converts From**: `ares-bml-per-rom`, `ares-bml-whole-rom`, `bizhawk-gamedb`, `clrmamepro-txt`, `doscenter`, `fdat`,
  `htgdb-smdb`, `libretro-rdb`, `logiqx-xml`, `mame-listxml`, `openmsx-xml`

XML DAT files following the Logiqx `datafile.dtd`, as used by No-Intro and Redump. Detection requires a `datafile` root
element, optionally preceded by a byte order mark, an XML declaration, a document type declaration, and comments. A file
matches fully when both its content and its extension match, and partially when only its content matches. The header is
read from the `header` element. Entries are read from `game` and `machine` elements, including their parent (`cloneof`),
category, No-Intro `id`, and `rom`, `disk`, and `sample` files with their sizes, CRC32, MD5, SHA-1, and SHA-256 hashes,
and serial numbers. Other attributes and elements are kept as extra data. Entity definitions and external references are
rejected.

A file whose hashes are all made of the letter `x`, repeated to the length of the hash, with a size of `-`, or of `0` next to
at least one such hash, is a placeholder, and is read as a file whose size and hashes are not recorded.
A CUE or GDI sheet that is listed as a good file without a size and hashes is written as such a placeholder, with a size of
`-`, and a value for each of these hashes that any file in the DAT has. FRIT 0.3.0 and older cannot read these files.

Files are written as UTF-8 XML 1.0, with the Logiqx document type declaration unless the `doctype` write flag is turned
off. Data is placed by name, following the DTD and the extensions written by SabreTools: unknown entry data is written as
child elements and unknown file data as attributes, so a nonstandard entry attribute is read back as an element.
Characters that XML 1.0 cannot hold are replaced with U+FFFD.

For `disk` items, FRIT matches the recorded SHA-1 to the overall SHA-1 in the header of a stored CHD. A complete
match that uses a CHD header is `DERIVED`. This checks only the header, so a damaged CHD can match.
Use `frit rom verify` to check the data of a CHD FRIT can decode.
